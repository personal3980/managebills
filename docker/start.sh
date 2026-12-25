#!/bin/sh
set -eu
exec python -m uvicorn config.asgi:app --host 0.0.0.0 --port 8000 --no-access-log --forwarded-allow-ips "${TRUSTED_PROXY:-127.0.0.1}"
