"""Password hashing and access tokens."""

from datetime import UTC, datetime, timedelta

import bcrypt
import jwt

from app.config import get_settings

# A real hash of a random string, used so that a login for an unknown e-mail
# takes as long as a login with a wrong password (no account enumeration by timing).
_DUMMY_HASH = bcrypt.hashpw(b"civicmind-dummy-password", bcrypt.gensalt()).decode()


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode()


def verify_password(password: str, password_hash: str | None) -> bool:
    candidate = password_hash or _DUMMY_HASH
    ok = bcrypt.checkpw(password.encode("utf-8"), candidate.encode("utf-8"))
    return ok and password_hash is not None


def create_access_token(user_id: int, role: str, department_id: int | None) -> str:
    settings = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "role": role,
        "dept": department_id,
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict:
    settings = get_settings()
    return jwt.decode(
        token,
        settings.jwt_secret,
        algorithms=[settings.jwt_algorithm],
        options={"require": ["sub", "exp", "iat"]},
    )
