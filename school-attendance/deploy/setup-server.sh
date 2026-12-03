#!/bin/sh
# First-time setup of a fresh Ubuntu server (22.04 or 24.04), run as root:
#   sh deploy/setup-server.sh
# Installs Docker, opens only the ports the portal needs, and writes a .env with
# random secrets if there is none yet. Safe to run again.
set -eu

if ! command -v docker >/dev/null 2>&1; then
  echo "Installing Docker..."
  curl -fsSL https://get.docker.com | sh
fi

if command -v ufw >/dev/null 2>&1; then
  echo "Opening ports 22 (SSH), 80 and 443 (the portal)..."
  ufw allow OpenSSH >/dev/null
  ufw allow 80/tcp >/dev/null
  ufw allow 443/tcp >/dev/null
  ufw allow 443/udp >/dev/null
  ufw --force enable >/dev/null
fi

cd "$(dirname "$0")/.."
if [ ! -f .env ]; then
  cp .env.example .env
  secret=$(head -c 48 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 64)
  dbpass=$(head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 32)
  sed -i "s|^SECRET_KEY=.*|SECRET_KEY=$secret|; s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$dbpass|" .env
  chmod 600 .env
  echo "Wrote .env with new random secrets. Now set DOMAIN, SCHOOL_NAME and PORTAL_URL in it."
else
  echo ".env already exists; left as it is."
fi
mkdir -p backups
echo "Done. Next: edit .env, then run: docker compose up -d --build"
