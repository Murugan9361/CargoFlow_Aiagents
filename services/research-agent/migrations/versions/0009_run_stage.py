"""the step each research run is on, for the progress shown on the page

Only adds one empty column to research_runs. Existing rows are not changed.

Revision ID: 0009
Revises: 0008
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("research_runs", sa.Column("stage", sa.String(16)))


def downgrade() -> None:
    op.drop_column("research_runs", "stage")
