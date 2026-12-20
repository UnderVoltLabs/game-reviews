# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Undervolt Review: a personal video game review site. Django 6, PostgreSQL, HTMX + Tailwind CSS v4, managed with uv. The public site is in French and English (see Languages); the admin stays in French; code, comments and commit messages are in English (see Rules).

## Rules

- Never commit or push to `main`: always work on a branch and open a PR.
- No `Co-Authored-By` line and no claude.ai link in commits or PRs.
- No secrets in code: everything goes through `.env` (and the variable is added to `.env.example` with a dummy value).
- Read `DESIGN.md` before any UI change. On any design feedback, update `DESIGN.md` first, then the code, in the same PR.
- A module never reads another module's models: it goes through that module's services (details under Architecture).
- Every function has a one-line docstring in English.
- Code, comments and commit messages in English.
- Hooks in `.claude/settings.json` (scripts in `.claude/hooks/`) enforce some of these: a push to `main`, from `main` or forced is blocked; every edited `.py` file goes through `ruff format` and `ruff check --fix`; `agent_bash_guard.py` limits the Bash commands (and their arguments) of the `reviewer`, `security`, `tester` and `design` agents (sub-agents and teammates); `agent_file_scope.py` keeps each agent's Edit/Write calls inside the files it owns (see Agents).

## Agents

Defined in `.claude/agents/`. Agent teams are enabled (`CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS` in `.claude/settings.json`), so each one can also be spawned as a teammate. Teammates are pinned to `"teammateMode": "in-process"`, the only mode the guard hooks are verified in: a split-pane (tmux) teammate whose hook input carried neither `agent_type` nor `agent_id` would look like the main session and go unchecked.

The guard hooks recognize an agent through `.claude/hooks/agent_identity.py`. A sub-agent's hook input carries its definition in `agent_type`, but a teammate's carries its teammate name (`security-guard-test`), so the definition is read from what Claude Code records at spawn: the meta file (`transcript_path` minus `.jsonl`, then `subagents/agent-<agent_id>.meta.json`: `agentType` for a sub-agent; for a teammate `spawnedAgentType`/`customAgentType`) and the team config (`~/.claude/teams/<team>/config.json`, the member's `agentType`). A teammate the team config lists with no type in either was spawned without one and is `general-purpose` (if the config or its entry cannot be read, it is blocked). A main session started with `claude --agent <name>` has no `agent_id`, and its `agent_type` is its definition. These files are Claude Code internals, so the hooks fail closed: if any name found is `reviewer`, `security`, `tester` or `design`, its rules apply (two different ones block); otherwise the definition must be known (front matter in `.claude/agents/` or `~/.claude/agents/`, a `plugin:agent`, or `BUILT_IN`), and anything else (an unreadable meta file, a bare teammate name, a new built-in, agents from other sources, a hook crash) blocks every Bash and Edit/Write call of that agent until `agent_identity.py` is updated. Confirmed live for sub-agents and in-process teammates (split-pane teammates are kept off by `teammateMode`); after a Claude Code upgrade, check that a `security` teammate's `touch x` is still blocked. They are guard rails, not a sandbox: `pytest` runs whatever the tests do, and the Bash of known agents without a rule (module agents, general-purpose) is not checked.

- `reviewer`: reviews the branch diff before a PR. Read-only (`git diff`/`log`/`status`/`show`).
- `security`: read-only audit (SQL injection, XSS, CSRF on HTMX requests, secrets, admin access (two-factor login, `ADMIN_URL`, lockout), image downloads, pip-audit). Its first line is `VERDICT: BLOCK` or `VERDICT: PASS`: on `BLOCK`, no PR is opened or pushed until it answers `PASS`.
- `tester`: writes the missing tests for a given module, runs pytest, ruff and mypy, reports failures. Writes only in `tests/`.
- `design`: sole owner of `templates/base.html`, `frontend/` and `static/` (any other sub-agent's Edit/Write is blocked there); also dresses module templates and edits `DESIGN.md`. It may not write `.js` files, since `tailwind build` (which it may run) would execute JavaScript loaded by `@plugin`/`@config`; that extension list is the real control, and a best-effort text check also refuses those two rules in its CSS. The lead adds scripts or plugins when needed. Module work delivers raw, working templates first; `design` dresses them without changing variables, URLs, `hx-*` attributes or French text.

## Commands

`migrate` needs PostgreSQL: start it with `docker compose up -d db` (exposed on `127.0.0.1:5432`). Tests need the separate, ephemeral test server: `docker compose up -d db-test` (`127.0.0.1:5433`, data in tmpfs). It is separate because the test credentials are public, and the real database must never carry a test role.

```bash
uv sync                                         # dependencies (dev included)
uv run pytest                                   # all tests
uv run pytest tests/test_reviews.py::test_create_review   # a single test
uv run ruff check . && uv run ruff format .     # lint + format
uv run mypy .                                   # type checking (strict on defs)
```

`pytest` and `mypy` use `config/settings_test.py`, which provides a default `SECRET_KEY` and sets `DATABASE_URL` from `TEST_DATABASE_URL` (default: the test-only `db-test` server), ignoring any exported `DATABASE_URL`; it refuses port 5432 or a user other than `undervolt`: no `.env` needed. `manage.py` commands go through `config/settings.py`, which requires those variables:

```bash
set -a && source .env && set +a                 # or prefix with DJANGO_SETTINGS_MODULE=config.settings_test
uv run manage.py makemigrations
uv run manage.py migrate
uv run manage.py tailwind runserver             # runserver + live Tailwind rebuild
uvx --from babel pybabel compile -d locale -D django -l en   # .po -> .mo (or compilemessages, if gettext is installed)
uv run manage.py setup_admin_2fa <username>     # enrol the admin's authenticator (--reset to replace it)
uv run manage.py axes_reset                     # lift every admin login lockout (axes_reset_username <name>: one user)
```

Full stack: `cp .env.example .env && docker compose up --build`. The `web` service applies migrations on startup, then runs gunicorn; the Dockerfile runs `tailwind build` and `collectstatic` at build time with dummy environment variables.

## Architecture: modular monolith

Business code lives in `modules/<app>/` (Django apps `games`, `reviews`, `catalog`, `stats`; app label = short name).

- **Logic goes in `services.py`**, which is the module's public API. Views stay thin: call a service, then `render`.
- **A module never imports another module's `models`**, nor reads their instances through a relation. It calls the other module's `services`, which return frozen dataclasses when data crosses the boundary (`games.services.GameSummary`, `reviews.services.ReviewCard`, `stats.services.StatsSummary`).
- Cross-module foreign keys are declared by string (`ForeignKey("games.Game", ...)`) and handled through `<fk>_id`. Example: `reviews.services.create_review` checks the game with `games.services.get_game(game_id)`, then creates the review with `game_id=`.
- Services take keyword-only arguments and validate with `full_clean()` before `save()`. A review's score and each criterion score (0–10) are also enforced by database `CheckConstraint`s.

Module roles:
- `games`: `Game` model (title, platform, cover `ImageField` stored in `media/games/`, ScreenScraper metadata) and `GameMedia` (kind, file in `media/games/media/`, position). Services: `GameMetadata`, `MediaFile(kind, path, extension)`, `GameDetail`, `save_game_metadata` (upsert by `screenscraper_id`, media replaced per kind) and `find_games_by_screenscraper_ids`.
- `reviews`: no review text. A `Review` is a set of `CriterionScore`s (integer 0–10 per `Criterion`, null = not applicable); `Review.score` (`Decimal`, one place) is computed, never typed in: the weighted mean of the scored criteria, rounded half up (`compute_score`, `recompute_score`; at least one criterion must be scored; a not-applicable criterion drops out with its weight). Each `Criterion` has a `weight` (1–10; migration 0003 sets Jouabilité 3, Tenue dans le temps 2, the others 1); changing it in the admin recomputes every review (`recompute_all_scores`), and the criteria lists show `×N` after a criterion weighted above 1. Criteria are shared by every review, seeded by a migration and edited in the admin; the review admin shows one prefilled inline row per criterion. `create_review` takes `scores` keyed by criterion slug. The home page's featured review shows its 3 best criteria (`top_criteria`: highest first, ties in criterion order, N/A skipped). Templates show the score with `floatformat:"-1"` (French decimal comma) and pass it to CSS with `unlocalize`. Also the home page (`/`, `reviews:home`, template `templates/reviews/index.html`) and the game page (`/jeux/<id>/`, `reviews:game`): the game metadata sits in the hero over the fanart, next to the video screen; the synopsis opens the review; `game_page` weaves the stills (screenshot, title screen, support, in `GALLERY_KINDS` order) into every other criterion row (`rows`, leftovers in `extra_images`).
- `stats`: no model; `/stats/` returns the `templates/stats/_summary.html` fragment, loaded by HTMX (`hx-trigger="load"`) into the home chip's bottom row, as silkscreen marks (`<span>`s).
- `tags`: genre tags; services `set_game_genres` and `tags_for_games`.
- `accounts`: no model of its own; admin lock-down (see Admin security). Services `enrol_admin` (returns `AdminEnrolment`) and `login_device_id`; the admin site class, its login form and the `setup_admin_2fa` command.
- `catalog`: the ScreenScraper client, parsing, services and the admin views at `<ADMIN_URL>screenscraper/` (default `admin/screenscraper/`). A game is imported once into the local database and `media/`; the public site is local-only and never calls ScreenScraper.
  - Every ScreenScraper call (API and media) is serialized across gunicorn workers by an `fcntl.flock` on `screenscraper.lock` in the cache directory, because the account allows 1 thread; the lock waits at most 60 s, then raises `RateLimitedError`.
  - API and media timeouts are 60 s, with a 10 s connect timeout; media hosts are pinned to an exact `MEDIA_HOSTS` list.
  - An import has a 150 s deadline and a byte budget, kept under gunicorn's `--timeout 180`.
  - Imports are all-or-nothing: every media that `select_medias` picks (9 kinds, one each) is required. Transient failures (network errors and timeouts, 429, 5xx, a slow download, lock wait) are retried up to 3 times, with a 2 s then 4 s back-off. If any media still fails, or the 150 s deadline arrives first, `IncompleteImportError` cancels the whole import before anything is saved, so a failed refresh leaves the game untouched.

Templates live in the root `templates/` directory (not inside apps), all extending `templates/base.html`.

## Languages

- French is the default and is served without a prefix (`/jeux/1/`); English lives under `/en/` with translated paths (`/en/games/1/`): the public routes sit in `i18n_patterns(prefix_default_language=False)` in `config/urls.py`, and path segments go through `gettext_lazy`. The admin (and `admin/screenscraper/`) is outside them and stays in French; the browser language is never used to pick one.
- The msgids are the French texts. Every public string goes through `{% translate %}` / `{% blocktranslate trimmed %}` or `gettext`/`gettext_lazy`; its English version goes into `locale/en/LC_MESSAGES/django.po`, and the compiled `django.mo` is committed (no gettext binaries needed: see Commands). `tests/test_i18n.py` fails when a msgid is missing from the .po or the .mo is stale.
- Dates use `date:"DATE_FORMAT"` (18 décembre 2026 / Dec. 18, 2026) and numbers follow the active language (7,4 / 7.4).
- Content: `Criterion.name_en`, `Tag.name_en` and `Game.synopsis_en`, editable in the admin, shown through `config.i18n.localized(text, text_en)`, which falls back to the French value when the English one is empty. An import stores ScreenScraper's English synopsis and genre names (a genre's English name is never overwritten once set). For games imported earlier, `manage.py fill_english_texts` fetches only their texts (one API call per game, no media) and fills what is missing.
- `config.context_processors.language_links` gives every page its URL in each language (`translate_url`): the header FR / EN switcher and the `hreflang` links. Scripts get their translated labels from the page (`data-label-*` on the video buttons, `data-dataset-label` on the chart).

## Settings

- Everything is read from the environment (`env_str`, `env_bool`, `env_list` in `config/settings.py`); `SECRET_KEY` and `DATABASE_URL` (dj-database-url format) are required.
- `django_stubs_ext.monkeypatch()` is called at the top of settings: it is what allows `admin.ModelAdmin[Game]` or `QuerySet[Review]` at runtime.
- Optional settings use `env_optional`: the `SCREENSCRAPER_*` keys (empty means the feature is disabled) and `CACHE_DIR` (shared `FileBasedCache`, default `var/cache` under the project root, which must stay private to the app user and never be a shared directory like `/tmp` since cache files are unpickled, so that the ScreenScraper throttle and cache work across gunicorn workers). The ScreenScraper client uses `httpx`.
- Admin and HTTPS keys, all optional: `ADMIN_URL` (validated by `admin_url`: slash-terminated segments of `[A-Za-z0-9_-]`, no leading slash, so no `..`, and no first segment from `PUBLIC_URL_PREFIXES`, which a test keeps in step with `i18n_patterns`; default `admin/`), `ADMIN_LOGIN_FAILURE_LIMIT` (5) and `ADMIN_LOCKOUT_MINUTES` (15), `CLIENT_IP_HEADER` (empty: `REMOTE_ADDR`) and `TRUSTED_PROXY_COUNT` (1). Outside `DEBUG` only: `SECURE_COOKIES` (1, session and CSRF cookies), `SECURE_HSTS_SECONDS` (0: ramp up to 300, then 31536000, once HTTPS works), `SECURE_HSTS_INCLUDE_SUBDOMAINS`, `SECURE_HSTS_PRELOAD`, `SECURE_SSL_REDIRECT` (all off) and `SECURE_PROXY_SSL_HEADER` (a header name such as `X-Forwarded-Proto`, read as `https`). `env_int` reads integers; `meta_header` turns a header name into its `request.META` key. An invalid value stops the start-up.
- Media serving: Django serves `MEDIA_URL` only when `DEBUG` is on, through `config/media.py` (`serve_media`), which answers a single HTTP `Range` with 206 Partial Content: browsers need ranges to load, seek and loop videos (ScreenScraper MP4s keep their index at the end of the file), and Django's own `static.serve` ignores them, which blacks the video out on reload. In production, a proxy must serve `media/` with `Range` support (nginx has it by default), `X-Content-Type-Options: nosniff`, a `sandbox` CSP, and `Content-Disposition: attachment` for PDFs.
- Typing is enforced (`django_otp` and `qrcode` ship no types: `ignore_missing_imports` in `pyproject.toml`): mypy with `disallow_untyped_defs` (tests included), ruff with the `ANN` rules (except in `tests/`) and `D102`/`D103`/`D105`/`D200`, which enforce the one-line docstring rule. Migrations are excluded from ruff and mypy.

## Admin security

The admin is locked down for a self-hosted deployment with a single owner account.
- Two-factor login (django-otp, `otp_totp` + `otp_static`): `INSTALLED_APPS` loads `modules.accounts.admin_apps.OTPAdminConfig` instead of `django.contrib.admin`, so `admin.site` is `UndervoltAdminSite` (an `OTPAdminSite` kept under the `admin` namespace) and `has_permission` also requires `request.user.is_verified()` (`OTPMiddleware`). Everything wrapped in `admin.site.admin_view`, the catalog views included, gets the same check. The login form (`AdminLoginForm`, template `templates/admin/otp_login.html`) asks for username, password and a code in one step: 6 digits go to the TOTP device, anything else to the backup codes (`login_device_id`); the device is never taken from the request. Every failure shows the same `LOGIN_ERROR` (« Identifiant, mot de passe ou code incorrect. »), and `_update_form` is a no-op so the typed password is never rendered back. TOTP stays at SHA1, 6 digits, 30 s, tolerance 1 (Microsoft/Google Authenticator), issuer `Undervolt Review`. django-otp's per-device throttling stays on, and a TOTP code cannot be replayed.
- `manage.py setup_admin_2fa <username>` (staff users only) creates a confirmed TOTP device and 10 single-use backup codes, and prints once (`AdminEnrolment` keeps its secrets out of `repr`) the otpauth URI, a terminal QR code (`--light-terminal` for a light background), the base32 secret in groups of 4 and the codes. It refuses a user who already has devices unless `--reset`, which deletes them all (old codes and verified sessions stop working).
- Secret path: `ADMIN_URL` moves the admin and the catalog views (`config/urls.py`, outside `i18n_patterns`); `/admin/` is then a 404. Templates and views use `{% url %}`/`reverse` only, never a literal `/admin/`.
- Lockout (django-axes, database handler, `AxesStandaloneBackend` first, `AxesMiddleware` last): `ADMIN_LOGIN_FAILURE_LIMIT` wrong passwords per username + client IP lock that pair for `ADMIN_LOCKOUT_MINUTES` after the last attempt (HTTP 429, `templates/admin/lockout.html`); a success resets the count. Wrong codes after a right password are not counted by axes (django-otp throttles them). Unlock: `manage.py axes_reset` (or `axes_reset_username <name>`, `axes_reset_ip <ip>`), or delete the access attempt in the admin.
- Client IP (`modules/accounts/client_ip.py`): `REMOTE_ADDR` unless `CLIENT_IP_HEADER` names a header set by a reverse proxy you control; for a list header (`X-Forwarded-For`) the client is the entry `TRUSTED_PROXY_COUNT` from the right. Never set it without such a proxy (clients could forge it); behind a proxy, leaving it empty makes every client share the proxy's IP.
- `config/settings_test.py` pins the admin and HTTPS keys to their defaults. Tests log into the admin with `tests.admin_login.login_verified(client, user)` (force_login plus a verified TOTP device in the session); a plain `force_login` is now refused by the admin.

## Front-end

- **Tailwind v4 via django-tailwind-cli** (standalone binary downloaded into `.django_tailwind_cli/`, no Node). Source: `frontend/tailwind.css`; generated output, ignored by git: `static/css/tailwind.css`. The source must stay outside `STATICFILES_DIRS` (`static/`), otherwise the package warns.
- The `DESIGN.md` tokens live in the `@theme` block of `frontend/tailwind.css` (colors `bg`, `panel`, `trace`, `cyan`, `text-soft`…, fonts `font-display` = Michroma, `font-body` = Barlow, `font-mono` = Share Tech Mono, neon glow layers `--glow-near`/`--glow-mid`/`--glow-far`). All border radii are disabled (`--radius-*: initial`) except `--radius-disc`.
- Custom components in `@layer components`: `.panel` (corners cut with `clip-path`; the background acts as the border and `::before` fills it), `.btn-primary`, `.score-disc` (a 10-segment gauge; score passed as `style="--score: N"`, which also sets its brightness and halo; a decimal score lights part of the next segment), the game page criteria (`.criteria` `<dl>` in a `.panel-still`, one `.criterion` row each: name, a horizontal 10-segment `.criterion-gauge` with the same charge as the disc, `.criterion-score`; a criterion weighted above 1 shows a `.criterion-weight` "×N" marker after its name; a not-applicable criterion shows `.criterion-na` text and no gauge), `.bus-heading` (section titles plugged into a trace), `.tab` (active via `aria-current="page"`), the header language switcher (`.lang-switch-pins`, `.lang-option`: a jumper on pins, active via `aria-current="true"`), `.label` (monospace uppercase labels and metadata), `.glow-title`, and the home scene (`.scene`, `.chip`, `.chip-pins-*`, `.chip-core` for the engraved logo and title, `.chip-logo`, `.chip-marks` for the silkscreen rows, `.trace-pulse`, neon `neon-ignition`/`hum` keyframes kept under 3 flashes a second, and a slow `breathe` on the chip title's halo copy (`::after`, needs `data-text`); the header bottom border is a trace lit by a pulse (`.site-header`, `.header-trace`, `.header-pulse`); markup in `templates/reviews/_scene.html`, whose trace coordinates must match the pin spacing in the CSS). The page background is a circuit-trace SVG pattern on `body`. Also: `.panel-still` (a framed panel that is not clickable, so it does not light up on hover: images, the video screen, the game hero), `.title-link` (card and featured titles: white Michroma, cyan underlined on hover), `a.label` (genre links: cyan, underlined), and the game page `.game-*` components (`.game-hero` with its `.game-fanart` duotone, `.game-hero-body`, `.game-hero-text`, `.game-wheel`, `.game-title`, `.game-specs` for the metadata as silkscreen markings, the video `.game-screen` with `.game-video`, `.game-screen-controls` and `.game-screen-btn`; the review's `.game-review-lead` with `.game-intro` and `.game-review-head`, `.game-cover`, the zig-zag `.game-review-rows`/`.game-review-row`(`-still`) with `.game-still`, the leftover strip `.game-stills`; the gauges charge as they scroll into view through a registered `--power` and the scroll-driven `gauge-charge` keyframes, only under `@supports (animation-timeline: view())` and `prefers-reduced-motion: no-preference`; markup in `templates/reviews/game.html`). Colour images (covers, screenshots, the video) are always framed in a panel and shown at full brightness, at rest and on hover: a clickable panel's feedback is its cyan outline and `.glow-frame` halo, never an effect on the picture. Only the hero fanart is tinted cyan (grey-and-cyan duotone, darkened only behind the text so it keeps AA contrast); never a glow or a filter on a photo. `.image-slot` images are contained, not cropped.
- Logo: the original is `frontend/brand/logo-source.jpg`; the served files in `static/img/` (`logo.png`, `favicon.ico`, `icon-192.png`, `apple-touch-icon.png`) are cut out of its black background (alpha from luminance) and committed. The header logo is decorative (`alt=""`).
- The game page video (`static/js/game-video.js`, written by the lead, loaded only when the game has a video): the markup keeps the native `controls` for visitors without JavaScript; the script removes them, loops the video, tries to play it with sound and, when the browser blocks audible autoplay (it always may), plays it muted and turns the sound on at the first click or key press. Its sound and play/pause buttons are always shown (WCAG 2.2.2 and 1.4.2); the sound choice is kept in `localStorage`; nothing autoplays under `prefers-reduced-motion`.
- htmx is served locally by django-htmx (`{% htmx_script %}`), not from a CDN. The CSRF token is sent through `hx-headers` on `<body>`. `request.htmx` is available in views (django-htmx middleware).

## Design guidelines (DESIGN.md)

Every UI change must follow `DESIGN.md`. The points that break most easily:
- hardware-architecture look (circuit traces, chips) in neon lines; cold colors only and a single neon, cyan, reserved for lines, outlines, scores, links and actions, never for paragraphs;
- no rounded corners (except the score disc), no grey shadows, no glassmorphism;
- Michroma only for headings and game titles, Share Tech Mono only for short labels and metadata, never either for a paragraph; no Orbitron, no Inter, no emojis as icons;
- no arcade clichés, no retrowave, and nothing borrowed from an existing film or game;
- fluid headings (`clamp`), single column on mobile, WCAG AA contrast, and no animation under `prefers-reduced-motion`.
