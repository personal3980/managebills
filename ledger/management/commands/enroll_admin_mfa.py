from getpass import getpass

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django_otp.plugins.otp_totp.models import TOTPDevice


class Command(BaseCommand):
    help = "Enroll an administrator from a trusted, private terminal. Requires their password."

    def add_arguments(self, parser):
        parser.add_argument("username")

    @transaction.atomic
    def handle(self, username, **options):
        import sys

        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise CommandError("Run from an interactive, private terminal.")
        user = (
            get_user_model()
            .objects.select_for_update()
            .filter(username=username, is_active=True, is_staff=True)
            .first()
        )
        if not user or not user.check_password(getpass("Current administrator password: ")):
            raise CommandError("Invalid administrator credentials.")
        if TOTPDevice.objects.filter(user=user, confirmed=True).exists():
            raise CommandError("Already enrolled. Use the existing authenticator.")
        device = TOTPDevice.objects.create(user=user, name="ManageBills", confirmed=False)
        self.stdout.write("Add this private setup key to your authenticator (time-based):")
        self.stdout.write(device.config_url.split("secret=")[1].split("&")[0])
        if not device.verify_token(getpass("Six-digit code: ")):
            raise CommandError("Incorrect code. No changes saved.")
        device.confirmed = True
        device.save(update_fields=["confirmed"])
        self.stdout.write("Enrolled. Use the next code when signing in at /admin/.")
