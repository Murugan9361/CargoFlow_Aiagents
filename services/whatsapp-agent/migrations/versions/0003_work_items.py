"""work items table: what an agent made from chat (drafts, scores, briefs)

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

from alembic import op
from cargoflow_shared.agent_kit.migration import create_work_items_table

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    create_work_items_table(op.get_bind())


def downgrade() -> None:
    pass  # the table is dropped together with the rest of the kit tables
