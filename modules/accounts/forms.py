"""Admin login form: username, password and a verification code in a single step."""

from typing import Any

from django import forms
from django.contrib.auth.models import AbstractBaseUser
from django.core.exceptions import ValidationError
from django_otp.admin import OTPAdminAuthenticationForm

from modules.accounts import services

LOGIN_ERROR = "Identifiant, mot de passe ou code incorrect."


class AdminLoginForm(OTPAdminAuthenticationForm):
    """Check the password, then the code: 6 digits from the app, or a single-use backup code.

    Every failure (password, missing, wrong or throttled code) shows the same error, so the page
    never tells whether the password was right.
    """

    otp_token = forms.CharField(
        label="Code de vérification",
        required=False,
        max_length=32,
        widget=forms.TextInput(
            attrs={"autocomplete": "one-time-code", "autocapitalize": "off", "spellcheck": "false"}
        ),
    )

    def clean_otp_token(self) -> str:
        """Drop spaces; backup codes are lowercase whatever the case they are typed in."""
        token = "".join(str(self.cleaned_data.get("otp_token") or "").split())
        return token if token.isdigit() else token.lower()

    def clean(self) -> dict[str, Any]:
        """Check the password, then the code against the device its shape points to."""
        try:
            # Password first: authenticate() lets django-axes count a failure or refuse a lockout.
            self.cleaned_data = super(OTPAdminAuthenticationForm, self).clean()
            user = self.get_user()
            token = self.cleaned_data.get("otp_token") or ""
            # The device is picked from the code, never from the request; no challenge devices.
            self.cleaned_data["otp_challenge"] = ""
            self.cleaned_data["otp_device"] = (
                services.login_device_id(user=user, token=token)
                if user is not None and token
                else ""
            )
            # django-otp throttles the device on a wrong code and refuses it while throttled.
            self.clean_otp(user)
        except ValidationError:
            raise ValidationError(LOGIN_ERROR, code="invalid_login") from None
        return self.cleaned_data

    def _update_form(self, user: AbstractBaseUser) -> None:
        """Do nothing: django-otp's version would render the typed password back into the page."""
