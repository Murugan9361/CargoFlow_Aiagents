"""delivered / opened / replied / bounced tracking

Revision ID: 0005
Revises: 0004
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = ("delivered_at", "opened_at", "replied_at", "bounced_at", "checked_at")


def upgrade() -> None:
    for name in COLUMNS:
        op.add_column("email_steps", sa.Column(name, DATETIME(fsp=6), nullable=True))
    op.create_table(
        "processed_mail",
        sa.Column("hash", sa.String(64), primary_key=True),
        sa.Column("created_at", DATETIME(fsp=6), nullable=False),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
    )


def downgrade() -> None:
    op.drop_table("processed_mail")
    for name in reversed(COLUMNS):
        op.drop_column("email_steps", name)
