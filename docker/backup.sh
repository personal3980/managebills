#!/bin/sh
set -eu
while true; do
    if ! find /app/var/backups -maxdepth 1 -name '*.sql.enc' -mtime -1 | grep -q .; then
        python manage.py backup_books --directory /app/var/backups
    fi
    if [ -n "${BACKUP_S3_BUCKET:-}" ]; then python manage.py archive_backups; fi
    sleep 3600
done
