"""Remove the built-in sample data: delete every sample prospect and drop prospects.is_sample

The Outreach Agent now holds only prospects received from the Research Agent (or a CSV the owner uploads).
Rows that were loaded as fictitious sample data are deleted with everything attached to them. The downgrade
puts the column back (all false); the deleted rows are not restored.

Revision ID: 0010
Revises: 0009
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SAMPLE = "SELECT id FROM (SELECT id FROM prospects WHERE is_sample = 1) AS s"
SAMPLE_EMAILS = f"SELECT id FROM (SELECT id FROM emails WHERE prospect_id IN ({SAMPLE})) AS e"


def upgrade() -> None:
    # Children first, so this does not depend on the foreign keys' ON DELETE rules.
    op.execute(f"DELETE FROM email_events WHERE email_id IN ({SAMPLE_EMAILS})")
    op.execute(f"UPDATE chat_actions SET email_id = NULL WHERE email_id IN ({SAMPLE_EMAILS})")
    op.execute(f"UPDATE chat_actions SET prospect_id = NULL WHERE prospect_id IN ({SAMPLE})")
    for table in ("responses", "handoffs", "unsubscribes", "activities", "emails"):
        op.execute(f"DELETE FROM {table} WHERE prospect_id IN ({SAMPLE})")
    op.execute(f"UPDATE prospects SET duplicate_of_id = NULL WHERE duplicate_of_id IN ({SAMPLE})")
    op.execute("DELETE FROM prospects WHERE is_sample = 1")
    op.execute("DELETE FROM activities WHERE actor = 'sample_data' OR action LIKE 'sample_data.%'")
    op.drop_index("ix_prospects_is_sample", table_name="prospects")
    op.drop_column("prospects", "is_sample")


def downgrade() -> None:
    op.add_column("prospects", sa.Column("is_sample", sa.Boolean, nullable=False, server_default=sa.false()))
    op.create_index("ix_prospects_is_sample", "prospects", ["is_sample"])
