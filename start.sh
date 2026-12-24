#!/bin/sh
set -eu
cd "$(dirname "$0")"

if [ "$#" -gt 1 ]; then
    echo "Usage: ./start.sh [public-ip-or-hostname]" >&2
    exit 2
fi
if ! docker compose version >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
    echo "Start Docker Desktop or Docker Engine with Docker Compose installed." >&2
    exit 1
fi

export WEB_PUBLIC_HOST="${1:-}"
export WEB_BIND_ADDRESS=127.0.0.1
if [ -n "$WEB_PUBLIC_HOST" ]; then
    export WEB_BIND_ADDRESS=0.0.0.0
    export WEB_PORT=80
fi

docker run --rm --network none --user "$(id -u):$(id -g)" -e WEB_PUBLIC_HOST \
    -v "$PWD:/project" -w /project python:3.12-slim-bookworm python docker/prepare_env.py
docker compose up -d --build --wait
docker compose exec -T web python manage.py bootstrap_books --status
