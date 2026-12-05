# Architecture

How the system works, why it is built this way, what happens when parts of
it fail, and how it would scale. Every claim here is backed by code and, where
it matters, a test (named in brackets).

## 1. Requirements

**Functional:** organizers create events and ticket types; buyers browse,
hold seats, pay, and receive a QR entry pass; organizers see sales and check
people in at the door; organizers get paid out; organizers' systems receive
booking webhooks.

**Non-functional, in priority order:**

1. **Never oversell** a ticket type, under any concurrency.
2. **Never charge twice** for one booking, under retries, double clicks, or a
   browser and a webhook confirming the same payment.
3. **Money is always accounted for:** every payment is in a balanced ledger;
   money taken that can't become tickets is refunded.
4. **Survive flash sales:** thousands of buyers arriving at once for a few
   hundred seats.
5. **Degrade, don't fail:** losing Redis should slow the site down, not take
   it offline.

Correctness wins over latency everywhere they conflict.

## 2. System overview

```mermaid
flowchart LR
    B[Browser<br/>React SPA] -->|HTTPS| C[Caddy<br/>TLS, static files, CSP]
    C -->|/api| A[FastAPI<br/>N uvicorn workers]
    A --> P[(PostgreSQL<br/>source of truth)]
    A --> R[(Redis<br/>cache, counters,<br/>queue, idempotency,<br/>rate limits)]
    A -->|orders, captures,<br/>refunds| RZ[Razorpay]
    RZ -->|signed webhook| C
    A -->|presigned URLs| S3[(S3<br/>event images)]
    W[Celery worker] --> P
    W -->|signed POST| O[Organizer webhook<br/>endpoints]
    BT[Celery beat] -->|schedules| W
    R ---|broker| W
```

| Component | Role | Why this choice |
|---|---|---|
| Caddy | TLS (auto Let's Encrypt), serves the SPA, proxies `/api`, security headers | One process, automatic certificates, one origin so no CORS |
| FastAPI | Stateless API; JWT auth, so any worker or instance can serve any request | Typed request validation, OpenAPI docs for free |
| PostgreSQL | Source of truth: users, events, stock, reservations, payments, ledger | Row locks and transactions are what make the guarantees hold |
| Redis | Everything that is fast, shared and allowed to be lost | Atomic Lua scripts; sorted sets for the queue |
| Celery + beat | Webhook delivery, queue admission, releasing expired holds, stock reconciliation | Retries with backoff, off the request path |

## 3. Data model

```mermaid
erDiagram
    USER ||--o{ EVENT : organizes
    EVENT ||--o{ TICKET_TYPE : has
    TICKET_TYPE ||--o{ RESERVATION : "held by"
    USER ||--o{ RESERVATION : makes
    RESERVATION ||--o{ TICKET : contains
    RESERVATION ||--o| TRANSACTION : "paid by"
    RESERVATION ||--o{ PAYMENT_ORDER : "Razorpay orders"
    TRANSACTION ||--|{ LEDGER_ENTRY : "debit + credit"
    LEDGER_ACCOUNT ||--o{ LEDGER_ENTRY : ""
    EVENT ||--o{ WEBHOOK_DELIVERY : ""
```

- `ticket_types.remaining_tickets` is the authoritative stock count.
- A reservation is `confirmed` (seats held for 15 minutes), then `completed`
  (paid) or `canceled` (hold expired, seats returned).
- `payment_orders` tracks each Razorpay order: `created → paid | refunded`.
- Ledger entries are append-only and always written in balanced pairs.

## 4. Key flows

### 4.1 Reserving seats

```mermaid
sequenceDiagram
    participant U as Buyer
    participant A as API
    participant R as Redis
    participant P as Postgres
    U->>A: POST /events/{id}/reservations<br/>Idempotency-Key: k
    A->>R: rate limit (30/min per user)
    A->>R: SET idem:{user}:{path}:k NX (claim)
    alt key already completed
        A-->>U: replay stored response
    end
    opt high-demand event
        A->>R: consume queue admission (one per user)
    end
    A->>P: BEGIN; INSERT reservation
    alt STOCK_STRATEGY = db_lock
        A->>P: SELECT ... FOR NO KEY UPDATE (ticket type)
        A->>P: check remaining, INSERT tickets, UPDATE remaining
    else STOCK_STRATEGY = redis_atomic
        A->>R: Lua: if stock >= n then DECRBY
        A->>P: INSERT tickets; UPDATE ... WHERE remaining >= n
    end
    A->>P: COMMIT
    A->>R: bump cache version; store response under k
    A-->>U: reservation (expires in 15 min)
```

### 4.2 Paying with Razorpay

```mermaid
sequenceDiagram
    participant U as Browser
    participant A as API
    participant RZ as Razorpay
    U->>A: POST .../razorpay/order
    A->>A: lock reservation, price it on the server
    A->>RZ: create order (amount in paise)
    A-->>U: order_id, amount, key_id
    U->>RZ: Checkout (card details never reach us)
    RZ-->>U: payment_id + signature
    par browser path
        U->>A: POST .../razorpay/verify
        A->>A: verify HMAC(order|payment, key_secret)
        A->>RZ: fetch payment (capture if only authorized)
        A->>A: settle(order, payment)
    and server path (browser may have closed)
        RZ->>A: webhook payment.captured, HMAC(body)
        A->>A: settle(order, payment)
    end
```

`settle` locks the **order row, then the reservation row**, in that order on
every path, so the browser and the webhook can't deadlock, and only one of them
fulfils. If the payment can't become tickets (hold expired, already paid,
price changed), it is **refunded**, never kept.
[test_verify_and_webhook_racing_fulfil_once,
test_payment_after_expiry_is_refunded_not_kept]

### 4.3 Entry at the door

The QR code holds `TKT1.<reservation id>.<HMAC>`. The organizer's scanner
posts it to `/events/{id}/checkin`: the signature is checked (forged codes
are rejected without a database read), then the reservation row is locked
and `checked_in_at` is set once. Two gates scanning the same pass at the
same moment admit it once. [test_two_gates_scanning_the_same_pass_admit_it_once]

### 4.4 Cancellations and refunds

A buyer cancels a hold any time (seats return to sale) or a paid booking for a
full refund until 24 hours before the event, unless it was already scanned
in. An organizer can cancel the whole event: sales stop immediately, the event
leaves the public list, and a Celery task refunds every booking one per
transaction, so a crash part-way loses nothing and a rerun continues. A beat
sweep finishes any run whose task was lost.

The gateway refund happens inside the same database transaction that records
it, under the reservation row lock shared with payment and check-in. So a
booking can't be refunded twice, or refunded while it's being scanned in, and
a failed gateway call records nothing. In the ledger, a refund before payout
reverses clearing → customer. After a payout, it claws back from the
organizer and the platform fee account in the original proportions. Payouts
re-check each transaction under their lock, so a refunded sale is never paid
out. [tests/test_cancellation.py]

### 4.5 Background work (Celery beat)

| Every | Task | Why |
|---|---|---|
| 5 s | Admit the next 50 users from each waiting queue | Smooths flash-sale spikes into a rate the DB handles |
| 30 s | Reconcile Redis stock counters with Postgres | Corrects drift (e.g. a counter decremented just before Redis failed) |
| 60 s | Release expired holds back to stock | Seats held by people who never paid return to sale |
| 60 s | Sweep pending webhooks | Re-enqueues deliveries a crashed worker dropped |
| 120 s | Finish event cancellations | Refunds bookings of cancelled events whose task was lost |

## 5. Correctness guarantees

| Guarantee | Mechanism | Backstop |
|---|---|---|
| No overselling | `db_lock`: row lock on the ticket type. `redis_atomic`: Lua check-and-decrement | `UPDATE ... WHERE remaining_tickets >= n` in the same transaction |
| No double booking from retries | `Idempotency-Key`, scoped per user and endpoint, replays the first response | — |
| No double charge | Reservation row lock; status check inside the lock | Razorpay: order row lock; extra captured payments are refunded |
| Price can't be tampered with | Server computes `price × quantity`; client amount must match | Razorpay order amount set by the server |
| Ledger balances | Debit and credit written in the purchase's own transaction | Payouts are idempotent per transaction |
| Webhooks not lost | Delivery row written in the booking transaction (outbox) | Sweeper re-enqueues; receivers dedupe on `X-Delivery-ID` |
| Cache never serves pre-write data after a write | Versioned keys: a write bumps the version after commit | TTL 300 s |

Proven under load: 500 concurrent buyers for 50 seats, both strategies, zero
oversells, one payment per ticket, balanced ledger
([loadtests/](../loadtests/)).

## 6. Security model

**Authentication**
- Passwords: bcrypt. The policy follows NIST 800-63B: at least 8 characters,
  common and leaked-style passwords rejected, no username or email inside, a
  72-byte cap (bcrypt silently ignores anything longer), and passphrases
  encouraged rather than "one symbol, one digit" rules.
- **Web sessions use two tokens.** A short-lived JWT access token lives only in
  JavaScript memory, never in `localStorage`, so an injected script can't lift a
  stored credential. A refresh token sits in an **httpOnly, SameSite=Strict
  cookie scoped to `/api/v1/auth`**, which JavaScript can't read and other
  sites can't make the browser send. On page load the app restores the session
  from the cookie, and on a 401 it refreshes once and retries.
- **Refresh tokens rotate, with reuse detection.** Every refresh issues a new
  token and retires the old one. Presenting a retired token means it was
  copied, so the whole session family is revoked: a stolen refresh token
  works at most until the real user's next refresh. Two tabs refreshing at the
  same moment is not theft: a 10-second grace window tells the late tab to
  retry, and the Web Locks API serializes refreshes across tabs.
  [test_refresh_rotates_and_reuse_revokes_the_whole_session,
  test_concurrent_refresh_from_two_tabs_is_not_treated_as_theft]
- Tokens are stored only as SHA-256 hashes, so a database leak doesn't expose
  live sessions or reset links.
- Users see each signed-in device and can sign one out or all of them. "Sign out
  everywhere", password changes and password resets also bump
  `token_version`, which kills outstanding access tokens immediately.
- **Password reset:** the same response whether or not the email exists (no
  account enumeration), 256-bit single-use tokens that expire in 30 minutes,
  a new request voids older links, a successful reset signs out every device,
  and requests are rate limited per IP and, silently, per email (no email
  bombing).
- Cookie endpoints also require an `X-Requested-With` header: defence in
  depth against CSRF on top of SameSite.
- Deactivated users can't sign in, and their existing tokens stop working.
- Login failures return the same message whether or not the email exists.

**Authorization**
- Ownership checks on every organizer resource. Non-owners get **404, not
  403**, so whether an event belongs to someone else can't be probed.
- Admin-only endpoints (roles, lookups, user list). There is no API that grants
  admin: it's a server-side script.
- Sign-up can only pick roles marked self-assignable.

**Abuse protection (Redis, shared across all workers)**

| Endpoint | Limit | Keyed by |
|---|---|---|
| Login | 20/min | IP |
| Login failures | 5 per 15 min, then locked | account (so rotating IPs doesn't help) |
| Sign-up | 10/hour | IP |
| Reserve | 30/min | user (an office behind one NAT can still buy) |
| Pay / Razorpay order / verify | 20/min | user |
| Check-in | 300/min | organizer |

Over the limit returns `429` with `Retry-After`. [test_login_locks_account_after_repeated_failures]

**Input and payments**
- Pydantic validation on every input: lengths, positive quantities, prices
  with 2 decimal places, end after start. Ticket types can't exceed event
  capacity, and totals can't drop below seats already sold.
- Razorpay: Checkout signature verified with constant-time compare, payment
  re-fetched from Razorpay, webhook body HMAC-verified.
- Organizer webhook URLs are resolved and rejected if they point at private
  or metadata addresses (SSRF).
- LIKE wildcards in search are escaped.

**Platform**
- The app **refuses to start in production** with a short `SECRET_KEY`, the
  fake payment provider (unless explicitly allowed for a demo), SSRF
  protection off, or rate limiting off. Validation errors never print secret
  values.
- Caddy: HTTPS with HSTS, CSP (scripts only from this site and Razorpay),
  `X-Frame-Options: DENY`, `nosniff`, a body size cap; `/metrics` and
  `/health` aren't routed publicly.
- Containers run as non-root; the database and S3 bucket aren't publicly
  reachable; S3 access uses the EC2 instance role, so no keys are stored.
- CI runs pip-audit, npm audit and Bandit on every push.

**Also:** two-factor sign-in (TOTP) and email verification before booking.
With `PASSWORD_BREACH_CHECK_ENABLED`, new passwords are also checked against
Have I Been Pwned using a 5-character hash prefix; if that service is down the
check is skipped. [test_breached_passwords_are_rejected]

**Event times** are stored as venue wall-clock time plus an IANA time zone and
converted to UTC wherever they're compared with "now": listing, booking,
refund cutoff, reminders and retention. [test_timezones.py]

**Known gaps, deliberately out of scope:** no WAF. Event lists sort by local
start time, so events in different zones a few hours apart can appear slightly
out of order.

## 7. Failure modes

| Failure | What happens | Why that's the right call |
|---|---|---|
| **Redis down** | Pages read straight from Postgres; login works (limiter fails open); `redis_atomic` bookings fall back to the row lock; idempotent writes and the waiting queue return `503 Retry-After` | Availability where it's safe, fail closed where a duplicate could cost money. [test_reads_and_logins_survive_redis_outage, test_redis_atomic_falls_back_to_row_lock_when_redis_is_down, test_idempotent_writes_fail_closed_with_503] |
| Postgres down | `/health/ready` returns 503; requests fail | Nothing can be sold safely without the source of truth |
| API worker crashes mid-booking | Transaction rolls back; the idempotency claim stays "in progress" until its TTL | No half-written booking; the client retries with a new key |
| API crashes after Razorpay captured money | Razorpay's signed webhook settles the order later | The browser isn't required for correctness |
| Razorpay API unreachable during a refund | Settle rolls back; the webhook returns 500; Razorpay retries | The refund is retried rather than lost |
| Duplicate Razorpay webhooks | Order lock + status make settle idempotent; refunds check status first | At-least-once delivery is the norm |
| Celery worker down | Webhooks queue in the outbox table; holds aren't released until it's back | Bookings and payments don't depend on it |
| Organizer's webhook endpoint down | 6 attempts with exponential backoff (10 s, 20 s, 40 s, ...) | Their outage doesn't affect us |
| Redis counter drifts from Postgres | Postgres `WHERE remaining >= n` rejects the oversell; reconciliation fixes the counter within 30 s | Redis is an accelerator, never the authority |

## 8. Observability and operations

- **Audit trail:** an append-only `audit_events` table records sign-ins and
  failures, sign-outs, revoked sessions, detected token theft, password
  changes and resets, admin actions, refunds, event cancellations and payouts,
  with actor, IP, user agent and request id. Rows commit in the same
  transaction as the action. Admins query `/admin/audit`; users see their own
  security activity on the Account page.
- **Errors:** Sentry (optional), tagged with request id and release. Before
  sending, the scrubber drops stack-frame variables (they hold raw request
  objects with tokens), credential headers, cookies and query strings. A test
  asserts none of them reach the event.
- **Dashboards and alerts:** Prometheus and Grafana (`compose.monitoring.yaml`)
  with seven alert rules, unit-tested with promtool in CI. SLOs and the
  response to each alert are in [RUNBOOK.md](RUNBOOK.md).
- **Delivery:** CI runs tests, migrations plus `alembic check`, ruff, the
  browser journey, pip-audit, npm audit, Bandit, promtool, actionlint and
  shellcheck. A green `main` builds SHA-tagged images and deploys them with
  automatic rollback on a failed health check.


- **Logs:** JSON, one access line per request, and a `request_id` that
  follows the request into the Celery tasks it enqueues (`X-Request-ID`).
- **Metrics** (`/metrics`, Prometheus, aggregated across workers):
  `http_requests_total` and `http_request_duration_seconds` by route
  *template* (bounded cardinality); `tickets_reserved_total`,
  `reservations_sold_out_total`, `payments_total{outcome}`,
  `checkins_total{outcome}`, `rate_limited_total{scope}`,
  `redis_degraded_total{component}`.
- **Health:** `/health/live` (restart if failing) and `/health/ready`
  (Postgres and Redis; stop routing if failing).
- **Alerts worth having:** p95 reserve latency > 1 s;
  `payments_total{outcome="refunded"}` rising (holds expiring mid-checkout);
  any `redis_degraded_total`; 5xx rate > 1%; `rate_limited_total{scope="login_fail"}`
  spikes (credential stuffing).

## 8b. Product features and how they stay correct

| Feature | The hard part | How it's solved |
|---|---|---|
| **Reserved seating** | Two buyers click the same seat at the same moment | A seat is taken exactly while a ticket row points at it, and `tickets.seat_id` is `UNIQUE`: the database lets one insert through and the other gets a 409. Expiry and cancellation delete tickets, which frees seats with no extra code. [test_twenty_buyers_race_for_one_seat] |
| **Live availability** | Updating every open browser across many API workers, without a flash sale turning into a database storm | Commits publish to a Redis pub/sub channel per event, and each worker forwards to its own WebSockets. Publishes are coalesced into 200 ms windows: the first change claims a Redis key and schedules one publish that reads the latest state, so the final state always arrives. |
| **Promo codes** | "100 uses" must mean 100 under concurrency | One conditional `UPDATE ... SET used_count = used_count + 1 WHERE used_count < max_uses` (Postgres serializes it per row) plus a `CHECK` constraint. Uses come back when holds expire or bookings are cancelled. [test_thirty_buyers_race_for_five_uses] |
| **Ticket transfer** | The sender keeps a screenshot of the QR | The pass version is part of the HMAC-signed QR payload and is bumped on transfer; check-in rejects old versions. Version 0 keeps the original format, so earlier passes still scan. |
| **Waitlist** | Two workers notifying at once must not email anyone twice | `SELECT ... FOR UPDATE SKIP LOCKED`, and emails are sent after commit. Seats freed by a cancelled event don't trigger emails. |
| **Reminders** | Overlapping scheduler runs | Each event is claimed with a conditional `UPDATE ... WHERE reminder_sent_at IS NULL`. |
| **Email verification** | Accounts made with someone else's email | Single-use hashed links; booking and creating events return 403 until verified. |
| **Two-factor sign-in** | Replay, brute force, token confusion | TOTP from RFC 6238 (checked against its test vectors). The last used time step is stored, so a code works once; 5 attempts per 5 minutes; challenges are typed JWTs, so an access token can't pose as one, and they carry `token_version`. Secrets are encrypted at rest and recovery codes hashed. |
| **Search** | "jaz concrt" should find "Jazz Concert", without scanning every row | `pg_trgm` word similarity (threshold measured: typos 0.4-0.6, unrelated text 0) through the `<%` operator, which can use a trigram GIN index (confirmed with `EXPLAIN`). |
| **Account deletion** | The law requires keeping payment records | Anonymize instead of deleting: personal data, credentials, sessions and audit IPs are removed, and the financial history stays on an anonymous id. Deletion is refused while the user holds upcoming tickets or runs live events. |

## 8c. Resilience and scale engineering

| Concern | Mechanism | Evidence |
|---|---|---|
| **Overload** | Every Postgres connection has `lock_timeout` (5 s), `statement_timeout` (10 s) and `idle_in_transaction_session_timeout` (30 s); pool waits capped at 5 s. These, and an unreachable database, become `503 Retry-After`, not hangs or 500s. A pure-ASGI middleware caps in-flight requests per worker and sheds the excess at once. | A booking blocked on a held row lock gets 503 within the timeout, and its idempotent retry then succeeds [test_overload.py] |
| **Failing partners** | Circuit breakers (closed → open → half-open with one probe), state in Redis, so all workers and servers trip together. Razorpay counts only outages (timeouts, 5xx), not 4xx. Webhooks get one circuit per receiving host; deliveries to an open circuit are deferred without spending an attempt. | [test_circuit_breaker.py] |
| **Bandwidth and crowds** | Weak ETags (hash of the body) on public reads, so `If-None-Match` gets a bodiless 304. Short `max-age` plus `stale-while-revalidate` lets a CDN absorb flash-sale refreshes; the web app revalidates every time, so it's never stale. | [test_http_cache.py] |
| **Debuggability** | OpenTelemetry traces: HTTP, every SQL statement, Redis, outbound HTTP and Celery, in one trace across API and worker (context in task headers), plus `trace_id` on log lines. Jaeger in `compose.monitoring.yaml`. | Subprocess test asserts one connected trace; a real trace spans `ticketing-api` and `ticketing-worker` ([screenshot](screenshots/trace.png)) |
| **Horizontal scale** | The API is stateless; everything global lives in Postgres or Redis. | `loadtests/scale_check.py` in CI, with 3 replicas behind a load balancer: lockout, idempotency, WebSocket fan-out and no-oversell all hold across replicas |
| **Hot rows in the ledger** | Running balances (`UPDATE ... SET balance = balance + x RETURNING`) instead of summing history; the platform clearing account split into 8 shards by transaction id. | Found via a trace: every purchase summed all past purchases under a global lock (25.7 ms at 200k entries, growing). Now 1.4 ms flat; payment p50 under load 880 → 220 ms |
| **Data growth** | Nightly retention deletes expired sessions and tokens, old webhook logs and old audit events, in 1000-row batches (short transactions, no long locks); financial records are never touched. | [test_retention.py] |

## 9. Database performance

Postgres doesn't index foreign keys. Twelve indexes, matched to the queries the
app runs, are built `CONCURRENTLY` so the migration doesn't block writes on a
live database. Measured at 500k reservations and 500k tickets:

| Query | Before | After |
|---|---|---|
| A user's bookings, newest first | 39.0 ms (full scan) | 0.056 ms |
| Tickets of a booking (every payment and expiry) | 37.6 ms | 0.043 ms |
| An event's bookings (organizer view) | 37.4 ms | 0.21 ms |

Every list endpoint is paginated (max 200 rows) and loads related rows in
bulk. A test asserts a 25-row page takes under 10 queries, so there's no N+1.

## 10. Scaling

**Measured today** (one machine, 4 workers, API, database and load generator
together): 221-273 req/s with `db_lock` and 287-316 req/s with
`redis_atomic`, with zero errors, for 500 buyers competing for 50 seats.
Median reserve latency is ~0.8 s and ~0.57 s respectively, measured with rate
limiting and metrics on.

**The first bottleneck is the hot row.** Every buyer of a popular ticket
type wants the same `ticket_types` row lock, so `db_lock` throughput for one
ticket type is bounded by how fast Postgres can hand that lock around.
`redis_atomic` moves the contention to a single Redis Lua call (microseconds)
and rejects sold-out requests without touching Postgres at all.

| Load | What breaks | Change |
|---|---|---|
| ~10× | Hot-row lock waits; DB connections (workers × pool) | Switch busy events to `redis_atomic`; mark them `high_demand` so the queue meters admission; PgBouncer in front of Postgres |
| ~10× reads | Browse traffic | Already cached; add a CDN for the SPA and cacheable GETs |
| ~100× | One API instance | Run N instances behind a load balancer: the API is stateless (JWT, shared Redis), so it scales horizontally as is |
| ~100× | Single Postgres | Read replicas for browse and analytics; the booking path stays on the primary |
| ~100× | Single Redis | Redis Cluster; keys are already per event or ticket type, so they shard naturally |
| Beyond | One database for everything | Partition by event: a flash sale only ever touches one event's rows |
| Ledger growth | Table size | Append-only, so partition by month and archive old partitions |

Paging uses `limit`/`offset` with a stable sort. Past roughly 10k rows, keyset
pagination on `(start_time, id)` would avoid deep offset scans.

## 11. Trade-offs and alternatives considered

| Decision | Alternative | Why this way |
|---|---|---|
| Pessimistic row lock (`db_lock`) | Optimistic locking (version column + retry) | Under contention, optimistic locking turns into retry storms: most buyers fail and retry. A lock queues them instead. |
| Redis counter with a DB backstop | Redis as the only stock record | Redis can lose writes; the DB constraint makes oversell impossible even then |
| Versioned cache keys | Delete on write | Delete-on-write has a race: a slow reader can repopulate stale data right after the delete |
| Seat hold (reserve, then pay) | Pay first | Without a hold, people pay and then find the seats gone; a 15-minute hold is the industry norm |
| Fixed-window rate limits | Sliding log or token bucket | Up to 2× burst at window edges is acceptable for abuse protection; one atomic INCR per request |
| Webhook outbox table | Publish to the queue inside the request | The delivery is written in the booking transaction, so a queue outage can't lose it |
| JWT with a version claim | Server-side sessions | Stateless scaling, while still allowing revocation (one indexed read per request, which already happens to load the user) |
| Fail open (cache, limiter), fail closed (idempotency) | One policy everywhere | The cost of failing differs: a slow page vs a duplicate charge |
| Monolith with modules | Microservices | One team, one deploy; the module boundaries (`event`, `payment`, `ledger`, `webhook`) are where it would split later |

## 12. Interview questions this design answers

**How do you stop two people buying the last ticket?** Both transactions
need the ticket type's row lock (`FOR NO KEY UPDATE`). The second waits, then
sees `remaining = 0` and gets 409. With `redis_atomic`, a Lua script
check-and-decrements atomically; Postgres's `WHERE remaining >= n` is the
backstop.

**Why `FOR NO KEY UPDATE`, not `FOR UPDATE`?** Inserting a reservation takes
a key-share lock on the referenced ticket type row. `FOR UPDATE` conflicts
with that and deadlocked under the load test; `FOR NO KEY UPDATE` doesn't.

**A user double-clicks Pay. What happens?** The same `Idempotency-Key` makes
the second request replay the first response. Even with a different key, the
reservation row lock plus status check rejects a second payment.

**Payment succeeds, but the browser crashes before telling you.** Razorpay's
signed `payment.captured` webhook settles it. Both paths call the same
idempotent `settle`.

**The hold expired while the user was paying.** The payment is captured but
can't be fulfilled, so `settle` refunds it automatically and the metric
records a refund.

**Redis goes down mid-sale.** See section 7: reads and logins continue,
bookings fall back to row locks, idempotent writes return 503 until Redis is
back.

**How do you invalidate a JWT?** Bump `users.token_version`; every token
carrying the old version is rejected on its next request.

**Where do you keep tokens in the browser, and why?** The access token stays in
memory (short-lived, invisible to storage-reading scripts). The refresh token
is in an httpOnly, SameSite=Strict cookie scoped to the auth path. XSS can't
read it, CSRF can't send it, and it rotates on every use with reuse detection.

**Someone steals a refresh token. What happens?** The first time either party
uses a token the other already rotated, the server sees a retired token and
revokes that whole session family. The attacker gets at most one refresh
before being locked out, and the user just signs in again.

**How would you handle 100× traffic?** See section 9: the waiting queue first
(admission control), then `redis_atomic`, PgBouncer, horizontal API
instances, read replicas, and partitioning by event.

**What did load testing teach you?** It found a connection-pool deadlock the
unit tests couldn't. Auth dependencies held a DB connection while waiting for
a worker thread; at 500 users the pool starved and 20% of requests timed out.
The fix was releasing the connection before the thread hop.

**Why 404 instead of 403 for other people's events?** A 403 confirms the
resource exists. 404 reveals nothing.

**A buyer cancels at the same moment their ticket is scanned at the door.**
Both take the reservation's row lock. Whichever gets it first wins, and the
other sees the new state: "already used" or "not paid". A test runs eight of
these races and always gets exactly one winner.

**How do you refund after the organizer was already paid?** Claw back from the
organizer's account and the platform fee account in the original 95/5 split,
written as paired entries so the ledger still balances.

**How do you deploy without downtime, and roll back?** Images are tagged with
the commit SHA. The deploy migrates first, starts the new version, and checks
readiness, rolling back to the previous SHA on failure. Migrations follow
expand/contract, so the old code still runs on the new schema.

**Two people tap the same seat at the same moment.** Both inserts reach the
database; the `UNIQUE` constraint on `tickets.seat_id` lets exactly one
commit. The loser's transaction rolls back, giving back any Redis stock it
took, and they see "that seat was just taken". No application lock is needed.

**How do live updates work across several servers?** Redis pub/sub: whichever
worker commits a booking publishes, and every worker forwards it to the
browsers connected to it. Publishes are coalesced per event, so 500 bookings a
second become at most 5 updates a second.

**How does 2FA stop a code being reused?** The server stores the last time step
that worked; a code from that step or earlier is rejected, even within its
30 seconds.

**How did you find the ledger bottleneck?** A trace of one cancellation showed
about 40 SQL statements. Reading them revealed that every posting re-summed an
account's entire history, and the platform clearing account, which every
purchase touches under a lock, grew with every sale. The fix was running
balances (O(1)) and sharding that hot account eight ways. It's measured, and
the load test now checks every running balance against its entries.

**How do you stop a slow payment provider from taking you down?** A circuit
breaker shared through Redis. After 5 failures in a minute, every server stops
calling the provider for 30 seconds and users get "try again in a minute",
instead of every request waiting out a 10-second timeout and exhausting the
worker threads. Then one trial request decides whether to close the circuit.

**What happens when the database is saturated?** Bounded waits everywhere
(pool, row locks, statements) turn overload into fast `503 Retry-After`
responses that clients can retry, instead of a pile-up where every request
times out. The in-flight cap sheds load before any work is done.

**What was your most interesting bug?** A flaky browser test turned out to be
a real bug. If a user navigated away while a session refresh was in flight,
the server rotated the token but the browser never received the new cookie.
The next request presented the old token and was treated as theft. The fix is
a short reuse interval, the same idea as Auth0's.
