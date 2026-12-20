"""The site-wide « Effets » switch: present on every page, wired to effects.js, translated."""

import re
from pathlib import Path

import pytest
from django.test import Client


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("path", "name", "on", "off"),
    [("/", "Effets animés", "activés", "en pause"), ("/en/", "Animated effects", "on", "paused")],
)
def test_every_page_carries_the_effects_switch(path: str, name: str, on: str, off: str) -> None:
    """The footer switch is a hidden-until-scripted toggle button with translated labels."""
    html = Client().get(path).content.decode()

    assert re.search(r'<script src="[^"]*js/effects(\.[0-9a-f]+)?\.js"></script>', html)
    button = re.search(r"<button[^>]*data-effects-switch[^>]*>.*?</button>", html, re.S)
    assert button is not None
    tag = button.group(0)
    assert 'type="button"' in tag
    assert 'aria-pressed="true"' in tag
    assert re.search(r"\shidden[\s>]", tag)
    assert f'data-label-on="{on}"' in tag
    assert f'data-label-off="{off}"' in tag
    assert name in tag
    assert re.search(
        r'aria-hidden="true"[^>]*data-effects-state|data-effects-state[^>]*aria-hidden="true"', tag
    )


CSS = Path(__file__).resolve().parent.parent / "frontend" / "tailwind.css"
OFF = ':root[data-effects="off"]'


def _rules(css: str) -> list[tuple[list[str], str]]:
    """Return the innermost CSS rules as (selectors, body), comments stripped."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [
        ([s.strip() for s in head.split(",")], body)
        for head, body in re.findall(r"([^{};]+)\{([^{}]*)\}", css)
    ]


def test_the_effects_switch_stops_every_looping_animation() -> None:
    """Every rule that loops an animation forever is stopped under data-effects="off"."""
    css = CSS.read_text(encoding="utf-8")
    looping_vars = set(re.findall(r"(--animate-[\w-]+):[^;]*\binfinite\b", css))
    rules = _rules(css)
    stopped = {
        selector.removeprefix(OFF).strip()
        for selectors, body in rules
        if "animation: none" in body
        for selector in selectors
        if selector.startswith(OFF)
    }
    looping = {
        selector
        for selectors, body in rules
        if re.search(r"animation[\w-]*:[^;]*\binfinite\b", body)
        or any(f"var({name})" in body for name in looping_vars)
        for selector in selectors
        if not selector.startswith(("@", ":root", "--"))
    }

    assert {".glow-title", ".trace-pulse", ".score-disc::after"} <= looping
    assert looping <= stopped, sorted(looping - stopped)
