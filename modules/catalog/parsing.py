"""Defensive parsing of ScreenScraper JSON; every API key path lives in this file."""

from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Region / language preference orders.
REGION_PREFERENCE = ("fr", "eu", "wor", "us", "ss", "jp")
LANGUAGE_PREFERENCE = ("fr", "en")

# ScreenScraper media types per local kind, in order of preference.
MEDIA_TYPES: dict[str, tuple[str, ...]] = {
    "box_2d": ("box-2D",),
    "box_3d": ("box-3D",),
    "wheel": ("wheel", "wheel-hd"),
    "screenshot": ("ss",),
    "title_screen": ("sstitle",),
    "fanart": ("fanart",),
    "support": ("support-2D",),
    "video": ("video-normalized", "video"),
    "manual": ("manuel",),
}
MAX_SCREENSHOTS = 4
CREDENTIAL_PARAMS = frozenset({"devid", "devpassword", "ssid", "sspassword", "softname"})
RATING_SCALE = 20


@dataclass(frozen=True, slots=True)
class SystemInfo:
    """A ScreenScraper system (platform)."""

    id: int
    name: str


@dataclass(frozen=True, slots=True)
class MediaRef:
    """A media entry of a game, with its (secret-bearing) remote URL."""

    kind: str
    url: str
    format: str
    fallback_url: str | None = None


@dataclass(frozen=True, slots=True)
class SearchResult:
    """One game returned by a search."""

    id: int
    title: str
    system_id: int
    system_name: str
    year: int | None
    cover_url: str | None


@dataclass(frozen=True, slots=True)
class GameInfo:
    """Full metadata of a game, as returned by jeuInfos."""

    id: int
    title: str
    system_id: int
    system_name: str
    release_date: date | None
    publisher: str
    developer: str
    players: str
    synopsis: str
    rating: float | None
    genres: tuple[str, ...]
    medias: tuple[MediaRef, ...]
    synopsis_en: str = ""
    # (genre name as stored, its English name), for the genres that have one.
    genres_en: tuple[tuple[str, str], ...] = ()


def strip_credentials(url: str) -> str:
    """Remove ScreenScraper credential query parameters from a URL, keeping the others."""
    parts = urlsplit(url)
    if not parts.query:
        return url
    kept = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in CREDENTIAL_PARAMS
    ]
    return urlunsplit(parts._replace(query=urlencode(kept)))


def has_credentials(url: str) -> bool:
    """Return True when a URL still carries a credential query parameter."""
    return any(
        key.lower() in CREDENTIAL_PARAMS
        for key, _ in parse_qsl(urlsplit(url).query, keep_blank_values=True)
    )


def _dict(value: Any) -> dict[str, Any]:
    """Return value if it is a dict, else an empty dict."""
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    """Return value as a list (a lone dict becomes a one-item list)."""
    if isinstance(value, list):
        return value
    return [value] if isinstance(value, dict) else []


def _int(value: Any) -> int | None:
    """Convert to int, or None."""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _text(value: Any) -> str:
    """Extract a text from a str or a {text|nom: ...} dict."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("text", "nom"):
            if isinstance(value.get(key), str):
                return str(value[key]).strip()
    return ""


def _pick(items: Any, key: str, preference: tuple[str, ...]) -> str:
    """Pick the text of a [{<key>: lang, text: ...}] list by preference, else the first."""
    entries = [_dict(item) for item in _list(items)]
    for wanted in preference:
        for entry in entries:
            if entry.get(key) == wanted and _text(entry):
                return _text(entry)
    for entry in entries:
        if _text(entry):
            return _text(entry)
    return ""


def _title(jeu: dict[str, Any]) -> str:
    """Return the game title: noms list by region, else nom_xx keys."""
    title = _pick(jeu.get("noms"), "region", REGION_PREFERENCE)
    if title:
        return title
    for region in REGION_PREFERENCE:
        if isinstance(jeu.get(f"nom_{region}"), str):
            return str(jeu[f"nom_{region}"]).strip()
    return _text(jeu.get("nom"))


def parse_date(raw: str) -> date | None:
    """Parse 'YYYY-MM-DD', 'YYYY-MM' or 'YYYY' (missing parts default to 1)."""
    numbers = [_int(part) for part in raw.strip().split("-")[:3]]
    if not numbers or numbers[0] is None:
        return None
    month = numbers[1] if len(numbers) > 1 and numbers[1] else 1
    day = numbers[2] if len(numbers) > 2 and numbers[2] else 1
    try:
        return date(numbers[0], month, day)
    except ValueError:
        return None


def normalize_rating(raw: Any) -> float | None:
    """Convert a note out of 20 to 0-10 with one decimal, or None."""
    if isinstance(raw, bool):
        return None
    value = _text(raw) if not isinstance(raw, int | float) else str(raw)
    try:
        note = float(value.replace(",", "."))
    except ValueError:
        return None
    if not 0 <= note <= RATING_SCALE:
        return None
    return round(note / RATING_SCALE * 10, 1)


def _system_name(names: Any) -> str:
    """Pick a system name from the systemes[].noms dict."""
    noms = _dict(names)
    for key in ("nom_eu", "nom_us"):
        if _text(noms.get(key)):
            return _text(noms[key])
    return _text(noms.get("noms_commun")).split(",")[0].strip()


def parse_systems(payload: Any) -> list[SystemInfo]:
    """Parse systemesListe: response.systemes[]."""
    systems: list[SystemInfo] = []
    for item in _list(_dict(_dict(payload).get("response")).get("systemes")):
        entry = _dict(item)
        system_id, name = _int(entry.get("id")), _system_name(entry.get("noms"))
        if system_id is not None and name:
            systems.append(SystemInfo(id=system_id, name=name))
    return sorted(systems, key=lambda system: system.name.lower())


def _release(dates: Any) -> date | None:
    """Pick a release date by region preference."""
    return parse_date(_pick(dates, "region", REGION_PREFERENCE))


def select_medias(raw_medias: Any) -> tuple[MediaRef, ...]:
    """Pick up to 4 screenshots and one media per other kind (region: fr, eu, wor, us, ss, jp)."""
    entries = [_dict(item) for item in _list(raw_medias)]

    def region_rank(entry: dict[str, Any]) -> int:
        """Rank an entry by region preference."""
        region = entry.get("region")
        return (
            REGION_PREFERENCE.index(region)
            if region in REGION_PREFERENCE
            else len(REGION_PREFERENCE)
        )

    selected: list[MediaRef] = []
    for kind, types in MEDIA_TYPES.items():
        per_type: list[list[dict[str, Any]]] = []
        for media_type in types:
            candidates = sorted(
                (
                    e
                    for e in entries
                    if e.get("type") == media_type and isinstance(e.get("url"), str) and e["url"]
                ),
                key=region_rank,
            )
            if candidates:
                per_type.append(candidates)
        if not per_type:
            continue
        limit = MAX_SCREENSHOTS if kind == "screenshot" else 1
        fallback = (
            strip_credentials(per_type[1][0]["url"])
            if kind != "screenshot" and len(per_type) > 1
            else None
        )
        seen: set[str] = set()
        for entry in per_type[0]:
            clean_url = strip_credentials(entry["url"])
            if clean_url in seen or len(seen) >= limit:
                continue
            seen.add(clean_url)
            selected.append(
                MediaRef(
                    kind=kind,
                    url=clean_url,
                    format=str(entry.get("format") or ""),
                    fallback_url=fallback,
                )
            )
    return tuple(selected)


def _english(items: Any) -> str:
    """Return the English text of a [{langue: lang, text: ...}] list, or an empty string."""
    for entry in (_dict(item) for item in _list(items)):
        if entry.get("langue") == "en" and _text(entry):
            return _text(entry)
    return ""


def _genres_en(raw: Any) -> tuple[tuple[str, str], ...]:
    """Pair each genre name, as _genres picks it, with its English name when there is one."""
    pairs: dict[str, str] = {}
    for genre in _list(raw):
        names = _dict(genre).get("noms")
        name, english = _pick(names, "langue", LANGUAGE_PREFERENCE), _english(names)
        if name and english:
            pairs.setdefault(name, english)
    return tuple(pairs.items())


def _genres(raw: Any) -> tuple[str, ...]:
    """Collect French (else English) genre names, deduplicated."""
    names: list[str] = []
    for genre in _list(raw):
        name = _pick(_dict(genre).get("noms"), "langue", LANGUAGE_PREFERENCE)
        if name and name not in names:
            names.append(name)
    return tuple(names)


def _system(jeu: dict[str, Any]) -> tuple[int, str]:
    """Return (system id, system name) of a game entry."""
    system = _dict(jeu.get("systeme"))
    return _int(system.get("id")) or 0, _text(system)


def parse_search(payload: Any) -> list[SearchResult]:
    """Parse jeuRecherche: response.jeux[] (entries without an id are ignored)."""
    results: list[SearchResult] = []
    for item in _list(_dict(_dict(payload).get("response")).get("jeux")):
        jeu = _dict(item)
        game_id = _int(jeu.get("id"))
        title = _title(jeu)
        if game_id is None or not title:
            continue
        system_id, system_name = _system(jeu)
        release = _release(jeu.get("dates"))
        covers = [m for m in select_medias(jeu.get("medias")) if m.kind == "box_2d"]
        results.append(
            SearchResult(
                id=game_id,
                title=title,
                system_id=system_id,
                system_name=system_name,
                year=release.year if release else None,
                cover_url=covers[0].url if covers else None,
            )
        )
    return results


def parse_game(payload: Any) -> GameInfo | None:
    """Parse jeuInfos: response.jeu; None when the payload holds no usable game."""
    jeu = _dict(_dict(_dict(payload).get("response")).get("jeu"))
    game_id = _int(jeu.get("id"))
    title = _title(jeu)
    if game_id is None or not title:
        return None
    system_id, system_name = _system(jeu)
    return GameInfo(
        id=game_id,
        title=title,
        system_id=system_id,
        system_name=system_name,
        release_date=_release(jeu.get("dates")),
        publisher=_text(jeu.get("editeur")),
        developer=_text(jeu.get("developpeur")),
        players=_text(jeu.get("joueurs")),
        synopsis=_pick(jeu.get("synopsis"), "langue", LANGUAGE_PREFERENCE),
        rating=normalize_rating(jeu.get("note")),
        genres=_genres(jeu.get("genres")),
        medias=select_medias(jeu.get("medias")),
        synopsis_en=_english(jeu.get("synopsis")),
        genres_en=_genres_en(jeu.get("genres")),
    )


def parse_max_requests_per_minute(payload: Any) -> int | None:
    """Parse ssuserInfos: response.ssuser.maxrequestspermin."""
    value = _int(
        _dict(_dict(_dict(payload).get("response")).get("ssuser")).get("maxrequestspermin")
    )
    return value if value and value > 0 else None
