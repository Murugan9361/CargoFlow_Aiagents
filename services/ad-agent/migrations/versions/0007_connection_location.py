"""the Page's location, kept with a logged-in Instagram account

Revision ID: 0007
Revises: 0006
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("studio_connections", sa.Column("location_id", sa.String(64), nullable=False, server_default=""))
    op.add_column("studio_connections", sa.Column("location_name", sa.String(256), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("studio_connections", "location_name")
    op.drop_column("studio_connections", "location_id")
