"""One Outreach view: the chat inside the 11-tab page, person routing, no approval bypasses

- outreach_chat_threads / outreach_chat_messages: chat history per signed-in person and per chat.
- outreach_chat_tool_calls: the chat's audit log (person, tool, arguments, result, time). A tool that changes
  data waits there as `proposed` until the person confirms it.
- handoffs.requested_by: a person's routing choice (Handoff or WhatsApp) made in a tab or the chat.
- chat_actions is dropped (the old chat's proposals), and so are outreach_settings.auto_send_enabled and
  chat_send_confirmation: every send needs an approved batch, and every chat change needs a Confirm click.

Revision ID: 0011
Revises: 0010
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision: str = "0011"
down_revision: str | None = "0010"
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
        "outreach_chat_threads",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user", sa.String(64), nullable=False, index=True),
        sa.Column("title", sa.String(120), nullable=False),
        ts("created_at"),
        ts("updated_at", index=True),
        **OPTS,
    )
    op.create_table(
        "outreach_chat_messages",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "thread_id",
            sa.String(36),
            sa.ForeignKey("outreach_chat_threads.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("context", sa.JSON, nullable=False),
        sa.Column("cards", sa.JSON, nullable=False),
        ts("created_at"),
        **OPTS,
    )
    op.create_table(
        "outreach_chat_tool_calls",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "thread_id",
            sa.String(36),
            sa.ForeignKey("outreach_chat_threads.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("user", sa.String(64), nullable=False, index=True),
        sa.Column("tool", sa.String(48), nullable=False, index=True),
        sa.Column("args", sa.JSON, nullable=False),
        sa.Column("preview", sa.JSON, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, index=True),
        sa.Column("result", sa.JSON, nullable=False),
        ts("created_at", index=True),
        ts("decided_at", nullable=True),
        ts("finished_at", nullable=True),
        **OPTS,
    )
    op.add_column("handoffs", sa.Column("requested_by", sa.String(64), nullable=True))
    op.drop_table("chat_actions")
    op.drop_column("outreach_settings", "auto_send_enabled")
    op.drop_column("outreach_settings", "chat_send_confirmation")


def downgrade() -> None:
    op.add_column("outreach_settings", sa.Column("chat_send_confirmation", sa.Boolean, nullable=False,
                                                 server_default=sa.true()))  # fmt: skip
    op.add_column("outreach_settings", sa.Column("auto_send_enabled", sa.Boolean, nullable=False,
                                                 server_default=sa.false()))  # fmt: skip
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
    op.drop_column("handoffs", "requested_by")
    op.drop_table("outreach_chat_tool_calls")
    op.drop_table("outreach_chat_messages")
    op.drop_table("outreach_chat_threads")
