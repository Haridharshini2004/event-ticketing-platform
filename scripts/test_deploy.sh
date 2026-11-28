#!/usr/bin/env bash
# Tests scripts/deploy.sh against a stub `docker` that records every call and
# reports the API healthy unless the image tag contains "broken".
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/bin" "$WORK/app"
cat > "$WORK/bin/docker" <<'STUB'
#!/usr/bin/env bash
echo "API_IMAGE=$API_IMAGE docker $*" >> "$CALLS"
if [ "$1 $2" = "compose exec" ] && [[ "$API_IMAGE" == *broken* ]]; then exit 1; fi
exit 0
STUB
chmod +x "$WORK/bin/docker"
export PATH="$WORK/bin:$PATH" CALLS="$WORK/calls" APP_DIR="$WORK/app"
export API_IMAGE_REPO=registry/api WEB_IMAGE_REPO=registry/web HEALTH_RETRIES=2 HEALTH_INTERVAL=0
fail() { echo "FAIL: $*" >&2; exit 1; }

# 1. A healthy release is recorded, after migrating before starting.
"$ROOT/scripts/deploy.sh" v1 > /dev/null
[ "$(cat "$WORK/app/.deployed_tag")" = v1 ] || fail "v1 not recorded"
grep -n "alembic upgrade head" "$CALLS" | head -1 | grep -q . || fail "no migration"
[ "$(grep -n 'run --rm api alembic' "$CALLS" | cut -d: -f1)" -lt "$(grep -n 'up -d' "$CALLS" | head -1 | cut -d: -f1)" ] \
  || fail "migration must run before the new version starts"

# 2. An unhealthy release fails the deploy and rolls back to v1.
: > "$CALLS"
if "$ROOT/scripts/deploy.sh" v2-broken > /dev/null 2>&1; then fail "broken release reported success"; fi
[ "$(cat "$WORK/app/.deployed_tag")" = v1 ] || fail "tag changed despite failure"
tail -n 3 "$CALLS" | grep -q "API_IMAGE=registry/api:v1 docker compose up -d" || fail "did not roll back to v1"

# 3. Then a fixed release goes out normally.
"$ROOT/scripts/deploy.sh" v3 > /dev/null
[ "$(cat "$WORK/app/.deployed_tag")" = v3 ] || fail "v3 not recorded"
echo "deploy.sh: all 3 scenarios pass (deploy, auto-rollback, recover)"
