import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.models import AuditLog, Department, Role, User


def test_migration_creates_all_tables(db):
    tables = set(inspect(db.get_bind()).get_table_names())
    assert {"departments", "users", "road_segments", "projects", "project_segments",
            "complaints", "audit_log"} <= tables
    assert db.execute(text("SELECT postgis_lib_version()")).scalar()


def test_seed_created_seven_departments(db):
    codes = set(db.scalars(select(Department.code)))
    assert codes == {"GHMC", "HMWSSB", "TGSPDCL", "GHMC_SWD", "GHMC_SAN", "HTP", "TELECOM"}


def test_audit_log_rejects_update_delete_and_truncate(db):
    entry = AuditLog(action="test.event", details={"k": "v"})
    db.add(entry)
    db.commit()

    for statement in (
        text("UPDATE audit_log SET action = 'tampered' WHERE id = :id"),
        text("DELETE FROM audit_log WHERE id = :id"),
        text("TRUNCATE audit_log"),
    ):
        with pytest.raises(DBAPIError, match="append-only"):
            db.execute(statement, {"id": entry.id})
        db.rollback()

    assert db.get(AuditLog, entry.id).action == "test.event"


def test_department_role_needs_department_at_database_level(db):
    db.add(User(email="nodept@example.com", full_name="X", password_hash="x", role=Role.DEPT_OFFICIAL))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()

    dept_id = db.scalar(select(Department.id).limit(1))
    db.add(User(email="citizen-dept@example.com", full_name="X", password_hash="x",
                role=Role.CITIZEN, department_id=dept_id))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_project_end_before_start_is_rejected(db):
    with pytest.raises(IntegrityError):
        db.execute(text(
            "INSERT INTO projects (reference, department_id, title, work_type, requires_excavation, "
            "planned_start, planned_end) SELECT 'BAD-1', id, 't', 'water_pipeline', true, "
            "'2027-02-01', '2027-01-01' FROM departments LIMIT 1"
        ))
    db.rollback()
