"""Upgrade the original local Docker accounts in place after a verified backup."""

import filecmp
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import dotenv_values

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from ledger.secure_files import convert  # noqa: E402


def main():
    config = dotenv_values(root / ".env")
    passwords = [
        config.get("DOCKER_" + name + "_PASSWORD", "")
        for name in ("MYSQL_ROOT", "MIGRATOR", "WEB", "BACKUP")
    ]
    if len(set(passwords)) != 4 or not all(re.fullmatch("[a-f0-9]{64}", s) for s in passwords):
        raise SystemExit("Run docker/prepare_env.py to generate separate credentials first.")
    admin, migrator, web, backup = passwords
    if config.get("MYSQL_DATABASE") != "managebills":
        raise SystemExit("This upgrade is specific to the original managebills schema.")
    seed = root / "var/docker-seed/mysql/initial.sql"
    if seed.exists():
        encrypted = seed.with_suffix(".sql.enc")
        if not encrypted.exists():
            convert(seed, encrypted, config["BACKUP_KEY"])
        with TemporaryDirectory(dir=seed.parent.parent) as folder:
            check = Path(folder) / "verified"
            convert(encrypted, check, config["BACKUP_KEY"], decrypt=True)
            if not filecmp.cmp(seed, check, shallow=False):
                raise SystemExit("The encrypted copy differs. Kept both copies.")
        encrypted.chmod(0o444)
        seed.unlink()
    command = [
        "docker",
        "compose",
        "exec",
        "-T",
        "mysql",
        "sh",
        "-c",
        'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql --protocol=socket -uroot --batch --skip-column-names managebills',
    ]

    def execute(sql):
        result = subprocess.run(command, cwd=root, input=sql, text=True, capture_output=True)
        if result.returncode:
            raise SystemExit(
                "Account setup failed. Check the original running container and saved secrets."
            )
        return result.stdout.strip()

    if execute("SELECT COUNT(*) FROM mysql.user WHERE user IN ('mb_web','mb_backup')") != "0":
        raise SystemExit("Dedicated accounts already exist. Refusing to overwrite.")
    execute(f"""
        CREATE USER 'mb_web'@'%' IDENTIFIED BY '{web}' REQUIRE SSL;
        GRANT SELECT, INSERT, UPDATE, DELETE ON managebills.* TO 'mb_web'@'%';
        CREATE USER 'mb_backup'@'%' IDENTIFIED BY '{backup}' REQUIRE SSL;
        GRANT SELECT, SHOW VIEW ON managebills.* TO 'mb_backup'@'%';
        GRANT ALL ON `mb\\_restore\\_%`.* TO 'mb_backup'@'%';
        REVOKE ALL PRIVILEGES ON `mb\\_restore\\_%`.* FROM 'managebills'@'%';
        ALTER USER 'managebills'@'%' IDENTIFIED BY '{migrator}' REQUIRE SSL;
        ALTER USER 'root'@'localhost' IDENTIFIED BY '{admin}';
    """)
    print("Recreate the containers with the new credentials. Keep the existing named volumes.")


if __name__ == "__main__":
    main()
