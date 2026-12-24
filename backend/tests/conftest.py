"""Test setup: a fresh PostGIS database, built with the real migration.

Set TEST_DATABASE_URL to an admin-capable connection to a throwaway database,
e.g. postgresql+psycopg://civicmind:civicmind@localhost:5432/civicmind_test
The database is dropped and recreated at the start of each test run.
"""

import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

BACKEND = Path(__file__).resolve().parents[1]
TEST_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://civicmind:civicmind@localhost:5432/civicmind_test"
)
os.environ["DATABASE_URL"] = TEST_URL
os.environ.setdefault("JWT_SECRET", "test-secret-" + "x" * 40)


def _recreate_database() -> None:
    url = make_url(TEST_URL)
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    admin.dispose()


@pytest.fixture(scope="session", autouse=True)
def database():
    _recreate_database()
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, check=True,
                   env={**os.environ, "DATABASE_URL": TEST_URL}, capture_output=True)
    subprocess.run([sys.executable, "-m", "scripts.seed"], cwd=BACKEND, check=True,
                   env={**os.environ, "DATABASE_URL": TEST_URL}, capture_output=True)
    yield


@pytest.fixture
def db():
    from app.db import session_factory

    session = session_factory()()
    yield session
    session.close()


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


def unique_email(prefix: str = "user") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@example.com"


GOOD_PASSWORD = "Str0ng-passw0rd!"


@pytest.fixture
def make_user(db):
    from app.models import Department, Role, User
    from app.security import hash_password

    def _make(role, department_code: str | None = None, active: bool = True):
        dept_id = None
        if department_code:
            dept_id = db.query(Department.id).filter(Department.code == department_code).scalar()
        user = User(email=unique_email(role.value), full_name="Test User", role=role,
                    password_hash=hash_password(GOOD_PASSWORD), department_id=dept_id, is_active=active)
        db.add(user)
        db.commit()
        return user

    _make.Role = Role
    return _make


@pytest.fixture
def token_for(client):
    def _token(user) -> str:
        r = client.post("/auth/login", data={"username": user.email, "password": GOOD_PASSWORD})
        assert r.status_code == 200, r.text
        return r.json()["access_token"]

    return _token


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}
