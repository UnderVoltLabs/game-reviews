FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /uvx /usr/local/bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /app

# Dependencies first (layer cached as long as uv.lock does not change)
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY . .

# Tailwind CSS + static files. Dummy variables scoped to this build step only.
RUN SECRET_KEY=build-only DATABASE_URL=sqlite:///:memory: \
    sh -c "python manage.py tailwind build && python manage.py collectstatic --noinput"

RUN useradd --create-home --uid 1000 app \
    && mkdir -p /app/media /app/var/cache \
    && chown -R app:app /app/media /app/var
USER app

EXPOSE 8000
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--timeout", "180", "--access-logfile", "-"]
