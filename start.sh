#!/bin/sh
set -eu
cd "$(dirname "$0")"

usage() {
    echo "Usage: ./start.sh [public-hostname [--preview]]" >&2
    exit 2
}
if [ "$#" -gt 2 ] || [ "${1:-}" = "--preview" ]; then
    usage
fi
if [ "$#" -eq 2 ] && { [ -z "$1" ] || [ "$2" != "--preview" ]; }; then
    usage
fi
if ! command -v docker >/dev/null 2>&1; then
    echo "Docker CLI not found. Install Docker Engine or Docker Desktop." >&2
    exit 1
fi
if ! docker compose version >/dev/null; then
    echo "Docker Compose is unavailable. Check 'docker compose version'." >&2
    exit 1
fi
if ! docker info >/dev/null; then
    if [ -S /var/run/docker.sock ] && [ ! -w /var/run/docker.sock ] && [ -z "${DOCKER_HOST:-}${DOCKER_CONTEXT:-}" ]; then
        echo "This user cannot access /var/run/docker.sock. If 'sudo docker info' works, run the same start command with sudo." >&2
    else
        echo "Cannot reach Docker Engine. Check 'docker context show' and 'docker info'." >&2
    fi
    exit 1
fi

export WEB_PUBLIC_HOST="${1:-}"
export COMPOSE_FILE=docker-compose.yml
if [ -n "$WEB_PUBLIC_HOST" ]; then
    if [ "${2:-}" = "--preview" ]; then
        echo "HTTPS preview uses separate test data. Live payments are disabled."
        export COMPOSE_FILE=docker-compose.yml:docker-compose.public.yml:docker-compose.preview.yml
    else
        export COMPOSE_FILE=docker-compose.yml:docker-compose.public.yml:docker-compose.live.yml
    fi
fi

# Exercise the same execution policy as certificates before a lengthy build.
# Run as the invoking user so sudo does not leave a root-owned .env.
if ! docker run --rm --network none --security-opt no-new-privileges:true \
    --user "${SUDO_UID:-$(id -u)}:${SUDO_GID:-$(id -g)}" -e WEB_PUBLIC_HOST \
    -v "$PWD:/project" -w /project python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 python docker/prepare_env.py; then
    case "$(docker info --format '{{.DockerRootDir}}')" in
        /var/snap/docker/*)
            echo "Snap Docker is active. For 'operation not permitted', check the AppArmor notes in README.md before retrying." >&2
            ;;
    esac
    exit 1
fi
docker compose up -d --build --wait
docker compose exec -T web python manage.py bootstrap_books --status
