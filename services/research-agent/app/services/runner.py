"""Starts runs (only when the owner asks in the chat or on the page) and owns the on/off switch."""
import asyncio
import logging
import threading
from datetime import datetime
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import Engine, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from cargoflow_shared.db import make_engine, utcnow
from cargoflow_shared.agent_kit import current_chat_session
from cargoflow_shared.events.bus import EventBus
from cargoflow_shared.events.models import Event, EventType

from app import compliance, modelstate, sources
from app import models as m
from app.brief import BRIEF_KEYS, SearchBrief
from app.adapters.geocode import Geocoder
from app.adapters.web.cache import CachedFetcher
from app.adapters.web.fetch import Pacer, SafeFetcher
from app.adapters.web.search import SearchStats, SearXNGSearch
from app.clock import IST
from app.config import SERVICE_NAME, Settings
from app.services import gate, pipeline, privacy, terms, web_pipeline

log = logging.getLogger(__name__)


class AgentOff(Exception):
    pass


class RunInProgress(Exception):
    pass


class AlreadyRan(Exception):
    pass


class NotConfigured(Exception):
    pass


class CannotRepeat(Exception):
    """A run that has no stored request cannot be taken up again from the chat."""


class InvalidPlace(Exception):
    """The request names nothing to search for, or nowhere to search. No place is ever refused for being a place."""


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
        self.search_stats = SearchStats()  # which search engines answer, kept between runs
        self.pacer = Pacer(settings.web.domain_min_interval)  # one pace for each website, shared by every run
        web = settings.web
        sources.configure(secondary=web.blocked_domains, never_fetch=web.never_fetch_domains, publishers=web.ranking_publishers)
        compliance.configure(web.blocked_countries)

    def geocoder(self, redis: Redis | None = None) -> Geocoder | None:
        """The place lookup, or None when none is configured: places are then used exactly as typed."""
        web = self.settings.web
        if not web.geocoder_url:
            return None
        return Geocoder(web.geocoder_url, redis if redis is not None else (self.redis if self.settings.redis_url or self._redis else None),
                        self.prefix, user_agent=web.user_agent, min_interval=web.geocoder_min_interval,
                        cache_days=web.geocoder_cache_days)

    def fetcher(self, redis: Redis) -> CachedFetcher:
        web = self.settings.web
        return CachedFetcher(
            SafeFetcher(timeout=web.page_timeout, max_subpages=web.site_pages, page_pause=web.site_page_pause,
                        user_agent=web.user_agent, pacer=self.pacer),
            redis, self.prefix, web.cache_days,
        )

    def searcher(self, redis: Redis) -> SearXNGSearch:
        web = self.settings.web
        return SearXNGSearch(
            web.searxng_url, redis=redis, timeout=web.search_timeout, engines=web.search_engines,
            failures_before_skip=web.engine_failures_before_skip, rest_seconds=web.engine_rest_seconds,
            retry_pause=web.search_retry_pause,
            cache_seconds=web.cache_days * 86400, stats=self.search_stats,
        )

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

    def _create_run(self, trigger: str, trigger_key: str | None, query: dict | None = None) -> m.ResearchRun:
        with self._start_lock, Session(self.engine, expire_on_commit=False) as session:
            if session.scalar(select(m.ResearchRun.id).where(m.ResearchRun.status == "running").limit(1)):
                raise RunInProgress
            # What the run started with: if the model was unavailable, its state and why, so the run says so later.
            report = {"model": stored} if (stored := modelstate.stored()) else None
            run = m.ResearchRun(
                trigger=trigger, trigger_key=trigger_key, adapter_mode=self.settings.adapter_mode, query=query,
                session_id=current_chat_session.get(), flow_state="collecting", report=report,
            )
            session.add(run)
            try:
                session.commit()
            except IntegrityError:
                raise AlreadyRan from None
            return run

    def _check_web_request(self, city: str | None, brief: SearchBrief | None = None) -> str | None:
        """Refuses a run before anything is recorded or spent, for one of two reasons only: it does not say what to
        look for or where, or web search is not set up. Any place in the world may be searched."""
        if brief is None:
            raise InvalidPlace("Say what kind of organisation to look for.")
        place = " ".join((city or "").split())[:64] or None
        if brief.websites:  # no search engine is used, so no search setup or place is needed
            return place
        web = self.settings.web
        missing = web.missing() or ([] if web.searxng_enabled else ["SEARXNG_ENABLED=true"])
        if missing:
            raise NotConfigured(f"Web search is not set up yet. Missing: {', '.join(missing)}.")
        if not (place or brief.area or brief.world):
            raise InvalidPlace("Say where to search: a city, a region, a country, or the whole world.")
        return place

    async def start(
        self, trigger: str, trigger_key: str | None = None, city: str | None = None,
        brief: SearchBrief | None = None,
    ) -> m.ResearchRun:
        if not await self.is_enabled():
            raise AgentOff
        city = self._check_web_request(city, brief)
        web = self.settings.web
        if brief.as_many and not brief.limit:
            brief = brief.model_copy(update={"limit": web.max_per_run})
        if brief.limit and brief.limit > web.max_per_run:  # more than one run holds: cut, and what was asked is kept
            brief = brief.model_copy(update={"asked": brief.asked or brief.limit, "limit": web.max_per_run})
        query = brief.model_dump(exclude_defaults=True) | {"city": city}
        if not brief.limit and not brief.websites:
            query["count_defaulted"] = True  # no number was given: the default is used, and the page says so
        run = self._create_run(trigger, trigger_key, query)
        await self._spawn(run.id, city, brief, None)
        return run

    async def _spawn(self, run_id: int, city: str | None, brief: SearchBrief | None, resume: dict[str, Any] | None) -> None:
        """Starts the work in its own thread with its own event loop, so a long run never blocks the API."""
        args = (run_id, city, brief, resume) if resume else (run_id, city, brief)
        task = asyncio.create_task(asyncio.to_thread(self._execute, *args))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def start_pass(
        self, run_id: int, mode: str, *, limit: int | None = None, company_ids: list[int] | None = None,
        chat_session: str | None = None,
    ) -> m.ResearchRun:
        """Takes up a run that already exists once more, on the owner's word: Verify again ("verify"), a higher
        count ("more") or fresh contact details for organisations already saved ("fresh"). The run goes back to
        running, so the page shows it and nothing can be approved until the pass has finished."""
        if not await self.is_enabled():
            raise AgentOff
        chat = chat_session or current_chat_session.get()

        def prepare() -> tuple[m.ResearchRun, str | None, SearchBrief | None]:
            with self._start_lock, Session(self.engine, expire_on_commit=False) as session:
                if session.scalar(select(m.ResearchRun.id).where(m.ResearchRun.status == "running").limit(1)):
                    raise RunInProgress
                run = session.get(m.ResearchRun, run_id)
                if run is None:
                    raise LookupError(f"There is no run {run_id}.")
                stored = dict(run.query or {})
                city = stored.get("city")
                brief = SearchBrief(**{k: stored[k] for k in BRIEF_KEYS if stored.get(k)}) if stored.get("what") else None
                if brief is None and mode != "fresh":
                    raise CannotRepeat("This search was not started from the chat, so I cannot take it up again.")
                was = {"status": run.status, "alert": run.alert, "flow_state": run.flow_state, "flow_note": run.flow_note}
                report = dict(run.report or {})
                report["pass"] = {
                    "mode": mode, "was": was, "rows_before": len(gate.run_rows(session, run_id)), "finished": False,
                    "started_at": utcnow().isoformat(timespec="seconds") + "Z", "session_id": chat,
                }
                report["phase"] = {"discover": "running" if mode == "more" else "done", "verify": "running"}
                run.report = report
                run.status, run.alert, run.finished_at = "running", None, None
                gate.set_state(run, gate.COLLECTING, "Running again.")
                if mode == "more" and limit:
                    run.query = {**{k: v for k, v in stored.items() if k != "count_defaulted"}, "limit": limit}
                session.commit()
                return run, city, brief

        run, city, brief = await asyncio.to_thread(prepare)
        resume: dict[str, Any] = {"mode": mode}
        if limit:
            resume["limit"] = limit
        if company_ids:
            resume["company_ids"] = company_ids
        await self._spawn(run.id, city, brief, resume)
        return run

    async def recheck(self, company_ids: list[int]) -> dict[int, str]:
        """Before sending: organisations whose stored result is older than the configured age are read again."""
        return await web_pipeline.recheck(self.engine, self.redis, self.prefix, self.fetcher(self.redis), company_ids)

    def _contact_provider(self) -> Any:
        """The model for the one batched contact-reading call, or None (no key, or it cannot be built)."""
        from app.kit import kit  # here: the kit imports this module's neighbours

        if modelstate.unavailable():  # basic mode: code-only extraction, and the run says what needed the model
            log.warning("the model is unavailable (%s); code-only extraction is used", modelstate.reason())
            return None
        try:
            with Session(self.engine) as session:
                return kit.contact_provider(session, self.settings.web.extraction_model)
        except Exception:
            log.warning("no model for reading contacts; code-only extraction is used")
            return None

    async def _localise(self, run_id: int, brief: SearchBrief, city: str | None, provider: Any) -> SearchBrief:
        """Adds the place's own words for the kind of organisation, so the search and the reading of local websites
        do not depend on English. They are used to find and to match, never as a fact about any organisation."""
        if provider is None or brief.world or brief.websites or len(brief.local_terms) >= 4:
            return brief
        found = await terms.local(provider, brief.what, ", ".join(brief.places(city)))
        if not found:
            return brief
        brief = brief.model_copy(update={"local_terms": list(dict.fromkeys([*brief.local_terms, *found]))[:8]})

        def store() -> None:
            with Session(self.engine) as session:
                run = session.get(m.ResearchRun, run_id)
                if run is not None:
                    run.query = {**(run.query or {}), "local_terms": brief.local_terms}
                    session.commit()

        await asyncio.to_thread(store)
        return brief

    async def _execute_web(
        self, run_id: int, city: str | None, redis: Redis, brief: SearchBrief | None = None,
        resume: dict[str, Any] | None = None,
    ) -> None:
        web = self.settings.web
        # With the owner's own websites nothing is searched, so SearXNG need not be set up.
        searching = not (brief and brief.websites) and web.searxng_enabled and bool(web.searxng_url)
        search = self.searcher(redis) if searching else None
        fetcher = self.fetcher(redis)
        contact_model = None
        if brief and not brief.websites:
            contact_model = await asyncio.to_thread(self._contact_provider)
            if not resume:
                brief = await self._localise(run_id, brief, city, contact_model)
        try:
            if resume:
                await web_pipeline.execute_pass(
                    self.engine, run_id, self.settings, city, redis, search, fetcher, prefix=self.prefix, brief=brief,
                    resume=resume, contact_model=contact_model,
                )
            else:
                await web_pipeline.execute_web_run(
                    self.engine, run_id, self.settings, city, redis, search, fetcher, prefix=self.prefix,
                    brief=brief, contact_model=contact_model,
                )
        finally:
            if search:
                await search.aclose()

    def _execute(
        self, run_id: int, city: str | None = None, brief: SearchBrief | None = None, resume: dict[str, Any] | None = None
    ) -> None:
        # Runs in a worker thread with its own event loop, so a long run never blocks the API.
        async def main() -> None:
            redis = Redis.from_url(self.settings.redis_url or "")
            try:
                await self._execute_web(run_id, city, redis, brief, resume)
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
        """A run that was running when the service stopped did not finish. A second pass over a finished run goes
        back to how the run was before it: the earlier results are kept."""
        with Session(self.engine) as session:
            for run in session.scalars(select(m.ResearchRun).where(m.ResearchRun.status == "running")):
                info = (run.report or {}).get("pass") or {}
                if info and not info.get("finished") and info.get("was"):
                    was = info["was"]
                    run.status, run.alert = was.get("status") or "completed", was.get("alert")
                    run.flow_state, run.flow_note = was.get("flow_state"), was.get("flow_note")
                    run.finished_at = utcnow()
                    run.report = {**(run.report or {}), "pass": {**info, "finished": True,
                                                                  "error": "The service restarted during this pass."}}
                    session.execute(
                        update(m.ResearchCandidate)
                        .where(m.ResearchCandidate.run_id == run.id, m.ResearchCandidate.status == "found")
                        .values(stage="verify", status="dropped", drop_reason="not finished: the service restarted")
                    )
                    gate.finish_pass(session, run)
                    continue
                run.status, run.alert, run.finished_at = "failed", "The service restarted during this run.", utcnow()
                run.flow_state, run.flow_note = "failed", "The service restarted during this run."
            session.commit()

    async def consume(self, stop: asyncio.Event) -> None:
        handlers: dict[EventType, Any] = {
            EventType.LEAD_DELETION_REQUESTED: self.on_deletion,
        }
        await EventBus(self.redis, SERVICE_NAME, prefix=self.prefix).run(handlers, stop)
