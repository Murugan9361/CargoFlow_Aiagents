from cargoflow_shared.db import Base as SharedBase


class Base(SharedBase):
    """Declarative base for this service's own tables. Use TABLE_ARGS on every model."""

    __abstract__ = True
