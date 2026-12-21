"""outreach-agent tables

Revision ID: 0004
Revises: 0003
"""
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OPTS: dict[str, Any] = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"}


def ts(name: str, nullable: bool = False, index: bool = False) -> sa.Column:
    return sa.Column(name, DATETIME(fsp=6), nullable=nullable, index=index)


def pk() -> sa.Column:
    return sa.Column("id", sa.Integer, primary_key=True)


def sequence_fk(**kw: Any) -> sa.Column:
    fk = sa.ForeignKey("sequences.id", ondelete="CASCADE")
    return sa.Column("sequence_id", sa.Integer, fk, nullable=False, **kw)


def upgrade() -> None:
    op.create_table(
        "sequences",
        pk(),
        sa.Column("company_id", sa.Integer, nullable=False, unique=True),
        sa.Column("company_name", sa.String(255), nullable=False),
        sa.Column("contact_name", sa.String(255), nullable=False),
        sa.Column("contact_email", sa.String(255), nullable=False, index=True),
        sa.Column("contact_phone", sa.String(32)),
        sa.Column("status", sa.String(32), nullable=False, index=True),
        sa.Column("stop_reason", sa.String(64)),
        sa.Column("is_mock", sa.Boolean, nullable=False),
        ts("created_at"),
        ts("approved_at", nullable=True),
        **OPTS,
    )
    op.create_table(
        "email_steps",
        pk(),
        sequence_fk(),
        sa.Column("number", sa.Integer, nullable=False),
        sa.Column("day_offset", sa.Integer, nullable=False),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, index=True),
        sa.Column("send_key", sa.String(36), nullable=False, unique=True),
        ts("due_at", nullable=True, index=True),
        ts("attempted_at", nullable=True),
        ts("sent_at", nullable=True),
        sa.Column("provider", sa.String(16)),
        sa.Column("provider_message_id", sa.String(255)),
        sa.Column("error", sa.Text),
        sa.UniqueConstraint("sequence_id", "number"),
        **OPTS,
    )
    op.create_table(
        "replies",
        pk(),
        sequence_fk(index=True),
        sa.Column("intent", sa.String(32), nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        ts("received_at"),
        **OPTS,
    )
    op.create_table(
        "suppressions",
        sa.Column("hash", sa.String(64), primary_key=True),
        ts("created_at"),
        **OPTS,
    )
    op.create_table(
        "outbox_events",
        pk(),
        sa.Column("type", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON, nullable=False),
        sa.Column("idempotency_key", sa.String(36), nullable=False),
        ts("created_at"),
        ts("published_at", nullable=True, index=True),
        **OPTS,
    )


def downgrade() -> None:
    for table in ("outbox_events", "suppressions", "replies", "email_steps", "sequences"):
        op.drop_table(table)
