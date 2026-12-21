"""chat_actions: actions the Outreach chat proposed, confirmed or refused (history and audit)

Revision ID: 0007
Revises: 0006
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OPTS: dict[str, Any] = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_unicode_ci",
}


def ts(name: str, nullable: bool = False, index: bool = False) -> sa.Column:
    return sa.Column(name, DATETIME(fsp=6), nullable=nullable, index=index)


def upgrade() -> None:
    op.create_table(
        "chat_actions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("kind", sa.String(24), nullable=False, index=True),
        sa.Column("prospect_id", sa.Integer, sa.ForeignKey("prospects.id", ondelete="SET NULL"), index=True),
        sa.Column("email_id", sa.Integer, sa.ForeignKey("emails.id", ondelete="SET NULL")),
        sa.Column("question", sa.String(500), nullable=False),
        sa.Column("params", sa.JSON, nullable=False),
        sa.Column("preview", sa.JSON, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, index=True),
        sa.Column("result", sa.JSON, nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("decided_by", sa.String(64)),
        ts("created_at", index=True),
        ts("expires_at"),
        ts("decided_at", nullable=True),
        **OPTS,
    )


def downgrade() -> None:
    op.drop_table("chat_actions")
