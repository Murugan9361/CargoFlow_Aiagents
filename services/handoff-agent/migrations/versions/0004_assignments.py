"""assignments: one row per lead handed to a salesperson

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    from app.models import Assignment

    Assignment.__table__.create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    op.drop_table("assignments")
