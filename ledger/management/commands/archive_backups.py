"""Optional off-host storage using the deployment's AWS role, never static AWS keys."""

import os
from pathlib import Path

from django.core.management.base import BaseCommand


def archive(folder, bucket, storage):
    for file in folder.glob("*.sql.enc"):
        marker = file.with_suffix(".enc.sent")
        if marker.exists() and marker.read_text() == bucket:
            continue
        storage.upload_file(
            str(file),
            bucket,
            "managebills/" + file.name,
            ExtraArgs={"ChecksumAlgorithm": "SHA256", "ServerSideEncryption": "AES256"},
        )
        marker.write_text(bucket)


class Command(BaseCommand):
    help = "Copy encrypted backups to the configured private S3 bucket."

    def handle(self, **options):
        bucket = os.getenv("BACKUP_S3_BUCKET")
        if bucket:
            import boto3

            archive(Path("/app/var/backups"), bucket, boto3.client("s3"))
