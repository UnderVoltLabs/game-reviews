"""Admin login form: username, password and a verification code in a single step."""

from typing import Any

from django import forms
from django_otp.admin import OTPAdminAuthenticationForm
from django_otp.forms import OTPAuthenticationFormMixin

from modules.accounts import services


class AdminLoginForm(OTPAdminAuthenticationForm):
    """Check the password, then the code: 6 digits from the app, or a single-use backup code."""

    otp_token = forms.CharField(
        label="Code de vérification",
        required=False,
        max_length=32,
        widget=forms.TextInput(
            attrs={"autocomplete": "one-time-code", "autocapitalize": "off", "spellcheck": "false"}
        ),
    )
    otp_error_messages = {
        **OTPAuthenticationFormMixin.otp_error_messages,
        "token_required": (
            "Saisissez le code à 6 chiffres de votre application d’authentification, "
            "ou un code de secours."
        ),
        "invalid_token": "Code de vérification incorrect.",
        "device_required": (
            "Code de vérification incorrect, ou double authentification non configurée "
            "pour ce compte (commande setup_admin_2fa)."
        ),
    }

    def clean_otp_token(self) -> str:
        """Drop spaces; backup codes are lowercase whatever the case they are typed in."""
        token = "".join(str(self.cleaned_data.get("otp_token") or "").split())
        return token if token.isdigit() else token.lower()

    def clean(self) -> dict[str, Any]:
        """Check the password, then the code against the device its shape points to."""
        self.cleaned_data = super(OTPAdminAuthenticationForm, self).clean()
        user = self.get_user()
        token = self.cleaned_data.get("otp_token") or ""
        # The device is picked from the code, never from the request; no challenge devices.
        self.cleaned_data["otp_challenge"] = ""
        self.cleaned_data["otp_device"] = (
            services.login_device_id(user=user, token=token) if user is not None and token else ""
        )
        self.clean_otp(user)
        return self.cleaned_data
