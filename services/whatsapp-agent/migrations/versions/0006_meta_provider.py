"""Meta Cloud API: chat provider, send retries, longer addresses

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
    op.alter_column("conversations", "phone", type_=sa.String(191), existing_type=sa.String(32), existing_nullable=False)
    op.add_column("conversations", sa.Column("provider", sa.String(16), nullable=False, server_default="mock"))
    op.add_column("messages", sa.Column("attempts", sa.Integer, nullable=False, server_default="0"))
    op.add_column("messages", sa.Column("next_attempt_at", DATETIME(fsp=6)))


def downgrade() -> None:
    op.drop_column("messages", "next_attempt_at")
    op.drop_column("messages", "attempts")
    op.drop_column("conversations", "provider")
    op.alter_column("conversations", "phone", type_=sa.String(32), existing_type=sa.String(191), existing_nullable=False)
