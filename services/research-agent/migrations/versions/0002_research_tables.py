"""research-agent tables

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


def ts(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, DATETIME(fsp=6), nullable=nullable)


def pk() -> sa.Column:
    return sa.Column("id", sa.Integer, primary_key=True)


def company(name: str = "company_id", **kw: Any) -> sa.Column:
    fk = sa.ForeignKey("companies_found.id", ondelete="CASCADE")
    return sa.Column(name, sa.Integer, fk, nullable=False, **kw)


def run() -> sa.Column:
    return sa.Column("run_id", sa.Integer, sa.ForeignKey("research_runs.id"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "research_runs",
        pk(),
        sa.Column("trigger", sa.String(20), nullable=False),
        sa.Column("trigger_key", sa.String(64), unique=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("adapter_mode", sa.String(10), nullable=False),
        sa.Column("alert", sa.Text),
        ts("started_at"),
        ts("finished_at", nullable=True),
        **OPTS,
    )
    op.create_table(
        "companies_found",
        pk(),
        run(),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("external_id", sa.String(128), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("city", sa.String(64), index=True),
        sa.Column("domain", sa.String(255)),
        sa.Column("gst_number", sa.String(32)),
        sa.Column("phone", sa.String(32)),
        sa.Column("found_at", DATETIME(fsp=6), nullable=False, index=True),
        **OPTS,
    )
    op.create_table(
        "company_enrichment",
        company(primary_key=True, autoincrement=False),
        sa.Column("city", sa.String(64)),
        sa.Column("branches", sa.Integer),
        sa.Column("staff_size", sa.Integer),
        sa.Column("business_type", sa.String(32)),
        sa.Column("website", sa.String(255)),
        ts("enriched_at"),
        **OPTS,
    )
    op.create_table(
        "decision_makers",
        pk(),
        company(index=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("role", sa.String(128), nullable=False),
        sa.Column("phone", sa.String(32)),
        sa.Column("email", sa.String(255)),
        sa.Column("phone_verified", sa.Boolean, nullable=False),
        sa.Column("email_verified", sa.Boolean, nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("sourced_on", sa.Date, nullable=False),
        **OPTS,
    )
    op.create_table(
        "buying_signals",
        pk(),
        company(index=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("evidence", sa.Text, nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        **OPTS,
    )
    op.create_table(
        "duplicate_matches",
        pk(),
        company(index=True),
        company("matched_company_id"),
        sa.Column("matched_on", sa.String(20), nullable=False),
        **OPTS,
    )
    op.create_table(
        "credit_usage",
        pk(),
        run(),
        sa.Column("provider", sa.String(20), nullable=False, index=True),
        sa.Column("operation", sa.String(20), nullable=False),
        sa.Column("credits", sa.Integer, nullable=False),
        sa.Column("is_mock", sa.Boolean, nullable=False),
        ts("created_at"),
        **OPTS,
    )
    op.create_table(
        "research_results",
        pk(),
        company(unique=True),
        run(),
        sa.Column("status", sa.String(32), nullable=False, index=True),
        sa.Column("fit", sa.JSON),
        ts("published_at", nullable=True),
        ts("created_at"),
        **OPTS,
    )


def downgrade() -> None:
    for table in (
        "research_results",
        "credit_usage",
        "duplicate_matches",
        "buying_signals",
        "decision_makers",
        "company_enrichment",
        "companies_found",
        "research_runs",
    ):
        op.drop_table(table)
