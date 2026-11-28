#!/usr/bin/env bash
# Runs ON the server (CI copies it there). Usage: deploy.sh <image-tag>
#
# Pull -> migrate -> start -> health check -> keep, or roll back to the
# previous tag. Rollback restores the previous images, not the database, so
# migrations must be backward compatible (expand now, contract in a later
# release): the old code must still run on the new schema.
set -euo pipefail

TAG="${1:?usage: deploy.sh <image-tag>}"
APP_DIR="${APP_DIR:-$HOME/app}"
cd "$APP_DIR"

: "${API_IMAGE_REPO:?set API_IMAGE_REPO, e.g. ghcr.io/owner/event-ticketing-api}"
: "${WEB_IMAGE_REPO:?set WEB_IMAGE_REPO, e.g. ghcr.io/owner/event-ticketing-web}"
export COMPOSE_FILE="${COMPOSE_FILE:-compose.prod.yaml:compose.prod.redis.yaml}"

PREVIOUS="$(cat .deployed_tag 2>/dev/null || true)"

use_tag() {
  export API_IMAGE="$API_IMAGE_REPO:$1" WEB_IMAGE="$WEB_IMAGE_REPO:$1"
}

healthy() {
  # Readiness from inside the API container: Postgres and Redis reachable.
  for _ in $(seq 1 "${HEALTH_RETRIES:-30}"); do
    if docker compose exec -T api python -c \
        "import urllib.request; urllib.request.urlopen('http://localhost:8000/health/ready', timeout=3)" \
        >/dev/null 2>&1; then
      return 0
    fi
    sleep "${HEALTH_INTERVAL:-2}"
  done
  return 1
}

echo "Deploying $TAG (previous: ${PREVIOUS:-none})"
use_tag "$TAG"
docker compose pull api celery_worker celery_beat caddy
docker compose run --rm api alembic upgrade head
docker compose up -d --remove-orphans

if healthy; then
  echo "$TAG" > .deployed_tag
  docker image prune -f >/dev/null
  echo "Deployed $TAG"
  exit 0
fi

echo "Health check failed for $TAG" >&2
if [ -n "$PREVIOUS" ]; then
  echo "Rolling back to $PREVIOUS" >&2
  use_tag "$PREVIOUS"
  docker compose up -d --remove-orphans
  healthy && echo "Rolled back to $PREVIOUS" >&2 || echo "Rollback is unhealthy too: investigate now" >&2
fi
exit 1
