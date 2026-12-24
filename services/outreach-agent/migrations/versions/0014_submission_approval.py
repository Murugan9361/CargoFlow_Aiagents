"""Submissions from Research wait for a person's approval in Outreach

The Research Agent now submits its Verified rows to this service. A submission is not an approval: the lead is
stored as `pending_approval` and nothing is drafted or sent for it until a person approves it here.

- prospects.approval_status: pending_approval | approved | rejected. Every lead that exists today becomes
  `approved` (a person approved it in Research before it arrived), except a lead whose stored origin says it was
  submitted and is still pending.
- prospects.approved_by / approved_at / submitted_by / submitted_at: who and when, copied from the stored origin.
- prospects.research_run_id (indexed): the Research run, copied from the stored origin.
- prospects.run_title: "Hospitals in Madurai". Not known for older leads; left empty, never invented.

Revision ID: 0014
Revises: 0013
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import DATETIME

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _moment(value: Any) -> datetime | None:
    """An ISO time from the stored origin as the naive UTC the database keeps, or None if it is not a time."""
    if not isinstance(value, str) or not value:
        return None
    try:
        when = datetime.fromisoformat(value)
    except ValueError:
        return None
    return when.astimezone(UTC).replace(tzinfo=None) if when.tzinfo else when


def upgrade() -> None:
    ts = sa.DateTime().with_variant(DATETIME(fsp=6), "mysql")
    op.add_column("prospects", sa.Column("approval_status", sa.String(24), nullable=False, server_default="approved"))
    op.add_column("prospects", sa.Column("approved_by", sa.String(100), nullable=True))
    op.add_column("prospects", sa.Column("approved_at", ts, nullable=True))
    op.add_column("prospects", sa.Column("submitted_by", sa.String(100), nullable=True))
    op.add_column("prospects", sa.Column("submitted_at", ts, nullable=True))
    op.add_column("prospects", sa.Column("research_run_id", sa.Integer, nullable=True))
    op.add_column("prospects", sa.Column("run_title", sa.String(255), nullable=True))
    op.create_index("ix_prospects_approval_status", "prospects", ["approval_status"])
    op.create_index("ix_prospects_research_run_id", "prospects", ["research_run_id"])

    # Existing leads are all `approved` (the column default). What the stored origin says is copied across.
    bind = op.get_bind()
    prospects = sa.table(
        "prospects",
        sa.column("id", sa.Integer),
        sa.column("research_origin", sa.JSON),
        sa.column("approval_status", sa.String),
        sa.column("approved_by", sa.String),
        sa.column("approved_at", sa.DateTime),
        sa.column("submitted_by", sa.String),
        sa.column("submitted_at", sa.DateTime),
        sa.column("research_run_id", sa.Integer),
    )
    for pid, proof in bind.execute(sa.select(prospects.c.id, prospects.c.research_origin)).all():
        if not isinstance(proof, dict):
            continue
        values: dict[str, Any] = {}
        run = proof.get("run_id")
        if isinstance(run, int) and not isinstance(run, bool) and run > 0:
            values["research_run_id"] = run
        if proof.get("approval_status") == "pending_approval":
            values["approval_status"] = "pending_approval"
        if proof.get("approved_by"):
            values["approved_by"] = str(proof["approved_by"])[:100]
            values["approved_at"] = _moment(proof.get("approved_at"))
        if proof.get("submitted_by"):
            values["submitted_by"] = str(proof["submitted_by"])[:100]
            values["submitted_at"] = _moment(proof.get("submitted_at"))
        if values:
            bind.execute(sa.update(prospects).where(prospects.c.id == pid).values(**values))


def downgrade() -> None:
    op.drop_index("ix_prospects_research_run_id", table_name="prospects")
    op.drop_index("ix_prospects_approval_status", table_name="prospects")
    for column in ("run_title", "research_run_id", "submitted_at", "submitted_by", "approved_at", "approved_by",
                   "approval_status"):  # fmt: skip
        op.drop_column("prospects", column)
