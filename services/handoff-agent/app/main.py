import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import Engine

from cargoflow_shared.agent_kit import install
from cargoflow_shared.db import make_engine, ping
from cargoflow_shared.health import health_router
from cargoflow_shared.logging import CorrelationIdMiddleware, configure_logging

from app.config import SERVICE_NAME
from app import service
from app.kit import kit
from app.routers import router

log = logging.getLogger(__name__)

_engine: Engine | None = None


def database_ready() -> bool:
    global _engine
    if _engine is None:
        _engine = make_engine()
    return ping(_engine)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_logging(SERVICE_NAME)
    stop = asyncio.Event()

    async def watch_pickups() -> None:
        """Every minute: a lead nobody picked up in time goes to the sales head."""
        while not stop.is_set():
            try:
                await service.check_escalations(kit)
            except Exception:
                log.exception("checking for unpicked leads failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), 60)

    watcher = asyncio.create_task(watch_pickups())
    try:
        async with kit.running():
            yield
    finally:
        stop.set()
        await watcher
    kit.dispose()
    if _engine is not None:
        _engine.dispose()


app = FastAPI(title=f"CargoFlow {SERVICE_NAME}", version="0.1.0", lifespan=lifespan)
app.add_middleware(CorrelationIdMiddleware)
app.include_router(health_router(SERVICE_NAME, {"mysql": database_ready}))
install(kit, app)
app.include_router(router)
