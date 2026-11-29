# Runbook

What to do when something goes wrong, and how routine operations are done.
Every alert in `docker/monitoring/alerts.yml` links to a section here.

## Service level objectives

| SLO | Target | Measured by |
|---|---|---|
| Availability | 99.5% of requests succeed (non-5xx), per 30 days (~3.6 h of errors budget) | `http_requests_total` |
| Booking latency | 95% of reservation requests under 1 s | `http_request_duration_seconds` (route `/reservations`) |
| Correctness | Zero oversold tickets, zero double charges, ledger always balanced | Tests, `loadtests/verify.py`, audit log |

Correctness is not traded for availability: when in doubt, the system
returns an error (503) rather than risk selling a seat twice.

When the error budget is spent, pause feature releases and fix reliability first.

## Where to look

| What | Where |
|---|---|
| Dashboards | Grafana → *TicketFlow: API and business* (`ssh -L 3001:localhost:3001 <host>`, then http://localhost:3001) |
| Firing alerts | Prometheus → Alerts (`ssh -L 9090:localhost:9090 <host>`) |
| Errors with stack traces | Sentry (search by tag `request_id`) |
| Logs for one request | `docker compose logs api celery_worker \| grep <request_id>`; the id is in the `X-Request-ID` response header |
| One request end to end | Jaeger (`ssh -L 16686:localhost:16686 <host>`): search by service, or paste a `trace_id` from a log line |
| Which server answered | `X-Served-By` response header (stripped by the public Caddy; visible on internal calls) |
| Who did what | `GET /api/v1/admin/audit?action=<prefix>.` (admin), or the `audit_events` table |
| Readiness | `docker compose exec api python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/health/ready').read())"` |

## Alerts

### API down
`up{job="api"} == 0` for 1 minute.

1. `docker compose ps`: is `api` running or restarting?
2. `docker compose logs --tail 100 api`: crash on boot? A settings error says
   exactly which variable is wrong (e.g. "Unsafe production settings: ...").
3. Bad release? Roll back (see *Rollback* below).
4. Host out of disk or memory: `df -h`, `free -m`, `docker system df`.

### High error rate
More than 1% of requests return 5xx for 5 minutes.

1. Grafana *Responses by status* and *Requests by route*: one route or all?
2. Sentry: the new or spiking issue has the stack trace and request ids.
3. All routes → usually a dependency: check `/health/ready` (Postgres, Redis).
4. Started with a deploy → roll back first, investigate after.

### Slow bookings
p95 booking latency above 1 s for 5 minutes.

1. A popular event on sale? Expected contention on one ticket type's row lock.
   Mark the event `high_demand` (waiting queue meters admission) and/or set
   `STOCK_STRATEGY=redis_atomic`, then restart the API.
2. Postgres: `SELECT * FROM pg_stat_activity WHERE state <> 'idle'`. Look for
   long transactions holding locks.
3. Connection pool exhaustion shows as timeouts in logs: check
   `DB_POOL_SIZE × workers` against Postgres `max_connections`.

### Redis degraded
Components are falling back because Redis calls fail.

The app keeps working by design (pages read from Postgres, bookings use row
locks, idempotent writes return 503). To restore full service:

1. `docker compose ps redis` / ElastiCache console; `redis-cli ping`.
2. Memory: `redis-cli info memory`. Stock counters have no TTL and must not be
   evicted (the default `volatile-lru` policy only evicts keys with a TTL).
3. After recovery, the reconciliation task re-syncs stock counters within 30 s.

### Refund spike
More than 20 refunds in 15 minutes.

1. An organizer cancelled an event? `GET /api/v1/admin/audit?action=event.cancelled`.
   Then it's expected.
2. Otherwise: holds expiring during checkout get refunded automatically. Check
   `payments_total{outcome="refunded"}` by provider, and for slow checkout or
   Razorpay latency.
3. Suspected abuse: audit log `booking.refunded` grouped by `actor_id`.

### Credential stuffing
More than 100 failed logins in 5 minutes.

Per-account lockout and per-IP limits are already slowing it down.

1. `GET /api/v1/admin/audit?action=auth.login_failed`: one IP or many? Many
   accounts, or one?
2. One IP: block it at the edge (security group / Caddy).
3. Many IPs, many accounts: consider a WAF/CAPTCHA, and watch for successful
   logins from the same IPs (`auth.login` with matching `ip_address`).

### Stolen session token
A retired refresh token was presented after the reuse interval, and its session was revoked.

1. Audit log `auth.refresh_token_reuse` → `actor_id` is the affected user.
2. Look at that user's recent `auth.login` IPs and user agents.
3. Contact the user; advise a password change (it signs out every device).
4. Several users at once → look for an XSS or a leaked log; rotate `SECRET_KEY`
   (see below) to invalidate every access token.

### Circuit open
A partner (Razorpay, or one organizer's webhook host) failed 5 times quickly,
so calls to it are failing fast for 30-60 s; one trial call then decides
whether to close the circuit.

1. Which circuit? The alert label: `razorpay` or `webhook:<host>`.
2. Razorpay: check their status page. Checkout returns "temporarily
   unavailable"; captured payments still arrive by webhook and are
   retried by Razorpay. Nothing to clean up afterwards.
3. Webhook host: their endpoint is down. Deliveries wait without using up
   attempts. Tell the organizer if it persists.

### Overloaded
Requests are being refused fast (503) because of lock timeouts, an
exhausted connection pool, or too many in-flight requests.

1. `overload_rejections_total` by `reason`:
   `db_lock_timeout` → a hot ticket type (see *Slow bookings*);
   `db_pool` → raise `DB_POOL_SIZE` only if Postgres `max_connections` allows,
   otherwise add PgBouncer; `in_flight` → add API instances.
2. Shedding is the system protecting itself: users get "please retry", not
   a hang. Scale out rather than raise the limits.

## Routine operations

### Deploy
Merging to `main` runs CI, then the *Deploy* workflow: images tagged with the
commit SHA are pushed to GHCR, then `scripts/deploy.sh` on the server pulls
them, runs migrations, starts the new version, and checks readiness. A failed
check rolls back automatically.

Manual deploy of a specific version: *Actions → Deploy → Run workflow*, with
the commit SHA as the tag.

### Rollback
*Actions → Deploy → Run workflow* with the previous good SHA, or on the server:
`API_IMAGE_REPO=... WEB_IMAGE_REPO=... ~/app/scripts/deploy.sh <previous-sha>`.

Rollback restores code, not data. Migrations are written expand/contract so the
previous release still runs on the new schema: add columns nullable or with
defaults, and drop columns only in a later release once no code reads them.

### Restore the database
RDS keeps automated backups (retention set in Terraform). Restore to a point in
time as a **new** instance, verify it, then point `DB_HOST` at it and restart.
Never restore over the live instance.

### Rotate secrets

| Secret | How | Effect |
|---|---|---|
| `SECRET_KEY` | New value in `.env.prod`, restart | All access tokens and QR passes become invalid; refresh cookies still work, so users stay signed in |
| Razorpay keys | Generate in the dashboard, update `.env.prod`, restart, revoke the old key | None for users |
| Razorpay webhook secret | Update in the dashboard and `.env.prod` together | Webhooks in flight during the switch are retried by Razorpay |
| Database password | RDS modify, then `.env.prod`, restart | Brief connection errors during restart |

Note: rotating `SECRET_KEY` also invalidates printed or emailed QR passes,
since they are signed with it. Plan it away from event days.

### Make someone an admin
`docker compose exec api python -m scripts.make_superuser person@example.com`
(recorded in the audit log as `admin.superuser_granted`).

### Load test before a big on-sale
`loadtests/run.sh redis_atomic` on a staging copy, never on production.
