"""Grants admin rights to an existing user. There is deliberately no API for
this; run it on the server:

    docker compose exec api python -m scripts.make_superuser someone@example.com
"""
import sys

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
        user.is_superuser = True
        audit.record(db, "admin.superuser_granted", target_type="user", target_id=user.id,
                     details={"via": "scripts/make_superuser.py"})
        db.commit()
    print(f"{email} is now an admin.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
