"""Starts runs (only when the owner asks in the chat or on the page) and owns the on/off switch."""
import asyncio
import logging
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import Engine, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from cargoflow_shared.db import make_engine, utcnow
from cargoflow_shared.agent_kit import current_chat_session
from cargoflow_shared.events.bus import EventBus
from cargoflow_shared.events.models import Event, EventType

from app import cities
from app import models as m
from app.brief import SearchBrief
from app.adapters.web.extract import OpenRouterExtractor
from app.adapters.web.cache import CachedFetcher
from app.adapters.web.fetch import SafeFetcher
from app.adapters.web.localmap import LocalMap
from app.adapters.web.osm import OpenStreetMap
from app.adapters.web.rules import RulesExtractor
from app.adapters.web.search import SearchStats, SearXNGSearch
from app.adapters.web.wikidata import WikidataPlaces
from app.config import SERVICE_NAME, Settings
from app.services import pipeline, privacy, web_pipeline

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
        # Set by the API: approves a finished run's Verified rows. Only used when auto-approve was switched on.
        self.after_run: Any = None
        self.search_stats = SearchStats()  # which search engines answer, kept between runs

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

    @property
    def auto_approve_key(self) -> str:
        return f"{self.prefix}:research-agent:auto-approve"

    async def auto_approve(self) -> bool:
        """Off unless someone switched it on. A person approves every row by default."""
        return await self.redis.get(self.auto_approve_key) in (b"1", "1")

    async def set_auto_approve(self, value: bool, actor: str = "owner") -> None:
        await self.redis.set(self.auto_approve_key, "1" if value else "0")
        await pipeline.audit(self.redis, self.prefix, "auto_approve_switched", enabled=value, by=actor)

    async def is_enabled(self) -> bool:
        return await self.redis.get(self.enabled_key) not in (b"0", "0")

    async def set_enabled(self, value: bool) -> None:
        await self.redis.set(self.enabled_key, "1" if value else "0")
        await pipeline.audit(self.redis, self.prefix, "switched", enabled=value)

    def _create_run(self, trigger: str, trigger_key: str | None, query: dict | None = None) -> m.ResearchRun:
        with self._start_lock, Session(self.engine, expire_on_commit=False) as session:
            if session.scalar(select(m.ResearchRun.id).where(m.ResearchRun.status == "running").limit(1)):
                raise RunInProgress
            run = m.ResearchRun(
                trigger=trigger, trigger_key=trigger_key, adapter_mode=self.settings.adapter_mode, query=query,
                session_id=current_chat_session.get(),
            )
            session.add(run)
            try:
                session.commit()
            except IntegrityError:
                raise AlreadyRan from None
            return run

    def _check_web_request(self, city: str | None, brief: SearchBrief | None = None) -> str | None:
        """Refuses a real run before anything is recorded or spent."""
        if brief and brief.websites:  # no search engine is used, so no search setup or city is needed
            if not city:
                return None
            if resolved := cities.resolve(city):
                return resolved
            raise InvalidCity(f"{city[:80]!r} is not a supported city.")
        web = self.settings.web
        if brief and web.osm_enabled:
            missing = []  # the map needs no setup; web search is used as well only if it is set up
        else:
            missing = web.missing() or ([] if web.searxng_enabled else ["SEARXNG_ENABLED=true"])
        if missing:
            raise NotConfigured(f"Real company search is not set up yet. Missing: {', '.join(missing)}.")
        if not city:
            raise InvalidCity("Choose a city to search.")
        resolved = cities.resolve(city)
        if not resolved:
            # Any town in India may be searched for a chosen kind of organisation; the map places it.
            if not (brief and re.fullmatch(r"[A-Za-z][A-Za-z .'-]{1,39}", city)):
                raise InvalidCity(f"{city[:80]!r} is not a supported city.")
            resolved = " ".join(city.split()).title()
        allowed = self.settings.web.allowed_cities
        if allowed and resolved not in allowed:
            raise InvalidCity(f"Real search is currently limited to: {', '.join(allowed)}.")
        return resolved

    async def start(
        self, trigger: str, trigger_key: str | None = None, city: str | None = None,
        brief: SearchBrief | None = None,
    ) -> m.ResearchRun:
        if not await self.is_enabled():
            raise AgentOff
        city = self._check_web_request(city, brief)
        query = None
        if brief:
            query = brief.model_dump(exclude_defaults=True) | {"city": city}
        run = self._create_run(trigger, trigger_key, query)
        args = (run.id, city, brief) if brief else (run.id, city)
        task = asyncio.create_task(self._run_then_review(run.id, args))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return run

    async def _run_then_review(self, run_id: int, args: tuple) -> None:
        await asyncio.to_thread(self._execute, *args)
        if self.after_run is None:
            return
        try:
            if await self.auto_approve():
                await pipeline.audit(self.redis, self.prefix, "auto_approve_ran", run_id=run_id)
                await self.after_run(run_id)
        except Exception:
            log.exception("auto-approve failed for run %s; the rows wait for a person", run_id)

    def _contact_provider(self) -> Any:
        """The model for the one batched contact-reading call, or None (no key, or it cannot be built)."""
        from app.kit import kit  # here: the kit imports this module's neighbours

        try:
            with Session(self.engine) as session:
                return kit.contact_provider(session, self.settings.web.extraction_model)
        except Exception:
            log.warning("no model for reading contacts; code-only extraction is used")
            return None

    async def _execute_web(
        self, run_id: int, city: str | None, redis: Redis, brief: SearchBrief | None = None
    ) -> None:
        web = self.settings.web
        # With the owner's own websites nothing is searched, so SearXNG need not be set up.
        searching = not (brief and brief.websites) and web.searxng_enabled and (web.searxng_url or not brief)
        search = (
            SearXNGSearch(
                web.searxng_url, redis=redis, timeout=web.search_timeout, engines=web.search_engines,
                failures_before_skip=web.engine_failures_before_skip, rest_seconds=web.engine_rest_seconds,
                cache_seconds=web.cache_days * 86400, stats=self.search_stats,
            )
            if searching
            else None
        )
        fetcher = CachedFetcher(
            SafeFetcher(timeout=web.page_timeout, max_subpages=web.site_pages, page_pause=web.site_page_pause),
            redis, self.prefix, web.cache_days,
        )
        places = None
        if brief and city and not brief.websites and web.osm_enabled:
            places = LocalMap(self.engine, OpenStreetMap(web.nominatim_url, web.overpass_url, redis, prefix=self.prefix))
        wikidata = None
        if places and web.wikidata_enabled:
            wikidata = WikidataPlaces(places.locate, redis)
        contact_model = None
        if brief and not brief.websites:
            contact_model = await asyncio.to_thread(self._contact_provider)
        extractor = (
            OpenRouterExtractor(web.openrouter_api_key, web.openrouter_model)
            if web.extractor == "openrouter" and not brief
            else RulesExtractor()
        )
        try:
            await web_pipeline.execute_web_run(
                self.engine, run_id, self.settings, city, redis, search, fetcher, extractor, prefix=self.prefix,
                **({"brief": brief} if brief else {}),
                **({"places": places} if places else {}),
                **({"wikidata": wikidata} if wikidata else {}),
                contact_model=contact_model,
            )
        finally:
            if search:
                await search.aclose()
            await extractor.aclose()
            if places:
                await places.aclose()
            if wikidata:
                await wikidata.aclose()

    def _execute(self, run_id: int, city: str | None = None, brief: SearchBrief | None = None) -> None:
        # Runs in a worker thread with its own event loop, so a long run never blocks the API.
        async def main() -> None:
            redis = Redis.from_url(self.settings.redis_url or "")
            try:
                await self._execute_web(run_id, city, redis, brief)
            finally:
                await redis.aclose()

        asyncio.run(main())

    async def on_schedule(self, event: Event) -> None:
        """Real searches use a limited free allowance and only start when someone asks in the chat."""
        log.info("schedule.weekly ignored: the Research Agent never starts a search on its own")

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

    async def consume(self, stop: asyncio.Event) -> None:
        handlers: dict[EventType, Any] = {
            EventType.LEAD_DELETION_REQUESTED: self.on_deletion,
        }
        await EventBus(self.redis, SERVICE_NAME, prefix=self.prefix).run(handlers, stop)
