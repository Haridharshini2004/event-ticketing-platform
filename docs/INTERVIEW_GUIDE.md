# Interview Guide: TicketFlow

How to explain this project in an interview: what it is, how it's built, why
each decision was made, the numbers behind it, and answers to the questions
interviewers usually ask. [ARCHITECTURE.md](ARCHITECTURE.md) has the full
design; this guide is the version you speak.

**Two rules before you start**

1. **Say where it started.** This project extends an open-source FastAPI CRUD
   app ([degisew/event_ticketing_fastapi](https://github.com/degisew/event_ticketing_fastapi),
   MIT). The README credits it. Say so up front: "I took a basic ticketing
   CRUD app and turned it into something that stays correct under flash-sale
   traffic." Interviewers respect that. They don't forgive finding it out
   themselves.
2. **Only claim what you can explain.** For every section below, open the file
   it names and trace the code until you could rewrite it on a whiteboard.
   Interviewers ask "and what happens if...?" until you run out of answers;
   the goal is that you don't.

---

## 1. The pitch

### 30 seconds

> It's an event ticketing platform, like a small BookMyShow. Organizers create
> events and ticket types; buyers hold seats for 15 minutes, pay through
> Razorpay and get a QR pass that's scanned at the door. The interesting part
> is correctness under load: when 500 people try to buy the last 50 tickets at
> the same moment, it never oversells, never charges anyone twice, and every
> rupee is recorded in a double-entry ledger. It's FastAPI, Postgres, Redis and
> Celery, with a React frontend, 168 backend tests, a browser end-to-end test
> and a load test in CI.

### 2 minutes

Add, in this order:

1. **The hard problem:** a flash sale is thousands of concurrent requests for
   one database row (the ticket type's remaining count). Get the locking wrong
   and you sell seat 51.
2. **Two solutions I compared:** a Postgres row lock, and an atomic Redis
   counter with the database as a backstop. Both measured under a 500-buyer
   Locust test.
3. **Money:** idempotency keys so retries don't double-book, Razorpay with
   signature checks and a webhook for buyers who close the tab, automatic
   refunds, and a double-entry ledger with organizer payouts.
4. **Failure:** if Redis dies the site keeps working (reads and logins), and
   anything that could cost money fails safely with a 503 instead.
5. **Two bugs I found by measuring**, not guessing: a connection-pool
   deadlock found by the load test, and a ledger hot spot found with tracing
   (payment latency 880 → 220 ms).

---

## 2. Architecture

```mermaid
flowchart LR
    B[Browser<br/>React + TypeScript] -->|HTTPS| C[Caddy<br/>TLS, static files,<br/>security headers]
    C -->|/api| A[FastAPI<br/>stateless, N workers]
    A --> P[(PostgreSQL<br/>source of truth)]
    A --> R[(Redis<br/>cache, counters, queue,<br/>idempotency, rate limits,<br/>pub/sub)]
    A -->|orders, refunds| RZ[Razorpay]
    RZ -->|signed webhook| C
    A -->|images| S3[(S3)]
    BT[Celery beat] -->|schedules| W[Celery worker]
    R ---|broker| W
    W --> P
    W -->|signed POST| O[Organizer webhooks]
```

| Component | What it does | Why this, not something else |
|---|---|---|
| FastAPI | REST API + WebSockets | Pydantic validation on every input, auto OpenAPI docs, async where it helps (WebSockets) |
| PostgreSQL | Every durable fact: events, stock, bookings, payments, ledger | Row locks, constraints and transactions are what make "never oversell" provable |
| Redis | Speed and coordination: cache, stock counters, waiting queue, idempotency keys, rate limits, circuit breaker state, pub/sub | Shared by every API worker, so the API itself holds no state and scales horizontally |
| Celery + beat | Work that mustn't slow a request: webhook delivery, refunds, expiring holds, reminders | Retries and schedules for free; the API keeps working if the worker is down |
| Caddy | HTTPS (automatic certificates), serves the React build, proxies `/api` | One process, one origin (so no CORS), security headers in one place |
| Razorpay | Payments | Indian gateway; card details never touch our server |

**Code layout** (`src/`): one module per domain, each with `routes → services →
repositories → models`:

| Module | Owns |
|---|---|
| `event/` | events, ticket types, seats, reservations, check-in, cancellation, waiting queue, live updates |
| `payment/` | Razorpay orders, verification, webhook, refunds |
| `ledger/` | double-entry accounts, entries, payouts |
| `auth/`, `account/` | sign-in, sessions, 2FA, email verification, users, roles, privacy |
| `promo/`, `waitlist/`, `webhook/`, `audit/` | one feature each |
| `core/` | DB, Redis, cache, idempotency, rate limits, circuit breaker, metrics, middleware |

**If asked "why a monolith?":** one team, one deploy, one database
transaction can cover booking + payment + ledger. The modules are where it
would split into services later, and splitting now would replace a database
transaction with a distributed one.

---

## 3. Data model

```mermaid
erDiagram
    EVENT ||--o{ TICKET_TYPE : has
    TICKET_TYPE ||--o{ SEAT : "seated sections"
    EVENT ||--o{ RESERVATION : ""
    USER ||--o{ RESERVATION : makes
    RESERVATION ||--o{ TICKET : contains
    TICKET |o--o| SEAT : "UNIQUE(seat_id)"
    RESERVATION ||--o| TRANSACTION : "paid by"
    RESERVATION ||--o{ PAYMENT_ORDER : "Razorpay orders"
    TRANSACTION ||--|{ LEDGER_ENTRY : "debit + credit"
    LEDGER_ACCOUNT ||--o{ LEDGER_ENTRY : ""
```

- `ticket_types.remaining_tickets` is **the** stock count. Everything else
  (Redis counters, cached pages) is a copy that can be wrong; this can't.
- A reservation is a **hold**: `confirmed` for 15 minutes, then `completed`
  (paid) or `canceled` (expired or cancelled), or `refunded`.
- A seat is taken exactly while a ticket row points at it.
- Ledger entries are append-only and always written in balanced pairs.
- Events store the venue's wall-clock time plus an IANA time zone
  (`Asia/Kolkata`), converted to UTC whenever compared with "now".

---

## 4. Follow one booking end to end

Interviewers love "walk me through a request". This is the one to know cold.
Code: `src/event/routes/event.py` → `src/event/services/reservation.py`.

1. `POST /api/v1/events/{id}/reservations` with an `Idempotency-Key` header.
2. **Auth:** the JWT is decoded; the user is loaded and its `token_version`
   compared with the token's (so "sign out everywhere" kills old tokens).
3. **Rate limit:** 30 reservations/minute per user, one atomic Lua call in
   Redis. Per user, not per IP, so an office behind one NAT can still buy.
4. **Email verified?** Unverified accounts get 403.
5. **Idempotency:** `SET key NX` claims the key with a hash of the body. If it
   already holds a finished response, that response is replayed and nothing
   runs twice.
6. **Checks:** ticket type belongs to the event, seats (if any) are valid,
   event isn't cancelled or over.
7. **Waiting queue:** for a `high_demand` event, the user's one-time admission
   is consumed (given back if the booking fails).
8. **One database transaction:** claim a promo use if any, insert the
   reservation, then take stock with the configured strategy (section 5.1),
   insert tickets, commit.
9. **After commit:** bump the cache version for the event, publish a live
   update, store the response under the idempotency key.
10. Return the reservation; it expires in 15 minutes unless paid.

Then payment (section 5.3), and a Celery beat task every 60 s releases holds
nobody paid for, returning stock and promo uses.

---

## 5. Deep dives

### 5.1 Not overselling (the core question)

**The race:** two requests read `remaining = 1`, both decide there's enough,
both write `0`. Two tickets sold, one seat.

**Strategy 1, `db_lock` (default)** — `ReservationService._create_tickets_db_lock`

```sql
SELECT ... FROM ticket_types WHERE id = :id FOR NO KEY UPDATE;
-- check remaining >= n, insert tickets, remaining = remaining - n; COMMIT
```

The second request waits on the row lock until the first commits, then reads
the new value. Simple and always correct.

*Why `FOR NO KEY UPDATE` and not `FOR UPDATE`?* Inserting a ticket that
references `ticket_types` takes a `KEY SHARE` lock on that row (foreign key
check). `FOR UPDATE` conflicts with `KEY SHARE`; `FOR NO KEY UPDATE` doesn't.
Using `FOR UPDATE` here is how you get deadlocks under load.

*Cost:* every buyer of one ticket type queues on one row.

**Strategy 2, `redis_atomic`** — `src/event/services/stock.py`

A Lua script does "if stock ≥ n then decrement" atomically in Redis (Lua runs
without interleaving). Sold-out requests are rejected in microseconds without
touching Postgres. The database update is still conditional:

```sql
UPDATE ticket_types SET remaining = remaining - n WHERE id = :id AND remaining >= n
```

So even if Redis is wrong, Postgres refuses the oversell. If the database
write fails, the Redis decrement is given back. A beat task reconciles Redis
with Postgres every 30 s. If Redis is down, the booking falls back to
`db_lock`.

**The line to remember:** *Redis is an accelerator, never the authority.*

**Proof:** 500 buyers for 50 tickets, both strategies: 50 sold, 0 errors, one
payment per ticket, ledger balanced (`loadtests/`, verified by
`loadtests/verify.py`).

**Reserved seats** add a second race: two buyers clicking seat A7. Solved with
a database constraint, `UNIQUE(seat_id)` on `tickets`: one insert wins, the
other gets 409. Test: 20 simultaneous buyers for one seat, exactly one wins.

### 5.2 Idempotency (no double booking from retries)

`src/core/idempotency.py`. The client sends a random `Idempotency-Key` per
action and reuses it on retry.

| Situation | Result |
|---|---|
| First request | Claimed with `SET NX` (atomic), runs, response stored for 24 h |
| Retry after success | Stored response replayed; nothing runs again |
| Retry while the first is still running | 409 "still processing" |
| Same key, different body | 409 (client bug or misuse) |
| First request failed | Claim deleted, so a retry starts fresh |
| Redis down | 503 Retry-After: **fail closed**, because a duplicate could cost money |

The key is scoped by user and path, so one user can't replay another's
response. A second, independent guard: payment locks the reservation row and
checks its status, so even two different keys can't pay twice.

### 5.3 Payments with Razorpay

`src/payment/services.py`

1. **Order:** the server prices the reservation (never trusts the client's
   amount) and creates a Razorpay order.
2. **Checkout:** runs in the browser; card data never reaches us.
3. **Verify:** the browser posts back `order_id`, `payment_id`, `signature`. We
   check the HMAC signature (constant-time compare), then **ask Razorpay
   directly** that the payment is captured for that amount.
4. **Webhook:** Razorpay also calls us (`payment.captured`, HMAC over the raw
   body). This covers the buyer who closes the tab after paying.

Both paths call `settle()`, which is idempotent. It locks the **order row,
then the reservation row, in that order on every path**, so the browser and
the webhook racing can't deadlock, and only one fulfils.

If money was captured but can't become tickets (hold expired, already paid,
price changed), it's **refunded automatically**. The rule: never keep money
for nothing.

### 5.4 The ledger (double-entry bookkeeping)

`src/ledger/services.py`. Every money movement is two entries, a debit and a
credit of the same amount, written in the **same transaction** as the payment.
So a completed payment can't exist without its ledger entries, and the sum of
all balances is always zero.

- Purchase: customer → platform clearing account.
- Payout: clearing → organizer (95%) and → platform revenue (5% fee).
  Idempotent per transaction: clicking "settle" twice pays once.
- Refund before payout reverses the purchase; after payout it claws back from
  the organizer and the fee account in the same proportions.
- Accounts are always locked in id order, so concurrent postings can't deadlock.

**The scaling story (tell this one):** under load, tracing showed every
purchase summing the clearing account's entire history under a lock: 25.7 ms
at 200k entries and growing. Two fixes:

1. **Running balances:** `UPDATE accounts SET balance = balance + x RETURNING
   balance`, O(1) instead of summing history.
2. **Hot-account sharding:** one clearing account means one locked row that
   every purchase in the country queues on. It's split into 8 shards, picked
   by the transaction id; the real balance is their sum. (Payment companies
   use the same trick.)

Result: 25.7 ms → 1.4 ms per posting, payment p50 under load 880 → 220 ms.

### 5.5 Flash sales: waiting queue, caching, live updates

**Waiting queue** (`src/event/services/waiting_queue.py`): for high-demand
events, buyers join a Redis sorted set (score = join time). A beat task admits
50 every 5 s with a Lua script that pops and grants admission in one step. One
admission buys one reservation. This turns a spike into a rate the database
can handle.

**Caching** (`src/core/cache.py`): event pages are cached with **versioned
keys**. A write bumps the version instead of deleting keys.

*Why not delete on write?* A slow reader can load old data, you delete the
key, then the reader writes the old data back. With versions, the slow reader
writes under the old version, which is never read again.

Bookings never read from the cache, so a stale page can't cause an oversell.
If Redis is down, reads go straight to Postgres (fail open).

**HTTP caching:** ETags on public reads, so an unchanged page returns a
bodiless `304 Not Modified`.

**Live availability** (`src/event/live.py`): ticket counts update in every
open browser over WebSockets (77 ms measured). Each worker subscribes to a
Redis pub/sub channel per event, so a booking on worker A reaches a browser
connected to worker B. Updates are **coalesced into 200 ms windows**:
publishing on every booking cost about 25% throughput in a flash sale.

### 5.6 Promo codes, transfers, check-in

- **Promo use limit:** one statement,
  `UPDATE promo_codes SET used_count = used_count + 1 WHERE id = :id AND used_count < max_uses`.
  Postgres serializes updates to one row, so exactly one request takes the last
  use; a `CHECK` constraint backs it up. Test: 30 buyers, 5 uses, exactly 5 win.
- **QR passes:** the QR holds `TKT1.<reservation id>.<HMAC>`. Forged codes are
  rejected without a database read. Check-in locks the reservation row and
  sets `checked_in_at` once, so two gates scanning one pass admit it once.
- **Transfer:** the pass version is inside the signed code and bumped on
  transfer, so the sender's screenshot stops working at the door.

### 5.7 Authentication and security

`src/auth/`

- **Two tokens.** A short-lived JWT access token kept only in JavaScript
  memory (not localStorage, so an XSS can't steal a stored credential) and a
  refresh token in an **httpOnly, SameSite=Strict cookie** scoped to
  `/api/v1/auth`.
- **Refresh rotation with reuse detection.** Each refresh issues a new token
  and retires the old one. A retired token coming back means it was copied, so
  that whole login is revoked. A 10-second grace handles two tabs refreshing
  at once.
- **Instant revocation.** Each JWT carries the user's `token_version`;
  password change or "sign out everywhere" bumps it, killing every
  outstanding token on the next request.
- **Passwords:** bcrypt; NIST 800-63B policy (length and known-bad lists, not
  "one symbol one digit"); optional Have I Been Pwned check that sends only
  5 characters of the SHA-1 hash (k-anonymity).
- **Two-factor sign-in:** TOTP implemented from RFC 6238 and checked against
  its test vectors, with replay protection and hashed recovery codes.
- **Authorization:** non-owners get **404, not 403**, so attackers can't tell
  whether an event exists.
- **Abuse:** Redis rate limits per IP or user, and per-account login lockout
  (5 failures in 15 minutes), so rotating IPs doesn't help.
- **Webhooks to organizers:** HMAC-signed with a timestamp (replay protection),
  and target URLs that resolve to private or cloud-metadata addresses are
  refused (SSRF).
- **Production guard:** the app refuses to start with a weak secret key, fake
  payments or rate limiting off.

### 5.8 When things fail

| Failure | What happens |
|---|---|
| Redis down | Pages and logins work (cache and limiter fail open); bookings fall back to row locks; idempotent writes and the queue return 503 (fail closed) |
| Database slow | Every connection has lock (5 s), statement (10 s) and idle-transaction (30 s) timeouts; these become `503 Retry-After`, not hangs |
| Too many requests | Each worker caps in-flight requests and sheds the rest with an instant 503 |
| Razorpay down | Circuit breaker: after repeated failures, calls fail fast for a cooldown, then one probe call tests recovery. State in Redis, so all workers trip together |
| API crashes after the customer paid | Razorpay's webhook settles the order |
| Celery worker down | Webhooks wait in an outbox table; bookings and payments are unaffected |

**The principle:** fail open where the cost is a slow page; fail closed where
the cost is a duplicate charge.

### 5.9 Testing, observability, delivery

- **168 backend tests** against real Postgres and Redis (row locks and Lua
  scripts are the things under test, so mocks would prove nothing). They
  include race tests that fire concurrent requests and assert exactly one wins.
- **Browser journey** (Playwright): organizer creates an event, buyer pays,
  organizer checks them in, a second scan is rejected, refunds work.
- **Load tests** (Locust) and a **scale check**: 3 API replicas behind a load
  balancer in CI, proving rate limits, idempotency and stock hold across
  instances.
- **Observability:** JSON logs with a request id that follows the request into
  Celery tasks; Prometheus metrics and alerts (unit-tested with promtool);
  Grafana; OpenTelemetry traces across API, Postgres, Redis and Celery; Sentry
  with credential scrubbing.
- **CI/CD:** GitHub Actions runs tests, migrations + `alembic check`, lint,
  security scans (pip-audit, npm audit, Bandit), then ships SHA-tagged images
  with automatic rollback on a failed health check.
- **Infrastructure as code:** Terraform for EC2, RDS, S3, optional
  ElastiCache and a budget alert.

---

## 6. Two debugging stories

Interviewers ask "tell me about a hard bug". Use the STAR shape: situation,
task, action, result.

**1. The connection-pool deadlock (found by the load test).**
*Situation:* under the 500-buyer load test, the API froze completely; no
errors, just timeouts. *Action:* FastAPI runs sync endpoints in a thread
pool. The auth dependency took a database connection, then the endpoint
waited for a free thread. With enough concurrent requests, every connection
was held by a request waiting for a thread, and every thread was waiting for
a connection. *Fix:* the auth dependency returns its connection before the
endpoint runs (`db.close()` in `UserService.get_current_user`), and requests
release connections before serializing responses. *Result:* zero failed
requests at 500 concurrent buyers.

**2. The ledger hot spot (found by tracing).** *Situation:* payment latency
grew over time. *Action:* an OpenTelemetry trace showed one SQL statement
dominating: summing the clearing account's whole history, under a lock every
purchase shares. *Fix:* running balances plus 8-way account sharding (section
5.4). *Result:* 25.7 ms → 1.4 ms per posting; payment p50 880 → 220 ms.

**A smaller one, if asked for a third:** the ticket email with the QR pass was
only sent on the test payment path, so real Razorpay buyers never got it. It
had also used an in-process background task, which is lost if the server
restarts. It's now a Celery task with retries, queued once per payment after
the commit, from both the browser and webhook paths, with a test that a
duplicate webhook doesn't send it twice.

---

## 7. Numbers to remember

| What | Number |
|---|---|
| Load test | 500 buyers, 50 tickets, 4 workers: 50 sold, 0 failed requests, ~205–245 req/s |
| Seat race | 20 buyers for one seat: exactly 1 wins |
| Promo race | 30 buyers for 5 uses: exactly 5 win |
| Live update latency | 77 ms |
| Ledger posting | 25.7 ms → 1.4 ms |
| Payment p50 under load | 880 ms → 220 ms |
| Indexes | up to ~870× faster at 500k rows, built `CONCURRENTLY` |
| Seat hold | 15 minutes |
| Idempotency key lifetime | 24 hours |
| Refund cutoff | 24 hours before the event |
| Tests | 168 backend + browser journey + load + scale check |

Load-test numbers came from one laptop running everything, so they compare
the two strategies rather than measure capacity. Say that if asked; it shows
you understand benchmarks.

---

## 8. Trade-offs (and what you'd say)

| Decision | Alternative | Why |
|---|---|---|
| Pessimistic row lock | Optimistic locking (version column + retry) | Under heavy contention optimistic locking becomes a retry storm; a lock queues buyers instead |
| Redis counter + database backstop | Redis as the only stock record | Redis can lose writes; the database constraint makes an oversell impossible anyway |
| Hold then pay | Pay first | Paying and then finding seats gone is worse; 15-minute holds are the industry norm |
| Versioned cache keys | Delete on write | Delete-on-write has a stale-repopulation race |
| Fixed-window rate limits | Sliding window / token bucket | Up to 2× burst at window edges is fine for abuse protection, and it's one atomic call |
| Outbox table for webhooks | Publish to the queue inside the request | The delivery row commits with the booking, so a queue outage can't lose it |
| JWT + version claim | Server-side sessions | Stateless scaling, but still revocable with one indexed read we already do |
| Monolith with modules | Microservices | One transaction covers booking, payment and ledger |
| Offset pagination | Keyset (cursor) | Fine at this size; past ~10k rows a cursor on `(starts_at, id)` avoids deep scans |

---

## 9. Likely questions, with answers

**How do you prevent overselling?** Section 5.1. Lead with "the database is
the authority": row lock or conditional update, and Redis only as a fast
pre-check.

**What if two users click "Pay" at the same time?** They're paying for
different reservations, so no conflict. If the same user double-clicks, the
idempotency key replays the first response, and the reservation row lock plus
status check stops a second payment even with different keys.

**What if Razorpay charges the customer and your server crashes?** Razorpay's
signed webhook arrives and settles the order. The browser isn't needed for
correctness.

**What if the webhook and the browser confirm the same payment at once?**
Both call `settle()`, which locks the order row first; the second sees `PAID`
and returns the same result. Same lock order on every path, so no deadlock.

**Why Redis and Postgres both?** Postgres for truth (transactions,
constraints); Redis for speed and coordination across workers. Nothing
correctness-critical lives only in Redis.

**What happens if Redis goes down?** Section 5.8. Name the split: fail open
for reads and logins, fail closed for idempotency.

**How would you scale this 100×?** Several API instances behind a load
balancer (already stateless, proven in CI). PgBouncer for connections. Read
replicas for browsing and analytics; bookings stay on the primary. Redis
Cluster (keys are already per event, so they shard). `redis_atomic` and the
waiting queue for hot events. A CDN for public pages (ETags already there).
Beyond that, partition data by event: a flash sale only touches one event's
rows.

**Where is the bottleneck today?** The hot row: every buyer of one ticket
type contends for one lock. `redis_atomic` moves that contention into a
microsecond Redis call.

**How do you make sure the price isn't tampered with?** The server computes
`price × quantity − discount`. The client's amount must match it exactly,
and the Razorpay order amount is set by the server.

**How does the 15-minute hold expire?** A Celery beat task every 60 s finds
expired `confirmed` reservations, deletes their tickets, returns stock and
promo uses in one transaction, then updates Redis and notifies the waitlist.

**Why store refresh tokens in a cookie but access tokens in memory?**
Section 5.7: a script injected into the page can read memory only while the
page is open and gets a token that expires in minutes; it can never read the
httpOnly cookie.

**How do you test concurrency?** Real Postgres and Redis, threads firing
simultaneous requests, assertions that exactly N succeed. Plus the load test,
which checks the database afterwards.

**Why 404 instead of 403 for other people's events?** A 403 confirms the
event exists; a 404 reveals nothing.

**How do you handle time zones?** Venue wall-clock time plus an IANA zone
name. Converted to UTC for every comparison with "now", including in SQL,
where an expression index keeps the sorted event list fast.

**How do you deploy without downtime?** CI builds an image tagged with the
commit SHA, the server pulls it, health checks run, and a failed check rolls
back to the previous SHA automatically. Migrations build indexes
`CONCURRENTLY` so they don't block writes.

**What would you do differently?** Section 10.

---

## 10. Known weaknesses (say these before they're found)

Naming your own limits is a strong signal. These are real:

- **One Postgres primary.** Fine for this scale; the scaling answer above is
  how it would grow.
- **Fixed-window rate limits** allow bursts at window edges (a deliberate
  trade-off).
- **Webhook SSRF check** can't stop DNS changing between the check and the
  connection; that needs blocking at the network level.
- **Status lookups** (`data_lookups`) are queried on each booking instead of
  cached in memory: a few extra fast queries per request.
- **No web application firewall**; that's a hosting choice (for example AWS
  WAF), not code.
- **Single currency (INR).**

---

## 11. Before the interview

1. **Run it:** `docker compose up -d`, `alembic upgrade head`, seed demo data,
   and click through a booking, payment, check-in and refund yourself.
2. **Read these files in this order:** `src/event/services/reservation.py`,
   `src/event/services/stock.py`, `src/core/idempotency.py`,
   `src/payment/services.py`, `src/ledger/services.py`,
   `src/core/cache.py`, `src/auth/sessions.py`.
3. **Run one race test and read it:** `pytest tests/test_correctness.py -v`.
4. **Draw the architecture diagram from memory** on paper until it takes
   under two minutes.
5. **Practise the 30-second pitch out loud** until it sounds like you, not
   like this page.

**About the job market:** this project shows depth most fresher projects
don't: concurrency, payments, failure handling and measurement. It gets you
past "tell me about a project" with room to spare. Offers still depend on the
rest of the interview (DSA, CS fundamentals, communication) and on being able
to defend each part of this project under questioning. Spend as much time on
those as on this.
