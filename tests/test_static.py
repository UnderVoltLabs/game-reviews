"""Regression test: collectstatic must succeed with the production static storage."""

from pathlib import Path

from django.core.management import call_command
from django.test import override_settings

from config.settings import STORAGES as PRODUCTION_STORAGES


def test_collectstatic_with_production_storage(tmp_path: Path) -> None:
    """Collect static files with the production manifest storage, into a temp directory."""
    with override_settings(STATIC_ROOT=tmp_path, STORAGES=PRODUCTION_STORAGES):
        call_command("collectstatic", interactive=False, verbosity=0)

    assert list(tmp_path.rglob("game-video.*.js")), "the hashed game video script was not collected"
    assert list(tmp_path.rglob("logo.*.png")), "the hashed logo was not collected"
    assert (tmp_path / "staticfiles.json").exists()
