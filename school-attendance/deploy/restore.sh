#!/bin/sh
# Puts a backup back, replacing everything now in the database.
#   ./deploy/restore.sh backups/school-2026-10-16.sql.gz
# Run on the server, in the project folder. The portal is stopped while it runs.
set -eu

file="${1:-}"
if [ -z "$file" ] || [ ! -f "$file" ]; then
  echo "Usage: $0 backups/school-YYYY-MM-DD.sql.gz" >&2
  echo "Backups on this server:" >&2
  ls -1 backups/school-*.sql.gz 2>/dev/null >&2 || echo "  (none)" >&2
  exit 1
fi

printf "This replaces ALL data in the portal with the backup %s. Type yes to go on: " "$file"
read -r answer
[ "$answer" = "yes" ] || { echo "Nothing was changed."; exit 1; }

docker compose stop backend
gunzip -c "$file" | docker compose exec -T db psql --quiet -v ON_ERROR_STOP=1 -U school -d school
docker compose start backend
echo "Restored from $file."
