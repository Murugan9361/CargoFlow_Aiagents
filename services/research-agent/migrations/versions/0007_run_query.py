"""what each research run was asked for, for the search history

Only adds one empty column to research_runs. Existing rows are not changed.

Revision ID: 0007
Revises: 0006
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("research_runs", sa.Column("query", sa.JSON()))


def downgrade() -> None:
    op.drop_column("research_runs", "query")
