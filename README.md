# 🎮 Undervolt Review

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
| Backend | Django 6 (Python, managed with [uv](https://docs.astral.sh/uv/)) |
| Database | PostgreSQL |
| Front end | HTMX + Tailwind CSS v4 (standalone binary, no Node) |
| Packaging | Docker + Docker Compose, gunicorn |
| Quality | pytest, ruff, mypy (strict on defs) |

The visual identity is described in [DESIGN.md](DESIGN.md).

## Architecture

Business code lives in `modules/`. Each module exposes its public API in
`services.py`.

| Module | Role |
|--------|------|
| `games` | Games (title, platform, cover art) |
| `reviews` | Reviews (game, score out of 10, text, date) and the home page |
| `stats` | Statistics (review count, average score), loaded by HTMX |
| `catalog` | ScreenScraper client to fetch cover art (empty for now) |

Rules:
- Logic goes in `services.py`. Views stay thin: call a service, then render.
- A module never reads another module's models: it goes through that module's services.
- Services take keyword-only arguments and validate with `full_clean()` before saving.
- Every function has a one-line docstring, and the code is fully typed.

## Run with Docker

```bash
cp .env.example .env          # then change SECRET_KEY
docker compose up --build
docker compose exec web python manage.py createsuperuser
```

- Site: http://localhost:8000
- Admin (games and reviews): http://localhost:8000/admin/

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
uv run manage.py tailwind runserver   # runserver + live Tailwind rebuild
```

On first run, django-tailwind-cli downloads the Tailwind binary into `.django_tailwind_cli/`.

## Tests and quality

```bash
docker compose up -d db       # tests run on PostgreSQL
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
| ScreenScraper client (cover art) | ⬜ Planned |
| Public review pages | ⬜ Planned |

## Log

### 2026-12
- Project renamed to Undervolt Review.
- Added the modular monolith skeleton (`games`, `reviews`, `stats`, `catalog`), Docker Compose setup and CI-ready quality tooling.
