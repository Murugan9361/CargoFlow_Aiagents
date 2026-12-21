"""who approved or rejected each research result

Only adds three empty columns to research_results. Existing rows are not changed: an empty
review_status means nobody has reviewed the result yet, so it cannot be sent to Outreach.

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "research_results"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("review_status", sa.String(16)))
    op.add_column(TABLE, sa.Column("reviewed_by", sa.String(100)))
    op.add_column(TABLE, sa.Column("reviewed_at", DATETIME(fsp=6)))


def downgrade() -> None:
    for column in ("reviewed_at", "reviewed_by", "review_status"):
        op.drop_column(TABLE, column)
