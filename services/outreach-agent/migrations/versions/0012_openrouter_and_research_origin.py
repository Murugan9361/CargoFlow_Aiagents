"""OpenRouter only, and every lead carries its Research origin; no simulated sends

- prospects.research_origin: the proof a lead came from the Research Agent (event id, run, approver, time,
  idempotency key, evidence). The service refuses to start while a lead without it exists.
- agent_settings: this agent's provider becomes OpenRouter (the model from shared/config/llm_models.json) and its
  token limit 600: one email or one chat turn needs a few hundred tokens.
- agent_secrets: a stored key of any other provider is deleted. It was entered for a provider this agent no longer
  has, and it can never be used with OpenRouter. Enter an OpenRouter key in the key settings.
- emails: a row marked `simulated` (a send that never left the server) is cancelled.

Revision ID: 0012
Revises: 0011
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from cargoflow_shared.llm import providers as llm

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MAX_TOKENS = 600


def upgrade() -> None:
    op.add_column("prospects", sa.Column("research_origin", sa.JSON, nullable=True))
    bind = op.get_bind()
    bind.execute(
        sa.text("UPDATE agent_settings SET provider = 'openrouter', model = :model, max_tokens = :tokens "
                "WHERE provider <> 'openrouter'"),
        {"model": llm.default_model("openrouter"), "tokens": MAX_TOKENS},
    )
    bind.execute(sa.text("DELETE FROM agent_secrets WHERE provider <> 'openrouter'"))
    bind.execute(sa.text("UPDATE emails SET status = 'cancelled', error = 'A simulated send: nothing was ever sent' "
                         "WHERE status = 'simulated'"))


def downgrade() -> None:
    op.drop_column("prospects", "research_origin")
