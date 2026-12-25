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
export COMPOSE_FILE=docker-compose.yml
if [ -n "$WEB_PUBLIC_HOST" ]; then
    export COMPOSE_FILE=docker-compose.yml:docker-compose.public.yml
fi

docker run --rm --network none --user "$(id -u):$(id -g)" -e WEB_PUBLIC_HOST \
    -v "$PWD:/project" -w /project python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 python docker/prepare_env.py
docker compose up -d --build --wait
docker compose exec -T web python manage.py bootstrap_books --status
