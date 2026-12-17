# Undervolt Review

Site de reviews de jeux vidéo. Django 6, PostgreSQL, HTMX et Tailwind CSS. La charte graphique est décrite dans [DESIGN.md](DESIGN.md).

## Prérequis

- [uv](https://docs.astral.sh/uv/)
- Docker avec Docker Compose

## Lancer avec Docker

```bash
cp .env.example .env          # puis changer SECRET_KEY
docker compose up --build
docker compose exec web python manage.py createsuperuser
```

- Site : http://localhost:8000
- Admin (jeux et reviews) : http://localhost:8000/admin/

Le conteneur `web` applique les migrations au démarrage puis lance gunicorn.

## Développement local

La base PostgreSQL tourne dans Docker, Django tourne sur la machine :

```bash
cp .env.example .env
docker compose up -d db
uv sync
set -a && source .env && set +a   # charge les variables dans le shell
uv run manage.py migrate
uv run manage.py createsuperuser
uv run manage.py tailwind runserver   # runserver + recompilation Tailwind en continu
```

Au premier lancement, django-tailwind-cli télécharge le binaire Tailwind dans `.django_tailwind_cli/` (pas besoin de Node).

## Tests et qualité

```bash
docker compose up -d db   # les tests tournent sur PostgreSQL
uv run pytest
uv run ruff check .
uv run ruff format .
uv run mypy .
```

`pytest` et `mypy` utilisent `config/settings_test.py`, qui fournit des valeurs par défaut : pas besoin de charger `.env`.

## Architecture

Monolithe modulaire. Le code métier vit dans `modules/` :

| Module    | Rôle                                                        |
|-----------|-------------------------------------------------------------|
| `games`   | Jeux (titre, plateforme, jaquette)                          |
| `reviews` | Reviews (jeu, note sur 10, texte, date) et page d'accueil   |
| `catalog` | Client ScreenScraper (vide pour l'instant)                  |
| `stats`   | Statistiques (nombre de reviews, note moyenne)              |

Règles :

- La logique va dans `services.py`. Les vues restent minces : elles appellent un service et rendent un template.
- Un module ne lit jamais les `models` d'un autre module : il passe par ses `services`.
- Le code est typé et vérifié par mypy.
