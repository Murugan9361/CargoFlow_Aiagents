"""chat, handoff, settings, key store and audit tables (agent kit)

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

from alembic import op
from cargoflow_shared.agent_kit.migration import create_agent_kit_tables, drop_agent_kit_tables

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    create_agent_kit_tables(op.get_bind())


def downgrade() -> None:
    drop_agent_kit_tables(op.get_bind())
