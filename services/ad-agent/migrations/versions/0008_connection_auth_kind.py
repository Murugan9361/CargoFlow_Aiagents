"""how an Instagram account was logged in (Facebook Page token or Instagram Login) and its account type

Revision ID: 0008
Revises: 0007
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("studio_connections", sa.Column("auth_kind", sa.String(12), nullable=False, server_default="facebook"))
    op.add_column("studio_connections", sa.Column("account_type", sa.String(20), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("studio_connections", "account_type")
    op.drop_column("studio_connections", "auth_kind")
