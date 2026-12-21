"""Outreach pipeline UI: draft check results, a pausable paced send queue

emails.meta holds the CRM draft details (personalization, facts used, review note, server check result).
outreach_settings.sending_paused and next_send_at drive the paced send queue (random 30-120 s gap).

Revision ID: 0009
Revises: 0008
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")


def upgrade() -> None:
    op.add_column("emails", sa.Column("meta", sa.JSON, nullable=True))
    op.add_column("outreach_settings", sa.Column("sending_paused", sa.Boolean, nullable=False,
                                                 server_default=sa.false()))  # fmt: skip
    op.add_column("outreach_settings", sa.Column("next_send_at", TS, nullable=True))
    op.add_column("outreach_settings", sa.Column("imap_last_poll_at", TS, nullable=True))
    op.add_column("outreach_settings", sa.Column("imap_last_result", sa.String(255), nullable=True))


def downgrade() -> None:
    op.drop_column("outreach_settings", "imap_last_result")
    op.drop_column("outreach_settings", "imap_last_poll_at")
    op.drop_column("outreach_settings", "next_send_at")
    op.drop_column("outreach_settings", "sending_paused")
    op.drop_column("emails", "meta")
