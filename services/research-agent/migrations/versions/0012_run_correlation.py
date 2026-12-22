"""remember which chat session started each run, so a session shows its own run and a past run brings back its chat

Adds one empty column to research_runs. Existing rows are not changed.

Revision ID: 0012
Revises: 0011
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("research_runs", sa.Column("session_id", sa.String(36)))
    op.create_index("ix_research_runs_session_id", "research_runs", ["session_id"])


def downgrade() -> None:
    op.drop_index("ix_research_runs_session_id", table_name="research_runs")
    op.drop_column("research_runs", "session_id")
