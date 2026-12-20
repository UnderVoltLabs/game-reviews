#!/bin/sh
# Back up the production database and media next to each other, keeping the last KEEP days.
# Run from the project directory, e.g. from cron:
#   30 3 * * * cd /opt/undervolt && sh deploy/backup.sh >> /var/log/undervolt-backup.log 2>&1
# Also exports the development stack, to move its data to production (deploy/README.md):
#   COMPOSE_FILE=compose.yaml BACKUP_DIR=./export sh deploy/backup.sh
# No pipes: a failing pg_dump or tar fails the script instead of leaving an empty archive, and a
# partial file is never renamed into the rotation.
set -eu

BACKUP_DIR="${BACKUP_DIR:-/var/backups/undervolt}"
KEEP="${KEEP:-14}"
COMPOSE_FILE="${COMPOSE_FILE:-compose.prod.yaml}"
STAMP="$(date +%Y-%m-%d_%H%M)"

umask 077
mkdir -p "$BACKUP_DIR"
db_file="$BACKUP_DIR/db_$STAMP.dump"
media_file="$BACKUP_DIR/media_$STAMP.tar.gz"
trap 'rm -f "$db_file.partial" "$media_file.partial"' EXIT

# Custom-format dump (compressed); restore with pg_restore --clean --if-exists (deploy/README.md).
docker compose -f "$COMPOSE_FILE" exec -T db \
  sh -c 'pg_dump -Fc --no-owner -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > "$db_file.partial"
[ -s "$db_file.partial" ] || { echo "Empty database dump" >&2; exit 1; }
mv "$db_file.partial" "$db_file"

docker compose -f "$COMPOSE_FILE" exec -T web tar -czf - -C /app/media . > "$media_file.partial"
[ -s "$media_file.partial" ] || { echo "Empty media archive" >&2; exit 1; }
mv "$media_file.partial" "$media_file"

find "$BACKUP_DIR" -type f \( -name 'db_*.dump' -o -name 'media_*.tar.gz' \) -mtime +"$KEEP" -delete
echo "Backup written to $BACKUP_DIR ($STAMP)"
