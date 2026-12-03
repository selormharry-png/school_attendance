#!/bin/sh
# Runs on the server for each GitHub Actions deploy (as root, through AWS SSM):
#   sh release.sh <bucket> <commit sha> <backend image> <region>
# Fetches the release files, points docker compose at the new backend image, restarts
# what changed and waits until the backend reports healthy. .env and backups/ are
# never touched.
set -eu

BUCKET="$1"
SHA="$2"
IMAGE="$3"
REGION="$4"
APP_DIR=/srv/school

export PATH="$PATH:/snap/bin"
mkdir -p "$APP_DIR"
cd "$APP_DIR"

echo "==> Fetching release $SHA"
aws s3 cp --region "$REGION" --recursive --only-show-errors "s3://$BUCKET/releases/$SHA/" .

if [ ! -f .env ]; then
  sh deploy/setup-server.sh
  echo "First deploy: .env was just created with new secrets."
  echo "Open a shell (aws ssm start-session), set DOMAIN, PORTAL_URL and SCHOOL_NAME in $APP_DIR/.env,"
  echo "then re-run the deploy."
  exit 1
fi

echo "==> Using image $IMAGE"
if grep -q '^BACKEND_IMAGE=' .env; then
  sed -i "s|^BACKEND_IMAGE=.*|BACKEND_IMAGE=$IMAGE|" .env
else
  printf '\nBACKEND_IMAGE=%s\n' "$IMAGE" >> .env
fi

echo "==> Pulling images"
aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "${IMAGE%%/*}"
docker compose pull --quiet

echo "==> Starting"
docker compose up -d --no-build --remove-orphans

echo "==> Waiting for the backend to be healthy (database migrations run first)"
i=0
while :; do
  status=$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose ps -q backend)" 2>/dev/null || echo starting)
  [ "$status" = healthy ] && break
  i=$((i + 1))
  if [ "$i" -ge 36 ]; then
    echo "Backend not healthy after 3 minutes (status: $status). Last log lines:"
    docker compose logs --tail 80 backend
    exit 1
  fi
  sleep 5
done

docker image prune -f > /dev/null
docker compose ps
echo "==> Deployed $SHA"
