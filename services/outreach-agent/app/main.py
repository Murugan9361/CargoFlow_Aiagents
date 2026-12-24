import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from cargoflow_shared.agent_kit import install
from cargoflow_shared.db import ping
from cargoflow_shared.health import health_router
from cargoflow_shared.logging import CorrelationIdMiddleware, configure_logging, register_secret
from fastapi import FastAPI
from sqlalchemy.orm import Session

from app.config import SERVICE_NAME, Settings
from app.kit import bind, kit
from app.routers import install_error_handlers
from app.routers.pipeline import router as pipeline_router
from app.services import origin
from app.services.runner import Runner

settings = Settings.from_env()
for _secret in (settings.smtp_password, settings.imap_password, settings.tracking_secret):
    if _secret:
        register_secret(_secret)  # the shared log redactor masks it everywhere

runner = Runner(settings, kit=kit)
bind(runner.on_pass, runner)


def database_ready() -> bool:
    return ping(runner.engine)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_logging(SERVICE_NAME)
    stop = asyncio.Event()
    tasks: list[asyncio.Task[None]] = []
    if os.environ.get("OUTREACH_ENFORCE_ORIGIN", "true").lower() != "false":
        with Session(kit.engine) as session:
            try:
                origin.check_startup(session)
            except origin.ForeignLeads:
                logging.getLogger(__name__).critical("startup check failed: leads without a Research origin", exc_info=True)
                raise
    # Without Redis (unit tests) the app serves HTTP only: no consumer, no scheduler.
    if runner.settings.redis_url:
        tasks = [
            asyncio.create_task(runner.consume(stop)),
            asyncio.create_task(runner.schedule(stop)),
            asyncio.create_task(runner.send_loop(stop)),
            asyncio.create_task(runner.inbox_loop(stop)),
        ]
    async with kit.running():
        yield
    stop.set()
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    kit.dispose()


app = FastAPI(title=f"CargoFlow {SERVICE_NAME}", version="0.2.0", lifespan=lifespan)
app.state.runner = runner
app.add_middleware(CorrelationIdMiddleware)
install_error_handlers(app)
app.include_router(health_router(SERVICE_NAME, {"mysql": database_ready}))
app.include_router(pipeline_router)
install(kit, app)
