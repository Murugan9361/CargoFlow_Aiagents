"""Starts runs (from the UI, the schedule.weekly event or the Monday timer) and owns the on/off switch."""
import asyncio
import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import Engine, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from cargoflow_shared.db import make_engine, utcnow
from cargoflow_shared.events.bus import EventBus
from cargoflow_shared.events.models import Event, EventType

from app import cities
from app import models as m
from app.adapters.web.extract import OpenRouterExtractor
from app.adapters.web.fetch import SafeFetcher
from app.adapters.web.rules import RulesExtractor
from app.adapters.web.search import SearXNGSearch
from app.config import SERVICE_NAME, Settings, load_icp
from app.services import fit, pipeline, privacy, web_pipeline

log = logging.getLogger(__name__)
IST = timezone(timedelta(hours=5, minutes=30), "IST")  # India has no daylight saving time


class AgentOff(Exception):
    pass


class RunInProgress(Exception):
    pass


class AlreadyRan(Exception):
    pass


class NotConfigured(Exception):
    pass


class InvalidCity(Exception):
    pass


def weekly_key(moment: datetime) -> str:
    year, week, _ = moment.astimezone(IST).isocalendar()
    return f"weekly:{year}-W{week:02d}"


class Runner:
    def __init__(
        self,
        settings: Settings,
        engine: Engine | None = None,
        redis: Redis | None = None,
        prefix: str = "cargoflow",
    ) -> None:
        self.settings = settings
        self.prefix = prefix
        self._engine = engine
        self._redis = redis
        self._start_lock = threading.Lock()
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def engine(self) -> Engine:
        if self._engine is None:
            self._engine = make_engine()
        return self._engine

    @property
    def redis(self) -> Redis:
        if self._redis is None:
            if not self.settings.redis_url:
                raise RuntimeError("REDIS_URL is not set")
            self._redis = Redis.from_url(self.settings.redis_url)
        return self._redis

    @property
    def enabled_key(self) -> str:
        return f"{self.prefix}:research-agent:enabled"

    async def is_enabled(self) -> bool:
        return await self.redis.get(self.enabled_key) not in (b"0", "0")

    async def set_enabled(self, value: bool) -> None:
        await self.redis.set(self.enabled_key, "1" if value else "0")
        await pipeline.audit(self.redis, self.prefix, "switched", enabled=value)

    def _create_run(self, trigger: str, trigger_key: str | None) -> m.ResearchRun:
        with self._start_lock, Session(self.engine, expire_on_commit=False) as session:
            if session.scalar(select(m.ResearchRun.id).where(m.ResearchRun.status == "running").limit(1)):
                raise RunInProgress
            run = m.ResearchRun(trigger=trigger, trigger_key=trigger_key, adapter_mode=self.settings.adapter_mode)
            session.add(run)
            try:
                session.commit()
            except IntegrityError:
                raise AlreadyRan from None
            return run

    def _check_web_request(self, city: str | None) -> str:
        """Refuses a real run before anything is recorded or spent."""
        if missing := self.settings.web.missing():
            raise NotConfigured(f"Real company search is not set up yet. Missing: {', '.join(missing)}.")
        if not city:
            raise InvalidCity("Choose a city to search.")
        resolved = cities.resolve(city)
        if not resolved:
            raise InvalidCity(f"{city[:80]!r} is not a supported city.")
        allowed = self.settings.web.allowed_cities
        if allowed and resolved not in allowed:
            raise InvalidCity(f"Real search is currently limited to: {', '.join(allowed)}.")
        return resolved

    async def start(
        self, trigger: str, trigger_key: str | None = None, city: str | None = None
    ) -> m.ResearchRun:
        if not await self.is_enabled():
            raise AgentOff
        if self.settings.adapter_mode == "web":
            city = self._check_web_request(city)
        run = self._create_run(trigger, trigger_key)
        task = asyncio.create_task(asyncio.to_thread(self._execute, run.id, city))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return run

    async def _execute_web(self, run_id: int, city: str, redis: Redis) -> None:
        web = self.settings.web
        search = SearXNGSearch(web.searxng_url)
        extractor = (
            OpenRouterExtractor(web.openrouter_api_key, web.openrouter_model)
            if web.extractor == "openrouter"
            else RulesExtractor()
        )
        try:
            await web_pipeline.execute_web_run(
                self.engine, run_id, self.settings, city, redis, search, SafeFetcher(), extractor, prefix=self.prefix
            )
        finally:
            await search.aclose()
            await extractor.aclose()

    def _execute(self, run_id: int, city: str | None = None) -> None:
        # Runs in a worker thread with its own event loop, so a long run never blocks the API.
        async def main() -> None:
            redis = Redis.from_url(self.settings.redis_url or "")
            icp = load_icp()
            try:
                if self.settings.adapter_mode == "web":
                    await self._execute_web(run_id, city or "", redis)
                    return
                try:
                    llm = fit.make_llm(icp)
                except Exception as exc:
                    log.exception("LLM client could not be created")
                    with Session(self.engine) as session:
                        run = session.get_one(m.ResearchRun, run_id)
                        run.status, run.alert, run.finished_at = "failed", str(exc), utcnow()
                        session.commit()
                    return
                await pipeline.execute_run(self.engine, run_id, self.settings, icp, redis, llm, prefix=self.prefix)
            finally:
                await redis.aclose()

        asyncio.run(main())

    async def run_weekly(self, moment: datetime) -> None:
        if self.settings.adapter_mode != "mock":
            return  # real searches use a limited free allowance and only start when someone clicks
        try:
            await self.start("weekly", weekly_key(moment))
        except AlreadyRan:
            pass
        except AgentOff:
            log.info("research agent is switched off; weekly run skipped")

    async def on_schedule(self, event: Event) -> None:
        await self.run_weekly(event.occurred_at)  # RunInProgress propagates, so the bus retries later

    async def on_deletion(self, event: Event) -> None:
        deleted = await privacy.delete_person(self.engine, self.redis, self.prefix, event.payload)
        await pipeline.audit(self.redis, self.prefix, "delete_my_data", event_id=event.id, rows=deleted)

    def fail_interrupted_runs(self) -> None:
        with Session(self.engine) as session:
            session.execute(
                update(m.ResearchRun)
                .where(m.ResearchRun.status == "running")
                .values(status="failed", alert="The service restarted during this run.", finished_at=utcnow())
            )
            session.commit()

    async def monday_timer(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            now = datetime.now(IST)
            if now.weekday() == 0 and now.hour >= self.settings.weekly_hour_ist:
                try:
                    await self.run_weekly(now)
                except RunInProgress:
                    pass
                except Exception:
                    log.exception("weekly timer failed; will retry")
            try:
                await asyncio.wait_for(stop.wait(), timeout=600)
            except TimeoutError:
                pass

    async def consume(self, stop: asyncio.Event) -> None:
        handlers: dict[EventType, Any] = {
            EventType.SCHEDULE_WEEKLY: self.on_schedule,
            EventType.LEAD_DELETION_REQUESTED: self.on_deletion,
        }
        await EventBus(self.redis, SERVICE_NAME, prefix=self.prefix).run(handlers, stop)
