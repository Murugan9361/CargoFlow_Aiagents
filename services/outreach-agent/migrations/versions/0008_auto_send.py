"""outreach_settings: automatic sending policy and chat send confirmation

auto_send_enabled starts off: an administrator switches it on. chat_send_confirmation starts on.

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
    op.add_column("outreach_settings", sa.Column("auto_send_enabled", sa.Boolean, nullable=False,
                                                 server_default=sa.false()))  # fmt: skip
    op.add_column("outreach_settings", sa.Column("chat_send_confirmation", sa.Boolean, nullable=False,
                                                 server_default=sa.true()))  # fmt: skip


def downgrade() -> None:
    op.drop_column("outreach_settings", "chat_send_confirmation")
    op.drop_column("outreach_settings", "auto_send_enabled")
