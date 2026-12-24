"""the run's approval state is stored: collecting, awaiting_approval, approved, sending, sent, ...

Revision ID: 0014
Revises: 0013
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from sqlalchemy.dialects.mysql import DATETIME

TS = DATETIME(fsp=6)

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("research_runs", sa.Column("flow_state", sa.String(24)))
    op.add_column("research_runs", sa.Column("flow_note", sa.Text()))
    op.add_column("research_runs", sa.Column("approved_by", sa.String(64)))
    op.add_column("research_runs", sa.Column("approved_at", TS))
    op.add_column("research_runs", sa.Column("sent_at", TS))
    op.create_index("ix_research_runs_flow_state", "research_runs", ["flow_state"])


def downgrade() -> None:
    op.drop_index("ix_research_runs_flow_state", table_name="research_runs")
    for name in ("sent_at", "approved_at", "approved_by", "flow_note", "flow_state"):
        op.drop_column("research_runs", name)
