"""The admin site: a staff login also needs a verified OTP device (TOTP or backup code)."""

from django_otp.admin import OTPAdminSite

from modules.accounts.forms import AdminLoginForm


class UndervoltAdminSite(OTPAdminSite):
    """Admin site that only lets in staff users verified by a second factor."""

    login_form = AdminLoginForm
    login_template = "admin/otp_login.html"

    def __init__(self, name: str = "admin") -> None:
        """Keep the standard "admin" namespace so every admin:… URL keeps working."""
        super().__init__(name)
