"""Réglages des tests : valeurs par défaut pour lancer `pytest` sans .env.

La base reste PostgreSQL (celle de `docker compose up -d db`) ; DATABASE_URL la surcharge si
elle est définie.
"""

import os

os.environ.setdefault("SECRET_KEY", "tests-only-not-a-secret")
os.environ.setdefault("DATABASE_URL", "postgres://undervolt:undervolt@localhost:5432/undervolt")

from config.settings import *  # noqa: E402, F403

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
# WhiteNoise sert les fichiers collectés (staticfiles/), inutile et absent en test.
MIDDLEWARE = [m for m in MIDDLEWARE if not m.startswith("whitenoise.")]  # noqa: F405
