#!/bin/sh
set -eu

python manage.py bootstrap_books
exec python -m uvicorn config.asgi:app --host 0.0.0.0 --port 8000
