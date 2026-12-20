"""Regression test: collectstatic must succeed with the production static storage."""

from pathlib import Path

import pytest
from django.core.management import call_command
from django.test import override_settings

from config.settings import STORAGES as PRODUCTION_STORAGES


def test_collectstatic_with_production_storage(tmp_path: Path) -> None:
    """Collect static files with the production manifest storage, into a temp directory."""
    with override_settings(STATIC_ROOT=tmp_path, STORAGES=PRODUCTION_STORAGES):
        call_command("collectstatic", interactive=False, verbosity=0)

    hashed = list(tmp_path.rglob("game-video.*.js"))
    assert hashed, "the hashed game video script was not collected"
    assert list(tmp_path.rglob("logo.*.png")), "the hashed logo was not collected"
    assert (tmp_path / "staticfiles.json").exists()
    # Chart.js was removed with the platforms chart: nothing of it may be collected again.
    assert list(tmp_path.rglob("chart.umd*")) == []
    assert list(tmp_path.rglob("platform_chart*")) == []


def test_collectstatic_fails_on_missing_source_map(tmp_path: Path) -> None:
    """A script pointing to a missing source map makes the production storage fail."""
    source = tmp_path / "source"
    source.mkdir()
    (source / "lib.js").write_text("var a = 1;\n//# sourceMappingURL=lib.js.map\n")
    root = tmp_path / "root"

    with override_settings(
        STATIC_ROOT=root,
        STATICFILES_DIRS=[source],
        STORAGES=PRODUCTION_STORAGES,
    ):
        with pytest.raises(Exception, match=r"lib\.js\.map"):
            call_command("collectstatic", interactive=False, verbosity=0)
