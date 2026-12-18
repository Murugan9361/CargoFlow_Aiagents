from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import Engine

from cargoflow_shared.agent_kit import install
from cargoflow_shared.db import make_engine, ping
from cargoflow_shared.health import health_router
from cargoflow_shared.logging import CorrelationIdMiddleware, configure_logging

from app.config import SERVICE_NAME
from app.kit import kit
from app.routers import router

_engine: Engine | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = make_engine()
    return _engine


def database_ready() -> bool:
    return ping(get_engine())


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_logging(SERVICE_NAME)
    async with kit.running():
        yield
    kit.dispose()
    if _engine is not None:
        _engine.dispose()


app = FastAPI(title=f"CargoFlow {SERVICE_NAME}", version="0.1.0", lifespan=lifespan)
app.state.get_engine = get_engine
app.add_middleware(CorrelationIdMiddleware)
app.include_router(health_router(SERVICE_NAME, {"mysql": database_ready}))
install(kit, app)
app.include_router(router)
