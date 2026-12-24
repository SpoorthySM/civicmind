"""ORM models for the CivicMind data layer.

Every table that the coordination engine depends on lives here:
departments, users, road segments, projects (and the road segments each
project touches), citizen complaints and the append-only audit log.
"""

import enum
from datetime import date, datetime

from geoalchemy2 import Geometry
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def _enum(cls: type[enum.Enum], name: str) -> Enum:
    """Store enum *values* (lower-case strings) with a CHECK constraint."""
    return Enum(
        cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


class Role(str, enum.Enum):
    CITIZEN = "citizen"
    DEPT_OFFICIAL = "dept_official"  # proposes projects for their department
    DEPT_ADMIN = "dept_admin"  # approves their department's projects and coordination decisions
    SYSTEM_ADMIN = "system_admin"  # manages users and departments; cannot act for a department


DEPARTMENT_ROLES = {Role.DEPT_OFFICIAL, Role.DEPT_ADMIN}


class WorkType(str, enum.Enum):
    WATER_PIPELINE = "water_pipeline"
    SEWER_LINE = "sewer_line"
    STORM_DRAIN = "storm_drain"
    POWER_CABLE = "power_cable"
    TELECOM_CABLE = "telecom_cable"
    ROAD_RESURFACING = "road_resurfacing"
    SANITATION = "sanitation"
    TRAFFIC_INFRA = "traffic_infra"


class ProjectStatus(str, enum.Enum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    APPROVED = "approved"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class ComplaintStatus(str, enum.Enum):
    OPEN = "open"
    LINKED = "linked"  # attached to a planned project
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    REJECTED = "rejected"


class Department(Base):
    __tablename__ = "departments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "(role IN ('dept_official','dept_admin')) = (department_id IS NOT NULL)",
            name="ck_users_department_matches_role",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[Role] = mapped_column(_enum(Role, "role"), nullable=False)
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    department: Mapped[Department | None] = relationship()


class RoadSegment(Base):
    """One directed-agnostic edge of the road graph (an OSM way between two junctions)."""

    __tablename__ = "road_segments"
    __table_args__ = (UniqueConstraint("u", "v", "key", name="uq_road_segments_uvk"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    u: Mapped[int] = mapped_column(BigInteger, nullable=False)
    v: Mapped[int] = mapped_column(BigInteger, nullable=False)
    key: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    osm_way_id: Mapped[int | None] = mapped_column(BigInteger)
    name: Mapped[str | None] = mapped_column(String(200))
    highway: Mapped[str | None] = mapped_column(String(64))
    length_m: Mapped[float] = mapped_column(Float, nullable=False)
    last_relaid_on: Mapped[date | None] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(32), nullable=False, server_default="osm")
    geom = mapped_column(Geometry("LINESTRING", srid=4326, spatial_index=False), nullable=False)


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (
        CheckConstraint("planned_end >= planned_start", name="ck_projects_dates"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reference: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    work_type: Mapped[WorkType] = mapped_column(_enum(WorkType, "work_type"), nullable=False)
    requires_excavation: Mapped[bool] = mapped_column(Boolean, nullable=False)
    requires_road_closure: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    planned_start: Mapped[date] = mapped_column(Date, nullable=False)
    planned_end: Mapped[date] = mapped_column(Date, nullable=False)
    latest_acceptable_end: Mapped[date | None] = mapped_column(Date)
    status: Mapped[ProjectStatus] = mapped_column(
        _enum(ProjectStatus, "project_status"), nullable=False, server_default="draft"
    )
    geom = mapped_column(Geometry("MULTILINESTRING", srid=4326, spatial_index=False), nullable=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    scenario_id: Mapped[str | None] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    department: Mapped[Department] = relationship()
    segments: Mapped[list["ProjectSegment"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


class ProjectSegment(Base):
    __tablename__ = "project_segments"

    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    segment_id: Mapped[int] = mapped_column(ForeignKey("road_segments.id"), primary_key=True)
    coverage: Mapped[float | None] = mapped_column(Float)  # share of the segment the project line follows
    matched_by: Mapped[str] = mapped_column(String(16), nullable=False, server_default="engine")
    run_id: Mapped[int | None] = mapped_column(ForeignKey("coordination_runs.id"))

    project: Mapped[Project] = relationship(back_populates="segments")
    segment: Mapped[RoadSegment] = relationship()


class Complaint(Base):
    __tablename__ = "complaints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    citizen_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    category: Mapped[str | None] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str | None] = mapped_column(String(16))
    image_path: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[ComplaintStatus] = mapped_column(
        _enum(ComplaintStatus, "complaint_status"), nullable=False, server_default="open"
    )
    priority: Mapped[float | None] = mapped_column(Float)
    segment_id: Mapped[int | None] = mapped_column(ForeignKey("road_segments.id"))
    linked_project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"))
    geom = mapped_column(Geometry("POINT", srid=4326, spatial_index=False), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditLog(Base):
    """Append-only. A database trigger rejects UPDATE and DELETE on this table."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    actor_role: Mapped[str | None] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(64))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(16), nullable=False, server_default="success")
    client_ip: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default="{}")


class RecommendationKind(str, enum.Enum):
    JOINT_EXECUTION = "joint_execution"              # dig once, together
    SEQUENCE_UTILITY_FIRST = "sequence_utility_first"  # resurfacing is planned before a cut: swap the order
    MORATORIUM_VIOLATION = "moratorium_violation"    # a cut on a recently relaid road


class RecommendationStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"


class CoordinationRun(Base):
    __tablename__ = "coordination_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    triggered_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    scenario_id: Mapped[str | None] = mapped_column(String(64))
    params: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default="{}")
    counts: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default="{}")
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="running")


class Recommendation(Base):
    __tablename__ = "recommendations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("coordination_runs.id"), nullable=False)
    kind: Mapped[RecommendationKind] = mapped_column(
        Enum(RecommendationKind, native_enum=False, create_constraint=False, length=32,
             values_callable=lambda e: [m.value for m in e]), nullable=False)
    project_a_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    project_b_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    score: Mapped[float] = mapped_column(Float, nullable=False)
    breakdown: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default="{}")
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    shared_segment_ids: Mapped[list] = mapped_column(JSONB, nullable=False, server_default="[]")
    shared_length_m: Mapped[float] = mapped_column(Float, nullable=False, server_default="0")
    gap_days: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[RecommendationStatus] = mapped_column(
        Enum(RecommendationStatus, native_enum=False, create_constraint=False, length=16,
             values_callable=lambda e: [m.value for m in e]), nullable=False, server_default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    project_a: Mapped[Project] = relationship(foreign_keys=[project_a_id])
    project_b: Mapped[Project | None] = relationship(foreign_keys=[project_b_id])
    decisions: Mapped[list["RecommendationDecision"]] = relationship(
        back_populates="recommendation", cascade="all, delete-orphan", order_by="RecommendationDecision.id")

    def departments_involved(self) -> set[int]:
        ids = {self.project_a.department_id}
        if self.project_b is not None:
            ids.add(self.project_b.department_id)
        return ids


class RecommendationDecision(Base):
    __tablename__ = "recommendation_decisions"
    __table_args__ = (UniqueConstraint("recommendation_id", "department_id", name="uq_decision_per_department"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    recommendation_id: Mapped[int] = mapped_column(
        ForeignKey("recommendations.id", ondelete="CASCADE"), nullable=False)
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"), nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    recommendation: Mapped[Recommendation] = relationship(back_populates="decisions")
