"""Marks an account's email as verified (support use, and the browser test):

    docker compose exec api python -m scripts.verify_email someone@example.com
"""
import sys
from datetime import UTC, datetime

from sqlalchemy import select

import src.event.models.reservation  # noqa: F401  (registers mappers)
from src.account.models import User
from src.audit import service as audit
from src.core.db import SessionLocal


def main(email: str) -> int:
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        if not user:
            print(f"No user with email {email}", file=sys.stderr)
            return 1
        user.email_verified_at = user.email_verified_at or datetime.now(UTC).replace(tzinfo=None)
        audit.record(db, "account.email_verified", target_type="user", target_id=user.id,
                     details={"via": "scripts/verify_email.py"})
        db.commit()
    print(f"{email} is verified.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
