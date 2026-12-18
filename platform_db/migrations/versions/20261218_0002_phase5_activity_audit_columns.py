"""Phase 5: extend activity_logs with structured migration/validation/connection tracking fields.

Revision ID: 20261218_0002
Revises: 20261218_0001
Create Date: 2026-12-18 20:45:00
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "20261218_0002"
down_revision: Union[str, Sequence[str], None] = "20261218_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "activity_logs",
        sa.Column("action_description", sa.String(length=255), server_default=sa.text("''"), nullable=False),
    )
    op.add_column("activity_logs", sa.Column("source_db_type", sa.String(length=32), nullable=True))
    op.add_column("activity_logs", sa.Column("target_db_type", sa.String(length=32), nullable=True))
    op.add_column("activity_logs", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("activity_logs", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("activity_logs", sa.Column("duration_ms", sa.Integer(), nullable=True))
    op.add_column("activity_logs", sa.Column("tables_processed", sa.Integer(), nullable=True))
    op.add_column("activity_logs", sa.Column("rows_processed", sa.BigInteger(), nullable=True))
    # PRIVACY: Only sanitized aggregate/table summary counts are permitted in validation_summary.
    op.add_column(
        "activity_logs",
        sa.Column("validation_summary", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column("activity_logs", sa.Column("error_summary", sa.String(length=500), nullable=True))

    op.create_index("ix_activity_logs_source_db_type", "activity_logs", ["source_db_type"], unique=False)
    op.create_index("ix_activity_logs_target_db_type", "activity_logs", ["target_db_type"], unique=False)
    op.create_index("ix_activity_logs_started_at", "activity_logs", ["started_at"], unique=False)
    op.create_index("ix_activity_logs_user_created", "activity_logs", ["user_id", "created_at"], unique=False)
    op.create_index("ix_activity_logs_event_created", "activity_logs", ["event_type", "created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_activity_logs_event_created", table_name="activity_logs")
    op.drop_index("ix_activity_logs_user_created", table_name="activity_logs")
    op.drop_index("ix_activity_logs_started_at", table_name="activity_logs")
    op.drop_index("ix_activity_logs_target_db_type", table_name="activity_logs")
    op.drop_index("ix_activity_logs_source_db_type", table_name="activity_logs")

    op.drop_column("activity_logs", "error_summary")
    op.drop_column("activity_logs", "validation_summary")
    op.drop_column("activity_logs", "rows_processed")
    op.drop_column("activity_logs", "tables_processed")
    op.drop_column("activity_logs", "duration_ms")
    op.drop_column("activity_logs", "completed_at")
    op.drop_column("activity_logs", "started_at")
    op.drop_column("activity_logs", "target_db_type")
    op.drop_column("activity_logs", "source_db_type")
    op.drop_column("activity_logs", "action_description")
