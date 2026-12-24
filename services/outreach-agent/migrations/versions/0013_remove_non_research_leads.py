"""Remove every lead that did not come from the Research Agent (data migration)

Runs app/cleanup.py. If every lead already has its Research origin (the cleanup was run, or the database is new) there
is nothing to do and it passes. Otherwise it deletes only when the person has said "go": OUTREACH_CLEANUP_BACKUP names a
backup file made by `python -m app.cleanup backup`, OUTREACH_CLEANUP_CONFIRM is GO, and OUTREACH_CLEANUP_LEDGER names a
saved copy of the Research Agent's /outbox. Without all three it refuses to run, so it can never delete by accident
and is not recorded as applied. The downgrade restores nothing: use `python -m app.cleanup restore FILE`.

Revision ID: 0013
Revises: 0012
"""

import os
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    from app import cleanup

    if not op.get_bind().execute(sa.text("SELECT COUNT(*) FROM prospects WHERE research_origin IS NULL")).scalar():
        return  # every lead came from the Research Agent: nothing to remove
    backup, confirm, ledger = (os.environ.get(n, "") for n in
                               ("OUTREACH_CLEANUP_BACKUP", "OUTREACH_CLEANUP_CONFIRM", "OUTREACH_CLEANUP_LEDGER"))
    if not (backup and ledger and confirm == cleanup.GO):
        raise RuntimeError("Migration 0013 deletes leads that did not come from the Research Agent. Run the dry-run, make "
                           "the backup, then set OUTREACH_CLEANUP_BACKUP, OUTREACH_CLEANUP_LEDGER and "
                           "OUTREACH_CLEANUP_CONFIRM=GO.")
    import json

    rows = json.loads(Path(ledger).read_text(encoding="utf-8"))
    cleanup.execute(op.get_bind(), cleanup.read_ledger(rows), Path(backup), confirm)


def downgrade() -> None:
    pass
