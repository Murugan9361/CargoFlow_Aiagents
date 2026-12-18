"""Creates the agent-kit tables inside a service's Alembic revision.

    def upgrade() -> None:
        create_agent_kit_tables(op.get_bind())

It builds the tables on a throwaway MetaData, so the revision does not import the service's app.
Later schema changes must be written as new revisions with explicit operations.
"""

from sqlalchemy import MetaData
from sqlalchemy.engine import Connection
from sqlalchemy.orm import DeclarativeBase

from cargoflow_shared.agent_kit.models import make_agent_models


def _tables() -> tuple[MetaData, list]:
    class _Base(DeclarativeBase):
        pass

    models = make_agent_models(_Base)
    return _Base.metadata, models.tables()


def create_agent_kit_tables(bind: Connection) -> None:
    metadata, tables = _tables()
    metadata.create_all(bind, tables=tables)


def create_work_items_table(bind: Connection) -> None:
    """For services that already ran the first kit revision. checkfirst makes it safe to run twice."""
    metadata, _ = _tables()
    metadata.tables["work_items"].create(bind, checkfirst=True)


def drop_agent_kit_tables(bind: Connection) -> None:
    metadata, tables = _tables()
    metadata.drop_all(bind, tables=tables)
