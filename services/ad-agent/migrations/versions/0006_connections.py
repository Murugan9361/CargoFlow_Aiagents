"""logged-in social accounts (the token is stored encrypted)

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


def upgrade() -> None:
    op.create_table(
        "studio_connections",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("company_id", sa.String(64), nullable=False, index=True),
        sa.Column("platform", sa.String(32), nullable=False),
        sa.Column("account_id", sa.String(64), nullable=False),
        sa.Column("username", sa.String(64), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("avatar_url", sa.Text, nullable=False),
        sa.Column("page_id", sa.String(64), nullable=False),
        sa.Column("page_name", sa.String(128), nullable=False),
        sa.Column("token", sa.Text, nullable=False),
        sa.Column("connected_by", sa.String(128), nullable=False),
        sa.Column("created_at", DATETIME(fsp=6), nullable=False),
        sa.Column("updated_at", DATETIME(fsp=6), nullable=False),
        sa.UniqueConstraint("company_id", "platform"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
    )


def downgrade() -> None:
    op.drop_table("studio_connections")
