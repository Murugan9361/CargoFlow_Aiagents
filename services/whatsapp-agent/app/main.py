import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import Engine

from cargoflow_shared.agent_kit import install
from cargoflow_shared.db import make_engine, ping
from cargoflow_shared.health import health_router
from cargoflow_shared.logging import CorrelationIdMiddleware, configure_logging

from app.adapters import make_provider
from app.config import SERVICE_NAME, Settings
from app.kit import kit
from app.routers import router
from app.routers.leads import router as lead_router
from app.routers.content import router as content_router
from app.routers.owner import router as owner_router
from app.services import worker

settings = Settings.from_env()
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
    stop = asyncio.Event()
    task: asyncio.Task[None] | None = None
    # kit.running() receives leads handed over by other agents; the worker runs the WhatsApp conversations.
    # Without REDIS_URL (unit tests) the app serves HTTP only.
    async with kit.running():
        if settings.redis_url:
            task = asyncio.create_task(worker.run(get_engine(), settings.redis_url, app.state.provider, stop))
        yield
        stop.set()
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    kit.dispose()
    if _engine is not None:
        _engine.dispose()


app = FastAPI(title=f"CargoFlow {SERVICE_NAME}", version="0.1.0", lifespan=lifespan)
app.state.engine = get_engine
app.state.provider = make_provider(settings.provider)
app.add_middleware(CorrelationIdMiddleware)
app.include_router(health_router(SERVICE_NAME, {"mysql": database_ready}))
app.include_router(router)
app.include_router(lead_router)
app.include_router(content_router)
app.include_router(owner_router)
install(kit, app)
