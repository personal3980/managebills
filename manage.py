#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""

import os
import sys


def main():
    """Run administrative tasks."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    if len(sys.argv) > 1:
        from pathlib import Path

        from dotenv import load_dotenv

        load_dotenv(Path(__file__).resolve().parent / ".env")
        command = sys.argv[1]
        if command == "test":
            os.environ.update(
                TURNSTILE_SITE_KEY="",
                TURNSTILE_SECRET_KEY="",
                OPENAI_CHAT_API_KEY="",
                RAZORPAY_KEY_ID="",
                RAZORPAY_KEY_SECRET="",
                RAZORPAY_WEBHOOK_SECRET="",
                EMAIL_HOST="",
                SCANNER_HOST="",
                MB_PRODUCTION="0",
            )
        role = (
            "migrate"
            if command in {"migrate", "test", "bootstrap_books"}
            else "backup"
            if command in {"backup_books", "prepare_docker_seed"}
            else None
        )
        key = "NATIVE_MIGRATOR_PASSWORD" if role == "migrate" else "NATIVE_BACKUP_PASSWORD"
        if role and os.getenv(key) and os.getenv("MYSQL_SOCKET"):
            os.environ.update(MYSQL_USER="mb_" + role, MYSQL_PASSWORD=os.environ[key])
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
