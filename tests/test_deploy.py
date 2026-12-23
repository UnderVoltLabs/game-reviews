"""The production stack keeps its safety properties: nothing public, headers Django can trust."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"


def _site_block(caddyfile: str, address: str) -> str:
    """Return the body of one Caddyfile site block."""
    match = re.search(rf"^{re.escape(address)} \{{\n(.*?)^\}}", caddyfile, re.M | re.S)
    assert match, address
    return match.group(1)


def test_tailscale_serves_https_to_caddy_with_funnel_off() -> None:
    """Tailscale serves HTTPS on the tailnet only, to Caddy's HTTPS entrance."""
    serve = json.loads((DEPLOY / "tailscale-serve.json").read_text(encoding="utf-8"))
    site = "${TS_CERT_DOMAIN}:443"

    assert serve["TCP"] == {"443": {"HTTPS": True}}
    assert serve["Web"][site]["Handlers"] == {"/": {"Proxy": "http://127.0.0.1:8080"}}
    assert serve["AllowFunnel"] == {site: False}


def test_caddy_overwrites_the_headers_django_trusts() -> None:
    """Each entrance sets its own scheme and the real client IP; the admin API is off."""
    caddyfile = (DEPLOY / "Caddyfile").read_text(encoding="utf-8")

    assert re.search(r"^\s*admin off$", caddyfile, re.M)
    assert "trusted_proxies" not in caddyfile
    assert "header_up X-Forwarded-Proto {args[0]}" in caddyfile
    assert "header_up X-Real-IP {remote_host}" in caddyfile
    assert _site_block(caddyfile, "http://:8080").split() == ["import", "site", "https"]
    lan = _site_block(caddyfile, "http://:80")
    assert "@admin path /{$ADMIN_URL:admin/}*" in lan
    assert "respond 404" in lan
    assert lan.split()[-3:] == ["import", "site", "http"]
    for header in ("X-Content-Type-Options nosniff", 'Content-Security-Policy "sandbox"'):
        assert header in caddyfile
    assert "Content-Disposition attachment" in caddyfile


def test_compose_prod_publishes_only_the_lan_entrance() -> None:
    """Only port 80 reaches the host; gunicorn and PostgreSQL stay internal."""
    compose = (ROOT / "compose.prod.yaml").read_text(encoding="utf-8")

    assert compose.count("ports:") == 1
    assert re.findall(r"^\s+ports:\n((?:\s+- .*\n)+)", compose, re.M) == ['      - "80:80"\n']
    assert 'TS_USERSPACE: "true"' in compose
    assert "network_mode: service:tailscale" in compose
    assert "${POSTGRES_PASSWORD:?" in compose
    for pinned in (
        "SECURE_PROXY_SSL_HEADER: X-Forwarded-Proto",
        "CLIENT_IP_HEADER: X-Real-IP",
        'TRUSTED_PROXY_COUNT: "1"',
    ):
        assert pinned in compose
    assert re.search(r"^\s+- media:/srv/media:ro$", compose, re.M)


def test_production_env_template_is_safe_and_complete() -> None:
    """The production template turns DEBUG off and leaves every secret as a placeholder."""
    template = (DEPLOY / "env.example").read_text(encoding="utf-8")
    values = dict(re.findall(r"^([A-Z_]+)=(.*)$", template, re.M))

    assert values["DEBUG"] == "0"
    for secret in ("SECRET_KEY", "POSTGRES_PASSWORD", "TS_AUTHKEY"):
        assert values[secret].startswith("<"), secret
    dev_keys = set(
        re.findall(r"^([A-Z_]+)=", (ROOT / ".env.example").read_text(encoding="utf-8"), re.M)
    )
    pinned = {
        "CLIENT_IP_HEADER",
        "TRUSTED_PROXY_COUNT",
        "SECURE_PROXY_SSL_HEADER",
        "SECURE_SSL_REDIRECT",
    }
    assert dev_keys - pinned - {"DATABASE_URL"} <= set(values)
