"""Per-step planned_start_at on batch stage logs.

Revision ID: 145_stage_log_planned_start_at
Revises: 144_production_batch_stage_log_items
Create Date: 2026-10-25
"""
from datetime import timedelta

import sqlalchemy as sa
from alembic import op

revision = "145_stage_log_planned_start_at"
down_revision = "144_production_batch_stage_log_items"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "production_batch_stage_logs",
        sa.Column("planned_start_at", sa.DateTime(), nullable=True),
    )

    # Core tables only. The live ORM models include columns added in later
    # revisions (production_batches.program_id arrives in 146).
    batches = sa.table(
        "production_batches",
        sa.column("id", sa.Integer),
        sa.column("workspace_id", sa.Integer),
        sa.column("planned_start_at", sa.DateTime),
    )
    logs = sa.table(
        "production_batch_stage_logs",
        sa.column("id", sa.Integer),
        sa.column("batch_id", sa.Integer),
        sa.column("workspace_id", sa.Integer),
        sa.column("stage_order", sa.Integer),
        sa.column("expected_duration_minutes", sa.Integer),
        sa.column("planned_start_at", sa.DateTime),
    )
    bind = op.get_bind()
    rows = bind.execute(
        sa.select(
            batches.c.id,
            batches.c.workspace_id,
            batches.c.planned_start_at,
        ).where(batches.c.planned_start_at.isnot(None))
    ).fetchall()
    for batch_id, workspace_id, planned in rows:
        log_rows = bind.execute(
            sa.select(logs.c.id, logs.c.expected_duration_minutes)
            .where(
                logs.c.batch_id == batch_id,
                logs.c.workspace_id == workspace_id,
            )
            .order_by(logs.c.stage_order.asc(), logs.c.id.asc())
        ).fetchall()
        cursor = planned
        for log_id, minutes in log_rows:
            bind.execute(
                logs.update().where(logs.c.id == log_id).values(planned_start_at=cursor)
            )
            cursor = cursor + timedelta(minutes=minutes or 0)


def downgrade() -> None:
    op.drop_column("production_batch_stage_logs", "planned_start_at")
