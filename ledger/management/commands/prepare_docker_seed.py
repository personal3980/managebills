"""Publish one verified snapshot for the first start of Docker MySQL."""

import os
import subprocess
import tempfile
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from .backup_books import export


class Command(BaseCommand):
    help = "Prepare a one-time Docker seed from the current MySQL database."

    def handle(self, **options):
        private = settings.BASE_DIR / "var" / "docker-seed"
        mount = private / "mysql"
        seed = mount / "initial.sql.enc"
        if seed.exists() or (mount / "initial.sql").exists():
            raise CommandError(f"Refusing to overwrite {seed}.")

        try:
            # Only the nested folder is mounted. MySQL has a different UID on Linux.
            private.mkdir(mode=0o700, parents=True, exist_ok=True)
            private.chmod(0o700)
            mount.mkdir(exist_ok=True)
            mount.chmod(0o755)
            with tempfile.TemporaryDirectory(dir=private) as staging:
                snapshot = export(Path(staging))
                snapshot.chmod(0o444)
                # Publish atomically, without replacing a concurrent export.
                os.link(snapshot, seed)
        except (OSError, subprocess.CalledProcessError) as exc:
            raise CommandError("Cannot prepare seed. Check MySQL tools and permissions.") from exc
        self.stdout.write(f"Verified seed saved to {seed}")
