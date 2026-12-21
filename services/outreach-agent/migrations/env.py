from alembic import context
from app.db import Base
from cargoflow_shared.db import make_engine

target_metadata = Base.metadata

if context.is_offline_mode():
    raise SystemExit("Offline migrations are not supported; run against MySQL.")

engine = make_engine()
with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
