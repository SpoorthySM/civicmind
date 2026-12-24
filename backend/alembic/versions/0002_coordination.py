"""Coordination engine: runs, recommendations and per-department decisions.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-24
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "coordination_runs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("triggered_by", sa.Integer, sa.ForeignKey("users.id")),
        sa.Column("scenario_id", sa.String(64)),
        sa.Column("params", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("counts", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(16), nullable=False, server_default="running"),
        sa.CheckConstraint("status IN ('running', 'finished', 'failed')", name="ck_runs_status"),
    )

    # Snapping results: which road segments the engine decided each project occupies.
    op.add_column("project_segments", sa.Column("coverage", sa.Float))
    op.add_column("project_segments", sa.Column("matched_by", sa.String(16), nullable=False, server_default="engine"))
    op.add_column("project_segments", sa.Column("run_id", sa.Integer, sa.ForeignKey("coordination_runs.id")))

    op.create_table(
        "recommendations",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("run_id", sa.Integer, sa.ForeignKey("coordination_runs.id"), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("project_a_id", sa.Integer, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_b_id", sa.Integer, sa.ForeignKey("projects.id", ondelete="CASCADE")),
        sa.Column("score", sa.Float, nullable=False),
        sa.Column("breakdown", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("explanation", sa.Text, nullable=False),
        sa.Column("shared_segment_ids", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("shared_length_m", sa.Float, nullable=False, server_default="0"),
        sa.Column("gap_days", sa.Integer),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "kind IN ('joint_execution', 'sequence_utility_first', 'moratorium_violation')", name="ck_rec_kind"),
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected', 'superseded')", name="ck_rec_status"),
        sa.CheckConstraint("score >= 0 AND score <= 100", name="ck_rec_score"),
        sa.CheckConstraint("(kind = 'moratorium_violation') = (project_b_id IS NULL)", name="ck_rec_pair"),
        sa.CheckConstraint("project_b_id IS NULL OR project_a_id < project_b_id", name="ck_rec_order"),
    )
    op.create_index("ix_recommendations_run", "recommendations", ["run_id"])
    op.create_index("ix_recommendations_status", "recommendations", ["status"])
    op.create_index("ix_recommendations_projects", "recommendations", ["project_a_id", "project_b_id"])

    op.create_table(
        "recommendation_decisions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("recommendation_id", sa.Integer,
                  sa.ForeignKey("recommendations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("department_id", sa.Integer, sa.ForeignKey("departments.id"), nullable=False),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("note", sa.Text),
        sa.Column("decided_by", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("recommendation_id", "department_id", name="uq_decision_per_department"),
        sa.CheckConstraint("decision IN ('approve', 'reject')", name="ck_decision_value"),
        sa.CheckConstraint("decision <> 'reject' OR length(trim(coalesce(note, ''))) > 0",
                           name="ck_reject_needs_reason"),
    )


def downgrade() -> None:
    op.drop_table("recommendation_decisions")
    op.drop_table("recommendations")
    op.drop_column("project_segments", "run_id")
    op.drop_column("project_segments", "matched_by")
    op.drop_column("project_segments", "coverage")
    op.drop_table("coordination_runs")
