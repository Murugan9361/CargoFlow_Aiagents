"""whatsapp-agent tables

Revision ID: 0002
Revises: 0001
"""
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OPTS: dict[str, Any] = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"}


def ts(name: str, **kw: Any) -> sa.Column:
    kw.setdefault("nullable", False)
    return sa.Column(name, DATETIME(fsp=6), **kw)


def conversation() -> sa.Column:
    fk = sa.ForeignKey("conversations.id", ondelete="CASCADE")
    return sa.Column("conversation_id", sa.Integer, fk, nullable=False, index=True)


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("phone", sa.String(32), nullable=False, unique=True),
        sa.Column("name", sa.String(255)),
        sa.Column("language", sa.String(8), nullable=False),
        sa.Column("state", sa.String(32), nullable=False, index=True),
        sa.Column("answers", sa.JSON, nullable=False),
        ts("created_at"),
        ts("updated_at"),
        **OPTS,
    )
    op.create_table(
        "messages",
        sa.Column("id", sa.Integer, primary_key=True),
        conversation(),
        sa.Column("direction", sa.String(3), nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("provider_message_id", sa.String(191), unique=True),
        sa.Column("status", sa.String(16), nullable=False),
        ts("created_at"),
        **OPTS,
    )
    op.create_table(
        "outbox_events",
        sa.Column("id", sa.Integer, primary_key=True),
        conversation(),
        sa.Column("type", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON, nullable=False),
        sa.Column("idempotency_key", sa.String(191), nullable=False, unique=True),
        ts("published_at", nullable=True, index=True),
        ts("created_at"),
        **OPTS,
    )


def downgrade() -> None:
    for table in ("outbox_events", "messages", "conversations"):
        op.drop_table(table)
