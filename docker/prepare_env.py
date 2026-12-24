"""Run in the Python base image so the host only needs Docker."""

import os
import re
import secrets
from pathlib import Path


def prepare():
    host = os.getenv("WEB_PUBLIC_HOST", "")
    label = r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
    if host and (len(host) > 253 or not re.fullmatch(rf"{label}(?:\.{label})*", host)):
        raise SystemExit("Use an IPv4 address or DNS name without a protocol, port or path.")

    env = Path(".env")
    if env.exists():
        return

    values = {
        "DJANGO_SECRET_KEY": secrets.token_hex(48),
        "MYSQL_PASSWORD": secrets.token_hex(32),
        "DOCKER_MYSQL_ROOT_PASSWORD": secrets.token_hex(32),
    }
    lines = Path("example.env").read_text(encoding="utf-8").splitlines()
    os.umask(0o077)
    with env.open("x", encoding="utf-8") as output:
        for line in lines:
            name = line.removeprefix("# ").partition("=")[0]
            print(f"{name}={values[name]}" if name in values else line, file=output)
    print("Created .env with private credentials. Keep it with this installation.")


if __name__ == "__main__":
    prepare()
