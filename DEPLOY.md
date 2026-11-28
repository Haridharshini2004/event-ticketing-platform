# Deploying to AWS

One EC2 instance with an Elastic IP (Caddy for HTTPS and the React app, API,
Celery worker and beat, and Redis unless you choose ElastiCache), RDS Postgres 16, a private S3
bucket for event images, and a monthly AWS budget alert. This has been checked
with `terraform validate` but **not applied to a real account**.

**Cost:** these resources are billed while they exist. Terraform requires
`budget_email` and emails it at 80% of `monthly_budget_usd` (default $30) and
when the month's forecast passes 100%. A budget alert only warns you; it
doesn't stop any spending. `managed_redis=true` adds two ElastiCache nodes.

## 1. Provision

You need Terraform 1.6+, configured AWS credentials, an existing EC2 key pair,
and a domain you can add a DNS record to.

```bash
cd infra
terraform init
terraform apply \
  -var key_name=<your-key> -var ssh_cidr=<your-ip>/32 \
  -var budget_email=<you@example.com>
# optional: -var managed_redis=true
```

AWS emails `budget_email` once to confirm the subscription. Click the link or
the alerts are never delivered.

Terraform state contains the database and Redis passwords. Keep it private; for
a team, use an encrypted S3 backend.

## 2. Point your domain at the server

Create a DNS `A` record for your hostname (e.g. `tickets.example.com`) with
the value of `terraform output -raw api_public_ip`. It's an Elastic IP, so it
won't change if the instance restarts. Wait for the record to resolve
(`dig +short tickets.example.com`) before step 5. Caddy requests the
certificate on startup and needs the record in place.

## 3. Copy the code to the instance

From the repository root, after a couple of minutes for first-boot setup:

```bash
IP=$(terraform -chdir=infra output -raw api_public_ip)
git archive --format=tar HEAD | ssh -i <key.pem> ec2-user@$IP 'mkdir -p app && tar -x -C app'
```

## 4. Configure

```bash
ssh -i <key.pem> ec2-user@$IP
cd app && cp env.prod.example .env.prod && chmod 600 .env.prod
```

Fill in `.env.prod`:

| Variable | Value |
|----------|-------|
| `DOMAIN` | the hostname from step 2 |
| `FRONTEND_URL` | `https://<DOMAIN>` (used in password reset emails) |
| `SECRET_KEY` | `openssl rand -hex 32` |
| `DB_HOST` | `terraform output -raw db_host` |
| `DB_PASS` | `terraform output -raw db_password` |
| `AWS_S3_BUCKET` | `terraform output -raw image_bucket` |
| `RAZORPAY_*` | see "Payments" below |
| `MAIL_*` | your SMTP provider |
| `REDIS_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | only with `managed_redis=true`: `terraform output -raw redis_url`, `celery_broker_url`, `celery_result_backend` |

### Payments

In the Razorpay dashboard, in Test Mode first:

1. **Settings → API Keys**: generate a key pair and set `RAZORPAY_KEY_ID`
   and `RAZORPAY_KEY_SECRET`.
2. **Settings → Webhooks**: add `https://<DOMAIN>/api/v1/payments/razorpay/webhook`
   with the `payment.captured` event and a secret you generate
   (`openssl rand -hex 32`). Put the same secret in `RAZORPAY_WEBHOOK_SECRET`.

The app refuses to start with `PAYMENT_PROVIDER=razorpay` if any of the three
is missing. With `ENVIRONMENT=production` it also refuses a short `SECRET_KEY`
or `PAYMENT_PROVIDER=fake`. For a public demo without a gateway, set
`PAYMENT_PROVIDER=fake` and `ALLOW_FAKE_PAYMENTS=true`. Anyone can then
"buy" tickets for free, so do that only on a demo. Switch to live keys only after a test-mode purchase and a refund
(for example by paying for an expired reservation) both work end to end.

## 5. Migrate and start

Pick the compose files once per shell:

```bash
# Redis on this instance (default):
export COMPOSE_FILE=compose.prod.yaml:compose.prod.redis.yaml
# or, with managed_redis=true:
export COMPOSE_FILE=compose.prod.yaml
```

```bash
docker compose build
docker compose run --rm api alembic upgrade head
docker compose up -d
curl -f https://<DOMAIN>/docs >/dev/null && echo OK
docker compose logs caddy | grep -i certificate   # should say "certificate obtained"
```

The site is at `https://<DOMAIN>` (React app) with the API under `/api` and
its docs at `/docs`. The Caddy image builds the frontend, so `docker compose build`
covers both.

For a demo with sample events (only with `PAYMENT_PROVIDER=fake`, since it
records payments directly):

```bash
docker compose run --rm -e PAYMENT_PROVIDER=fake -e ALLOW_FAKE_PAYMENTS=true api python -m scripts.seed_demo
```

Create your account on the site, then make it an admin:

```bash
docker compose exec api python -m scripts.make_superuser you@example.com
```

To update: repeat step 3, then step 5.

## 6. Continuous deployment (optional)

After the first manual deploy, let GitHub ship every green `main`:

1. **Settings → Secrets and variables → Actions → Secrets:**
   `DEPLOY_HOST` (the Elastic IP or domain), `DEPLOY_USER` (`ec2-user`),
   `DEPLOY_SSH_KEY` (a private key whose public half is in the server's
   `~/.ssh/authorized_keys`; use a dedicated deploy key, not your own), and
   `DEPLOY_KNOWN_HOSTS` (output of `ssh-keyscan <host>`).
2. **Variables:** `DEPLOY_ENABLED=true`, and `COMPOSE_FILE` if you use managed
   Redis (`compose.prod.yaml`).
3. **Settings → Environments → production:** add yourself as a required
   reviewer for a manual approval gate before each deploy.

Every push to `main` then builds the API and web images, tags them with the
commit SHA, pushes them to GHCR, and runs `scripts/deploy.sh` on the server:
pull, migrate, start, health check, and **automatic rollback** to the
previous SHA if the new version isn't ready within a minute. Rollback restores
code, not data, so migrations must stay backward compatible (see
[docs/RUNBOOK.md](docs/RUNBOOK.md#rollback)).

## 7. Monitoring and error tracking

```bash
export COMPOSE_FILE=$COMPOSE_FILE:compose.monitoring.yaml
echo "GRAFANA_ADMIN_PASSWORD=$(openssl rand -hex 16)" >> .env   # compose reads .env
docker compose up -d prometheus grafana
```

Both listen on 127.0.0.1 only. Open them through an SSH tunnel:
`ssh -L 3001:localhost:3001 -L 9090:localhost:9090 ec2-user@$IP`, then
http://localhost:3001 (Grafana) and http://localhost:9090/alerts.

For error tracking, create a Sentry project and set `SENTRY_DSN` in
`.env.prod`. Credentials are scrubbed before events leave the server.

What each alert means and what to do: [docs/RUNBOOK.md](docs/RUNBOOK.md).

## Notes

- **HTTPS:** Caddy is the only container with public ports. It serves the
  React build, proxies `/api` to FastAPI (same origin, so no CORS), and obtains and
  renews the Let's Encrypt certificate, redirects HTTP to HTTPS, and sends
  HSTS. Port 80 must stay open for renewals. If `DOMAIN` is empty, it serves
  plain HTTP on port 80, which is only for a first smoke test. In that case,
  restrict access with `-var 'http_cidrs=["<your-ip>/32"]'`.
- **Redis on the instance:** AOF persistence covers restarts, but if the
  instance itself is lost, waiting-queue positions and idempotency keys are
  lost. Paying twice is still impossible, since the reservation row lock
  prevents it, and stock counters are rebuilt from Postgres. Use
  `managed_redis=true` if that matters.
- **Refunds:** automatic refunds are logged as `Refunded Razorpay payment`.
  If the Razorpay API is unreachable, the webhook returns 500 and Razorpay
  retries it.

## Tear down

```bash
terraform apply   -var deletion_protection=false -var key_name=<key> -var ssh_cidr=<ip>/32 -var budget_email=<email>
terraform destroy -var deletion_protection=false -var key_name=<key> -var ssh_cidr=<ip>/32 -var budget_email=<email>
```

Empty the image bucket first. A final database snapshot is kept and billed
until you delete it. Remove the DNS record too.
