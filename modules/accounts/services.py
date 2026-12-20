"""Public API of the accounts module: two-factor enrolment and login of admin users."""

import re
from base64 import b32encode
from dataclasses import dataclass, field

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django_otp import devices_for_user
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice

BACKUP_CODE_COUNT = 10
TOTP_DEVICE_NAME = "Application d’authentification"
BACKUP_DEVICE_NAME = "Codes de secours"
# Universally supported TOTP parameters (Microsoft, Google... authenticators): SHA1 (the only
# algorithm django-otp's TOTPDevice uses), 6 digits, 30 s steps, one step of tolerance.
TOTP_DIGITS = 6
TOTP_STEP = 30
TOTP_TOLERANCE = 1
TOTP_CODE = re.compile(rf"\d{{{TOTP_DIGITS}}}")


class EnrolmentError(Exception):
    """The user cannot be enrolled (unknown, not staff, or already enrolled)."""


@dataclass(frozen=True, slots=True)
class AdminEnrolment:
    """A fresh two-factor enrolment, shown once to the owner."""

    username: str
    # Secrets stay out of repr(), so a log or traceback never shows them.
    config_url: str = field(repr=False)
    secret: str = field(repr=False)
    backup_codes: tuple[str, ...] = field(repr=False)

    @property
    def grouped_secret(self) -> str:
        """Return the base32 secret in groups of 4 characters, for manual entry."""
        return " ".join(self.secret[i : i + 4] for i in range(0, len(self.secret), 4))


def _backup_codes() -> tuple[str, ...]:
    """Return BACKUP_CODE_COUNT distinct random backup codes."""
    codes: list[str] = []
    while len(codes) < BACKUP_CODE_COUNT:
        code = StaticToken.random_token()
        if code not in codes:
            codes.append(code)
    return tuple(codes)


def enrol_admin(*, username: str, reset: bool = False) -> AdminEnrolment:
    """Give a staff user a TOTP device and fresh backup codes (old ones replaced only on reset)."""
    user_model = get_user_model()
    try:
        user = user_model._default_manager.get_by_natural_key(username)
    except user_model.DoesNotExist:
        raise EnrolmentError(f"No user named {username!r}.") from None
    if not getattr(user, "is_staff", False):
        raise EnrolmentError(f"{username!r} is not a staff user: the admin would refuse them.")
    with transaction.atomic():
        existing = list(devices_for_user(user, confirmed=None))
        if existing and not reset:
            raise EnrolmentError(
                f"{username!r} already has two-factor devices; use --reset to replace them "
                "(the current authenticator and backup codes stop working)."
            )
        for device in existing:
            device.delete()
        totp = TOTPDevice.objects.create(
            user=user,
            name=TOTP_DEVICE_NAME,
            confirmed=True,
            digits=TOTP_DIGITS,
            step=TOTP_STEP,
            tolerance=TOTP_TOLERANCE,
        )
        backup = StaticDevice.objects.create(user=user, name=BACKUP_DEVICE_NAME, confirmed=True)
        codes = _backup_codes()
        StaticToken.objects.bulk_create(StaticToken(device=backup, token=code) for code in codes)
    return AdminEnrolment(
        username=username,
        config_url=totp.config_url,
        secret=b32encode(totp.bin_key).decode(),
        backup_codes=codes,
    )


def login_device_id(*, user: AbstractBaseUser, token: str) -> str:
    """Return the persistent id of the device a login code is for (6 digits: TOTP), or ""."""
    model = TOTPDevice if TOTP_CODE.fullmatch(token) else StaticDevice
    device = model.objects.devices_for_user(user, confirmed=True).first()
    return device.persistent_id if device is not None else ""
