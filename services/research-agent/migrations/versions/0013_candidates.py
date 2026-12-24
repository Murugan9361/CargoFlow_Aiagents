"""one row per website a search offered, with what became of it; remove the OpenStreetMap copy

Revision ID: 0013
Revises: 0012
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from cargoflow_shared.db import TABLE_ARGS

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "research_candidates",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("research_runs.id"), nullable=False),
        sa.Column("url", sa.String(512)),
        sa.Column("domain", sa.String(255)),
        sa.Column("name", sa.String(255)),
        sa.Column("source", sa.String(64)),
        sa.Column("stage", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("drop_reason", sa.String(200)),
        sa.Column("company_id", sa.Integer),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        **TABLE_ARGS,
    )
    op.create_index("ix_research_candidates_run", "research_candidates", ["run_id", "status"])
    for table in ("osm_places", "osm_localities", "osm_imports"):
        op.execute(f"DROP TABLE IF EXISTS {table}")


def downgrade() -> None:
    op.drop_index("ix_research_candidates_run", table_name="research_candidates")
    op.drop_table("research_candidates")
