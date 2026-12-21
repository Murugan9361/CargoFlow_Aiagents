"""prospect-based outreach: one initial email per prospect, responses, handoffs, unsubscribes, activity

Replaces the 4-5 step sequence tables (approved 2026-12-18; they held development data only).
Opt-out hashes from `suppressions` are carried over to `unsubscribes` so no opt-out is lost.

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OPTS: dict[str, Any] = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_unicode_ci",
}


def ts(name: str, nullable: bool = False, index: bool = False) -> sa.Column:
    return sa.Column(name, DATETIME(fsp=6), nullable=nullable, index=index)


def pk() -> sa.Column:
    return sa.Column("id", sa.Integer, primary_key=True)


def fk(name: str, table: str, ondelete: str, nullable: bool = False, index: bool = True) -> sa.Column:
    return sa.Column(
        name, sa.Integer, sa.ForeignKey(f"{table}.id", ondelete=ondelete), nullable=nullable, index=index
    )


def upgrade() -> None:
    op.create_table(
        "prospects",
        pk(),
        sa.Column("research_company_id", sa.Integer, unique=True),
        sa.Column("external_ref", sa.String(64), unique=True),
        sa.Column("company_name", sa.String(255), nullable=False),
        sa.Column("contact_name", sa.String(255)),
        sa.Column("contact_role", sa.String(120)),
        sa.Column("email", sa.String(255), index=True),
        sa.Column("phone", sa.String(32)),
        sa.Column("website", sa.String(255)),
        sa.Column("sector", sa.String(64), nullable=False, index=True),
        sa.Column("sector_source", sa.String(16), nullable=False),
        sa.Column("location", sa.String(255)),
        sa.Column("description", sa.Text),
        sa.Column("research_summary", sa.Text),
        sa.Column("lead_source", sa.String(64), nullable=False),
        sa.Column("email_permission", sa.Boolean),
        sa.Column("whatsapp_permission", sa.Boolean, nullable=False),
        sa.Column("consent_note", sa.String(255)),
        sa.Column("raw_research", sa.JSON, nullable=False),
        sa.Column("is_sample", sa.Boolean, nullable=False, index=True),
        sa.Column("intake_status", sa.String(16), nullable=False, index=True),
        sa.Column("validation_errors", sa.JSON, nullable=False),
        fk("duplicate_of_id", "prospects", "SET NULL", nullable=True, index=False),
        sa.Column("response_status", sa.String(24), nullable=False, index=True),
        sa.Column("qualification_status", sa.String(24), nullable=False, index=True),
        sa.Column("wants_whatsapp", sa.Boolean, nullable=False),
        ts("follow_up_at", nullable=True, index=True),
        sa.Column("reengage_attempts", sa.Integer, nullable=False),
        ts("next_reengage_at", nullable=True, index=True),
        ts("last_activity_at", index=True),
        ts("created_at", index=True),
        ts("updated_at"),
        sa.Index("ix_prospects_sector_response", "sector", "response_status"),
        **OPTS,
    )
    op.create_table(
        "emails",
        pk(),
        fk("prospect_id", "prospects", "CASCADE"),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("attempt", sa.Integer, nullable=False),
        sa.Column("generated_subject", sa.String(255), nullable=False),
        sa.Column("generated_body", sa.Text, nullable=False),
        sa.Column("generated_by", sa.String(32), nullable=False),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("edited", sa.Boolean, nullable=False),
        sa.Column("status", sa.String(24), nullable=False, index=True),
        sa.Column("send_key", sa.String(36), nullable=False, unique=True),
        sa.Column("approved_by", sa.String(64)),
        ts("approved_at", nullable=True),
        ts("attempted_at", nullable=True),
        ts("sent_at", nullable=True, index=True),
        sa.Column("mode", sa.String(16)),
        sa.Column("smtp_message_id", sa.String(255)),
        sa.Column("smtp_response", sa.String(255)),
        sa.Column("error", sa.Text),
        ts("created_at"),
        ts("updated_at"),
        sa.UniqueConstraint("prospect_id", "kind", "attempt"),
        **OPTS,
    )
    op.create_table(
        "email_events",
        pk(),
        fk("email_id", "emails", "CASCADE"),
        sa.Column("type", sa.String(24), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("detail", sa.Text),
        ts("occurred_at"),
        **OPTS,
    )
    op.create_table(
        "responses",
        pk(),
        fk("prospect_id", "prospects", "CASCADE"),
        fk("email_id", "emails", "SET NULL", nullable=True, index=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("classification", sa.String(24), nullable=False),
        sa.Column("reason", sa.String(255), nullable=False),
        sa.Column("classified_by", sa.String(32), nullable=False),
        ts("follow_up_at", nullable=True),
        sa.Column("wants_whatsapp", sa.Boolean, nullable=False),
        ts("received_at"),
        **OPTS,
    )
    op.create_table(
        "handoffs",
        pk(),
        fk("prospect_id", "prospects", "CASCADE"),
        sa.Column("target", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, index=True),
        sa.Column("kit_handoff_id", sa.String(36)),
        sa.Column("trigger", sa.String(32)),
        sa.Column("summary", sa.JSON, nullable=False),
        sa.Column("detail", sa.String(255)),
        ts("created_at"),
        ts("updated_at"),
        sa.UniqueConstraint("prospect_id", "target"),
        **OPTS,
    )
    op.create_table(
        "unsubscribes",
        pk(),
        sa.Column("hash", sa.String(64), nullable=False, index=True),
        fk("prospect_id", "prospects", "SET NULL", nullable=True, index=False),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("note", sa.String(255)),
        ts("recorded_at"),
        ts("revoked_at", nullable=True),
        sa.Column("revoked_reason", sa.String(255)),
        **OPTS,
    )
    op.create_table(
        "activities",
        pk(),
        fk("prospect_id", "prospects", "CASCADE", nullable=True),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("action", sa.String(64), nullable=False, index=True),
        sa.Column("detail", sa.JSON, nullable=False),
        ts("created_at", index=True),
        **OPTS,
    )
    op.create_table(
        "outreach_settings",
        pk(),
        sa.Column("reengagement_enabled", sa.Boolean, nullable=False),
        sa.Column("reengagement_interval_days", sa.Integer, nullable=False),
        sa.Column("reengagement_max_attempts", sa.Integer, nullable=False),
        sa.Column("followup_enabled", sa.Boolean, nullable=False),
        sa.Column("updated_by", sa.String(64)),
        ts("updated_at"),
        **OPTS,
    )

    # Keep every opt-out recorded under the old design.
    op.execute(
        "INSERT INTO unsubscribes (hash, source, note, recorded_at) "
        "SELECT hash, 'migrated', 'carried over from the sequence design', created_at FROM suppressions"
    )
    for table in ("processed_mail", "replies", "email_steps", "sequences", "suppressions"):
        op.drop_table(table)


def downgrade() -> None:
    raise NotImplementedError("0006 replaced the sequence tables; restore from a backup to go back.")
