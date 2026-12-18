"""Phase 8: add created_by_app, error_summary, and extra_target_tables to migration_history.

Revision ID: 20261218_0003
Revises: 20261218_0002
Create Date: 2026-12-18 22:00:00
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "20261218_0003"
down_revision: Union[str, Sequence[str], None] = "20261218_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "migration_history",
        sa.Column("created_by_app", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "migration_history",
        sa.Column("error_summary", sa.String(length=500), nullable=True),
    )
    # PRIVACY: Store ONLY sanitized extra table names present on target; never write row data or secrets.
    op.add_column(
        "migration_history",
        sa.Column(
            "extra_target_tables",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("migration_history", "extra_target_tables")
    op.drop_column("migration_history", "error_summary")
    op.drop_column("migration_history", "created_by_app")
