"""One authenticated import on a blank schema. An interrupted import stays blocked."""

import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from ledger.secure_files import convert


class Command(BaseCommand):
    help = "Docker only. Restore a verified seed to an empty application database."

    def handle(self, **kwargs):
        tables = set(connection.introspection.table_names())
        marker = "mb_seed_incomplete"
        if marker in tables:
            raise CommandError("Incomplete seed import. Restore the database before continuing.")
        if tables:
            return
        seed = Path("/seed/initial.sql.enc")
        if Path("/seed/initial.sql").exists():
            raise CommandError("Encrypt the legacy seed before first boot.")
        if not seed.exists():
            return
        cfg = connection.settings_dict
        with TemporaryDirectory() as stage:
            sql = Path(stage) / "seed.sql"
            convert(seed, sql, settings.BACKUP_KEY, decrypt=True)
            with connection.cursor() as cursor:
                cursor.execute("CREATE TABLE mb_seed_incomplete (flag INTEGER)")
            with sql.open("rb") as data:
                subprocess.run(
                    [
                        "mysql",
                        "--binary-mode",
                        "--ssl-ca=" + settings.MYSQL_CA,
                        "--ssl-verify-server-cert",
                        "-h",
                        cfg["HOST"],
                        "-u",
                        cfg["USER"],
                        cfg["NAME"],
                    ],
                    stdin=data,
                    env={"MYSQL_PWD": cfg["PASSWORD"], "PATH": os.environ["PATH"]},
                    check=True,
                )
            with connection.cursor() as cursor:
                for table in ("ledger_bill", "ledger_passage"):
                    cursor.execute(f"UPDATE {table} SET indexed = ''")
                cursor.execute("DROP TABLE mb_seed_incomplete")
