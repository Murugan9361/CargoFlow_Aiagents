"""calling workspace: lead details, transcripts, demos, scripts, settings

Revision ID: 0005
Revises: 0004
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    from app.models import Call, CallScriptRow, CallSetting

    bind = op.get_bind()
    have = {c["name"] for c in sa.inspect(bind).get_columns("calls")}
    for col in Call.__table__.columns:  # a database made by 0004 before these columns existed gets them now
        if col.name not in have:
            op.add_column("calls", col.copy())
    CallScriptRow.__table__.create(bind, checkfirst=True)
    CallSetting.__table__.create(bind, checkfirst=True)


def downgrade() -> None:
    op.drop_table("calling_settings")
    op.drop_table("call_scripts")
