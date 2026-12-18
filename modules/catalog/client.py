"""HTTP client for the ScreenScraper API v2: throttled, cached, with safe media downloads."""

import fcntl
import hashlib
import logging
import os
import re
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from django.conf import settings
from django.core.cache import cache
from PIL import Image, UnidentifiedImageError

from modules.catalog import parsing
from modules.catalog.parsing import GameInfo, SearchResult, SystemInfo, has_credentials
from modules.games.services import MediaFile

logger = logging.getLogger(__name__)
# httpx logs full request URLs (credentials included) at INFO level.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

API_BASE = "https://api.screenscraper.fr/api2"
CONNECT_TIMEOUT = 10.0
API_TIMEOUT = httpx.Timeout(60.0, connect=CONNECT_TIMEOUT)
MEDIA_TIMEOUT = httpx.Timeout(60.0, connect=CONNECT_TIMEOUT)
LOCK_WAIT = 60.0
MIN_TIME_LEFT = 1.0
LOCK_POLL = 0.1
LOCK_FILE_NAME = "screenscraper.lock"
MAX_REDIRECTS = 3
MEDIA_HOSTS = frozenset(
    {
        "api.screenscraper.fr",
        "neoclone.screenscraper.fr",
        "www.screenscraper.fr",
        "screenscraper.fr",
    }
)

SYSTEMS_TTL = 24 * 3600
SEARCH_TTL = 3600
GAME_TTL = 3600
COVER_TTL = 3600
LIMITS_TTL = 3600
THUMB_TTL = 24 * 3600
DEFAULT_REQUESTS_PER_MIN = 20
MAX_THROTTLE_WAIT = 10.0

IMAGE_MAX_BYTES = 10 * 1024 * 1024
VIDEO_MAX_BYTES = 60 * 1024 * 1024
PDF_MAX_BYTES = 40 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
IMAGE_DEADLINE = 30.0
LONG_DEADLINE = 120.0
IMPORT_MAX_BYTES = 150 * 1024 * 1024
IMPORT_DEADLINE = 150.0
HTTPX_ERRORS = (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError)
_HOSTNAME = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)*$")
WEBP_QUALITY = 85
THUMB_SIZE = (200, 280)

CACHE_KEY_SYSTEMS = "screenscraper:systems"
CACHE_KEY_LAST_CALL = "screenscraper:last_call"
CACHE_KEY_MIN_INTERVAL = "screenscraper:min_interval"
CACHE_KEY_SEARCH = "screenscraper:search:{digest}"
CACHE_KEY_GAME = "screenscraper:game:{game_id}:{system_id}"
CACHE_KEY_COVER = "screenscraper:cover:{game_id}"
CACHE_KEY_THUMB = "screenscraper:thumb:{game_id}"

_SECRET_PARAM = re.compile(
    r"(devid|devpassword|ssid|sspassword|softname)=[^&\s'\"]*", re.IGNORECASE
)


class ScreenScraperError(Exception):
    """Base error; `message` is a French text safe to show to the admin."""

    message = "Erreur inattendue lors de l'appel à ScreenScraper."

    def __init__(self, message: str | None = None) -> None:
        """Store the French message."""
        self.message = message or self.message
        super().__init__(self.message)


class NotConfiguredError(ScreenScraperError):
    """The SCREENSCRAPER_* settings are empty."""

    message = "ScreenScraper n'est pas configuré : renseignez les clés SCREENSCRAPER_* dans .env."


class BadRequestError(ScreenScraperError):
    """HTTP 400."""

    message = "Requête invalide envoyée à ScreenScraper."


class ApiClosedError(ScreenScraperError):
    """HTTP 401 or 423."""

    message = "L'API ScreenScraper est fermée aux non-membres ou saturée. Réessayez plus tard."


class BadCredentialsError(ScreenScraperError):
    """HTTP 403."""

    message = "Identifiants développeur refusés : vérifiez SCREENSCRAPER_DEVID et _DEVPASSWORD."


class GameNotFoundOnScreenScraperError(ScreenScraperError):
    """HTTP 404."""

    message = "Jeu introuvable sur ScreenScraper."


class SoftwareBlacklistedError(ScreenScraperError):
    """HTTP 426."""

    message = (
        "Ce logiciel est sur liste noire côté ScreenScraper : vérifiez SCREENSCRAPER_SOFTNAME."
    )


class RateLimitedError(ScreenScraperError):
    """HTTP 429."""

    message = (
        "Trop de requêtes vers ScreenScraper (par minute ou en parallèle). Patientez une minute."
    )


class QuotaExceededError(ScreenScraperError):
    """HTTP 430."""

    message = "Quota journalier ScreenScraper dépassé. Réessayez demain."


class TooManyUnknownError(ScreenScraperError):
    """HTTP 431."""

    message = "Trop d'éléments non reconnus envoyés à ScreenScraper : accès temporairement limité."


class UnavailableError(ScreenScraperError):
    """Network failure, timeout or unusable response."""

    message = "ScreenScraper est injoignable ou a renvoyé une réponse inexploitable."


class MediaDownloadError(ScreenScraperError):
    """A media file was refused or could not be downloaded (`transient` failures are retried)."""

    message = "Téléchargement du média refusé ou impossible."

    def __init__(
        self,
        message: str | None = None,
        *,
        transient: bool = False,
        reason: str = "téléchargement impossible",
    ) -> None:
        """Store the French message, whether a retry may help, and a short French reason."""
        super().__init__(message)
        self.transient = transient
        self.reason = reason


class IncompleteImportError(ScreenScraperError):
    """Some required media could not be fetched: the import was cancelled before saving."""

    message = "Import annulé : des médias n'ont pas pu être récupérés. Rien n'a été modifié."


STATUS_ERRORS: dict[int, type[ScreenScraperError]] = {
    400: BadRequestError,
    401: ApiClosedError,
    403: BadCredentialsError,
    404: GameNotFoundOnScreenScraperError,
    423: ApiClosedError,
    426: SoftwareBlacklistedError,
    429: RateLimitedError,
    430: QuotaExceededError,
    431: TooManyUnknownError,
}


def redact(text: str) -> str:
    """Remove credential query parameters from any text."""
    return _SECRET_PARAM.sub(r"\1=***", text)


def safe_url(url: str) -> str:
    """Return host and path only, dropping the query string (where credentials live)."""
    parts = urlsplit(url)
    return f"{parts.hostname or '?'}{parts.path}"


def is_enabled() -> bool:
    """Return True when every required SCREENSCRAPER_* setting is filled in."""
    return all(
        getattr(settings, name, "")
        for name in ("SCREENSCRAPER_DEVID", "SCREENSCRAPER_DEVPASSWORD", "SCREENSCRAPER_SOFTNAME")
    )


def _lock_directory() -> Path:
    """Return the directory holding the cross-process lock file (the cache dir, else var/cache)."""
    location = settings.CACHES.get("default", {}).get("LOCATION")
    if isinstance(location, str) and location.startswith("/"):
        return Path(location)
    return Path(settings.BASE_DIR) / "var" / "cache"


@contextmanager
def network_lock(*, wait: float = LOCK_WAIT) -> Iterator[None]:
    """Serialize ScreenScraper HTTP exchanges across processes (flock); wait at most `wait` s."""
    directory = _lock_directory()
    directory.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(
        directory / LOCK_FILE_NAME, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600
    )
    try:
        waited_since = time.monotonic()
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() - waited_since > wait:
                    raise RateLimitedError(
                        "ScreenScraper est déjà sollicité par une autre requête (un seul accès "
                        "simultané autorisé). Réessayez dans un instant."
                    ) from None
                time.sleep(LOCK_POLL)
        try:
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def _check_no_secret(*urls: str | None) -> None:
    """Refuse to cache a URL that still carries credentials (never includes the value)."""
    if any(url and has_credentials(url) for url in urls):
        raise RuntimeError("Refusing to cache a URL that carries credentials.")


def _media_host_allowed(url: str) -> bool:
    """Return True for https URLs on a MEDIA_HOSTS host with the default port and no userinfo."""
    try:
        parts = urlsplit(url)
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError:
        return False
    return (
        _HOSTNAME.match(host) is not None
        and parts.scheme == "https"
        and port in (None, 443)
        and "@" not in parts.netloc
        and host in MEDIA_HOSTS
    )


class ByteBudget:
    """Total bytes and wall-clock time an import may spend downloading media."""

    def __init__(self, total: int = IMPORT_MAX_BYTES, seconds: float = IMPORT_DEADLINE) -> None:
        """Start with `total` bytes and `seconds` left."""
        self.remaining = total
        self._expires_at = time.monotonic() + seconds

    def seconds_left(self) -> float:
        """Return the seconds left before the import deadline (0 when passed)."""
        return max(0.0, self._expires_at - time.monotonic())

    def cap_wait(self, default: float) -> float:
        """Return `default` capped by the time left before the import deadline."""
        return min(default, self.seconds_left())

    def cap_timeout(self, base: httpx.Timeout) -> httpx.Timeout:
        """Return an httpx timeout whose read and connect parts fit in the time left."""
        left = self.seconds_left()
        return httpx.Timeout(min(base.read or left, left), connect=min(base.connect or left, left))

    def consume(self, size: int) -> None:
        """Spend bytes, raising MediaDownloadError when the import budget is exhausted."""
        self.remaining -= size
        if self.remaining < 0:
            raise MediaDownloadError(
                "Média ignoré : volume total d'import dépassé.", reason="volume total dépassé"
            )


class ScreenScraperClient:
    """ScreenScraper API client; pass `transport` (e.g. httpx.MockTransport) in tests."""

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Build the client."""
        self._transport = transport
        self._sleep = sleep

    def _http(self, timeout: httpx.Timeout) -> httpx.Client:
        """Return a short-lived httpx client that never follows redirects by itself."""
        softname = str(getattr(settings, "SCREENSCRAPER_SOFTNAME", "") or "undervolt-review")
        return httpx.Client(
            transport=self._transport,
            timeout=timeout,
            follow_redirects=False,
            headers={"User-Agent": softname},
        )

    def _credentials(self) -> dict[str, str]:
        """Return the auth query parameters, or raise NotConfiguredError."""
        if not is_enabled():
            raise NotConfiguredError
        credentials = {
            "devid": settings.SCREENSCRAPER_DEVID,
            "devpassword": settings.SCREENSCRAPER_DEVPASSWORD,
            "softname": settings.SCREENSCRAPER_SOFTNAME,
            "ssid": getattr(settings, "SCREENSCRAPER_SSID", ""),
            "sspassword": getattr(settings, "SCREENSCRAPER_SSPASSWORD", ""),
            "output": "json",
        }
        return {key: value for key, value in credentials.items() if value}

    def pause(self, seconds: float) -> None:
        """Sleep through the injectable sleep function (used for retry back-off)."""
        self._sleep(seconds)

    def _media_credentials(self) -> dict[str, str]:
        """Return the credentials to append to a media URL (called only after the host check)."""
        return {k: v for k, v in self._credentials().items() if k != "output"}

    def _min_interval(self, budget: ByteBudget | None) -> float:
        """Return the minimum seconds between two calls, from the user's maxrequestspermin."""
        interval = cache.get(CACHE_KEY_MIN_INTERVAL)
        if interval is None:
            cache.set(
                CACHE_KEY_MIN_INTERVAL, 60.0 / DEFAULT_REQUESTS_PER_MIN, 60
            )  # guards against recursion
            per_minute = DEFAULT_REQUESTS_PER_MIN
            try:
                per_minute = (
                    parsing.parse_max_requests_per_minute(
                        self._call("ssuserInfos", {}, budget=budget)
                    )
                    or per_minute
                )
            except ScreenScraperError:
                logger.warning("ssuserInfos unavailable: using the default request rate")
            interval = 60.0 / per_minute
            cache.set(CACHE_KEY_MIN_INTERVAL, interval, LIMITS_TTL)
        return float(interval)

    def _throttle(self, interval: float, budget: ByteBudget | None) -> None:
        """Sleep so that calls stay under maxrequestspermin; must run inside network_lock."""
        last = cache.get(CACHE_KEY_LAST_CALL)
        if last is not None:
            wait = last + interval - time.time()
            if 0 < wait:
                limit = MAX_THROTTLE_WAIT if budget is None else budget.cap_wait(MAX_THROTTLE_WAIT)
                self._sleep(min(wait, limit))
        cache.set(CACHE_KEY_LAST_CALL, time.time(), 300)

    def _call(
        self, endpoint: str, params: dict[str, str | int], *, budget: ByteBudget | None = None
    ) -> object:
        """GET an API endpoint and return the decoded JSON, mapping failures to typed errors."""
        credentials = self._credentials()
        interval = None if endpoint == "ssuserInfos" else self._min_interval(budget)
        try:
            with (
                network_lock(wait=LOCK_WAIT if budget is None else budget.cap_wait(LOCK_WAIT)),
                self._http(API_TIMEOUT) as http,
            ):
                if budget is not None and budget.seconds_left() < MIN_TIME_LEFT:
                    raise UnavailableError("Délai total d'import dépassé.")
                if interval is not None:
                    self._throttle(interval, budget)
                timeout = API_TIMEOUT if budget is None else budget.cap_timeout(API_TIMEOUT)
                response = http.get(
                    f"{API_BASE}/{endpoint}.php",
                    params={**credentials, **params},
                    timeout=timeout,
                )
        except HTTPX_ERRORS as exc:
            logger.warning("ScreenScraper call %s failed: %s", endpoint, type(exc).__name__)
            raise UnavailableError from None
        error = STATUS_ERRORS.get(response.status_code)
        if error:
            raise error
        if response.status_code >= 400:
            raise UnavailableError(
                f"ScreenScraper a répondu avec le code HTTP {response.status_code}."
            )
        try:
            return response.json()
        except ValueError:
            text = redact(response.text[:200])
            if re.search(r"non trouv|not found|aucun", text, re.IGNORECASE):
                raise GameNotFoundOnScreenScraperError from None
            logger.warning("ScreenScraper non-JSON response on %s: %s", endpoint, text)
            raise UnavailableError from None

    def list_systems(self) -> list[SystemInfo]:
        """Return the ScreenScraper systems, cached for 24 hours."""
        systems: list[SystemInfo] | None = cache.get(CACHE_KEY_SYSTEMS)
        if systems is None:
            systems = parsing.parse_systems(self._call("systemesListe", {}))
            cache.set(CACHE_KEY_SYSTEMS, systems, SYSTEMS_TTL)
        return systems

    def search_games(self, *, name: str, system_id: int | None) -> list[SearchResult]:
        """Search games by name (optionally on one system), cached for 1 hour."""
        digest = hashlib.sha256(f"{name.strip().lower()}|{system_id or 0}".encode()).hexdigest()
        key = CACHE_KEY_SEARCH.format(digest=digest)
        results: list[SearchResult] | None = cache.get(key)
        if results is None:
            params: dict[str, str | int] = {"recherche": name.strip()}
            if system_id:
                params["systemeid"] = system_id
            try:
                results = parsing.parse_search(self._call("jeuRecherche", params))
            except GameNotFoundOnScreenScraperError:
                results = []
            _check_no_secret(*(result.cover_url for result in results))
            cache.set(key, results, SEARCH_TTL)
        for result in results:
            if result.cover_url:
                _check_no_secret(result.cover_url)
                cache.set(CACHE_KEY_COVER.format(game_id=result.id), result.cover_url, COVER_TTL)
        return results

    def get_game(
        self,
        *,
        game_id: int,
        system_id: int | None = None,
        fresh: bool = False,
        budget: ByteBudget | None = None,
    ) -> GameInfo:
        """Return the full metadata of a game (cached 1 hour; `fresh` bypasses then rewrites)."""
        key = CACHE_KEY_GAME.format(game_id=game_id, system_id=system_id or 0)
        info: GameInfo | None = None if fresh else cache.get(key)
        if info is None:
            params: dict[str, str | int] = {"gameid": game_id, "romtype": "rom"}
            if system_id:
                params["systemeid"] = system_id
            info = parsing.parse_game(self._call("jeuInfos", params, budget=budget))
            if info is None:
                raise GameNotFoundOnScreenScraperError
            _check_no_secret(*(m.url for m in info.medias), *(m.fallback_url for m in info.medias))
            cache.set(key, info, GAME_TTL)
        cover = next((m.url for m in info.medias if m.kind == "box_2d"), None)
        if cover:
            _check_no_secret(cover)
            cache.set(CACHE_KEY_COVER.format(game_id=game_id), cover, COVER_TTL)
        return info

    def cover_url(self, *, game_id: int, system_id: int) -> str | None:
        """Return the box-2D URL of a game (cache first, else a game lookup)."""
        url: str | None = cache.get(CACHE_KEY_COVER.format(game_id=game_id))
        if url is None:
            self.get_game(game_id=game_id, system_id=system_id)
            url = cache.get(CACHE_KEY_COVER.format(game_id=game_id))
        return url

    def download_media(
        self,
        url: str,
        *,
        kind: str,
        directory: Path,
        budget: ByteBudget | None = None,
    ) -> MediaFile:
        """Download, validate and re-encode one media into `directory`; raise MediaDownloadError."""
        limit = {"video": VIDEO_MAX_BYTES, "manual": PDF_MAX_BYTES}.get(kind, IMAGE_MAX_BYTES)
        deadline = LONG_DEADLINE if kind in ("video", "manual") else IMAGE_DEADLINE
        raw = self.fetch_to_file(
            url, limit=limit, deadline=deadline, directory=directory, budget=budget
        )
        try:
            if kind == "video":
                if _head(raw, 8)[4:8] != b"ftyp":
                    raise MediaDownloadError(
                        "Vidéo refusée : ce n'est pas un fichier MP4.", reason="contenu invalide"
                    )
                return MediaFile(kind=kind, path=raw, extension="mp4")
            if kind == "manual":
                if _head(raw, 5) != b"%PDF-":
                    raise MediaDownloadError(
                        "Manuel refusé : ce n'est pas un fichier PDF.", reason="contenu invalide"
                    )
                return MediaFile(kind=kind, path=raw, extension="pdf")
            path, extension = reencode_image(raw, directory=directory)
            raw.unlink(missing_ok=True)
            return MediaFile(kind=kind, path=path, extension=extension)
        except MediaDownloadError:
            raw.unlink(missing_ok=True)
            raise

    def fetch_to_file(
        self,
        url: str,
        *,
        limit: int,
        deadline: float,
        directory: Path,
        budget: ByteBudget | None = None,
    ) -> Path:
        """Stream a screenscraper.fr URL into a temp file under size and time caps."""
        current = url
        started = time.monotonic()
        if budget is not None:
            deadline = min(deadline, budget.seconds_left())
            if deadline <= 0:
                raise MediaDownloadError(
                    "Média ignoré : délai total d'import dépassé.", reason="délai dépassé"
                )
        handle, name = tempfile.mkstemp(dir=directory, prefix="media-")
        path = Path(name)
        try:
            with os.fdopen(handle, "wb") as out, self._http(MEDIA_TIMEOUT) as http:
                for _ in range(MAX_REDIRECTS + 1):
                    if not _media_host_allowed(current):
                        raise MediaDownloadError(
                            "Média refusé : hôte non autorisé.", reason="hôte non autorisé"
                        )
                    request_url = httpx.URL(current).copy_merge_params(self._media_credentials())
                    wait = LOCK_WAIT if budget is None else budget.cap_wait(LOCK_WAIT)
                    with network_lock(wait=wait):
                        if budget is not None and budget.seconds_left() < MIN_TIME_LEFT:
                            raise MediaDownloadError(
                                "Média ignoré : délai total d'import dépassé.",
                                reason="délai dépassé",
                            )
                        timeout = (
                            MEDIA_TIMEOUT if budget is None else budget.cap_timeout(MEDIA_TIMEOUT)
                        )
                        with http.stream("GET", request_url, timeout=timeout) as response:
                            if response.is_redirect and (
                                location := response.headers.get("location")
                            ):
                                current = str(response.url.join(location))
                                continue
                            if response.status_code != 200:
                                raise MediaDownloadError(
                                    f"Média indisponible (HTTP {response.status_code}).",
                                    transient=response.status_code == 429
                                    or response.status_code >= 500,
                                    reason=f"indisponible (HTTP {response.status_code})",
                                )
                            declared = response.headers.get("content-length", "")
                            if declared.isdigit() and int(declared) > limit:
                                raise MediaDownloadError(
                                    "Média refusé : fichier trop volumineux.",
                                    reason="trop volumineux",
                                )
                            size = 0
                            for chunk in response.iter_bytes():
                                size += len(chunk)
                                if size > limit:
                                    raise MediaDownloadError(
                                        "Média refusé : fichier trop volumineux.",
                                        reason="trop volumineux",
                                    )
                                if budget is not None:
                                    budget.consume(len(chunk))
                                if time.monotonic() - started > deadline:
                                    raise MediaDownloadError(
                                        "Média refusé : téléchargement trop lent.",
                                        transient=True,
                                        reason="trop lent",
                                    )
                                out.write(chunk)
                            return path
            raise MediaDownloadError(
                "Média refusé : trop de redirections.", reason="trop de redirections"
            )
        except HTTPX_ERRORS as exc:
            path.unlink(missing_ok=True)
            logger.warning("Media download failed (%s): %s", safe_url(url), type(exc).__name__)
            raise MediaDownloadError(
                transient=not isinstance(exc, httpx.InvalidURL), reason="erreur réseau"
            ) from None
        except RateLimitedError as exc:
            path.unlink(missing_ok=True)
            raise MediaDownloadError(exc.message, transient=True, reason="service occupé") from None
        except BaseException:
            path.unlink(missing_ok=True)
            raise


def _head(path: Path, size: int) -> bytes:
    """Return the first bytes of a file."""
    with path.open("rb") as handle:
        return handle.read(size)


def reencode_image(
    source: Path,
    *,
    directory: Path,
    max_size: tuple[int, int] | None = None,
) -> tuple[Path, str]:
    """Verify an image with Pillow and re-encode it to a new temp file (WebP, PNG if alpha)."""
    try:
        with Image.open(source) as probe:
            if probe.width * probe.height > MAX_IMAGE_PIXELS:
                raise MediaDownloadError(
                    "Image refusée : dimensions excessives.", reason="dimensions excessives"
                )
            probe.verify()
        with Image.open(source) as image:
            image.load()
            has_alpha = image.mode in ("RGBA", "LA") or "transparency" in image.info
            converted = image.convert("RGBA" if has_alpha else "RGB")
            if max_size:
                converted.thumbnail(max_size)
            extension = "png" if has_alpha else "webp"
            handle, name = tempfile.mkstemp(dir=directory, prefix="image-", suffix=f".{extension}")
            with os.fdopen(handle, "wb") as out:
                if has_alpha:
                    converted.save(out, format="PNG", optimize=True)
                else:
                    converted.save(out, format="WEBP", quality=WEBP_QUALITY)
            return Path(name), extension
    except MediaDownloadError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError):
        raise MediaDownloadError(
            "Image refusée : fichier illisible ou corrompu.", reason="image invalide"
        ) from None


def make_thumbnail(*, client: ScreenScraperClient, game_id: int, system_id: int) -> bytes | None:
    """Return a small cover for a search result (cached 24 hours), or None."""
    key = CACHE_KEY_THUMB.format(game_id=game_id)
    cached: bytes | None = cache.get(key)
    if cached is not None:
        return cached
    url = client.cover_url(game_id=game_id, system_id=system_id)
    if not url:
        return None
    with tempfile.TemporaryDirectory(prefix="ss-thumb-") as tmp:
        directory = Path(tmp)
        raw = client.fetch_to_file(
            url, limit=IMAGE_MAX_BYTES, deadline=IMAGE_DEADLINE, directory=directory
        )
        path, _ = reencode_image(raw, directory=directory, max_size=THUMB_SIZE)
        content = path.read_bytes()
    cache.set(key, content, THUMB_TTL)
    return content
