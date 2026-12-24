"""Create the seven departments and the first system administrator.

Usage:
    python -m scripts.seed --admin-email admin@civicmind.local

The admin password is read from the CIVICMIND_ADMIN_PASSWORD environment
variable, or asked for interactively. It is never accepted on the command line,
so it does not end up in shell history.
"""

import argparse
import getpass
import os
import sys

from sqlalchemy import select

from app import audit
from app.db import session_factory
from app.models import Department, Role, User
from app.schemas import _check_password
from app.security import hash_password

DEPARTMENTS = [
    ("GHMC", "Greater Hyderabad Municipal Corporation (Engineering)"),
    ("HMWSSB", "Hyderabad Metropolitan Water Supply and Sewerage Board"),
    ("TGSPDCL", "Telangana Southern Power Distribution Company Limited"),
    ("GHMC_SWD", "GHMC Storm Water Drain Wing"),
    ("GHMC_SAN", "GHMC Sanitation Department"),
    ("HTP", "Hyderabad Traffic Police"),
    ("TELECOM", "Telecom Utility Providers"),
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--admin-email", help="Create this system admin if no admin exists yet")
    parser.add_argument("--admin-name", default="System Administrator")
    args = parser.parse_args()

    db = session_factory()()
    try:
        existing = set(db.scalars(select(Department.code)))
        added = [Department(code=c, name=n) for c, n in DEPARTMENTS if c not in existing]
        db.add_all(added)
        for d in added:
            audit.record(db, "department.create", entity_type="department", entity_id=d.code)
        db.commit()
        print(f"Departments: {len(added)} added, {len(existing)} already present")

        if args.admin_email:
            if db.scalar(select(User.id).where(User.role == Role.SYSTEM_ADMIN).limit(1)):
                print("A system admin already exists; not creating another.")
                return 0
            password = os.environ.get("CIVICMIND_ADMIN_PASSWORD") or getpass.getpass("Admin password: ")
            try:
                _check_password(password)
            except ValueError as exc:
                print(f"Refused: {exc}", file=sys.stderr)
                return 1
            admin = User(email=args.admin_email.lower(), full_name=args.admin_name,
                         password_hash=hash_password(password), role=Role.SYSTEM_ADMIN)
            db.add(admin)
            db.flush()
            audit.record(db, "user.create", entity_type="user", entity_id=admin.id,
                         details={"role": "system_admin", "via": "seed script"})
            db.commit()
            print(f"System admin created: {admin.email}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
