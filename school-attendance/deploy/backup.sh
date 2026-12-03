#!/bin/sh
# Runs inside the "backup" container: once a night, at BACKUP_HOUR (school time), saves
# the whole database to /backups/school-YYYY-MM-DD.sql.gz and deletes copies older than
# BACKUP_KEEP_DAYS. Also makes one copy straight away when the container starts, so a
# fresh server has a backup from day one.
set -eu

KEEP="${BACKUP_KEEP_DAYS:-14}"
HOUR="${BACKUP_HOUR:-2}"

backup() {
  name="/backups/school-$(date +%Y-%m-%d).sql.gz"
  tmp="$name.part"
  # --clean lets restore.sh replace everything that is there; a half-written file is
  # never left under the real name.
  if pg_dump --clean --if-exists --no-owner | gzip > "$tmp"; then
    mv "$tmp" "$name"
    echo "$(date '+%F %T') backup saved: $name ($(du -h "$name" | cut -f1))"
  else
    rm -f "$tmp"
    echo "$(date '+%F %T') BACKUP FAILED" >&2
  fi
  find /backups -name 'school-*.sql.gz' -mtime +"$KEEP" -delete
}

mkdir -p /backups
backup
while true; do
  # Sleep until the next BACKUP_HOUR:00.
  now=$(date +%s)
  next=$(date -d "$(date +%F) $HOUR:00" +%s)
  [ "$next" -le "$now" ] && next=$((next + 86400))
  sleep $((next - now))
  backup
done
