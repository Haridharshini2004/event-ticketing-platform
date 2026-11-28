#!/bin/sh
# Usage: loadtests/run.sh [db_lock|redis_atomic]
set -e
export STOCK_STRATEGY="${1:-db_lock}"
dc="docker compose -f compose.yaml -f compose.loadtest.yaml"
$dc up -d --wait db redis
# Recreate so a run never reuses processes with old code or settings.
$dc up -d --force-recreate api celery_worker celery_beat
$dc exec -T api alembic upgrade head
until $dc exec -T api python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/docs')" 2>/dev/null; do sleep 1; done
$dc exec -T api python -m loadtests.seed
echo "=== STOCK_STRATEGY=$STOCK_STRATEGY ==="
$dc run --rm locust
$dc exec -T api python -m loadtests.verify
