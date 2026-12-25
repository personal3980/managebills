"""Create missing project credentials without printing them or replacing existing keys."""

import base64
import os
import re
import secrets
from pathlib import Path


def prepare():
    host = os.getenv("WEB_PUBLIC_HOST", "")
    label = r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
    if host and (len(host) > 253 or not re.fullmatch(rf"{label}(?:\.{label})*", host)):
        raise SystemExit("Use a public DNS name without protocol, port or path.")
    os.umask(0o077)
    env = Path(".env")
    lines = (env if env.exists() else Path("example.env")).read_text().splitlines()
    values = {
        k: secrets.token_hex(32)
        for k in (
            "MYSQL_PASSWORD",
            "DOCKER_MYSQL_ROOT_PASSWORD",
            "DOCKER_WEB_PASSWORD",
            "DOCKER_MIGRATOR_PASSWORD",
            "DOCKER_BACKUP_PASSWORD",
        )
    }
    values["DJANGO_SECRET_KEY"] = secrets.token_hex(48)
    values["BACKUP_KEY"] = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
    for i, line in enumerate(lines):
        name, sep, val = line.partition("=")
        if sep and name in values:
            default = values.pop(name)
            if not val.strip():
                lines[i] = name + "=" + default
    lines.extend(k + "=" + v for k, v in values.items())
    data = "\n".join(lines) + "\n"
    if not env.exists() or env.read_text() != data:
        temp = env.with_suffix(".env.new")
        with temp.open("x") as output:
            output.write(data)
        temp.replace(env)
        print(
            "Updated missing installation secrets. Back up .env privately, away from SQL backups."
        )


if __name__ == "__main__":
    prepare()
