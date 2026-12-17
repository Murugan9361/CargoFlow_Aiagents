"""follow-ups, human replies and the on/off switch

Revision ID: 0003
Revises: 0002
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("last_inbound_at", DATETIME(fsp=6)))
    op.add_column("conversations", sa.Column("followups_sent", sa.Integer, nullable=False, server_default="0"))
    op.execute(
        "UPDATE conversations c SET last_inbound_at = "
        "(SELECT MAX(created_at) FROM messages WHERE conversation_id = c.id AND direction = 'in'), "
        "updated_at = c.updated_at"
    )
    op.add_column("messages", sa.Column("sender", sa.String(16), nullable=False, server_default="agent"))
    op.execute("UPDATE messages SET sender = 'lead' WHERE direction = 'in'")
    op.create_table(
        "agent_settings",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
    )


def downgrade() -> None:
    op.drop_table("agent_settings")
    op.drop_column("messages", "sender")
    op.drop_column("conversations", "followups_sent")
    op.drop_column("conversations", "last_inbound_at")
