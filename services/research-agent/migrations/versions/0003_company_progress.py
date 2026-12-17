"""track each company's progress, so an interrupted run can be resumed

Only adds columns to companies_found. Existing rows are not changed.

Revision ID: 0003
Revises: 0002
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "companies_found"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("state", sa.String(16)))
    op.add_column(TABLE, sa.Column("stage", sa.String(16)))
    op.add_column(TABLE, sa.Column("attempts", sa.Integer, nullable=False, server_default="0"))
    op.add_column(TABLE, sa.Column("error", sa.Text))
    op.add_column(TABLE, sa.Column("extra", sa.JSON))
    op.create_index("ix_companies_found_state", TABLE, ["state"])


def downgrade() -> None:
    op.drop_index("ix_companies_found_state", table_name=TABLE)
    for column in ("extra", "error", "attempts", "stage", "state"):
        op.drop_column(TABLE, column)
