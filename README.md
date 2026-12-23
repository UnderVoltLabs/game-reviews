<p align="center"><img src="static/img/logo.png" alt="Undervolt Review logo: a chip with a V drawn in circuit traces" width="160"></p>

# Undervolt Review

A personal video game review site, built as a clean **modular monolith**:
a small Django app with strict module boundaries, typed code, tests, and a
fully containerized setup. The public site is in French (default) and English
(under `/en/`); the admin stays in French; code, comments and commits are in English.

## Goal

A fun side project: the point is to learn **multi-agent** development by
building a website for the pleasure of it.

## Stack

| Layer | Tool |
|-------|------|
| Backend | Django 6 (Python 3.14, managed with [uv](https://docs.astral.sh/uv/)) |
| Database | PostgreSQL |
| Front end | HTMX + Tailwind CSS v4 (standalone binary, no Node) |
| Packaging | Docker + Docker Compose, gunicorn, WhiteNoise |
| Quality | pytest, ruff, mypy (strict on defs) |

## Look

The site is a motherboard seen from above, in the dark, lit by a single cyan neon.
[DESIGN.md](DESIGN.md) is the reference for every UI change.

- **Home page**: a processor chip with pins and circuit traces running to the page edges.
  It lights up like a neon tube on load, and current pulses run along two traces. Its lid is
  silkscreened with the logo, a part number and the stats (review count, average score).
- **Scores**: a 10-segment gauge (a disc on cards, bars on the game page and stats). The score
  sets its colour (dead steel grey, azure, then cyan with a white core) and its electric aura:
  jagged arcs that crackle more often the higher the score.
- **Game page**: the game's metadata sits in a hero over its fanart, next to a looping video;
  the review is a set of criteria gauges woven with screenshots.
- **Stats** ("Banc de mesure"): key figures, best and lowest review, criteria averages, the score
  distribution and the average per platform, with no chart library.
- **Genres**: one neon pictogram per genre, and each genre's reviewed games, best first.
- **Header**: its bottom border is a trace that a pulse lights up on hover or focus.
- **Accessibility**: WCAG AA contrast; the arcs' flicker stays far under the WCAG 2.3.1
  flash-area threshold (budget in DESIGN.md); nothing moves under `prefers-reduced-motion`.

The logo's original is `frontend/brand/logo-source.jpg`; the served files in `static/img/`
(logo, favicons) are cut out of its black background.

## Architecture

Business code lives in `modules/`. Each module exposes its public API in
`services.py`.

| Module | Role |
|--------|------|
| `games` | Games (title, platform, ScreenScraper metadata, cover and media files) |
| `reviews` | Reviews: one 0–10 score per criterion, weighted into the review score (no text); the home page and the game page |
| `stats` | The "Banc de mesure" stats page and the home chip's stats fragment (HTMX) |
| `tags` | Genre tags and their pictograms; the genre pages |
| `filters` | Review search by platform, score range and sort (HTMX results) |
| `catalog` | ScreenScraper client and admin import: a game and its media are imported once, all-or-nothing; the public site never calls ScreenScraper |
| `accounts` | Admin lock-down: two-factor login, `setup_admin_2fa` command |

Rules:
- Logic goes in `services.py`. Views stay thin: call a service, then render.
- A module never reads another module's models: it goes through that module's services.
- Services take keyword-only arguments and validate with `full_clean()` before saving.
- Every function has a one-line docstring, and the code is fully typed.

## Working with Claude Code

The project is built with Claude Code; the rules it follows are in [CLAUDE.md](CLAUDE.md).

- `/new-feature <idea>` (`.claude/skills/new-feature/`): fresh branch from `main`, plan shown
  for approval, code with raw templates, then the `design` agent (if templates or CSS changed),
  the `tester` agent until green, the `security` agent (must answer `PASS`) and the `reviewer`
  agent, then a PR. After any fix, `tester` and `security` run again, and fixes to the design
  agent's files go back to `design`. The agents run as sub-agents. It never merges.
- `reviewer` agent (`.claude/agents/reviewer.md`): reviews the diff before a PR (bugs,
  migrations, security, module boundaries, DESIGN.md, tests) and lists findings by severity.
- `security` agent (`.claude/agents/security.md`): read-only audit (SQL injection, XSS, CSRF on
  HTMX requests, secrets, admin access, image downloads, pip-audit); answers `VERDICT: BLOCK` on
  a serious issue.
- `tester` agent (`.claude/agents/tester.md`): writes the missing tests for a module, runs
  pytest, ruff and mypy; writes only in `tests/`.
- `design` agent (`.claude/agents/design.md`): sole owner of `templates/base.html`, `frontend/`
  and `static/`; dresses the raw templates of the other agents following DESIGN.md, with the
  `frontend-design` skill. It writes no `.js` (the Tailwind build could run it).
- Hooks (`.claude/hooks/`) block pushes to `main`, run ruff on edited Python files, and keep
  each agent to its own commands and files. `agent_identity.py` tells which agent a call comes
  from, for sub-agents and agent-team teammates alike, and blocks an agent it cannot identify.
- Agent teams are enabled in `.claude/settings.json`, with teammates pinned to
  `"teammateMode": "in-process"`, the only mode the guards are verified in. After a Claude Code
  upgrade, check that a `security` teammate's `touch x` is still blocked.

## Run with Docker

```bash
cp .env.example .env          # then change SECRET_KEY
docker compose up --build
docker compose exec web python manage.py createsuperuser
docker compose exec web python manage.py setup_admin_2fa <username>   # two-factor login
```

- Site: http://localhost:8000
- English version: http://localhost:8000/en/
- Admin (games and reviews): http://localhost:8000/admin/ (or the `ADMIN_URL` you set)
- Games imported before the English version: `docker compose exec web python manage.py fill_english_texts` fetches their English synopsis and genre names.

The admin needs a password **and** a code from an authenticator app (see below).

The `web` container applies migrations on startup, then runs gunicorn.

## Deploy

The site is live. Production runs with `compose.prod.yaml` in a Proxmox LXC with Docker, reached through Tailscale:
- HTTPS at `https://undervolt.<tailnet>.ts.net`, with nothing exposed to the internet;
- Caddy in front of gunicorn, serving `media/`;
- a backup script.

Step-by-step guide, including the LXC settings and why each one matters:
[deploy/README.md](deploy/README.md).

## Local development

PostgreSQL runs in Docker, Django runs on the host:

```bash
cp .env.example .env
docker compose up -d db
uv sync
set -a && source .env && set +a
uv run manage.py migrate
uv run manage.py createsuperuser
uv run manage.py setup_admin_2fa <username>
uv run manage.py tailwind runserver   # runserver + live Tailwind rebuild
```

On first run, django-tailwind-cli downloads the Tailwind binary into `.django_tailwind_cli/`.

## Admin security

The admin has three locks:
- a password **and** a 6-digit code (two-factor authentication, TOTP);
- a secret address (`ADMIN_URL`);
- a lockout: 5 wrong passwords lock that username + IP address for 15 minutes.

### Before deploying

In `.env` on the server:
- **`ADMIN_URL`:** a random secret path, for example `k3x9-console-7f2q/`, with no leading `/` and a trailing `/`.
  - The admin then lives at `https://your-site/k3x9-console-7f2q/`, and `/admin/` returns 404.
  - Public prefixes (`en/`, `jeux/`, `stats/`, `static/`…) are refused.
- **`DEBUG=0`**, a real `SECRET_KEY`, and the site served over HTTPS.
- **Behind a reverse proxy** (nginx, Caddy…) that you control and that fills these headers: `SECURE_PROXY_SSL_HEADER=X-Forwarded-Proto` and `CLIENT_IP_HEADER=X-Real-IP` (or `X-Forwarded-For`).
  - **`CLIENT_IP_HEADER` is required behind a proxy.** Without it every visitor has the proxy's IP, so anyone can lock you out by failing 5 passwords on your username.
  - Without a proxy, leave it empty, or clients could forge their address.
- **HSTS (force HTTPS in browsers):** keep `SECURE_HSTS_SECONDS=0` until HTTPS works. Then set `300` (5 minutes) to check, then `31536000` (one year) once HTTPS is confirmed. Browsers remember a high value, so it is hard to take back.

### Enrol your phone

Do this once per database: locally to test, then again on the server.

1. **Create the key.** In a terminal, in the project folder:
   ```bash
   docker compose exec web python manage.py setup_admin_2fa <your-username>
   ```
   - Create the account first with `createsuperuser` if needed.
   - Run it in your own terminal, not through a tool that logs its output: it prints the secret.
   - The command prints a **QR code**, the **key** in groups of 4 characters, and **10 backup codes**.
2. **In Microsoft Authenticator** (Google Authenticator and Aegis work the same way): tap **+** → **Other account (Google, Facebook, etc.)** → scan the QR code.
   - If the scan fails, choose **Or enter code manually**: account name *Undervolt Review*, then the key (spaces don't matter).
   - On a light terminal background, the QR code may not scan: rerun the command with `--reset --light-terminal`.
3. **Check the entry.** An **Undervolt Review** entry appears, showing a 6-digit code that changes every 30 seconds.
4. **Sign in** at `/admin/` (or your `ADMIN_URL`) with your username, your password and the current code.

### Backup codes

- The 10 backup codes are shown **once**. Each works once, typed instead of the 6-digit code if your phone is lost.
- Keep them on paper or in a password manager, never on the server or in the repository.
- Out of codes, or a new phone: rerun the command with `--reset`. The old phone and the old codes stop working, so delete the old entry in the app.

### Troubleshooting

- **"A device already exists":** add `--reset`.
- **A correct-looking code is refused:** set the phone's clock to automatic, since the code depends on the time.
- **Locked out after too many attempts:** wait 15 minutes, or on the server run `docker compose exec web python manage.py axes_reset` (unlock everyone) or `axes_reset_username <your-username>`.
- **Code entry slowed down:** after several wrong codes in a row, code entry is also slowed down for a few seconds; wait, then retry.
- **One error message for every failure:** the login page always says « Identifiant, mot de passe ou code incorrect. », whichever of the three was wrong. That is on purpose: it never reveals that the password was right.

## Tests and quality

```bash
docker compose up -d db-test  # tests run on a separate, ephemeral PostgreSQL (port 5433)
uv run pytest
uv run ruff check . && uv run ruff format .
uv run mypy .
```

`pytest` and `mypy` use `config/settings_test.py`, which provides default values: no `.env` needed.
It pins the admin, HTTPS and ScreenScraper keys, so a shell that sourced `.env` changes nothing,
and refuses the real database.

The suite is kept to the essentials (about 220 tests, a few seconds): what would hurt in
production. That covers:
- the admin's two-factor login and lockout;
- media serving;
- the all-or-nothing ScreenScraper import;
- the weighted scores and their database constraints;
- stats, genres and translations;
- a French/English smoke test of every public page.

`tests/test_security.py` adds:
- CSRF;
- download size and content checks;
- production defaults;
- no external call from public pages;
- SQL-injection payloads on every user input;
- a guard that keeps app code free of raw SQL.

## Progress

| Step | Status |
|------|--------|
| Django skeleton, Docker setup | ✅ Done |
| Games and reviews (models, admin, home page) | ✅ Done |
| HTMX stats fragment | ✅ Done |
| Tailwind theme from DESIGN.md | ✅ Done |
| Claude Code setup (reviewer agent, `/new-feature` skill) | ✅ Done |
| Agent team: tester, security and design agents | ✅ Done |
| `/new-feature` agent pipeline (design, tester, security, reviewer) | ✅ Done |
| Hardware design: home chip scene, neon, score gauge | ✅ Done |
| Logo and favicon | ✅ Done |
| Filters, genres and stats pages | ✅ Done |
| ScreenScraper import (metadata, media, video) | ✅ Done |
| Criteria-based reviews (weighted score) | ✅ Done |
| Live game page (fanart hero, looping video, criteria gauges) | ✅ Done |
| English version | ✅ Done |
| Stats and genres rebuild, electric score aura | ✅ Done |
| Admin two-factor login, secret path, lockout | ✅ Done |
| Deployment: Proxmox LXC, Docker, Tailscale HTTPS, Caddy, backups | ✅ Done |

## Log

### 2026-12
- Project renamed to Undervolt Review.
- Added the modular monolith skeleton (`games`, `reviews`, `stats`, `catalog`), Docker Compose setup and CI-ready quality tooling.
- Added the `reviewer` agent and the `/new-feature` skill.
- Moved the design to a hardware architecture look (circuit traces, single cyan neon, monospace labels).
- Built the home page chip scene: neon ignition, trace pulses, header pulse, featured review ("Sur le banc d'essai") and score gauges.
- Added the logo (header, favicon, engraved on the chip lid) and moved the stats onto the chip.
- Added the `tester`, `security` and `design` agents, their guard hooks, and enabled agent teams.
- `/new-feature` now runs the `design` (if needed), `tester`, `security` (must answer `PASS`) and `reviewer` agents before the PR.
- The guard hooks now recognize agent-team teammates (`agent_identity.py`) and fail closed on an unknown agent; teammates are pinned to in-process mode.
- The Bash guard accepts `git -C <project dir>`, and refuses backslashes and carriage returns.
- Added filters, genre tags and the stats fragment, then the ScreenScraper import (all-or-nothing, pinned media hosts, retries).
- Reviews became a set of weighted criteria (no text); the score is computed.
- Rebuilt the game page: fanart hero, looping video with sound controls, criteria woven with screenshots; videos now load and loop through HTTP Range responses.
- Added the English version (`/en/`), with English synopses and genre names from ScreenScraper.
- Rebuilt the stats ("Banc de mesure") and genre pages; scores now carry an electric aura that grows with the score; one pictogram per genre.
- Locked down the admin: TOTP two-factor login (Microsoft Authenticator compatible), secret `ADMIN_URL`, lockout after 5 failed logins.
- Trimmed the test suite to the essentials and added security tests (CSRF, downloads, SQL injection).
- Added the production stack (`compose.prod.yaml`, `deploy/`): Tailscale HTTPS in userspace mode, Caddy for media and proxy headers, backups, and a Proxmox LXC guide.
- Deployed the site to production on the Proxmox LXC.
