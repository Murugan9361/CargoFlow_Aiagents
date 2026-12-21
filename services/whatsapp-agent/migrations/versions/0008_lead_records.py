"""central lead records and the log of everything the Ad and Outreach agents sent

Revision ID: 0008
Revises: 0007
"""
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OPTS: dict[str, Any] = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"}


def ts(name: str) -> sa.Column:
    return sa.Column(name, DATETIME(fsp=6), nullable=False)


def upgrade() -> None:
    op.create_table(
        "leads",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("phone", sa.String(32), nullable=False, unique=True),
        sa.Column("lead_id", sa.String(64), index=True),
        sa.Column("name", sa.String(255)),
        sa.Column("email", sa.String(255)),
        sa.Column("campaign_name", sa.String(255), index=True),
        sa.Column("campaign_id", sa.String(64)),
        sa.Column("original_source", sa.String(64), nullable=False),
        sa.Column("sources", sa.JSON, nullable=False),
        sa.Column("context", sa.Text),
        sa.Column("product_interest", sa.String(255)),
        sa.Column("requirements", sa.Text),
        sa.Column("budget", sa.String(128)),
        sa.Column("timeline", sa.String(128)),
        sa.Column("location", sa.String(255)),
        sa.Column("language", sa.String(8)),
        sa.Column("consent", sa.Boolean),
        sa.Column("details", sa.JSON, nullable=False),
        sa.Column("extra", sa.JSON, nullable=False),
        ts("created_at"),
        ts("updated_at"),
        **OPTS,
    )
    op.create_table(
        "lead_inputs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("lead_record_id", sa.Integer, sa.ForeignKey("leads.id", ondelete="CASCADE"), nullable=False,
                  index=True),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("campaign_name", sa.String(255)),
        sa.Column("payload", sa.JSON, nullable=False),
        sa.Column("duplicate", sa.Boolean, nullable=False),
        sa.Column("intro_queued", sa.Boolean, nullable=False),
        ts("received_at"),
        **OPTS,
    )


def downgrade() -> None:
    op.drop_table("lead_inputs")
    op.drop_table("leads")
