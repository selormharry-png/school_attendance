#!/usr/bin/env bash
# End-to-end check: starts the real server on a temporary SQLite database with demo data,
# then runs the phone's offline queue and API client against it (offline, reconnect,
# lost replies, refused ticks, expired sign-in). Nothing is left behind.
#
# Needs: the backend dependencies installed (pip install -r backend/requirements-dev.txt)
# and the mobile dependencies installed (cd mobile && npm install).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="${PYTHON:-python3}"
PORT="${PORT:-8765}"
WORK="$(mktemp -d)"
cleanup() {
  if [ -n "${SERVER_PID:-}" ]; then
    # On Windows (Git Bash) the venv python is a launcher with the server as its child,
    # so kill the whole Windows process tree; elsewhere a plain kill is enough.
    if [ -r "/proc/$SERVER_PID/winpid" ]; then
      taskkill //F //T //PID "$(cat "/proc/$SERVER_PID/winpid")" >/dev/null 2>&1 || true
    else
      kill "$SERVER_PID" 2>/dev/null || true
    fi
    wait "$SERVER_PID" 2>/dev/null || true
  fi
  rm -rf "$WORK"
}
trap cleanup EXIT

# On Windows (Git Bash) Python cannot open /tmp/... paths, so hand it the Windows form.
DB_DIR="$WORK"
command -v cygpath >/dev/null 2>&1 && DB_DIR="$(cygpath -m "$WORK")"
export DATABASE_URL="sqlite:///$DB_DIR/e2e.db"
SECRET_KEY="e2e-$(head -c 24 /dev/urandom | base64 | tr -dc 'a-zA-Z0-9')"
export SECRET_KEY
export COOKIE_SECURE=false

cd "$ROOT/backend"
"$PYTHON" -m alembic upgrade head >/dev/null 2>&1
"$PYTHON" -m app.cli seed-demo > "$WORK/demo.txt" 2>/dev/null
TEACHER_PASSWORD="$(awk '/teacher@example.com/ {print $2}' "$WORK/demo.txt")"

"$PYTHON" -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT" >"$WORK/server.log" 2>&1 &
SERVER_PID=$!
for _ in $(seq 1 50); do
  curl -fs "http://127.0.0.1:$PORT/health" >/dev/null 2>&1 && break
  sleep 0.2
done
curl -fs "http://127.0.0.1:$PORT/health" >/dev/null || { echo "Server did not start:"; cat "$WORK/server.log"; exit 1; }

cd "$ROOT/mobile"
E2E_API_URL="http://127.0.0.1:$PORT" \
E2E_TEACHER_EMAIL="teacher@example.com" \
E2E_TEACHER_PASSWORD="$TEACHER_PASSWORD" \
  npx vitest run
