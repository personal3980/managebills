"""Create and verify a private, restorable MySQL dump without temporary workspaces."""

import re
import subprocess
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, connections
from django.utils import timezone

from ledger.models import Client, DemoBudget, EmailChallenge, ImportJob, SecurityCounter
from ledger.secure_files import convert


@contextmanager
def scratch():
    name = "mb_restore_" + uuid.uuid4().hex
    with connection.cursor() as cursor:
        cursor.execute(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4")
    connections.databases[name] = {**connection.settings_dict, "NAME": name}
    try:
        yield name
    finally:
        connections[name].close()
        del connections[name]
        del connections.databases[name]
        with connection.cursor() as cursor:
            cursor.execute(f"DROP DATABASE `{name}`")


def counts(name):
    conn = connections[name]
    output = {}
    with conn.cursor() as cursor:
        for table in conn.introspection.table_names():
            cursor.execute("SELECT COUNT(*) FROM " + conn.ops.quote_name(table))
            output[table] = cursor.fetchone()[0]
    return output


def export(directory):
    if not settings.BACKUP_KEY:
        raise CommandError("Set BACKUP_KEY outside the backup directory before exporting.")
    cfg = connection.settings_dict
    source = cfg["NAME"]
    if not re.fullmatch(r"[a-zA-Z0-9_]+", source):
        raise CommandError("Use a database name containing letters, digits and underscores.")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = directory / (source + "-" + timezone.now().strftime("%Y%m%dT%H%M%S%f") + ".sql.enc")
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        options = Path(tmp) / "client.cnf"

        def escape(s):
            return str(s).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

        options.write_text(
            "[client]\n"
            + "".join(
                f'{k.lower()}="{escape(cfg[k])}"\n' for k in ("HOST", "USER", "PASSWORD", "PORT")
            )
        )
        if cfg["HOST"].startswith("/"):
            options.write_text(options.read_text().replace("host=", "socket="))
        if settings.MYSQL_CA:
            with options.open("a") as out:
                out.write("ssl-ca=" + settings.MYSQL_CA + "\n")
                out.write(
                    "ssl-verify-server-cert\n"
                    if b"MariaDB" in subprocess.check_output(["mysql", "--version"])
                    else "ssl-mode=VERIFY_IDENTITY\n"
                )
        options.chmod(0o600)
        defaults = "--defaults-file=" + str(options)
        dump = [
            "mysqldump",
            defaults,
            "--single-transaction",
            "--no-tablespaces",
            "--skip-triggers",
            "--hex-blob",
        ]
        # Debian's default MySQL client ships MariaDB's compatible dump utility.
        if b"MariaDB" not in subprocess.check_output(["mysqldump", "--version"]):
            dump.append("--set-gtid-purged=OFF")
            if b"--masking-policies" in subprocess.check_output(["mysqldump", "--help"]):
                dump.append("--skip-masking-policies")
        sql = Path(tmp) / "verified.sql"
        with scratch() as copy:
            # Keep session schema, but never copy signed-in sessions or guest conversations.
            with subprocess.Popen(
                [*dump, "--ignore-table=" + source + ".django_session", source],
                stdout=subprocess.PIPE,
            ) as stream:
                subprocess.run(["mysql", defaults, copy], stdin=stream.stdout, check=True)
                if stream.wait():
                    raise CommandError("MySQL snapshot failed.")
            schema = subprocess.check_output([*dump, "--no-data", source, "django_session"])
            subprocess.run(["mysql", defaults, copy], input=schema, check=True)
            Client.objects.using(copy).filter(demo_until__isnull=False).delete()
            DemoBudget.objects.using(copy).all().delete()
            ImportJob.objects.using(copy).filter(status__in=["processing", "review"]).delete()
            EmailChallenge.objects.using(copy).filter(verified=False).delete()
            SecurityCounter.objects.using(copy).filter(key__startswith="ip:").delete()
            expected = counts(copy)
            with sql.open("wb") as out:
                subprocess.run([*dump, copy], stdout=out, check=True)
            sql.chmod(0o600)
        with scratch() as restored, sql.open("rb") as data:
            subprocess.run(["mysql", defaults, restored], stdin=data, check=True)
            if (
                counts(restored) != expected
                or Client.objects.using(restored).filter(demo_until__isnull=False).exists()
            ):
                raise CommandError("Restored table counts or workspace checks failed.")
        convert(sql, target, settings.BACKUP_KEY)
    return target


class Command(BaseCommand):
    help = "Back up permanent books. Restore into a disposable schema and verify every table count."

    def add_arguments(self, parser):
        parser.add_argument("--directory", type=Path, default=settings.BASE_DIR / "var" / "backups")

    def handle(self, **options):
        try:
            self.stdout.write(f"Verified {export(options['directory'])}")
        except (OSError, subprocess.CalledProcessError) as exc:
            raise CommandError(
                "Backup failed. Check MySQL tools, permissions and free disk space."
            ) from exc
