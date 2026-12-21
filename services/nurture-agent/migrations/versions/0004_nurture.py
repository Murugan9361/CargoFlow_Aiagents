"""nurture: leads, messages, opt-outs and replies

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    from app.models import NurtureLead, NurtureMessage, NurtureOptOut, NurtureReply

    for t in (NurtureLead, NurtureMessage, NurtureOptOut, NurtureReply):
        t.__table__.create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    for name in ("nurture_replies", "nurture_optouts", "nurture_messages", "nurture_leads"):
        op.drop_table(name)
