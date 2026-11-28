# Deploying to AWS

One EC2 instance (API, Celery worker, Celery beat, Redis), RDS Postgres 16, and a
private S3 bucket for event images. This has been validated with
`terraform validate` but **not applied to a real account**.

**Cost:** these resources are billed while they exist. Check current pricing for
your region and set an AWS budget alert before applying.

## 1. Provision

You need Terraform 1.6+, configured AWS credentials, and an existing EC2 key pair.

```bash
cd infra
terraform init
terraform apply -var key_name=<your-key> -var ssh_cidr=<your-ip>/32
```

Terraform state contains the database password. Keep it private; for a team,
use an encrypted S3 backend.

## 2. Copy the code to the instance

From the repository root, after a couple of minutes for first-boot setup:

```bash
IP=$(terraform -chdir=infra output -raw api_public_ip)
git archive --format=tar HEAD | ssh -i <key.pem> ec2-user@$IP 'mkdir -p app && tar -x -C app'
```

## 3. Configure

```bash
ssh -i <key.pem> ec2-user@$IP
cd app && cp env.prod.example .env.prod && chmod 600 .env.prod
```

Fill in `.env.prod`:

| Variable | Value |
|----------|-------|
| `SECRET_KEY` | `openssl rand -hex 32` |
| `DB_HOST` | `terraform output -raw db_host` |
| `DB_PASS` | `terraform output -raw db_password` |
| `AWS_S3_BUCKET` | `terraform output -raw image_bucket` |
| `MAIL_*` | your SMTP provider |

## 4. Migrate and start

```bash
docker compose -f compose.prod.yaml build
docker compose -f compose.prod.yaml run --rm api alembic upgrade head
docker compose -f compose.prod.yaml up -d
curl -f http://localhost/docs >/dev/null && echo OK
```

To update: repeat step 2, then step 4.

## Before real users

- **There is no TLS.** Passwords and tokens travel in plain text. Until you add
  a domain with HTTPS (an ALB with an ACM certificate, or Caddy), set
  `-var 'http_cidrs=["<your-ip>/32"]'`.
- Role and lookup creation endpoints, user listing, and per-event reservation
  listing are unauthenticated, and sign-up lets the caller choose any role.
- Payments are only recorded, not charged; there is no payment gateway.
- Redis shares the instance, so losing it loses queues and idempotency keys.

## Tear down

```bash
terraform apply -var deletion_protection=false -var key_name=<key> -var ssh_cidr=<ip>/32
terraform destroy -var deletion_protection=false -var key_name=<key> -var ssh_cidr=<ip>/32
```

Empty the image bucket first. A final database snapshot is kept and billed until
you delete it.
