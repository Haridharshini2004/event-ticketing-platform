# Event Ticketing Platform

<div align="center">

<!-- ![Project Logo](https://via.placeholder.com/150x150/0066cc/ffffff?text=LOGO) -->

**Full-stack event ticketing: a FastAPI backend that stays correct under flash-sale traffic, with a React frontend**

[![CI](https://github.com/Haridharshini2004/event-ticketing-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/Haridharshini2004/event-ticketing-platform/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-brightgreen.svg)](https://fastapi.tiangolo.com)
[![React](https://img.shields.io/badge/React-18-61dafb.svg)](https://react.dev)
[![Docker](https://img.shields.io/badge/Docker-20.10+-blue.svg)](https://docker.com)

Extends [degisew/event_ticketing_fastapi](https://github.com/degisew/event_ticketing_fastapi) (MIT) by Degisew Mengist.

</div>

## Overview

An event ticketing platform built to stay correct under flash-sale traffic: no overselling, no double charges, and a ledger that always balances. Buyers browse events, hold seats for 15 minutes, pay and get a QR entry pass. Organizers create events, track sales and check people in at the door.

| Browse events | Book | Pay |
|---|---|---|
| ![Events](docs/screenshots/home.png) | ![Event detail](docs/screenshots/event-detail.png) | ![Checkout](docs/screenshots/checkout.png) |
| **QR entry pass** | **Organizer dashboard** | **Mobile** |
| ![Ticket QR](docs/screenshots/ticket-qr.png) | ![Organizer dashboard](docs/screenshots/organizer-dashboard.png) | ![Mobile](docs/screenshots/mobile.png) |

**Interview guide:** [docs/INTERVIEW_GUIDE.md](docs/INTERVIEW_GUIDE.md) explains the project as you'd present it: the pitch, a request walked end to end, each design decision and its trade-off, the measured numbers, likely questions with answers, and known weaknesses.

**Design doc:** [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) covers the requirements, request flows (with sequence diagrams), correctness guarantees, the security model, failure modes, scaling to 100×, and the trade-offs behind each decision.

**What this fork adds** to the original CRUD app (see the commit history):

- Two interchangeable anti-overselling strategies (Postgres row locks, Redis Lua atomic counters), compared under a 500-buyer Locust load test
- Idempotent booking and payment (`Idempotency-Key`), and a double-entry ledger with organizer payouts
- Razorpay checkout with signature verification, a signed webhook, and automatic refunds for payments that can't be fulfilled
- Virtual waiting queue for high-demand events, and a versioned Redis read cache
- HMAC-signed organizer webhooks with exponential-backoff retries and SSRF protection
- Organizer analytics, JSON logs with request IDs carried into Celery tasks
- Admin-only endpoints, organizer-only event data, and restricted sign-up roles
- HMAC-signed QR entry passes with single-use check-in (two gates scanning one pass admit it once)
- React + TypeScript frontend: browsing, seat holds with a countdown, Razorpay or demo checkout, QR tickets, and an organizer dashboard with analytics and door check-in
- Browser end-to-end test of the whole journey in CI, alongside the backend tests
- Authentication done properly: access token in memory plus a rotating refresh token in an httpOnly SameSite cookie with reuse detection, password reset that doesn't reveal which emails exist, a NIST-style password policy with a live strength meter, and a "where you're signed in" page to sign out any device
- Security hardening: Redis rate limits with per-account login lockout, revocable JWTs (log out everywhere, password change), strict input validation, production config guards, CSP and security headers, and dependency and code scanning in CI (pip-audit, npm audit, Bandit)
- Resilience: with Redis down, pages and logins keep working, bookings fall back to Postgres row locks, and writes that can't be made safe return `503 Retry-After`, each covered by a test
- Reserved seating: organizers create seat maps, buyers pick exact seats, and a database uniqueness rule makes it impossible to sell one seat twice (20 simultaneous buyers for one seat: exactly one wins)
- Live availability over WebSockets: counts and seat maps update in every open browser (77 ms measured), fanned out across API workers through Redis pub/sub and coalesced so a flash sale doesn't overload the database
- Promo codes with a use limit that holds under concurrency (30 buyers racing for 5 uses: exactly 5 succeed), ticket transfer that invalidates the sender's QR pass, a waitlist for sold-out tickets, and day-before reminder emails
- Accounts: email verification before booking, two-factor sign-in with authenticator apps (TOTP implemented from the RFC and checked against its test vectors, with replay protection and recovery codes), typo-tolerant search (`pg_trgm` + GIN index), and data export and account deletion (GDPR / DPDP Act)
- Resilience and scale: bounded waits (lock, statement, pool) and load shedding turn overload into `503 Retry-After`; Redis-backed circuit breakers for Razorpay and webhooks; ETags with 304s; OpenTelemetry tracing across API, Postgres, Redis and Celery (Jaeger); 3 API replicas behind a load balancer verified in CI; nightly batched data retention
- Ledger scaling: a trace exposed that every purchase re-summed the platform account's whole history under a global lock. Fixed with running balances and 8-way hot-account sharding: 25.7 ms → 1.4 ms per posting, and payment latency under load 880 → 220 ms
- Cancellations and refunds: buyers cancel for a full refund until 24 h before the event; organizers cancel events and every buyer is refunded in the background. Gateway refund, ledger reversal (or claw-back after payout) and seat release happen atomically under the same lock as payment and check-in
- Production operations: audit log, Sentry (with tested credential scrubbing), Prometheus alerts with promtool unit tests, a Grafana dashboard, SLOs and a [runbook](docs/RUNBOOK.md), and CI/CD that ships SHA-tagged images with automatic rollback
- Database performance: 12 foreign-key indexes built `CONCURRENTLY` (up to ~870× faster at 500k rows), paginated lists, N+1 queries removed
- Observability: Prometheus metrics (HTTP by route template, tickets, payments, check-ins, rate limits, Redis fallbacks) and liveness/readiness health checks
- AWS deployment as code: Terraform for EC2, RDS, S3, optional ElastiCache and a budget alert; Caddy for HTTPS
- A connection-pool deadlock found by the load test and fixed (commit "Add Locust load test")

**Original features**:

- Secure JWT authentication and role-based access control.
- Containerized deployment with Docker.
- Background processing with Celery (webhooks, queue admission, expiry) and FastAPI BackgroundTasks (email).
- QR code ticket generation and sending them through email.
- Ticket booking before payment with expiration time.

<!-- **Links**:

- **Portfolio**: [Portfolio](https://degisew-portfolio.netlify.com)
- **GitHub**: [GitHub](https://github.com/degisew)
- **LinkedIn**: [LinkedIn](https://linkedin.com/in/degisew-mengist) -->

## Table of Contents

- [Overview](#overview)
- [Quick Start](#quick-start)
- [Project Structure](#project-structure)
- [Setup](#setup)
- [API Reference](#api-reference)
- [Architecture](#architecture)
  <!-- - [Testing](#testing) -->
- [Deployment](#deployment)

## Quick Start

```bash
git clone https://github.com/Haridharshini2004/event-ticketing-platform.git
cd event-ticketing-platform
cp .env.example .env            # dummy development values; edit as needed
docker compose up --build -d
docker compose exec api alembic upgrade head
docker compose exec api python -m scripts.seed_demo   # optional demo data
```

| | URL |
|---|---|
| Web app | http://localhost:5173 |
| API docs (Swagger) | http://localhost:8000/docs |
| pgAdmin | http://localhost:8001 |

Demo logins (password `demo12345`): `organizer@demo.com` (organizer), `priya@demo.com` (attendee).

## Project Structure

```bash
├── alembic/               # Alembic migrations Configurations
├── docker
│     └── dev/          
│          └── Dockerfile # FastAPI API Dockerfile for development environment
├── frontend/             # React + TypeScript app (Vite); e2e/ holds the browser journey test
├── infra/                # Terraform for AWS
├── loadtests/            # Locust load test and post-run checks
├── src/                  # FastAPI apps: account, auth, event, payment, ledger, webhook
├── tests/                # pytest suite (real Postgres and Redis)
├── docs/screenshots/     # README images
├── scripts/              # make_superuser, seed_demo
├── .env                  # Environment variables (you will create this)
├── compose.yaml          # Docker Compose configuration file
└── README.md             # This README file
```

## Setup

<details>
<summary><strong>Show Setup Details</strong></summary>

### Prerequisites

- Python 3.10+
- Docker 20.10+ & Docker Compose 1.29+
- PostgreSQL 14+ (for local setup)
- Git 2.30+

### Instructions

1. **Clone the Repository**:

   ```bash
   git clone https://github.com/Haridharshini2004/event-ticketing-platform.git
   cd event-ticketing-platform
   ```

2. **Configure Environment**:

   ```bash
   Create a .env file with-in your root project directory and store secure values.
   ```

   Example `.env`:

   ```bash
   # Database
   POSTGRES_USER=your_db_user
   POSTGRES_PASSWORD=your_db_password
   POSTGRES_DB=your_db_name

   # FastAPI
   SECRET_KEY=your_secret_key
   ALGORITHM=HS256

   # Optional: pgAdmin
   PGADMIN_DEFAULT_EMAIL=admin@example.com
   PGADMIN_DEFAULT_PASSWORD=your_pgadmin_password
   ```

3. **Run the Application**:
   - **Docker (Recommended)**:

     ```bash
     docker compose up --build
     ```

   - **Local Development**:

     ```bash
     python -m venv venv
     source venv/bin/activate
     pip install -r requirements/dev.txt
     fastapi dev main.py
     ```

4. **Access Services**:
   - API: [http://localhost:8000](http://localhost:8000)
   - API Docs: [http://localhost:8000/docs](http://localhost:8000/docs)
   - pgAdmin (if included): [http://localhost:8001](http://localhost:8001)

</details>

## API Reference

<details>
<summary><strong>Show API Reference</strong></summary>

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/v1/account/users` | POST | Register a new user |
| `/api/v1/account/users/profile/edit` | PATCH | Update current user profile |
| `/api/v1/events` | GET | List all events |
| `/api/v1/events` | POST | Create a new event |
| `/api/v1/events/{id}/reservations` | POST | Reserve a ticket for a specific event |
| `/api/v1/reservations/{id}/payments` | POST | Instant payment (only with `PAYMENT_PROVIDER=fake`) |
| `/api/v1/reservations/{id}/payments/razorpay/order` | POST | Create a Razorpay order for the reservation |
| `/api/v1/reservations/{id}/payments/razorpay/verify` | POST | Confirm a completed Razorpay Checkout |
| `/api/v1/payments/razorpay/webhook` | POST | Razorpay `payment.captured` webhook (HMAC-signed) |
| `/api/v1/reservations/me` | GET | Get all reservations for a current user|
| `/api/v1/event/{id}/ticket_types` | GET | List all available ticket types for a specific event |

**Full Docs**: [http://localhost:8000/docs](http://localhost:8000/docs)

</details>

## Correctness Guarantees

**Stock strategy** (`STOCK_STRATEGY` env var). Both prevent overselling.

| Value | How it works | Trade-off |
|-------|--------------|-----------|
| `db_lock` (default) | `SELECT ... FOR NO KEY UPDATE` on the ticket type row | Simple and always consistent, but buyers of one ticket type queue on a row lock |
| `redis_atomic` | Lua check-and-decrement in Redis, then a conditional DB update | Sold-out requests are rejected without locking the DB, but needs a reconciliation job (Celery beat, every 30s) to correct drift |

**Idempotency**: reserving and paying require an `Idempotency-Key` header. Retries with the same key and body replay the first response; a different body returns 409.

**Ledger**: each purchase writes a balanced debit/credit pair in the same DB transaction. `POST /api/v1/ledger/events/{event_id}/payouts` settles to the organizer, less a 5% fee.

**Tests**:

- Backend: `docker compose exec api pytest`
- Browser journey (organizer creates an event, a buyer pays, the organizer checks them in, a second scan is rejected): `cd frontend && npm ci && npx playwright install chromium && npm run e2e`

CI runs both on every push, plus a frontend typecheck/build and `terraform validate`.

## Payments and Access

**Payments** (`PAYMENT_PROVIDER`). `fake` (default) completes `POST /reservations/{id}/payments` instantly and is used by tests and load tests. `razorpay` turns that endpoint off and uses Razorpay Checkout:

1. `POST .../payments/razorpay/order`: the server prices the reservation and returns `order_id`, `amount` (paise), `currency` and `key_id` for Checkout.
2. The browser runs Checkout, then posts its `razorpay_order_id`, `razorpay_payment_id` and `razorpay_signature` to `.../razorpay/verify`. The server checks the signature, confirms the payment with Razorpay (capturing it if only authorized) and issues the tickets.
3. Razorpay's signed `payment.captured` webhook does the same, for buyers who close the tab before step 2.

Both paths are idempotent per payment. A captured payment that can't become tickets (reservation expired or already paid, or price changed) is refunded automatically.

**Access**: sign-up accepts only roles marked `self_assignable` (seeded: attendee, organizer). Creating roles or lookups and listing users needs an admin; there is no API to become one:

```bash
docker compose exec api python -m scripts.make_superuser you@example.com
```

## Traffic, Integrations, and Operations

**Waiting queue**: for events with `high_demand: true`, buyers call `POST /api/v1/events/{id}/queue/join`, poll `/queue/status`, and can reserve once admitted. Celery beat admits `WAITING_QUEUE_ADMIT_BATCH_SIZE` users every 5s. One admission buys one reservation.

**Caching**: event list, event detail, and ticket type list are cached in Redis under versioned keys. A write bumps the version after commit, so a slow reader cannot put stale data back (a risk with delete-on-write).

**Webhooks**: register with `POST /api/v1/webhooks/`. Bookings are delivered with `X-Signature: sha256=HMAC(secret, "<X-Timestamp>.<body>")`, retried with exponential backoff up to 6 attempts. Delivery is at least once: de-duplicate on `X-Delivery-ID`. Private and metadata addresses are rejected.

**Analytics**: `GET /api/v1/events/{id}/analytics` (organizer only) returns revenue, attendance, sell-through, and running daily revenue.

**Observability**: JSON logs with a `request_id` shared by the API request (`X-Request-ID`) and the Celery tasks it enqueues.

**Deployment**: see [DEPLOY.md](DEPLOY.md).

## Load Test

500 buyers compete for 50 tickets against 4 API workers:

```bash
loadtests/run.sh db_lock
loadtests/run.sh redis_atomic
```

The script recreates the app containers, runs Locust, then checks the database. Two runs of each on one development machine (API, database, and load generator together, so compare the strategies rather than treating these as capacity figures):

| Strategy | Failed requests | Reserve median | Requests/s | Sold / stock |
|----------|-----------------|----------------|------------|--------------|
| `db_lock` | 0 | ~1.0 s | ~205-215 | 50 / 50 |
| `redis_atomic` | 0 | ~1.1 s | ~220-245 | 50 / 50 |

Measured on one laptop with everything (API, database, Redis, load generator) on it, so treat these as relative numbers. Run-to-run noise there is about ±25%. Running the pre-feature commit on the same day gave 217 (`db_lock`) and 261 (`redis_atomic`) req/s: `db_lock` is unchanged, `redis_atomic` is within that noise, and turning live updates on or off made no measurable difference.

If port 6379 is taken, set `REDIS_HOST_PORT`.

## Architecture

**Tech Stack**:

- **Backend**: FastAPI, SQLAlchemy 2, Alembic, Pydantic v2
- **Frontend**: React 18, TypeScript, React Router, Vite (no UI library; hand-written CSS with dark mode)
- **Data**: PostgreSQL 16, Redis 7
- **Background work**: Celery worker and beat
- **Payments**: Razorpay
- **Testing**: pytest against real Postgres and Redis, Playwright browser journey, Locust load tests, GitHub Actions CI
- **Infrastructure**: Docker, Terraform (AWS EC2, RDS, S3, ElastiCache, Budgets), Caddy

<!-- ## Testing

<details>
<summary><strong>Show Testing Details</strong></summary>

```bash
# Run tests With coverage
docker compose exec api pytest

- 85%+ test coverage with `pytest` and `coverage.py`.
- Includes unit tests (models, utilities) and integration tests (API endpoints).
```

</details> -->

## Deployment

See [DEPLOY.md](DEPLOY.md) for AWS (Terraform).

## License

MIT License. See [LICENSE](LICENSE).

<div align="center">

**⭐ Star this repo if you found it useful!**

Extended by [Haridharshini](https://github.com/Haridharshini2004), from the original by [Degisew Mengist](https://github.com/degisew)

[⬆ Back to Top](#event-ticket-reservation)

</div>
