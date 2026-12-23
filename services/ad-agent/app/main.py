import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import Engine
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from cargoflow_shared.agent_kit import install
from cargoflow_shared.db import make_engine, ping
from cargoflow_shared.health import health_router
from cargoflow_shared.logging import CorrelationIdMiddleware, configure_logging

from app.config import SERVICE_NAME
from app.kit import kit
from app.routers import router
from app.social.oauth import router as oauth_router
from app.social.public import router as public_router
from app.studio import service
from app.studio.router import router as studio_router

_engine: Engine | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = make_engine()
    return _engine


def database_ready() -> bool:
    return ping(get_engine())


def _send_due_posts() -> None:
    with Session(app.state.get_engine()) as session:
        service.send_due(session)


async def _scheduler() -> None:
    """Sends scheduled posts when their time comes."""
    while True:
        await asyncio.sleep(30)
        try:
            await run_in_threadpool(_send_due_posts)
        except Exception:
            logging.getLogger(__name__).exception("scheduled posting failed")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_logging(SERVICE_NAME)
    async with kit.running():
        task = asyncio.create_task(_scheduler())
        yield
        task.cancel()
    kit.dispose()
    if _engine is not None:
        _engine.dispose()


app = FastAPI(title=f"CargoFlow {SERVICE_NAME}", version="0.1.0", lifespan=lifespan)
app.state.get_engine = get_engine
app.state.studio_kit = kit  # holds the stored AI key; None means template text
app.add_middleware(CorrelationIdMiddleware)
app.include_router(health_router(SERVICE_NAME, {"mysql": database_ready}))
install(kit, app)
app.include_router(router)
app.include_router(studio_router)
app.include_router(oauth_router)
app.include_router(public_router)
