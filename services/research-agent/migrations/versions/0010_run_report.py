"""what became of everything each research run found, step by step

Only adds one empty column to research_runs. Existing rows are not changed.

Revision ID: 0010
Revises: 0009
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("research_runs", sa.Column("report", sa.JSON()))


def downgrade() -> None:
    op.drop_column("research_runs", "report")
