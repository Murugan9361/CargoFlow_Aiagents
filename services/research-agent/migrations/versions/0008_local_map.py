"""our own copy of OpenStreetMap, so a search needs no public map server

Adds three empty tables of public map data. Existing tables are not touched.

Revision ID: 0008
Revises: 0007
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from cargoflow_shared.db import TABLE_ARGS

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "osm_places",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("ref", sa.String(32), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("lat", sa.Double(), nullable=False),
        sa.Column("lon", sa.Double(), nullable=False),
        sa.Column("tags", sa.String(255), nullable=False),
        sa.Column("website", sa.String(255)),
        sa.Column("email", sa.String(255)),
        sa.Column("phone", sa.String(64)),
        sa.Column("address", sa.String(500)),
        **TABLE_ARGS,
    )
    op.create_index("ix_osm_places_position", "osm_places", ["lat", "lon"])
    op.create_table(
        "osm_localities",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("lat", sa.Double(), nullable=False),
        sa.Column("lon", sa.Double(), nullable=False),
        **TABLE_ARGS,
    )
    op.create_index("ix_osm_localities_name", "osm_localities", ["name"])
    op.create_table(
        "osm_imports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("region", sa.String(64), nullable=False),
        sa.Column("data_date", sa.Date(), nullable=False),
        sa.Column("places", sa.Integer(), nullable=False),
        **TABLE_ARGS,
    )


def downgrade() -> None:
    for table in ("osm_imports", "osm_localities", "osm_places"):
        op.drop_table(table)
