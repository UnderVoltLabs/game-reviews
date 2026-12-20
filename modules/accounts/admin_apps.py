"""Admin app configuration whose default site requires two-factor authentication.

Kept apart from apps.py: Django would otherwise see two AppConfig classes there.
"""

from django.contrib.admin.apps import AdminConfig


class OTPAdminConfig(AdminConfig):
    """django.contrib.admin, with admin.site built from the two-factor admin site."""

    default_site = "modules.accounts.admin_site.UndervoltAdminSite"
