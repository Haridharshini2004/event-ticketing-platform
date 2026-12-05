# TicketFlow: Complete Project and Interview Guide

Everything about this project in one place, in the order you'd explain it:
what it does, the stack and why each piece was chosen, the architecture,
every workflow from sign-up to payout, how it's tested, run, deployed and
monitored, and the questions interviewers ask, with answers.

[ARCHITECTURE.md](ARCHITECTURE.md) has more detail on the design and
[RUNBOOK.md](RUNBOOK.md) on operations; you don't need them to follow this.

**Two rules before you start**

1. **Own the starting point in one sentence.** "I started from a small
   open-source CRUD app and rebuilt it into a platform that stays correct
   under flash-sale traffic." Then move straight on to what you built.
   Saying it yourself takes five seconds; an interviewer finding it first
   costs far more.
2. **Only claim what you can explain.** For every section below, open the file
   it names and trace the code until you could rewrite it on a whiteboard.
   Interviewers ask "and what happens if...?" until you run out of answers;
   the goal is that you don't.

**Contents**

1. [What the product does](#1-what-the-product-does)
2. [The pitch](#2-the-pitch)
3. [Tech stack and why](#3-tech-stack-and-why)
4. [System architecture](#4-system-architecture)
5. [Code architecture](#5-code-architecture)
6. [Data model](#6-data-model)
7. [Workflows, end to end](#7-workflows-end-to-end)
8. [Deep dives: the hard problems](#8-deep-dives-the-hard-problems)
9. [Frontend](#9-frontend)
10. [Testing strategy](#10-testing-strategy)
11. [Observability and operations](#11-observability-and-operations)
12. [Running it locally](#12-running-it-locally)
13. [CI/CD and deployment](#13-cicd-and-deployment)
14. [Scaling](#14-scaling)
15. [Debugging stories](#15-debugging-stories)
16. [Numbers to remember](#16-numbers-to-remember)
17. [Trade-offs](#17-trade-offs)
18. [Interview questions, with answers](#18-interview-questions-with-answers)
19. [Known weaknesses](#19-known-weaknesses)
20. [Before the interview](#20-before-the-interview)

---

## 1. What the product does

An event ticketing platform, like a small BookMyShow, with three kinds of user.

| User | Can do |
|---|---|
| **Buyer** (attendee) | Browse and search events, see live availability, pick seats, hold tickets for 15 minutes, apply promo codes, pay with Razorpay, get a QR pass by email and in the app, cancel for a refund, transfer a ticket, join a waitlist for sold-out tickets |
| **Organizer** | Create events with a venue time zone, ticket types and seat maps, upload a photo, create promo codes, see sales analytics, scan passes at the door, cancel an event (everyone is refunded), settle payouts, receive signed webhooks |
| **Admin** | Manage roles and lookups, list users, read the audit log. Admin can't be granted through the API, only by a server-side script |

Every account gets email verification, optional two-factor sign-in, a list of
signed-in devices, data export and account deletion.

**The core requirements, in priority order:**

1. **Never oversell** a ticket, under any concurrency.
2. **Never charge twice**, under retries, double clicks, or a browser and a
   webhook confirming the same payment.
3. **Account for every rupee:** every payment in a balanced ledger; money that
   can't become tickets is refunded.
4. **Survive flash sales:** thousands of buyers at once for a few hundred seats.
5. **Degrade, don't fail:** losing Redis slows the site, it doesn't take it down.

Correctness wins over speed wherever they conflict.

---

## 2. The pitch

### 30 seconds

> It's an event ticketing platform, like a small BookMyShow. Organizers create
> events and ticket types; buyers hold seats for 15 minutes, pay through
> Razorpay and get a QR pass that's scanned at the door. The interesting part
> is correctness under load: when 500 people try to buy the last 50 tickets at
> the same moment, it never oversells, never charges anyone twice, and every
> rupee is recorded in a double-entry ledger. It's FastAPI, Postgres, Redis and
> Celery, with a React frontend, 168 backend tests, a browser end-to-end test
> and a load test in CI, deployed to AWS with Terraform.

### 2 minutes

Add, in this order:

1. **The hard problem:** a flash sale is thousands of concurrent requests for
   one database row (the ticket type's remaining count). Get the locking wrong
   and you sell seat 51.
2. **Two solutions I compared:** a Postgres row lock, and an atomic Redis
   counter with the database as a backstop, both measured under a 500-buyer
   load test.
3. **Money:** idempotency keys so retries don't double-book, Razorpay with
   signature checks and a webhook for buyers who close the tab, automatic
   refunds, and a double-entry ledger with organizer payouts.
4. **Failure:** if Redis dies the site keeps working, and anything that could
   cost money fails safely with a 503 instead.
5. **Two bugs found by measuring, not guessing:** a connection-pool deadlock
   found by the load test, and a ledger hot spot found with tracing (payment
   latency 880 → 220 ms).

---

## 3. Tech stack and why

Interviewers ask "why X?" for every item. Each row has your answer.

### Backend

| Technology | Used for | Why this | Alternative considered |
|---|---|---|---|
| **Python 3.11 + FastAPI** | REST API and WebSockets | Pydantic validation on every request, automatic OpenAPI docs at `/docs`, dependency injection for auth and DB sessions, async where it helps (WebSockets) | Django REST Framework: more built in, but heavier, with less direct control over locking |
| **Pydantic v2** | Request/response schemas, settings | Rejects bad input before it reaches business logic; typed settings that refuse unsafe production config | Hand-written validation |
| **SQLAlchemy 2** | ORM and queries | Full control of SQL: `FOR NO KEY UPDATE`, `SKIP LOCKED`, conditional updates, expression indexes | Raw SQL everywhere |
| **Alembic** | Database migrations | Versioned schema changes; CI checks models and migrations agree | Creating tables at startup |
| **PostgreSQL 16** | Source of truth for everything durable | Transactions, row locks and constraints are what make "never oversell" provable; `pg_trgm` for typo-tolerant search | MySQL: also workable; Postgres has richer lock modes and extensions |
| **Redis 7** | Cache, stock counters, waiting queue, idempotency keys, rate limits, circuit breaker state, pub/sub, Celery broker | Shared by all API workers, so the API holds no state; Lua scripts make multi-step operations atomic | Memcached: no atomic scripts, sorted sets or pub/sub |
| **Celery + beat** | Background jobs and schedules | Retries with backoff, periodic tasks, survives API restarts | FastAPI BackgroundTasks: lost if the process dies |
| **JWT (PyJWT) + bcrypt** | Access tokens, password hashing | Stateless auth that scales horizontally; bcrypt is slow on purpose | Server-side sessions |
| **Razorpay** | Payments | Indian gateway with UPI and cards; card data never touches our server | Stripe: weaker coverage in India |
| **Pillow, qrcode, boto3** | Image re-encoding, QR passes, S3 uploads | Re-encoding strips metadata and rejects malformed files | — |

### Frontend

| Technology | Why |
|---|---|
| **React 18 + TypeScript** | Typed API contracts catch mismatches at build time |
| **React Router 7** | Client-side routes with guards for signed-in and organizer pages |
| **Vite** | Fast dev server and production build |
| **No UI library** | Hand-written CSS with dark mode; nothing extra to learn or upgrade |

### Infrastructure and operations

| Technology | Used for | Why |
|---|---|---|
| **Docker + Docker Compose** | Every environment: dev, test, load test, production | Same images everywhere |
| **Caddy** | HTTPS, serving the React build, proxying `/api` | Automatic Let's Encrypt certificates; one origin means no CORS |
| **AWS: EC2, RDS, S3, ElastiCache** | Hosting | Managed Postgres with backups; S3 through an instance role (no stored keys) |
| **Terraform** | AWS as code | Reproducible infrastructure, reviewed like code, with a budget alert |
| **GitHub Actions + GHCR** | CI/CD and image registry | Tests and scans on every push; images tagged with the commit SHA |
| **Prometheus + Grafana** | Metrics, dashboards, alerts | Industry standard; alert rules are unit-tested |
| **OpenTelemetry + Jaeger** | Distributed tracing | One trace across API, SQL, Redis and Celery; how the ledger bottleneck was found |
| **Sentry** | Error tracking | Crashes with context, credentials scrubbed |

### Testing

| Tool | Tests |
|---|---|
| **pytest** | 168 backend tests against real Postgres and Redis |
| **Playwright** | The full user journey in a real browser |
| **Locust** | 500 concurrent buyers, then a database check for correctness |

---

## 4. System architecture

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
    W -->|SMTP| M[Email]
```

| Component | Role |
|---|---|
| **Caddy** | The only public entry point: TLS, the React build, `/api` proxy, security headers (CSP, HSTS), request size cap. `/metrics` and `/health` aren't exposed publicly |
| **FastAPI** | All business logic. **Stateless**: anything shared lives in Postgres or Redis, so any number of copies can run |
| **PostgreSQL** | Every fact that matters: events, stock, bookings, payments, ledger, sessions, audit log |
| **Redis** | Speed and coordination. Nothing correctness-critical lives only in Redis |
| **Celery worker** | Webhook delivery, refunds for cancelled events, ticket and reminder emails, waitlist notices |
| **Celery beat** | The scheduler that triggers periodic jobs (section 7.12) |

**Why a monolith and not microservices?** One team, one deploy, and one
database transaction can cover booking + payment + ledger. The modules below
are where it would split later; splitting now would turn one database
transaction into a distributed one.

### Production topology

```mermaid
flowchart TB
    U[Users] -->|443| EIP[Elastic IP]
    subgraph EC2[EC2 instance]
        CA[Caddy] --> API[API: uvicorn, 2 workers]
        WK[Celery worker]
        BE[Celery beat]
        RD[(Redis, or ElastiCache)]
    end
    EIP --> CA
    API --> RDS[(RDS Postgres<br/>private, encrypted)]
    WK --> RDS
    API --> S3[(S3, private)]
```

- The database and S3 bucket aren't reachable from the internet.
- SSH is open only to the operator's IP (Terraform refuses `0.0.0.0/0`).
- Containers run as a non-root user.

---

## 5. Code architecture

### Folder structure

```
src/
  main.py            app setup: middleware, routers, exception handlers
  core/              shared infrastructure
    config.py        typed settings; refuses unsafe production config
    db.py            engine, sessions, timeouts, atomic_transaction()
    redis.py cache.py idempotency.py rate_limit.py circuit_breaker.py
    middleware.py    load shedding, request ids, metrics
    exceptions.py    domain errors → HTTP status codes
    metrics.py tracing.py observability.py health.py retention.py
  account/           users, roles, profile, data export and deletion
  auth/              login, sessions, refresh tokens, 2FA, password reset, email verification
  event/             events, ticket types, seats, reservations, check-in,
                     cancellation, transfer, waiting queue, live updates, time zones
  payment/           Razorpay orders, verification, webhook, refunds
  ledger/            double-entry accounts and entries, payouts
  promo/ waitlist/ webhook/ audit/ notify/
alembic/versions/    database migrations
tests/               pytest suite
frontend/            React app; e2e/ holds the browser journey
loadtests/           Locust load test, correctness check, scale check
infra/               Terraform for AWS
docker/              Dockerfiles, Caddy config, Prometheus/Grafana config
scripts/             seed demo data, make an admin, deploy script
```

### Layers inside each module

```mermaid
flowchart LR
    R[routes<br/>HTTP: parse, auth,<br/>rate limit] --> S[services<br/>business rules,<br/>transactions] --> Repo[repositories<br/>queries] --> M[models<br/>SQLAlchemy tables]
    R -.validates with.-> Sch[schemas<br/>Pydantic]
```

- **Routes** stay thin: read the request, check permissions, call a service.
- **Services** hold the rules and own the transaction boundary
  (`with atomic_transaction(db):` commits on success, rolls back on any error).
- **Repositories** hold the SQL, including locks.
- **Schemas** validate input (lengths, positive amounts, end after start,
  no nulls in updates) so services never see bad data.

**Why layers?** Business rules can be tested without HTTP, and the same
service is called from a route, a Celery task or a script.

### What happens to every request

```mermaid
flowchart LR
    In[Request] --> LS[Load shedding<br/>503 if this worker<br/>is saturated]
    LS --> CI[Request id,<br/>access log, metrics]
    CI --> D[Dependencies:<br/>DB session,<br/>current user]
    D --> H[Route handler]
    H --> EX[Exception handlers<br/>→ status codes]
```

**Errors are domain exceptions mapped to status codes in one place**
(`src/core/exceptions.py`):

| Exception | Status |
|---|---|
| Validation error (Pydantic) | 422 |
| `BadRequestException` | 400 |
| `AuthenticationErrorException` | 401 |
| `ForbiddenException` | 403 |
| `NotFoundException` (also for other users' resources) | 404 |
| `NoEnoughTicketException`, `IdempotencyConflictException`, unique-constraint race | 409 |
| `RateLimitedException` | 429 + `Retry-After` |
| Lock or statement timeout, pool exhausted, Redis down | 503 + `Retry-After` |
| `InternalInvariantError` ("can't happen") | 500, reported to Sentry |

---

## 6. Data model

```mermaid
erDiagram
    USER ||--o{ EVENT : organizes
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
    EVENT ||--o{ PROMO_CODE : ""
    TICKET_TYPE ||--o{ WAITLIST_ENTRY : ""
    USER ||--o{ WEBHOOK : registers
    WEBHOOK ||--o{ WEBHOOK_DELIVERY : ""
```

| Table | Holds | Key rule |
|---|---|---|
| `events` | Name, venue, start/end (venue wall-clock time), `timezone`, `high_demand`, cancellation | Times converted to UTC for every comparison with "now" |
| `ticket_types` | Price, `total_tickets`, `remaining_tickets` | `remaining_tickets` is **the** stock count; everything else is a copy |
| `seats` | Row and number per seated ticket type | A seat is taken exactly while a ticket points at it |
| `reservations` | A buyer's hold: quantity, status, `expires_at`, promo, check-in, pass version | Locked by payment, check-in, cancellation and transfer |
| `tickets` | One row per ticket | `UNIQUE(seat_id)`: one seat can't be sold twice |
| `transactions` | A completed payment | Always written with its ledger entries |
| `payment_orders` | Each Razorpay order: `created → paid / refunded` | Locked before the reservation, on every path |
| `ledger_accounts`, `ledger_entries` | Double-entry bookkeeping, running balance | Entries are append-only and come in balanced pairs |
| `promo_codes` | Percent off, `max_uses`, `used_count` | `CHECK (used_count <= max_uses)` |
| `waitlist_entries`, `webhooks`, `webhook_deliveries` | One feature each | Deliveries are an outbox written in the booking transaction |
| `users`, `roles`, `refresh_tokens`, `password_reset_tokens`, `email_verification_tokens`, MFA recovery codes | Accounts and sessions | Tokens stored only as SHA-256 hashes |
| `audit_events` | Security and money actions | Append-only, written in the same transaction as the action |
| `data_lookups` | Status values (confirmed, completed, sold...) | Seeded by a migration |

### A reservation's life

```mermaid
stateDiagram-v2
    [*] --> confirmed: reserve (hold 15 min)
    confirmed --> completed: paid
    confirmed --> canceled: hold expired, or buyer cancels
    completed --> refunded: buyer cancels before cutoff, or event cancelled
    completed --> completed: transferred (new holder, new pass)
```

---

## 7. Workflows, end to end

### 7.1 Sign-up, login and sessions

**Sign-up** (`POST /account/users/`): rate limited per IP → password checked
(length, common passwords, not containing your name, optionally Have I Been
Pwned) → bcrypt hash → account saved with an audit event → a verification
email is sent. Booking and creating events return 403 until the email is
verified.

**Login:**

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as API
    B->>A: POST /auth/login (email, password)
    A->>A: rate limit per IP; lockout after 5 failures per account
    alt 2FA enabled
        A-->>B: mfa_token (a short-lived, typed challenge)
        B->>A: POST /auth/login/2fa (mfa_token, 6-digit code)
    end
    A-->>B: access token (JSON) + refresh token (httpOnly cookie)
    Note over B: access token kept in memory only
    B->>A: API calls with Authorization: Bearer
    B->>A: on 401: POST /auth/refresh (cookie)
    A-->>B: new access token + rotated refresh cookie
```

Section 8.7 explains why tokens are stored this way.

### 7.2 Organizer sets up an event

1. `POST /events/` with name, venue, times and the venue's time zone
   (`Asia/Kolkata`). Aware times are converted to the venue's wall clock; an
   unknown zone or an event that's already over is refused.
2. `POST /events/{id}/ticket_types`: price and quantity. Under a lock on the
   event row, ticket types can't exceed the event's capacity. The Redis stock
   counter is seeded after commit.
3. Optional: a seat map (rows × seats per row), a photo (re-encoded, metadata
   stripped, max 5 MB), promo codes, webhooks.

### 7.3 Buyer browses

- `GET /events/` lists upcoming events, sorted by when they actually start
  across time zones (an expression index keeps that fast), with typo-tolerant
  search via `pg_trgm`.
- Pages are cached in Redis with versioned keys and served with ETags, so an
  unchanged page is a bodiless `304`.
- The event page opens a WebSocket for live ticket counts and seat maps.

### 7.4 Reserving (the most important flow)

Code: `src/event/routes/event.py` → `src/event/services/reservation.py`.

```mermaid
sequenceDiagram
    participant U as Buyer
    participant A as API
    participant R as Redis
    participant P as Postgres
    U->>A: POST /events/{id}/reservations<br/>Idempotency-Key: k
    A->>R: rate limit (30/min per user)
    A->>R: SET idem key NX (claim)
    alt key already completed
        A-->>U: replay stored response
    end
    opt high-demand event
        A->>R: consume queue admission
    end
    A->>P: BEGIN; claim promo use; INSERT reservation
    alt db_lock
        A->>P: SELECT ticket_type FOR NO KEY UPDATE
        A->>P: check remaining, INSERT tickets, UPDATE remaining
    else redis_atomic
        A->>R: Lua: if stock >= n then DECRBY
        A->>P: INSERT tickets; UPDATE ... WHERE remaining >= n
    end
    A->>P: COMMIT
    A->>R: bump cache version, publish live update,<br/>store response under k
    A-->>U: reservation (expires in 15 min)
```

Step by step:

1. **Auth:** JWT decoded; user loaded; its `token_version` must match the
   token's.
2. **Rate limit:** 30 per minute per user (per user, not IP, so an office
   behind one NAT can still buy).
3. **Email verified**, or 403.
4. **Idempotency:** a retry with the same key replays the first response.
5. **Checks:** ticket type belongs to the event; seats valid; event not
   cancelled or over.
6. **Waiting queue** admission for high-demand events.
7. **One transaction:** promo use, reservation, stock, tickets.
8. **After commit:** cache invalidated, live update published, response stored.

### 7.5 Paying

**Two providers** (`PAYMENT_PROVIDER`): `fake` completes instantly (tests,
demos, load tests); `razorpay` is the real flow:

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
        A->>A: verify HMAC signature
        A->>RZ: fetch payment (capture if only authorized)
        A->>A: settle(order, payment)
    and server path (browser may have closed)
        RZ->>A: webhook payment.captured, HMAC(body)
        A->>A: settle(order, payment)
    end
```

`settle()` locks the order row, then the reservation row, then in **one
transaction** records the payment, marks tickets sold, and writes the ledger
entries and the webhook outbox rows. After commit it queues the organizer
webhooks and the ticket email (once per payment, however many confirmations
arrive). Money captured for a hold that can no longer be fulfilled is
refunded automatically.

### 7.6 The ticket

- The QR code holds `TKT1.<reservation id>.<version>.<HMAC signature>`.
- Shown in "My tickets" and emailed as an attachment by a Celery task with
  retries.

### 7.7 Entry at the door

1. The organizer scans the QR; it's posted to `POST /events/{id}/checkin`.
2. The signature is checked first, so forged codes cost no database read.
3. The reservation row is locked: wrong event → 404; old pass version
   (transferred) → rejected; unpaid → rejected; already scanned → 409 with the
   time it was used.
4. `checked_in_at` is set. Two gates scanning one pass admit it once.

### 7.8 Cancellations and refunds

- **Buyer cancels a hold:** seats and promo use go back immediately.
- **Buyer cancels a paid booking** until 24 hours before the event (venue
  time, converted to UTC), unless already scanned in or received by transfer:
  Razorpay refund, ledger reversal and seat release in one transaction under
  the reservation lock.
- **Organizer cancels the event:** sales stop at once (202 Accepted), and a
  Celery task refunds every booking, one per transaction, so a crash part-way
  loses nothing. A beat job every 2 minutes finishes any run that was lost.
- **After a payout:** the refund claws back from the organizer and the fee
  account in the same 95/5 split, so the ledger stays balanced.

### 7.9 Transfer

Under the reservation lock, the booking moves to the recipient's account and
its pass version goes up. The sender's QR (and any screenshot of it) is
rejected at the door from that moment. Transferred tickets can't be refunded,
since the refund would go to the original payer.

### 7.10 Waitlist and reminders

- Sold out? Join a waitlist. When holds expire or bookings are cancelled, the
  longest-waiting people are emailed (`SKIP LOCKED`, so two workers never
  email anyone twice).
- A day before an event, every ticket holder gets a reminder; each event is
  claimed with a conditional update so overlapping runs can't double-send.

### 7.11 Payouts

`POST /ledger/events/{id}/payouts` moves each unpaid sale from the platform's
clearing account to the organizer (95%) and platform revenue (5%). Each sale
is re-checked under the account locks (a refund that just committed isn't
paid out), and each is paid at most once, so clicking twice is safe.

### 7.12 Background jobs

| Every | Job | Why |
|---|---|---|
| 5 s | Admit the next 50 users from each waiting queue | Turns a spike into a rate the database can handle |
| 30 s | Reconcile Redis stock counters with Postgres | Fixes drift if Redis lost a write |
| 60 s | Release expired holds | Unpaid seats go back on sale |
| 60 s | Re-queue overdue webhook deliveries | A crashed worker can't lose one |
| 2 min | Finish event cancellations | Refunds whose task was lost |
| 15 min | Day-before reminders | |
| Nightly | Delete expired sessions, tokens, old webhook logs and audit events in 1,000-row batches | Data growth; financial records are never deleted |
| On demand | Ticket emails, webhook delivery, event refunds, waitlist notices | Queued after commits |

---

## 8. Deep dives: the hard problems

### 8.1 Not overselling (the core question)

**The race:** two requests read `remaining = 1`, both decide there's enough,
both write `0`. Two tickets sold, one seat.

**Strategy 1, `db_lock` (default)**: `ReservationService._create_tickets_db_lock`

```sql
SELECT ... FROM ticket_types WHERE id = :id FOR NO KEY UPDATE;
-- check remaining >= n, insert tickets, remaining = remaining - n; COMMIT
```

The second request waits on the row lock until the first commits, then reads
the new value. Simple and always correct.

*Why `FOR NO KEY UPDATE` and not `FOR UPDATE`?* Inserting a ticket that
references `ticket_types` takes a `KEY SHARE` lock on that row (the foreign
key check). `FOR UPDATE` conflicts with `KEY SHARE`; `FOR NO KEY UPDATE`
doesn't. With `FOR UPDATE` you get deadlocks under load.

*Cost:* every buyer of one ticket type queues on one row.

**Strategy 2, `redis_atomic`**: `src/event/services/stock.py`

A Lua script does "if stock ≥ n then decrement" atomically (Redis runs a
script without interleaving). Sold-out requests are rejected in microseconds
without touching Postgres. The database update is still conditional:

```sql
UPDATE ticket_types SET remaining = remaining - n WHERE id = :id AND remaining >= n
```

So even if Redis is wrong, Postgres refuses the oversell. If the database
write fails, the Redis decrement is given back; a beat job reconciles every
30 s; if Redis is down, the booking falls back to `db_lock`.

**The line to remember:** *Redis is an accelerator, never the authority.*

**Proof:** 500 buyers for 50 tickets, both strategies: 50 sold, 0 errors, one
payment per ticket, ledger balanced (`loadtests/verify.py` checks the
database after each run).

**Reserved seats** add a second race (two buyers clicking seat A7), solved by
a database constraint: `UNIQUE(seat_id)` on `tickets`. One insert wins, the
other gets 409. Test: 20 simultaneous buyers for one seat, exactly one wins.

### 8.2 Idempotency (no double booking from retries)

`src/core/idempotency.py`. The client sends a random `Idempotency-Key` per
action and reuses it on retry.

| Situation | Result |
|---|---|
| First request | Claimed with `SET NX` (atomic), runs, response stored for 24 h |
| Retry after success | Stored response replayed; nothing runs again |
| Retry while the first is still running | 409 "still processing" |
| Same key, different body | 409 |
| First request failed | Claim deleted, so a retry starts fresh |
| Redis down | 503 Retry-After: **fail closed**, because a duplicate could cost money |

The key is scoped by user and path. A second, independent guard: payment
locks the reservation and checks its status, so even two different keys
can't pay twice.

### 8.3 Payments

`src/payment/services.py`

- **The server sets every price.** The client's amount must equal
  `price × quantity − discount`; the Razorpay order amount comes from the
  server.
- **Signatures:** Checkout's HMAC is checked with a constant-time compare,
  then Razorpay is asked directly that the payment is captured for that
  amount. The webhook's HMAC covers the raw body bytes.
- **Lock order:** order row, then reservation row, on every path, so the
  browser and webhook racing can't deadlock.
- **Never keep money for nothing:** expired hold, already paid, or price
  changed → automatic refund.
- **Razorpay down:** a circuit breaker fails calls fast instead of tying up
  workers.

### 8.4 The ledger (double-entry bookkeeping)

`src/ledger/services.py`. Every money movement is a debit and a credit of the
same amount, written in the **same transaction** as the payment, so a payment
can't exist without its entries and all balances always sum to zero.

- Purchase: customer → platform clearing account.
- Payout: clearing → organizer (95%) and → platform revenue (5%).
- Accounts are locked in id order, so concurrent postings can't deadlock.

**Scaling story:** tracing showed every purchase summing the clearing
account's entire history under a lock: 25.7 ms at 200k entries and growing.

1. **Running balances:** `UPDATE accounts SET balance = balance + x RETURNING
   balance`, O(1) instead of summing history.
2. **Hot-account sharding:** one clearing account is one row every purchase
   queues on. It's split into 8 shards picked by the transaction id; the real
   balance is their sum. Payment companies use the same trick.

Result: 25.7 ms → 1.4 ms per posting, payment p50 under load 880 → 220 ms.

### 8.5 Flash-sale traffic

**Waiting queue** (`src/event/services/waiting_queue.py`): buyers join a Redis
sorted set (score = join time); a Lua script admits 50 every 5 s, popping and
granting admission in one atomic step. One admission buys one reservation.

**Caching** (`src/core/cache.py`): versioned keys. A write bumps the version
instead of deleting keys. *Why not delete on write?* A slow reader can load
old data, you delete the key, then the reader writes the old data back. With
versions, the slow reader writes under an old version nobody reads. Bookings
never read the cache, so a stale page can't cause an oversell.

**HTTP caching:** ETags on public reads; unchanged → `304 Not Modified`.

**Live updates** (`src/event/live.py`): each API worker subscribes to a Redis
pub/sub channel per event and forwards to its WebSockets, so a booking on one
worker reaches browsers on every worker (77 ms measured). Updates are
**coalesced into 200 ms windows**: publishing on every booking cost about 25%
throughput.

### 8.6 Promo codes, passes, transfers

- **Promo limit:** one statement,
  `UPDATE ... SET used_count = used_count + 1 WHERE id = :id AND used_count < max_uses`.
  Postgres serializes updates to a row, so exactly one request takes the last
  use. Test: 30 buyers, 5 uses, exactly 5 win.
- **Passes** are HMAC-signed with a key derived for that purpose only; the
  version inside the signature makes transfers invalidate old passes.

### 8.7 Security

- **Two tokens.** The access token (short-lived JWT) lives only in JavaScript
  memory, not localStorage, so a script injected into the page can't steal a
  stored credential. The refresh token is in an **httpOnly, SameSite=Strict
  cookie** sent only to `/api/v1/auth`.
- **Refresh rotation with reuse detection.** Each refresh retires the old
  token. A retired token coming back means it was copied, so that login is
  revoked. A 10-second grace handles two tabs refreshing at once.
- **Instant revocation.** Each JWT carries `token_version`; a password change
  or "sign out everywhere" bumps it.
- **Passwords:** bcrypt; NIST 800-63B policy; optional Have I Been Pwned check
  sending only 5 characters of the hash.
- **Two-factor:** TOTP from RFC 6238, checked against the RFC's test vectors,
  with replay protection and hashed recovery codes.
- **Authorization:** non-owners get **404, not 403**, so attackers can't tell
  what exists.
- **Abuse:** Redis rate limits and per-account lockout (5 failures / 15 min).
- **Webhooks:** HMAC-signed with a timestamp; URLs that resolve to private or
  cloud-metadata addresses are refused (SSRF).
- **Uploads:** size and pixel-dimension limits (decompression bombs),
  re-encoded to strip metadata.
- **Platform:** CSP, HSTS, `X-Frame-Options: DENY`; the app refuses to start
  in production with a weak secret, fake payments or rate limiting off; CI
  runs pip-audit, npm audit and Bandit.

### 8.8 When things fail

| Failure | What happens |
|---|---|
| Redis down | Pages and logins work (cache and limiter fail open); bookings fall back to row locks; idempotent writes and the queue return 503 (fail closed) |
| Database slow | Lock (5 s), statement (10 s) and idle-transaction (30 s) timeouts become `503 Retry-After`, not hangs |
| Too many requests | Each worker caps in-flight requests and sheds the rest instantly |
| Razorpay down | Circuit breaker opens after repeated failures, then lets one probe through. State in Redis, so all workers trip together |
| API crashes after the customer paid | Razorpay's webhook settles the order |
| Celery worker down | Webhooks wait in the outbox table; bookings and payments unaffected |
| Organizer's webhook endpoint down | 6 attempts with exponential backoff; a circuit per host |

**The principle:** fail open where the cost is a slow page; fail closed where
the cost is a duplicate charge.

### 8.9 Time zones

Events store the venue's wall-clock time plus an IANA zone name. Every
comparison with "now" (listing, booking, refund cutoff, reminders,
retention) converts to UTC, in Python and in SQL. Old zone names browsers
still send (`Asia/Calcutta`) are mapped to current ones, and names Postgres
doesn't know are refused, since they'd break every query touching the row.

---

## 9. Frontend

`frontend/src/`

| Part | What it does |
|---|---|
| `App.tsx` | Routes: events, event detail, checkout, my tickets, organizer pages, account, auth pages. `RequireAuth` guards signed-in and organizer-only routes |
| `api.ts` | One typed function per endpoint. Keeps the access token in memory, refreshes once on a 401 and retries, serializes refreshes across tabs with the Web Locks API, sends an `Idempotency-Key` per booking or payment, turns API errors into readable messages |
| `auth.tsx` | Restores the session from the refresh cookie on page load |
| `live.ts` | WebSocket hook for live stock, reconnecting with exponential backoff |
| `pages/` | Checkout with a hold countdown, Razorpay or demo payment, QR tickets, organizer dashboard with analytics, door check-in, promo codes, seat maps, time zone editing |

Built with Vite into static files that Caddy serves; in development Vite
proxies `/api` to FastAPI.

---

## 10. Testing strategy

| Level | What | Why it matters |
|---|---|---|
| **Backend (pytest), 168 tests** | Real Postgres and Redis | Row locks and Lua scripts are the things under test; mocks would prove nothing |
| **Race tests** | Threads fire simultaneous requests; assert exactly N succeed (one seat, five promo uses, two gates, verify vs webhook) | Concurrency bugs don't show up in one-at-a-time tests |
| **Failure tests** | Redis down, held row locks, open circuits, lost webhooks | Proves the failure table in 8.8 |
| **Browser journey (Playwright)** | Organizer creates an event and sets its time zone, buyer pays, organizer checks in, second scan rejected, refunds, sign out everywhere | Proves frontend and backend work together |
| **Load test (Locust)** | 500 buyers for 50 tickets, then a database check | Correctness under real contention |
| **Scale check** | 3 API replicas behind a load balancer | Rate limits, idempotency, live updates and stock hold across instances |
| **Migrations** | `alembic upgrade head` on an empty database, then `alembic check` | Models and schema can't drift |

---

## 11. Observability and operations

- **Logs:** JSON, one access line per request, with a `request_id` that
  follows the request into the Celery tasks it queues.
- **Metrics** (Prometheus): requests and latency by route *template* (so
  labels stay bounded), tickets reserved, sold out, payments by outcome,
  check-ins by outcome, rate limits, Redis fallbacks, overload, circuit events.
- **Alerts** (9 rules, unit-tested with promtool): API down, high error rate,
  slow bookings, Redis degraded, refund spike, credential stuffing, stolen
  session token, circuit open, overloaded.
- **SLOs:** 99.5% of requests succeed per 30 days; 95% of reservations under
  1 s; zero oversells or double charges.
- **Tracing:** OpenTelemetry across HTTP, SQL, Redis, outbound calls and
  Celery, viewed in Jaeger.
- **Errors:** Sentry, tagged with request id and release, with credentials
  scrubbed (a test checks).
- **Health:** `/health/live` (restart if failing) and `/health/ready`
  (Postgres and Redis; stop sending traffic if failing).
- **Audit log:** sign-ins, failures, revoked sessions, detected token theft,
  password changes, admin actions, refunds, cancellations, payouts.
- **Runbook:** [RUNBOOK.md](RUNBOOK.md) says what to do for each alert.

---

## 12. Running it locally

```bash
cp .env.example .env
docker compose up --build -d          # db, redis, api, web, worker, beat, pgadmin
docker compose exec api alembic upgrade head
docker compose exec api python -m scripts.seed_demo
```

| | URL |
|---|---|
| Web app | http://localhost:5173 |
| API docs | http://localhost:8000/docs |

Demo logins (password `demo12345`): `organizer@demo.com`, `priya@demo.com`.

| Task | Command |
|---|---|
| Backend tests | `docker compose exec api pytest` |
| Browser journey | `cd frontend && npm ci && npx playwright install chromium && npm run e2e` |
| Load test | `loadtests/run.sh db_lock` or `loadtests/run.sh redis_atomic` |
| Monitoring | `docker compose -f compose.yaml -f compose.monitoring.yaml up -d` |
| New migration | `docker compose exec api alembic revision --autogenerate -m "..."` |
| Make an admin | `docker compose exec api python -m scripts.make_superuser you@example.com` |

**Compose files:** `compose.yaml` (development), `compose.prod.yaml` (+
`compose.prod.redis.yaml`), `compose.monitoring.yaml` (Prometheus, Grafana,
Jaeger), `compose.scale.yaml` (3 replicas + load balancer),
`compose.loadtest.yaml` (Locust).

---

## 13. CI/CD and deployment

### Every push (GitHub Actions, `ci.yml`)

```mermaid
flowchart LR
    P[push / PR] --> T[test: migrations,<br/>alembic check, pytest]
    P --> F[frontend: typecheck, build]
    P --> E[e2e: browser journey]
    P --> L[lint: ruff]
    P --> S[scale: 3 replicas]
    P --> SEC[security: pip-audit,<br/>npm audit, Bandit]
    P --> D[delivery: actionlint,<br/>shellcheck, deploy-script test]
    P --> M[monitoring: promtool]
    P --> TF[terraform validate]
```

### After CI passes on `main` (`deploy.yml`)

```mermaid
flowchart LR
    G[CI green on main] --> I[build API and web images<br/>tagged with the commit SHA]
    I --> R[push to GHCR]
    R --> Q{DEPLOY_ENABLED?}
    Q -->|yes| SSH[SSH to EC2]
    SSH --> DS[deploy.sh:<br/>pull → migrate → start]
    DS --> H{health check}
    H -->|ok| K[keep; record tag]
    H -->|fail| RB[roll back to<br/>previous SHA]
```

- **SHA tags** mean every deploy is an exact, known build, and rollback is
  "start the previous tag".
- **Rollback restores code, not the database**, so migrations are written to
  be backward compatible (expand now, remove later). Indexes are built
  `CONCURRENTLY` so a migration never blocks writes.
- The `production` environment can require a manual approval.

### Infrastructure (Terraform, `infra/`)

EC2 instance with an Elastic IP, RDS Postgres (private, encrypted, backups,
deletion protection), a private S3 bucket reached through the instance role,
optional ElastiCache (two nodes across availability zones, TLS), security
groups that only let the API reach the database, and a monthly budget alert.

---

## 14. Scaling

**Today:** stateless API, proven with 3 replicas in CI.

| Load | What breaks first | Change |
|---|---|---|
| ~10× | Hot-row lock waits; database connections | `redis_atomic` and the waiting queue for busy events; PgBouncer |
| ~10× reads | Browsing | Already cached with ETags; add a CDN |
| ~100× | One API server | More instances behind a load balancer (already stateless) |
| ~100× | One Postgres | Read replicas for browsing and analytics; bookings stay on the primary |
| ~100× | One Redis | Redis Cluster; keys are per event, so they shard naturally |
| Beyond | One database | Partition by event: a flash sale only touches one event's rows |
| Ledger growth | Table size | Append-only, so partition by month and archive |

Lists use `limit`/`offset`; past ~10k rows, keyset pagination on
`(starts_at, id)` would avoid deep scans.

---

## 15. Debugging stories

Interviewers ask "tell me about a hard bug". Use STAR: situation, task,
action, result.

**1. The connection-pool deadlock (found by the load test).**
*Situation:* under 500 concurrent buyers, the API froze with timeouts and no
errors. *Action:* FastAPI runs sync endpoints in a thread pool. The auth
dependency took a database connection, then the endpoint waited for a free
thread. Under load, every connection was held by a request waiting for a
thread, and every thread was waiting for a connection. *Fix:* the auth
dependency returns its connection before the endpoint runs (`db.close()` in
`UserService.get_current_user`), and handlers release connections before
serializing responses. *Result:* zero failed requests at 500 concurrent
buyers.

**2. The ledger hot spot (found by tracing).** *Situation:* payment latency
grew over time. *Action:* a trace showed one SQL statement dominating:
summing the clearing account's whole history under a lock every purchase
shares. *Fix:* running balances plus 8-way sharding (8.4). *Result:* 25.7 ms →
1.4 ms per posting; payment p50 880 → 220 ms.

**3. A smaller one, if asked for a third:** the ticket email with the QR pass
was only sent on the test payment path, so real Razorpay buyers never got it.
It had also used an in-process background task, lost if the server restarts.
It's now a Celery task with retries, queued once per payment after the
commit, from both the browser and webhook paths, with a test that a
duplicate webhook doesn't send it twice.

---

## 16. Numbers to remember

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

## 17. Trade-offs

| Decision | Alternative | Why |
|---|---|---|
| Pessimistic row lock | Optimistic locking (version + retry) | Under heavy contention optimistic locking becomes a retry storm; a lock queues buyers |
| Redis counter + database backstop | Redis as the only stock record | Redis can lose writes; the database constraint makes oversell impossible anyway |
| Hold then pay | Pay first | Paying and then finding seats gone is worse; 15-minute holds are the norm |
| Versioned cache keys | Delete on write | Delete-on-write has a stale-repopulation race |
| Fixed-window rate limits | Sliding window / token bucket | Up to 2× burst at edges is fine for abuse protection; one atomic call |
| Outbox table for webhooks | Publish to the queue in the request | The delivery commits with the booking, so a queue outage can't lose it |
| JWT + version claim | Server-side sessions | Stateless scaling, still revocable with one read we already do |
| Monolith with modules | Microservices | One transaction covers booking, payment and ledger |
| Store venue time + zone | Store UTC only | Organizers think in local time; a stored zone survives daylight-saving changes |
| Offset pagination | Keyset | Fine at this size; switch past ~10k rows |

---

## 18. Interview questions, with answers

**How do you prevent overselling?** Section 8.1. Lead with "the database is
the authority": row lock or conditional update, with Redis only as a fast
pre-check.

**What if the same user double-clicks Pay?** The idempotency key replays the
first response, and the reservation row lock plus status check stops a second
payment even with different keys.

**What if Razorpay charges the customer and your server crashes?** Razorpay's
signed webhook arrives and settles the order. The browser isn't needed.

**What if the webhook and the browser confirm the same payment at once?**
Both call `settle()`, which locks the order row first; the second sees `PAID`
and returns the same result. Same lock order on every path, so no deadlock.

**Why both Redis and Postgres?** Postgres for truth (transactions,
constraints); Redis for speed and coordination across workers. Nothing
correctness-critical lives only in Redis.

**What happens if Redis goes down?** Section 8.8: fail open for reads and
logins, fail closed for idempotency.

**How would you scale this 100×?** Section 14.

**Where is the bottleneck today?** The hot row: every buyer of one ticket
type contends for one lock. `redis_atomic` moves that contention into a
microsecond Redis call.

**How do you stop price tampering?** The server computes the amount; the
client's must match exactly; the Razorpay order amount is set by the server.

**How does a hold expire?** A beat job every 60 s finds expired holds,
deletes their tickets and returns stock and promo uses in one transaction,
then updates Redis and notifies the waitlist.

**Why the refresh token in a cookie but the access token in memory?** Section
8.7: an injected script can never read the httpOnly cookie, and what it can
reach in memory expires in minutes.

**How do you test concurrency?** Real Postgres and Redis, threads firing
simultaneous requests, assertions that exactly N succeed, plus the load test
checking the database afterwards.

**Why 404 instead of 403 for other people's events?** A 403 confirms the
event exists.

**How do you handle time zones?** Section 8.9.

**How do you deploy without downtime, and roll back?** Section 13.

**Why FastAPI over Django?** Section 3: validation, async WebSockets, and
precise control over SQL locking through SQLAlchemy.

**Why Celery over FastAPI background tasks?** Background tasks die with the
process; Celery jobs survive restarts, retry with backoff and run on a
schedule. Section 15, story 3, is a real example.

**What would you do differently?** Section 19.

---

## 19. Known weaknesses

Naming your own limits is a strong signal. These are real:

- **One Postgres primary.** Fine at this scale; section 14 is how it grows.
- **Fixed-window rate limits** allow bursts at window edges (deliberate).
- **Webhook SSRF check** can't stop DNS changing between the check and the
  connection; that needs blocking at the network level.
- **Status lookups** (`data_lookups`) are queried on each booking instead of
  cached in memory: a few extra fast queries per request.
- **No web application firewall**; a hosting choice (for example AWS WAF).
- **Single currency (INR).**

---

## 20. Before the interview

1. **Run it:** start it locally, seed demo data, and click through a booking,
   payment, check-in and refund yourself.
2. **Read these files in order:** `src/event/services/reservation.py`,
   `src/event/services/stock.py`, `src/core/idempotency.py`,
   `src/payment/services.py`, `src/ledger/services.py`, `src/core/cache.py`,
   `src/auth/sessions.py`.
3. **Run one race test and read it:** `pytest tests/test_correctness.py -v`.
4. **Draw the architecture diagram from memory** until it takes under two
   minutes.
5. **Practise the 30-second pitch out loud** until it sounds like you, not
   like this page.

**About the job market:** this project shows depth most fresher projects
don't: concurrency, payments, failure handling and measurement. It carries the
"tell me about a project" round with room to spare. Offers still depend on the
rest of the interview (DSA, CS fundamentals, communication) and on defending
each part of this project under questioning. Spend as much time on those as
on this.
