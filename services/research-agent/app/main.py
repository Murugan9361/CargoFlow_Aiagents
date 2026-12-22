import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from cargoflow_shared.agent_kit import install
from cargoflow_shared.db import ping
from cargoflow_shared.health import health_router
from cargoflow_shared.logging import CorrelationIdMiddleware, configure_logging

from app.config import SERVICE_NAME, Settings
from app.kit import kit
from app.routers import approve_all_verified, router
from app.services.runner import Runner

runner = Runner(Settings.from_env())


async def _approve_run(run_id: int) -> None:
    await approve_all_verified(run=run_id)


runner.after_run = _approve_run


def database_ready() -> bool:
    return ping(runner.engine)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_logging(SERVICE_NAME)
    stop = asyncio.Event()
    tasks: list[asyncio.Task[None]] = []
    # Without REDIS_URL (unit tests) the app serves HTTP only: no consumer.
    if runner.settings.redis_url:
        try:
            runner.fail_interrupted_runs()
        except Exception:
            logging.getLogger(__name__).exception("could not check for interrupted runs")
        tasks = [asyncio.create_task(runner.consume(stop))]
    async with kit.running():
        yield
    stop.set()
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title=f"CargoFlow {SERVICE_NAME}", version="0.1.0", lifespan=lifespan)
app.state.runner = runner
app.add_middleware(CorrelationIdMiddleware)
app.include_router(health_router(SERVICE_NAME, {"mysql": database_ready}))
app.include_router(router)
install(kit, app)
