"""Initial schema: departments, users, road segments, projects, complaints, audit log.

Revision ID: 0001
Revises:
Create Date: 2026-12-21
"""

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geometry
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

ROLES = ("citizen", "dept_official", "dept_admin", "system_admin")
WORK_TYPES = (
    "water_pipeline", "sewer_line", "storm_drain", "power_cable",
    "telecom_cable", "road_resurfacing", "sanitation", "traffic_infra",
)
PROJECT_STATUSES = ("draft", "submitted", "approved", "in_progress", "completed", "cancelled")
COMPLAINT_STATUSES = ("open", "linked", "in_progress", "resolved", "rejected")


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")

    op.create_table(
        "departments",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(32), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        "users",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("email", sa.String(254), nullable=False, unique=True),
        sa.Column("full_name", sa.String(200), nullable=False),
        sa.Column("password_hash", sa.String(200), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("department_id", sa.Integer, sa.ForeignKey("departments.id"), nullable=True),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint(_in("role", ROLES), name="role"),
        sa.CheckConstraint(
            "(role IN ('dept_official','dept_admin')) = (department_id IS NOT NULL)",
            name="ck_users_department_matches_role",
        ),
    )

    op.create_table(
        "road_segments",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("u", sa.BigInteger, nullable=False),
        sa.Column("v", sa.BigInteger, nullable=False),
        sa.Column("key", sa.Integer, nullable=False, server_default="0"),
        sa.Column("osm_way_id", sa.BigInteger),
        sa.Column("name", sa.String(200)),
        sa.Column("highway", sa.String(64)),
        sa.Column("length_m", sa.Float, nullable=False),
        sa.Column("last_relaid_on", sa.Date),
        sa.Column("source", sa.String(32), nullable=False, server_default="osm"),
        sa.Column("geom", Geometry("LINESTRING", srid=4326, spatial_index=False), nullable=False),
        sa.UniqueConstraint("u", "v", "key", name="uq_road_segments_uvk"),
    )
    op.create_index("ix_road_segments_geom", "road_segments", ["geom"], postgresql_using="gist")

    op.create_table(
        "projects",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("reference", sa.String(64), nullable=False, unique=True),
        sa.Column("department_id", sa.Integer, sa.ForeignKey("departments.id"), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("work_type", sa.String(32), nullable=False),
        sa.Column("requires_excavation", sa.Boolean, nullable=False),
        sa.Column("requires_road_closure", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("planned_start", sa.Date, nullable=False),
        sa.Column("planned_end", sa.Date, nullable=False),
        sa.Column("latest_acceptable_end", sa.Date),
        sa.Column("status", sa.String(32), nullable=False, server_default="draft"),
        sa.Column("geom", Geometry("MULTILINESTRING", srid=4326, spatial_index=False)),
        sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id")),
        sa.Column("scenario_id", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint(_in("work_type", WORK_TYPES), name="work_type"),
        sa.CheckConstraint(_in("status", PROJECT_STATUSES), name="project_status"),
        sa.CheckConstraint("planned_end >= planned_start", name="ck_projects_dates"),
    )
    op.create_index("ix_projects_geom", "projects", ["geom"], postgresql_using="gist")
    op.create_index("ix_projects_scenario_id", "projects", ["scenario_id"])
    op.create_index("ix_projects_dates", "projects", ["planned_start", "planned_end"])

    op.create_table(
        "project_segments",
        sa.Column("project_id", sa.Integer, sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("segment_id", sa.Integer, sa.ForeignKey("road_segments.id"), primary_key=True),
    )
    op.create_index("ix_project_segments_segment", "project_segments", ["segment_id"])

    op.create_table(
        "complaints",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("citizen_id", sa.Integer, sa.ForeignKey("users.id")),
        sa.Column("category", sa.String(64)),
        sa.Column("description", sa.Text, nullable=False),
        sa.Column("language", sa.String(16)),
        sa.Column("image_path", sa.String(500)),
        sa.Column("status", sa.String(32), nullable=False, server_default="open"),
        sa.Column("priority", sa.Float),
        sa.Column("segment_id", sa.Integer, sa.ForeignKey("road_segments.id")),
        sa.Column("linked_project_id", sa.Integer, sa.ForeignKey("projects.id")),
        sa.Column("geom", Geometry("POINT", srid=4326, spatial_index=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint(_in("status", COMPLAINT_STATUSES), name="complaint_status"),
    )
    op.create_index("ix_complaints_geom", "complaints", ["geom"], postgresql_using="gist")

    op.create_table(
        "audit_log",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("actor_user_id", sa.Integer, sa.ForeignKey("users.id")),
        sa.Column("actor_role", sa.String(32)),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("entity_type", sa.String(64)),
        sa.Column("entity_id", sa.String(64)),
        sa.Column("outcome", sa.String(16), nullable=False, server_default="success"),
        sa.Column("client_ip", sa.String(64)),
        sa.Column("details", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.create_index("ix_audit_log_occurred_at", "audit_log", ["occurred_at"])
    op.create_index("ix_audit_log_entity", "audit_log", ["entity_type", "entity_id"])

    # The audit log is append-only: no row may ever be changed or removed.
    op.execute(
        """
        CREATE FUNCTION audit_log_block_changes() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'audit_log is append-only: % is not allowed', TG_OP;
        END;
        $$ LANGUAGE plpgsql;

        CREATE TRIGGER audit_log_no_update_delete
            BEFORE UPDATE OR DELETE ON audit_log
            FOR EACH ROW EXECUTE FUNCTION audit_log_block_changes();

        CREATE TRIGGER audit_log_no_truncate
            BEFORE TRUNCATE ON audit_log
            FOR EACH STATEMENT EXECUTE FUNCTION audit_log_block_changes();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS audit_log_no_truncate ON audit_log")
    op.execute("DROP TRIGGER IF EXISTS audit_log_no_update_delete ON audit_log")
    op.execute("DROP FUNCTION IF EXISTS audit_log_block_changes()")
    for table in ("audit_log", "complaints", "project_segments", "projects", "road_segments", "users", "departments"):
        op.drop_table(table)
