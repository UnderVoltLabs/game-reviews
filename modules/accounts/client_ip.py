"""Client IP address for the login lockout, trusting a proxy header only when configured."""

from ipaddress import ip_address

from django.conf import settings
from django.http import HttpRequest


def _valid_ip(value: str) -> str | None:
    """Return the value if it is an IP address, else None."""
    try:
        return str(ip_address(value))
    except ValueError:
        return None


def client_ip(request: HttpRequest) -> str | None:
    """Return the client IP: REMOTE_ADDR, or the configured proxy header's trusted entry."""
    remote_addr = _valid_ip(request.META.get("REMOTE_ADDR", ""))
    header = settings.CLIENT_IP_HEADER
    if not header:
        return remote_addr
    entries = [item.strip() for item in request.META.get(header, "").split(",") if item.strip()]
    if not entries:
        return remote_addr
    # Each trusted proxy appends the address it saw: the client is TRUSTED_PROXY_COUNT from
    # the right; anything further left was sent by the client and can be forged.
    index = max(len(entries) - settings.TRUSTED_PROXY_COUNT, 0)
    return _valid_ip(entries[index]) or remote_addr
