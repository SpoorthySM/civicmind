from sqlalchemy import select

from app.models import AuditLog, Role
from tests.conftest import GOOD_PASSWORD, auth, unique_email


def _register(client, email, password=GOOD_PASSWORD, **extra):
    return client.post("/auth/register", json={"email": email, "full_name": "Asha Rao",
                                                 "password": password, **extra})


def test_citizen_can_register_login_and_see_profile(client):
    email = unique_email("citizen")
    r = _register(client, email)
    assert r.status_code == 201, r.text
    assert r.json()["role"] == "citizen"
    assert "password" not in r.text and "hash" not in r.text

    token = client.post("/auth/login", data={"username": email, "password": GOOD_PASSWORD}).json()["access_token"]
    me = client.get("/auth/me", headers=auth(token))
    assert me.status_code == 200 and me.json()["email"] == email


def test_registration_cannot_choose_a_role(client):
    r = _register(client, unique_email("sneaky"), role="system_admin", department_code="GHMC")
    assert r.status_code == 201
    assert r.json()["role"] == "citizen" and r.json()["department_id"] is None


def test_duplicate_email_and_weak_passwords_are_refused(client):
    email = unique_email("dup")
    assert _register(client, email).status_code == 201
    assert _register(client, email.upper()).status_code == 409
    assert _register(client, unique_email("weak"), password="short1!").status_code == 422
    assert _register(client, unique_email("weak"), password="onlyletterslong").status_code == 422


def test_failed_login_is_refused_and_audited_without_the_password(client, db):
    email = unique_email("victim")
    _register(client, email)
    r = client.post("/auth/login", data={"username": email, "password": "Wrong-passw0rd"})
    assert r.status_code == 401
    entry = db.scalars(select(AuditLog).where(AuditLog.action == "auth.login", AuditLog.outcome == "failure")
                       .order_by(AuditLog.id.desc())).first()
    assert entry is not None and entry.details == {"reason": "bad_credentials"}
    assert "Wrong-passw0rd" not in str(entry.details)

    unknown = client.post("/auth/login", data={"username": unique_email("ghost"), "password": GOOD_PASSWORD})
    assert unknown.status_code == 401 and unknown.json() == r.json()  # same answer: no account enumeration


def test_bad_and_tampered_tokens_are_rejected(client, make_user, token_for):
    assert client.get("/auth/me", headers=auth("not-a-token")).status_code == 401
    token = token_for(make_user(Role.CITIZEN))
    head, body, sig = token.split(".")
    tampered = ".".join([head, body, sig[::-1]])
    assert client.get("/auth/me", headers=auth(tampered)).status_code == 401


def test_citizen_is_denied_admin_routes_and_the_denial_is_audited(client, db, make_user, token_for):
    citizen = make_user(Role.CITIZEN)
    token = token_for(citizen)
    assert client.get("/admin/users", headers=auth(token)).status_code == 403
    assert client.get("/admin/audit", headers=auth(token)).status_code == 403
    assert client.get("/roads/stats", headers=auth(token)).status_code == 403
    denied = db.scalars(select(AuditLog).where(AuditLog.action == "access.denied",
                                               AuditLog.actor_user_id == citizen.id)).all()
    assert len(denied) == 3


def test_admin_creates_department_official_who_can_read_roads(client, make_user, token_for):
    admin_token = token_for(make_user(Role.SYSTEM_ADMIN))
    email = unique_email("ae-hmwssb")
    body = {"email": email, "full_name": "AE HMWSSB", "password": GOOD_PASSWORD, "role": "dept_official"}

    assert client.post("/admin/users", json=body, headers=auth(admin_token)).status_code == 422  # no dept
    assert client.post("/admin/users", json={**body, "department_code": "NOPE"},
                       headers=auth(admin_token)).status_code == 422
    r = client.post("/admin/users", json={**body, "department_code": "HMWSSB"}, headers=auth(admin_token))
    assert r.status_code == 201, r.text
    assert r.json()["role"] == "dept_official" and r.json()["department_id"] is not None

    official_token = client.post("/auth/login", data={"username": email, "password": GOOD_PASSWORD}).json()["access_token"]
    assert client.get("/roads/stats", headers=auth(official_token)).status_code == 200
    assert client.get("/admin/users", headers=auth(official_token)).status_code == 403


def test_deactivated_user_loses_access_immediately(client, make_user, token_for):
    admin_token = token_for(make_user(Role.SYSTEM_ADMIN))
    official = make_user(Role.DEPT_OFFICIAL, department_code="TGSPDCL")
    token = token_for(official)
    assert client.get("/auth/me", headers=auth(token)).status_code == 200

    r = client.post(f"/admin/users/{official.id}/deactivate", headers=auth(admin_token))
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert client.get("/auth/me", headers=auth(token)).status_code == 401  # existing token stops working
    assert client.post("/auth/login", data={"username": official.email, "password": GOOD_PASSWORD}).status_code == 401


def test_admin_can_read_the_audit_trail(client, make_user, token_for):
    admin_token = token_for(make_user(Role.SYSTEM_ADMIN))
    r = client.get("/admin/audit", params={"action": "auth.login"}, headers=auth(admin_token))
    assert r.status_code == 200
    assert r.json() and all(e["action"] == "auth.login" for e in r.json())
