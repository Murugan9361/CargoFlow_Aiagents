"""work items table: what an agent made from chat (drafts, scores, briefs)

Revision ID: 0005
Revises: 0004
"""

from collections.abc import Sequence

from alembic import op
from cargoflow_shared.agent_kit.migration import create_work_items_table

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    create_work_items_table(op.get_bind())


def downgrade() -> None:
    pass  # the table is dropped together with the rest of the kit tables
