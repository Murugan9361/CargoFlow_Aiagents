import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI

from cargoflow_shared.agent_kit import install
from cargoflow_shared.db import ping
from cargoflow_shared.health import health_router
from cargoflow_shared.logging import CorrelationIdMiddleware, configure_logging

from app import actor, approvalmode, compliance
from app.config import SERVICE_NAME, Settings
from app.keytest import router as key_test_router
from app.kit import kit
from app.routers import router
from app.services.runner import Runner

runner = Runner(Settings.from_env())
# A stored result older than the configured age is read again from its own website before it is sent.
kit.rechecker, kit.recheck_days = runner.recheck, runner.settings.web.recheck_days


def database_ready() -> bool:
    return ping(runner.engine)


async def _resume_sending(stop: asyncio.Event) -> None:
    """A run that was approved but not fully sent when the service stopped sends only what is left."""
    for _ in range(30):  # the kit and the database need a moment after start
        if stop.is_set():
            return
        try:
            resumed = await kit.resume_sending()
            if resumed:
                logging.getLogger(__name__).info("resumed sending for %s run(s)", resumed)
            return
        except Exception:
            await asyncio.sleep(2)
    logging.getLogger(__name__).error("could not resume sending after the restart")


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
        try:
            await compliance.load(runner.redis, runner.prefix)  # the countries blocked on the page
        except Exception:
            logging.getLogger(__name__).exception("could not load the blocked countries")
        try:
            await approvalmode.load(runner.redis, runner.prefix)  # where approval happens
        except Exception:
            logging.getLogger(__name__).exception("could not load where approval happens")
        tasks = [asyncio.create_task(runner.consume(stop)), asyncio.create_task(_resume_sending(stop))]
    async with kit.running():
        yield
    stop.set()
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


# Every route, the kit's chat routes too, knows who is signed in: an approval records that person.
app = FastAPI(title=f"CargoFlow {SERVICE_NAME}", version="0.1.0", lifespan=lifespan, dependencies=[Depends(actor.set_from)])
app.state.runner = runner
app.add_middleware(CorrelationIdMiddleware)
app.include_router(health_router(SERVICE_NAME, {"mysql": database_ready}))
app.include_router(router)
app.include_router(key_test_router)  # before the kit's routes: its Test connection answer wins
install(kit, app)
