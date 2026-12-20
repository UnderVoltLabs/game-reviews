"""Enrol an admin user's authenticator app (TOTP) and print single-use backup codes."""

from typing import Any

import qrcode
from django.core.management.base import BaseCommand, CommandError, CommandParser

from modules.accounts import services


class Command(BaseCommand):
    """Create a confirmed TOTP device and backup codes, and print them once."""

    help = (
        "Enrol USERNAME's authenticator app: prints the otpauth URI, a QR code and "
        f"{services.BACKUP_CODE_COUNT} single-use backup codes, shown only once."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        """Declare the username and the --reset and --light-terminal options."""
        parser.add_argument("username", help="An existing staff user.")
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Replace the existing authenticator and backup codes (the old ones stop working).",
        )
        parser.add_argument(
            "--light-terminal",
            action="store_true",
            help="Draw the QR code for a terminal with a light background.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Enrol the user, then print the URI, the QR code, the secret and the backup codes."""
        try:
            enrolment = services.enrol_admin(username=options["username"], reset=options["reset"])
        except services.EnrolmentError as error:
            raise CommandError(str(error)) from None
        qr = qrcode.QRCode(border=2)
        qr.add_data(enrolment.config_url)
        qr.make(fit=True)
        self.stdout.write(f"Two-factor authentication enrolled for {enrolment.username!r}.\n")
        self.stdout.write("Scan this QR code with your authenticator app:\n")
        # A dark terminal draws blocks in a light colour: invert so the code reads dark on light.
        self.stdout.write(qr.get_ascii(invert=not options["light_terminal"]))
        self.stdout.write(f"otpauth URI: {enrolment.config_url}")
        self.stdout.write(
            "Or enter the key manually (time-based, SHA1, 6 digits, 30 s): "
            f"{enrolment.grouped_secret}\n"
        )
        self.stdout.write("Backup codes (single use each, shown only once; store them offline):")
        for code in enrolment.backup_codes:
            self.stdout.write(f"  {code}")
