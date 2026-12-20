<p align="center"><img src="static/img/logo.png" alt="Undervolt Review logo: a chip with a V drawn in circuit traces" width="160"></p>

# Undervolt Review

A personal video game review site, built as a clean **modular monolith**:
a small Django app with strict module boundaries, typed code, tests, and a
fully containerized setup. The interface is in French; code, comments and
commits are in English.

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
- **Scores**: a 10-segment gauge; the higher the score, the brighter its glow.
- **Header**: its bottom border is a trace that a pulse lights up on hover or focus.
- **Accessibility**: WCAG AA contrast, flicker kept under 3 flashes a second, and no
  animation under `prefers-reduced-motion`.

The logo's original is `frontend/brand/logo-source.jpg`; the served files in `static/img/`
(logo, favicons) are cut out of its black background.

## Architecture

Business code lives in `modules/`. Each module exposes its public API in
`services.py`.

| Module | Role |
|--------|------|
| `games` | Games (title, platform, cover art) |
| `reviews` | Reviews (game, score out of 10, text, date) and the home page |
| `stats` | Statistics (review count, average score), loaded by HTMX |
| `catalog` | ScreenScraper client to fetch cover art (empty for now) |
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
- Admin (games and reviews): http://localhost:8000/admin/ (or the `ADMIN_URL` you set)

The admin needs a password **and** a code from an authenticator app (see below).

The `web` container applies migrations on startup, then runs gunicorn.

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

## Admin security (en français, pour le propriétaire)

L'admin est protégée par trois verrous : un mot de passe **et** un code à 6 chiffres
(double authentification), une adresse secrète (`ADMIN_URL`), et un blocage après
5 mots de passe faux en 15 minutes (par nom d'utilisateur et adresse IP).

**Avant le déploiement**, dans `.env` sur le serveur :
- `ADMIN_URL` : une adresse secrète au hasard, par exemple `k3x9-gestion-7f2q/`
  (sans `/` au début, avec un `/` à la fin). L'admin sera sur `https://votre-site/k3x9-gestion-7f2q/`
  et `/admin/` répondra « page introuvable ».
- `DEBUG=0`, un vrai `SECRET_KEY`, et le site servi en HTTPS. Derrière un reverse proxy
  (nginx…) : `SECURE_PROXY_SSL_HEADER=X-Forwarded-Proto` et `CLIENT_IP_HEADER=X-Real-IP`
  (ou `X-Forwarded-For`), seulement si ce proxy est le vôtre et remplit ces en-têtes.
  **Derrière un reverse proxy, `CLIENT_IP_HEADER` est obligatoire** : sans lui, tous les
  visiteurs ont l'adresse IP du proxy, et n'importe qui peut bloquer l'admin en ratant
  5 mots de passe sur votre identifiant. Sans proxy, laissez-le vide.
- HSTS (forcer HTTPS dans les navigateurs) : laissez `SECURE_HSTS_SECONDS=0` jusqu'à ce que
  HTTPS fonctionne, puis `300` (5 minutes) pour vérifier, puis `31536000` (un an) une fois
  HTTPS confirmé. Une valeur haute ne se retire pas facilement : les navigateurs la gardent.

**Enregistrer son téléphone** (une fois, après le déploiement) :
1. Sur le serveur : `docker compose exec web python manage.py setup_admin_2fa <votre-identifiant>`
   (créez d'abord le compte avec `createsuperuser` si besoin).
2. Dans Microsoft Authenticator : **+** → « Autre compte (Google, Facebook, etc.) » →
   scannez le QR code affiché dans le terminal. S'il ne se lit pas, choisissez
   « Ou entrez le code manuellement » et tapez la clé affichée en groupes de 4 caractères
   (nom du compte : Undervolt Review). Si le QR code s'affiche mal sur un terminal à fond clair,
   relancez avec `--reset --light-terminal`.
3. L'entrée « Undervolt Review » apparaît et affiche un code à 6 chiffres qui change toutes
   les 30 secondes. Connectez-vous à l'admin avec identifiant, mot de passe et ce code.

**Codes de secours** : la commande affiche aussi 10 codes de secours, **une seule fois**.
Chacun ne sert qu'une fois, à taper à la place du code à 6 chiffres si le téléphone est perdu.
Notez-les sur papier ou dans un gestionnaire de mots de passe, jamais sur le serveur ni dans
le dépôt. Plus de codes, ou téléphone changé : relancez la commande avec `--reset`
(l'ancien téléphone et les anciens codes cessent de fonctionner).

**Débloquer après trop d'essais** : attendre 15 minutes, ou sur le serveur
`docker compose exec web python manage.py axes_reset` (tout débloquer) ou
`axes_reset_username <votre-identifiant>`. Après plusieurs codes faux d'affilée, la saisie
du code est aussi ralentie quelques secondes : attendez puis réessayez.

## Tests and quality

```bash
docker compose up -d db-test  # tests run on a separate, ephemeral PostgreSQL (port 5433)
uv run pytest
uv run ruff check . && uv run ruff format .
uv run mypy .
```

`pytest` and `mypy` use `config/settings_test.py`, which provides default values: no `.env` needed.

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
| ScreenScraper client (cover art) | ⬜ Planned |
| Public review pages | ⬜ Planned |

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
