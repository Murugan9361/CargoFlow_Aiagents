"""delete every made-up (mock mode) run and its rows

The mock mode no longer exists, so nothing fake may stay in the database. Real runs are not touched.
Their rows go in order: results, credit use and duplicate links first, then the companies (which
remove their own enrichment, contacts and signals), then the runs.

Revision ID: 0011
Revises: 0010
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MOCK_RUNS = "(SELECT id FROM (SELECT id FROM research_runs WHERE adapter_mode = 'mock') AS r)"


def upgrade() -> None:
    op.execute(f"DELETE FROM research_results WHERE run_id IN {MOCK_RUNS}")
    op.execute(f"DELETE FROM credit_usage WHERE run_id IN {MOCK_RUNS}")
    op.execute(f"DELETE FROM companies_found WHERE run_id IN {MOCK_RUNS}")
    op.execute("DELETE FROM research_runs WHERE adapter_mode = 'mock'")


def downgrade() -> None:
    """Deleted made-up data is not brought back."""
