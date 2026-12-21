"""ad studio tables; company_id on the older ad drafts

Revision ID: 0005
Revises: 0004
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _table(name: str, *columns: sa.schema.SchemaItem) -> None:
    op.create_table(
        name,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("company_id", sa.String(64), nullable=False, index=True),
        *columns,
        sa.Column("created_at", DATETIME(fsp=6), nullable=False),
        sa.Column("updated_at", DATETIME(fsp=6), nullable=False),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
    )


def _col(name: str, kind, null: bool = False, index: bool = False) -> sa.Column:
    return sa.Column(name, kind, nullable=null, index=index)


def upgrade() -> None:
    op.add_column("ad_drafts", sa.Column("company_id", sa.String(64), nullable=False, server_default="default"))
    _table("studio_ads", _col("domain", sa.String(64)), _col("product", sa.String(128)), _col("poster_type", sa.String(32)),
           _col("season", sa.String(16), True), _col("channel", sa.String(32)), _col("tone", sa.String(16)),
           _col("current_version", sa.Integer))
    _table("studio_versions", _col("ad_id", sa.Integer, index=True), _col("number", sa.Integer), _col("status", sa.String(16)),
           _col("source", sa.String(8)), _col("content", sa.JSON), _col("created_by", sa.String(128)),
           _col("approved_by", sa.String(300), True), _col("approved_at", DATETIME(fsp=6), True),
           _col("reject_reason", sa.String(500), True), sa.UniqueConstraint("ad_id", "number"))
    _table("studio_signoffs", _col("version_id", sa.Integer, index=True), _col("kind", sa.String(24)),
           _col("user", sa.String(128)), sa.UniqueConstraint("version_id", "kind", "user"))
    _table("studio_posts", _col("version_id", sa.Integer, index=True), _col("platform", sa.String(32)),
           _col("status", sa.String(16)), _col("attempts", sa.Integer), _col("scheduled_at", DATETIME(fsp=6), True),
           _col("posted_at", DATETIME(fsp=6), True), _col("link", sa.String(500), True), _col("error", sa.String(500), True),
           _col("payload", sa.JSON, True), sa.UniqueConstraint("company_id", "version_id", "platform"))


def downgrade() -> None:
    for name in ("studio_posts", "studio_signoffs", "studio_versions", "studio_ads"):
        op.drop_table(name)
    op.drop_column("ad_drafts", "company_id")
