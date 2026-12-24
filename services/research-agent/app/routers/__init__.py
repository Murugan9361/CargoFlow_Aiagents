"""HTTP API. The gateway serves these as /api/research/* and does the authentication."""
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

import logging
import re

from cargoflow_shared.agent_kit.chat import ChatEngine, sse

from app import actor, approvalmode, brain, compliance, geo, modelstate, policy
from app import models as m
from app.brief import BRIEF_KEYS, SearchBrief
from app.clock import IST
from app.kit import kit
from app.services import web_pipeline
from app.services import confidence, contact_table, gate, gate_text, known, progress, review
from app.services.fit import Status
from app.services.pipeline import credits_used
from app.services.runner import AgentOff, InvalidPlace, NotConfigured, RunInProgress, Runner

Mode = Literal["web"]

# The pause between two pieces of a streamed reply. Kept apart from the waits a model retry makes.
_stream_pause = asyncio.sleep

router = APIRouter(tags=["research"])


def get_runner(request: Request) -> Runner:
    return request.app.state.runner


def get_session(runner: Runner = Depends(get_runner)) -> Iterator[Session]:
    with Session(runner.engine) as session:
        yield session


def latlon(evidence: dict[str, Any]) -> tuple[float | None, float | None]:
    """The stored coordinates, whether kept as [lat, lon] or as {lat, lon}. Anything else is no coordinates."""
    where = evidence.get("coordinates")
    try:
        if isinstance(where, (list, tuple)) and len(where) == 2:
            return float(where[0]), float(where[1])
        if isinstance(where, dict) and where.get("lat") is not None and where.get("lon") is not None:
            return float(where["lat"]), float(where["lon"])
    except (TypeError, ValueError):
        pass
    return None, None


def iso(value: datetime | None) -> str | None:
    """Columns hold naive UTC. The Z lets the browser convert to IST correctly."""
    return value.isoformat(timespec="seconds") + "Z" if value else None


class Window(BaseModel):
    start: date
    end: date
    city: str | None
    mode: str

    def apply(self, stmt: Select[Any]) -> Select[Any]:
        def utc(day: date) -> datetime:
            return datetime.combine(day, time.min, IST).astimezone(UTC).replace(tzinfo=None)

        stmt = stmt.where(
            m.CompanyFound.found_at >= utc(self.start),
            m.CompanyFound.found_at < utc(self.end + timedelta(days=1)),
            m.CompanyFound.run_id.in_(select(m.ResearchRun.id).where(m.ResearchRun.adapter_mode == self.mode)),
        )
        return stmt.where(m.CompanyFound.city == self.city) if self.city else stmt


def window(
    from_: date | None = Query(None, alias="from"),
    to: date | None = None,
    city: str | None = None,
    mode: Mode | None = None,
    runner: Runner = Depends(get_runner),
) -> Window:
    end = to or datetime.now(IST).date()
    start = from_ or end - timedelta(days=6)
    if start > end:
        raise HTTPException(422, "'from' must not be after 'to'")
    if (end - start).days > 366:
        raise HTTPException(422, "The date range can be at most one year")
    return Window(start=start, end=end, city=city, mode=mode or runner.settings.adapter_mode)


class RunIn(BaseModel):
    """A search request: what to look for and where. Any place in the world; no place is refused."""

    what: str | None = None
    city: str | None = None  # the place: a city, a district, a region or a country, as typed
    area: str | None = None
    country: str | None = None
    world: bool = False
    exclude: list[str] = []
    websites: list[str] = []
    limit: int | None = None
    ranking: str | None = None
    radius_km: float | None = None
    require: list[str] = []

    def brief(self) -> SearchBrief:
        if not self.what:
            raise ValueError("Say what kind of organisation to look for ('what').")
        if refusal := policy.check(" ".join(x for x in (self.what, self.area, self.city) if x)):
            raise ValueError(refusal.text)
        given = self.model_dump(exclude={"city"})
        if self.country:
            code = geo.country_code(self.country)
            if code is None:
                raise ValueError(f"{self.country[:40]!r} is not a country.")
            given["country"] = code
        return SearchBrief(**{k: given[k] for k in BRIEF_KEYS if given.get(k)})


class RunOut(BaseModel):
    id: int
    trigger: str
    status: str
    adapter_mode: str
    alert: str | None
    # What was asked for, for the search history.
    query: dict[str, Any] | None = None
    # discover, websites, verify, dedupe or prepare: the step a running or failed search is on.
    stage: str | None = None
    started_at: str
    finished_at: str | None

    @classmethod
    def of(cls, run: m.ResearchRun) -> "RunOut":
        return cls(id=run.id, trigger=run.trigger, status=run.status, adapter_mode=run.adapter_mode,
                   alert=run.alert, query=run.query, stage=run.stage, started_at=iso(run.started_at) or "", finished_at=iso(run.finished_at))


class Progress(BaseModel):
    """What happened to the companies a run found."""

    succeeded: int
    failed: int
    pending: int
    duplicates: int


class Stats(BaseModel):
    companies_found: int
    leads_enriched: int
    verified_contacts: int
    duplicates_removed: int


class DayCount(BaseModel):
    date: date
    count: int


class TypeCount(BaseModel):
    business_type: str
    count: int


class RecentRow(BaseModel):
    id: int
    company: str
    city: str | None
    business_type: str | None
    result: str
    found_at: str
    # Real companies only: each field's verification status and the page it was read from.
    evidence: dict[str, Any] | None = None
    # None until a person approves or rejects it. `handoff` is set once it has been sent to Outreach.
    review_status: str | None = None
    handoff: str | None = None
    handoff_at: str | None = None  # when it was sent to Outreach
    website: str | None = None
    email: str | None = None
    phone: str | None = None
    # Why it cannot be approved, or None if it can.
    blocked_reason: str | None = None
    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    # 0 to 100 with the reason for every point. None for made-up data, which has no sources.
    confidence: int | None = None
    confidence_reasons: list[str] = []
    # verified, partial, unverified or rejected, and why. None for made-up data.
    verification: str | None = None
    verification_reasons: list[str] = []
    retrieved_at: str | None = None
    sources: list[str] = []


class ResultPage(BaseModel):
    items: list[RecentRow]
    total: int
    page: int
    page_size: int
    # Approved and not yet with Outreach, across every page. At most 50 are sent at once.
    approved_unsent: list[int]
    # How many real results are at each verification level, across every page.
    verification_counts: dict[str, int]


class ReviewOut(BaseModel):
    message: str | None = None
    id: int
    review_status: str | None
    reviewed_by: str | None
    reviewed_at: str | None
    handoff: str | None


class SendIn(BaseModel):
    company_ids: list[int] = Field(min_length=1, max_length=50)


class SendRow(BaseModel):
    id: int
    sent: bool
    status: str | None = None
    detail: str | None = None


class ModeOut(BaseModel):
    mode: str
    # Names of settings that must be filled in before a real search can run. Never their values.
    missing: list[str]
    # The free discovery sources that are switched on.
    sources: list[str] = []
    # Whether the external API has been given an address and key. Never their values.
    api_configured: bool = False


class CreditRow(BaseModel):
    provider: str
    used: int
    budget: int | None


class AgentSettings(BaseModel):
    enabled: bool
    # Countries whose leads are never sent to the Outreach Agent. None in a request leaves the list as it is.
    blocked_countries: list[str] | None = None
    blocked_by_config: list[str] = []  # blocked by the service's own settings: shown, and not changed from the page
    guidance: str = ""
    # Where a person approves: "research" (here, the default) or "outreach" (the rows are sent as submissions and approved there).
    # None in a request leaves it as it is.
    approval_where: str | None = None
    # Read only: why the model cannot be used right now (the page shows it and offers Test connection), or None.
    basic_mode: dict[str, Any] | None = None


def _without_filter_words(body: RunIn) -> RunIn:
    """"Tamilnadu With Contact" typed as the place is the place "Tamilnadu" and the filter "contact": the words that are
    filters never become part of the place that is searched for, or of the title."""
    from app.brief import tidy_place

    filters = list(body.require)
    changes: dict[str, Any] = {}
    for key in ("city", "area"):
        text = getattr(body, key)
        if text:
            cleaned, found = tidy_place(text)
            changes[key] = cleaned
            filters += found
    return body.model_copy(update=changes | {"require": list(dict.fromkeys(filters))})


@router.post("/runs", response_model=RunOut, status_code=202)
async def create_run(body: RunIn | None = None, runner: Runner = Depends(get_runner)) -> RunOut:
    try:
        body = _without_filter_words(body or RunIn())
        brief = body.brief()
    except ValidationError as exc:
        raise HTTPException(422, "; ".join(e["msg"].removeprefix("Value error, ") for e in exc.errors())) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    try:
        return RunOut.of(await runner.start("manual", city=body.city if body else None, brief=brief))
    except NotConfigured as exc:
        raise HTTPException(409, str(exc)) from None
    except InvalidPlace as exc:
        raise HTTPException(422, str(exc)) from None
    except AgentOff:
        raise HTTPException(409, "The Research Agent is switched off. Turn it on from the Agents page.") from None
    except RunInProgress:
        raise HTTPException(409, "A research run is already in progress.") from None


@router.get("/runs", response_model=list[RunOut])
def list_runs(
    mode: Mode | None = None,
    chat_session: str | None = Query(None, alias="session", max_length=36),
    runner: Runner = Depends(get_runner),
    session: Session = Depends(get_session),
) -> list[RunOut]:
    """Recent runs, newest first. With `session`, only the runs that chat session started: a new session has none."""
    stmt = select(m.ResearchRun).where(m.ResearchRun.adapter_mode == (mode or runner.settings.adapter_mode))
    if chat_session:
        stmt = stmt.where(m.ResearchRun.session_id == chat_session)
    runs = session.scalars(stmt.order_by(m.ResearchRun.id.desc()).limit(20))
    return [RunOut.of(r) for r in runs]


class SavedSearch(RunOut):
    # Organisations this search saved, not counting duplicates.
    results: int


class History(BaseModel):
    searches: list[SavedSearch]
    totals: dict[str, int]


@router.get("/history", response_model=History)
def history(session: Session = Depends(get_session)) -> History:
    """Every real search and what is saved from them. Reads only: nothing is changed."""
    runs = list(session.scalars(
        select(m.ResearchRun).where(m.ResearchRun.adapter_mode == "web").order_by(m.ResearchRun.id.desc())
    ))
    saved = session.execute(
        select(m.CompanyFound.id, m.CompanyFound.extra, m.ResearchResult.run_id, m.ResearchResult.review_status)
        .join(m.ResearchResult, m.ResearchResult.company_id == m.CompanyFound.id)
        .where(m.ResearchResult.run_id.in_([r.id for r in runs]), m.ResearchResult.status != Status.DUPLICATE)
    ).all()
    per_run = Counter(run_id for _, _, run_id, _ in saved)
    levels = Counter(confidence.level(extra, decision)[0] for _, extra, _, decision in saved)
    sent = handoffs(session, [company_id for company_id, *_ in saved])
    totals = {
        "searches": len(runs),
        "organisations": len(saved),
        **{level: levels[level] for level in confidence.LEVELS},
        "approved": sum(1 for *_, decision in saved if decision == review.APPROVED),
        "sent": sum(1 for state in sent.values() if state != "rejected"),
    }
    searches = [SavedSearch(**RunOut.of(r).model_dump(), results=per_run[r.id]) for r in runs]
    return History(searches=searches, totals=totals)


@router.get("/mode", response_model=ModeOut)
def read_mode(runner: Runner = Depends(get_runner), session: Session = Depends(get_session)) -> ModeOut:
    web = runner.settings.web
    on = [
        ("Web search", web.searxng_enabled and bool(web.searxng_url)),
        ("Organisation websites", web.websites_enabled),
    ]
    return ModeOut(
        mode=runner.settings.adapter_mode, missing=web.missing(), sources=[name for name, used in on if used],
        api_configured=bool(web.research_api_url and web.research_api_key),
    )


@router.get("/countries")
def list_countries() -> list[dict[str, str]]:
    """Every country, for the setting that blocks leads from chosen countries. It never limits where a search runs."""
    return sorted(({"code": code, "name": geo.country_name(code) or code} for code in geo.codes()), key=lambda c: c["name"])


@router.get("/runs/{run_id}")
def read_run(run_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    """The whole state of one run: its query, its five stages with counts, and the rows found so far."""
    run = session.get(m.ResearchRun, run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    return progress.snapshot(session, run)


@router.get("/runs/{run_id}/known")
def run_known(run_id: int, session: Session = Depends(get_session)) -> list[dict[str, Any]]:
    """The organisations this run met that were already saved by an earlier run, and where each one is now."""
    run = session.get(m.ResearchRun, run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    return known.for_run(session, run)


@router.post("/runs/{run_id}/stop")
async def stop_run(run_id: int, runner: Runner = Depends(get_runner)) -> dict[str, Any]:
    """"Stop and use what's found": Discover ends now, and what was found so far is verified and kept."""
    def read() -> str | None:
        with Session(runner.engine) as session:
            run = session.get(m.ResearchRun, run_id)
            return run.status if run else None

    status = await asyncio.to_thread(read)
    if status is None:
        raise HTTPException(404, "Run not found")
    if status != "running":
        raise HTTPException(409, "This run is not running.")
    web_pipeline.STOP_REQUESTS.add(run_id)
    return {"stopping": True, "message": "Stopping. What was found so far is kept."}


class DecideIn(BaseModel):
    company_ids: list[int] | None = None  # None: every Verified row that is waiting
    batch: int | None = Field(default=None, ge=1)  # only that batch of a large run; allowed once the batch is complete


def _gate_error(exc: gate.GateError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


async def _gate_view(runner: Runner, run_id: int) -> dict[str, Any]:
    def read() -> dict[str, Any]:
        with Session(runner.engine) as session:
            run = session.get(m.ResearchRun, run_id)
            if run is None:
                raise HTTPException(404, "Run not found")
            out = gate.view(session, run)
            session.commit()  # settle() may have moved the state on
            return out

    view = await asyncio.to_thread(read)
    queue = await kit.outreach_queue(run_id) if view["sent"] or view["state"] in (gate.SENDING, gate.SENT) else None
    if queue is None:
        online = await kit.outreach_online()
        return view | {"outreach": {"online": online, "published": 0, "arrived": 0, "queued": 0}}
    return view | {"outreach": queue}


@router.get("/runs/{run_id}/gate")
async def run_gate(run_id: int, runner: Runner = Depends(get_runner)) -> dict[str, Any]:
    """Where the run is in collect, wait for approval, send; and whether Outreach has taken the leads in."""
    return await _gate_view(runner, run_id)


@router.get("/runs/{run_id}/contacts.csv")
def contacts_csv(run_id: int, request: Request, session: Session = Depends(get_session)) -> Response:
    """The Verified contacts of a run with the page, the words and the time each was read: for the signed-in admin only.
    The gateway sets `x-user` from the signed-in person; a call without it did not come through the gateway. Every download
    is written to the audit log, without the contacts themselves."""
    if not (request.headers.get("x-user") or "").strip():
        raise HTTPException(403, "Only the signed-in admin can download contacts. Sign in and try again.")
    if session.get(m.ResearchRun, run_id) is None:
        raise HTTPException(404, "No such run.")
    rows = contact_table.rows_of(session, run_id)
    kit.audit(session, actor.current.get(), "contacts.exported", run_id=run_id, rows=len(rows), format="csv")
    session.commit()
    return Response(
        contact_table.csv_text(rows, run_id), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="research-run-{run_id}-contacts.csv"', "Cache-Control": "no-store"},
    )


@router.post("/runs/{run_id}/approve")
async def approve_run(run_id: int, body: DecideIn | None = None, runner: Runner = Depends(get_runner)) -> dict[str, Any]:
    """Approves the chosen Verified rows (or all of them) and sends exactly those to Outreach, once each."""
    try:
        done = await kit.approve_run(run_id, body.company_ids if body else None, actor.current.get(), batch=body.batch if body else None)
    except gate.GateError as exc:
        raise _gate_error(exc) from None
    view = await _gate_view(runner, run_id)
    message = gate_text.sent_message(done, online=view["outreach"]["online"])
    return {"message": message, "sent": len(done["sent"]), "skipped": [
        {"id": r["id"], "number": r["number"], "reason": r["why"]} for r in done["skipped"]
    ], "failed": [{"id": i, "reason": why} for i, why in done["failed"]], "gate": view}


@router.post("/runs/{run_id}/reject")
async def reject_run_rows(run_id: int, body: DecideIn, runner: Runner = Depends(get_runner)) -> dict[str, Any]:
    if not body.company_ids:
        raise HTTPException(422, "Choose at least one row to reject.")
    try:
        done = await kit.reject_rows(run_id, body.company_ids, actor.current.get())
    except gate.GateError as exc:
        raise _gate_error(exc) from None
    return {"message": gate_text.rejected_message(done), "rejected": [r["id"] for r in done["rejected"]],
            "gate": await _gate_view(runner, run_id)}


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: int, runner: Runner = Depends(get_runner)) -> dict[str, Any]:
    try:
        done = await kit.cancel_run(run_id, actor.current.get())
    except gate.GateError as exc:
        raise _gate_error(exc) from None
    if done["was_collecting"]:
        web_pipeline.STOP_REQUESTS.add(run_id)
    return {"message": "Cancelled. Nothing was sent.", "gate": await _gate_view(runner, run_id)}


@router.post("/runs/{run_id}/not-now")
async def not_now(run_id: int, runner: Runner = Depends(get_runner)) -> dict[str, Any]:
    """Leaves the leads waiting. Nothing is sent, nothing is lost: the run can be approved later."""
    await kit.not_now(run_id, actor.current.get())
    return {"message": "Okay. Nothing was sent. The leads stay ready for you to approve later.",
            "gate": await _gate_view(runner, run_id)}


@router.get("/runs/{run_id}/events")
async def run_events(run_id: int, request: Request, runner: Runner = Depends(get_runner)) -> StreamingResponse:
    """Live events as server-sent events (run.started, stage.started, stage.progress, row.added, row.updated,
    stage.done, stage.failed, run.finished), each numbered. SSE rather than WebSocket: the page only listens, the
    browser-side parser reconnects, and it passes through the gateway as an ordinary streamed response. A client
    that connects (or reconnects after a reload) is replayed the run from the start, so it ends in the same state."""
    def read() -> dict[str, Any] | None:
        with Session(runner.engine) as session:
            run = session.get(m.ResearchRun, run_id)
            return progress.snapshot(session, run) if run else None

    if await asyncio.to_thread(read) is None:
        raise HTTPException(404, "Run not found")

    async def stream() -> Any:
        last, number = None, 0
        while not await request.is_disconnected():
            snap = await asyncio.to_thread(read)
            if snap is None:
                return
            for kind, data in progress.diff(last, snap):
                number += 1
                yield f"id: {number}\nevent: {kind}\ndata: {json.dumps(data, default=str)}\n\n"
            last = snap
            if snap["finished"]:
                return
            await asyncio.sleep(0.5)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


class ChatLine(BaseModel):
    role: str
    content: str
    at: str


@router.get("/runs/{run_id}/chat", response_model=list[ChatLine])
async def run_chat(run_id: int, runner: Runner = Depends(get_runner)) -> list[ChatLine]:
    """The conversation of the chat session that started this run. Empty if the run was not
    started from the chat (or is older than the link), so nothing is ever made up."""
    def read(s: Session) -> list[ChatLine]:
        run = s.get(m.ResearchRun, run_id)
        if run is None:
            raise HTTPException(404, "Run not found")
        if not run.session_id:
            return []
        msg = kit.m.ChatMessage
        rows = s.scalars(select(msg).where(msg.session_id == run.session_id).order_by(msg.id))
        return [ChatLine(role=r.role, content=r.content, at=iso(r.created_at) or "") for r in rows]

    return await kit.db(read)


@router.get("/runs/{run_id}/candidates")
def run_candidates(
    run_id: int, stage: str | None = None, reason: str | None = None, session: Session = Depends(get_session)
) -> dict[str, Any]:
    """Every website the run offered, with what became of it. Filter by the stage and drop reason a funnel line shows."""
    if session.get(m.ResearchRun, run_id) is None:
        raise HTTPException(404, "Run not found")
    stmt = select(m.ResearchCandidate).where(m.ResearchCandidate.run_id == run_id).order_by(m.ResearchCandidate.id)
    if stage:
        stmt = stmt.where(m.ResearchCandidate.stage == stage)
    if reason:
        stmt = stmt.where(m.ResearchCandidate.drop_reason == reason)
    return {"candidates": [
        {"id": r.id, "url": r.url, "domain": r.domain, "name": r.name, "source": r.source, "stage": r.stage,
         "status": r.status, "reason": r.drop_reason, "company_id": r.company_id}
        for r in session.scalars(stmt)
    ]}


@router.get("/runs/{run_id}/report")
def run_report(run_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    """What became of everything a search found. `recorded` is False for searches from before it was kept."""
    run = session.get(m.ResearchRun, run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    report = run.report or {}
    return {"recorded": run.report is not None, "found": report.get("found", []), "known": report.get("known", []),
            "sources": report.get("sources", [])}


@router.get("/runs/{run_id}/progress", response_model=Progress)
def run_progress(run_id: int, session: Session = Depends(get_session)) -> Progress:
    if session.get(m.ResearchRun, run_id) is None:
        raise HTTPException(404, "Run not found")
    states = dict(
        session.execute(
            select(m.CompanyFound.state, func.count())
            .where(m.CompanyFound.run_id == run_id, m.CompanyFound.state.is_not(None))
            .group_by(m.CompanyFound.state)
        ).all()
    )
    duplicates = session.scalar(
        select(func.count())
        .select_from(m.ResearchResult)
        .join(m.CompanyFound, m.CompanyFound.id == m.ResearchResult.company_id)
        .where(m.CompanyFound.run_id == run_id, m.ResearchResult.status == Status.DUPLICATE)
    )
    return Progress(
        succeeded=states.get("succeeded", 0),
        failed=states.get("failed", 0),
        pending=states.get("pending", 0),
        duplicates=duplicates or 0,
    )


def _settings_view(enabled: bool) -> AgentSettings:
    return AgentSettings(enabled=enabled, blocked_countries=compliance.blocked_countries(),
                         blocked_by_config=compliance.fixed_countries(), guidance=compliance.guidance(),
                         approval_where=approvalmode.where(), basic_mode=modelstate.banner())


@router.get("/settings", response_model=AgentSettings)
async def read_settings(runner: Runner = Depends(get_runner)) -> AgentSettings:
    return _settings_view(await runner.is_enabled())


@router.put("/settings", response_model=AgentSettings)
async def write_settings(body: AgentSettings, runner: Runner = Depends(get_runner)) -> AgentSettings:
    await runner.set_enabled(body.enabled)
    if body.blocked_countries is not None:
        try:
            wanted = compliance.clean(body.blocked_countries)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        await compliance.save(runner.redis, runner.prefix, [c for c in wanted if c not in compliance.fixed_countries()])
        await asyncio.to_thread(_audit_setting, runner, "settings.blocked_countries", {"countries": compliance.blocked_countries()})
    if body.approval_where is not None:
        try:
            wanted_where = approvalmode.clean(body.approval_where)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        if wanted_where != approvalmode.where():
            await approvalmode.save(runner.redis, runner.prefix, wanted_where)
            await asyncio.to_thread(_audit_setting, runner, "settings.approval_where", {"where": wanted_where})
    return _settings_view(body.enabled)


def _audit_setting(runner: Runner, action: str, detail: dict[str, Any]) -> None:
    with Session(runner.engine) as session:
        kit.audit(session, actor.current.get(), action, **detail)
        session.commit()


@router.get("/stats", response_model=Stats)
def stats(w: Window = Depends(window), session: Session = Depends(get_session)) -> Stats:
    by_status = dict(
        session.execute(
            w.apply(
                select(m.ResearchResult.status, func.count())
                .join(m.CompanyFound, m.CompanyFound.id == m.ResearchResult.company_id)
            ).group_by(m.ResearchResult.status)
        ).all()
    )
    # A real company's contact details come from its website and are part of being Enriched.
    verified = by_status.get(Status.ENRICHED, 0) if w.mode == "web" else session.scalar(
        w.apply(
            select(func.count(m.DecisionMaker.id))
            .join(m.CompanyFound, m.CompanyFound.id == m.DecisionMaker.company_id)
            # Only companies with a result: contacts of unfinished companies are not leads yet.
            .join(m.ResearchResult, m.ResearchResult.company_id == m.CompanyFound.id)
            .where(m.DecisionMaker.phone_verified | m.DecisionMaker.email_verified)
        )
    )
    return Stats(
        companies_found=sum(by_status.values()),
        leads_enriched=by_status.get(Status.ENRICHED, 0),
        verified_contacts=verified or 0,
        duplicates_removed=by_status.get(Status.DUPLICATE, 0),
    )


@router.get("/companies-per-day", response_model=list[DayCount])
def companies_per_day(w: Window = Depends(window), session: Session = Depends(get_session)) -> list[DayCount]:
    stamps = session.scalars(w.apply(select(m.CompanyFound.found_at)))
    counts = Counter(s.replace(tzinfo=UTC).astimezone(IST).date() for s in stamps)
    days = (w.end - w.start).days + 1
    return [DayCount(date=(d := w.start + timedelta(days=i)), count=counts[d]) for i in range(days)]


@router.get("/by-business-type", response_model=list[TypeCount])
def by_business_type(w: Window = Depends(window), session: Session = Depends(get_session)) -> list[TypeCount]:
    rows = session.execute(
        w.apply(
            select(m.CompanyEnrichment.business_type, func.count())
            .join(m.CompanyFound, m.CompanyFound.id == m.CompanyEnrichment.company_id)
            .join(m.ResearchResult, m.ResearchResult.company_id == m.CompanyFound.id)
            .where(m.ResearchResult.status == Status.ENRICHED, m.CompanyEnrichment.business_type.is_not(None))
        ).group_by(m.CompanyEnrichment.business_type)
    ).all()
    counts = dict(rows)  # whatever kinds were searched for: there is no fixed list
    return [TypeCount(business_type=t, count=n) for t, n in sorted(counts.items(), key=lambda x: (-x[1], x[0]))]


def _results(w: Window) -> Select[Any]:
    return w.apply(
        select(m.CompanyFound, m.ResearchResult.status, m.CompanyEnrichment.business_type)
        .join(m.ResearchResult, m.ResearchResult.company_id == m.CompanyFound.id)
        .outerjoin(m.CompanyEnrichment, m.CompanyEnrichment.company_id == m.CompanyFound.id)
    ).order_by(m.CompanyFound.found_at.desc(), m.CompanyFound.id.desc())


def _rows(session: Session, stmt: Select[Any]) -> list[RecentRow]:
    rows = session.execute(stmt).all()
    ids = [c.id for c, *_ in rows]
    results = {
        r.company_id: r
        for r in session.scalars(select(m.ResearchResult).where(m.ResearchResult.company_id.in_(ids)))
    }
    websites = dict(
        session.execute(
            select(m.CompanyEnrichment.company_id, m.CompanyEnrichment.website)
            .where(m.CompanyEnrichment.company_id.in_(ids))
        ).all()
    )
    sent = handoffs(session, ids)
    sent_at = handoff_times(session, ids)
    out = []
    for c, s, t in rows:
        email, phone = review.contacts(session, c)
        evidence = (c.extra or {}) if c.source == "web" else {}
        value, reasons = confidence.score(evidence)
        verification, why = (
            confidence.level(evidence, results[c.id].review_status) if c.source == "web" else (None, [])
        )
        out.append(
            RecentRow(
                id=c.id, company=c.name, city=c.city, business_type=t, result=s, found_at=iso(c.found_at) or "",
                evidence=c.extra if c.source == "web" else None,
                review_status=results[c.id].review_status, handoff=sent.get(c.id), handoff_at=sent_at.get(c.id),
                website=websites.get(c.id) or c.domain, email=email, phone=phone,
                blocked_reason=review.blocker(session, c, results[c.id]),
                address=((evidence.get("fields") or {}).get("address") or {}).get("value"),
                latitude=latlon(evidence)[0],
                longitude=latlon(evidence)[1],
                confidence=value, confidence_reasons=reasons,
                verification=verification, verification_reasons=why, retrieved_at=evidence.get("checked_at"),
                sources=review.sources(evidence),
            )
        )
    return out


@router.get("/recent", response_model=list[RecentRow])
def recent(
    w: Window = Depends(window),
    limit: int = Query(20, ge=1, le=100),
    session: Session = Depends(get_session),
) -> list[RecentRow]:
    return _rows(session, _results(w).limit(limit))


@router.get("/results", response_model=ResultPage)
def results_page(
    w: Window = Depends(window),
    q: str = Query("", max_length=100),
    review_filter: Literal["all", "open", "approved", "rejected"] = Query("all", alias="review"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    contact: Literal["any", "website", "phone"] = "any",
    verification: Literal["all", "verified", "partial", "unverified", "rejected"] = "all",
    run: int | None = Query(None, ge=1),
    session: Session = Depends(get_session),
) -> ResultPage:
    stmt = _results(w)
    if run is not None:
        stmt = stmt.where(m.ResearchResult.run_id == run)
    if contact == "website":
        stmt = stmt.where(m.CompanyEnrichment.website.is_not(None))
    elif contact == "phone":
        stmt = stmt.where(m.CompanyFound.phone.is_not(None))
    if text := q.strip():
        columns = (m.CompanyFound.name, m.CompanyFound.city, m.CompanyFound.domain, m.CompanyEnrichment.business_type)
        stmt = stmt.where(or_(*(column.icontains(text, autoescape=True) for column in columns)))
    if review_filter == "open":
        stmt = stmt.where(m.ResearchResult.review_status.is_(None), m.ResearchResult.status.in_(review.REVIEWABLE))
    elif review_filter != "all":
        stmt = stmt.where(m.ResearchResult.review_status == review_filter)

    # The level is worked out from the stored evidence, so stored records are never rewritten.
    columns = (m.CompanyFound.id, m.CompanyFound.source, m.CompanyFound.extra, m.ResearchResult.review_status)
    levels = {
        company_id: confidence.level(extra, decision)[0]
        for company_id, source, extra, decision in session.execute(stmt.with_only_columns(*columns).order_by(None))
        if source == "web"
    }
    counts = {level: sum(1 for found in levels.values() if found == level) for level in confidence.LEVELS}
    if verification != "all":
        stmt = stmt.where(m.CompanyFound.id.in_([i for i, found in levels.items() if found == verification]))
    total = session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0

    approved = list(
        session.scalars(
            w.apply(
                select(m.CompanyFound.id)
                .join(m.ResearchResult, m.ResearchResult.company_id == m.CompanyFound.id)
                .where(m.ResearchResult.review_status == review.APPROVED)
            ).order_by(m.CompanyFound.id)
        )
    )
    sent = handoffs(session, approved)
    return ResultPage(
        items=_rows(session, stmt.offset((page - 1) * page_size).limit(page_size)),
        total=total, page=page, page_size=page_size, verification_counts=counts,
        approved_unsent=[i for i in approved if sent.get(i) in (None, "rejected")][:50],
    )


def handoff_times(session: Session, company_ids: list[int]) -> dict[int, str]:
    """When each company was last sent to Outreach."""
    log = kit.m.HandoffLog
    wanted = {review.lead_id(i): i for i in company_ids}
    rows = session.execute(
        select(log.lead_id, func.max(log.created_at))
        .where(log.lead_id.in_(wanted), log.to_target == "outreach", log.status == "sent")
        .group_by(log.lead_id)
    ).all()
    return {wanted[lead]: iso(at) or "" for lead, at in rows}


def handoffs(session: Session, company_ids: list[int]) -> dict[int, str]:
    """The state of each company's latest pass to Outreach."""
    log = kit.m.HandoffLog
    wanted = {review.lead_id(i): i for i in company_ids}
    rows = session.execute(
        select(log.lead_id, log.status)
        .where(log.lead_id.in_(wanted), log.to_target == "outreach")
        .order_by(log.created_at)
    ).all()
    return {wanted[lead]: status for lead, status in rows}


def _review_out(session: Session, company_id: int) -> ReviewOut:
    _, result = review.find(session, company_id)
    return ReviewOut(
        id=company_id, review_status=result.review_status, reviewed_by=result.reviewed_by,
        reviewed_at=iso(result.reviewed_at), handoff=handoffs(session, [company_id]).get(company_id),
    )



async def _decide(company_id: int, decision: str) -> ReviewOut:
    try:
        await kit.decide_result(company_id, decision, actor.current.get())
    except review.ReviewError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    return await kit.db(lambda s: _review_out(s, company_id))


async def _approve_and_send(company_id: int) -> ReviewOut:
    """Approving is the only way a lead reaches Outreach, so approving sends it. Sending twice sends once."""
    out = await _decide(company_id, review.APPROVED)
    try:
        await kit.send_to_outreach(company_id, actor.current.get())
    except review.ReviewError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    out = await kit.db(lambda s: _review_out(s, company_id))
    out.message = "Approved. 1 lead sent to the Outreach Agent."
    return out


@router.post("/results/{company_id}/approve", response_model=ReviewOut)
async def approve_result(company_id: int) -> ReviewOut:
    return await _approve_and_send(company_id)


class ApproveAllOut(BaseModel):
    approved: int
    skipped: list[SendRow]
    message: str


@router.post("/results/approve-verified", response_model=ApproveAllOut)
async def approve_all_verified(run: int | None = Query(None, ge=1)) -> ApproveAllOut:
    """Approve and send every Verified result nobody has decided yet. Unverified ones are left alone."""
    def waiting(s: Session) -> list[int]:
        stmt = (
            select(m.CompanyFound.id).join(m.ResearchResult, m.ResearchResult.company_id == m.CompanyFound.id)
            .where(m.ResearchResult.review_status.is_(None), m.ResearchResult.status.in_(review.REVIEWABLE))
            .order_by(m.CompanyFound.id)
        )
        if run is not None:
            stmt = stmt.where(m.ResearchResult.run_id == run)
        found = []
        for company_id in s.scalars(stmt):
            company, result = review.find(s, company_id)
            if review.blocker(s, company, result) is None:
                found.append(company_id)
        return found

    approved, skipped = 0, []
    for company_id in await kit.db(waiting):
        try:
            await _approve_and_send(company_id)
            approved += 1
        except HTTPException as exc:
            skipped.append(SendRow(id=company_id, sent=False, detail=str(exc.detail)))
    noun = "lead" if approved == 1 else "leads"
    return ApproveAllOut(approved=approved, skipped=skipped, message=f"Approved. {approved} {noun} sent to the Outreach Agent.")


@router.post("/results/{company_id}/reject", response_model=ReviewOut)
async def reject_result(company_id: int) -> ReviewOut:
    return await _decide(company_id, review.REJECTED)


@router.post("/outreach", response_model=list[SendRow])
async def send_to_outreach(body: SendIn) -> list[SendRow]:
    """Sends approved results to the Outreach inbox. Nothing is emailed or called."""
    out = []
    for company_id in dict.fromkeys(body.company_ids):
        try:
            sent = await kit.send_to_outreach(company_id, actor.current.get())
        except review.ReviewError as exc:
            out.append(SendRow(id=company_id, sent=False, detail=str(exc)))
            continue
        out.append(SendRow(id=company_id, sent=sent["status"] in ("sent", "pending_delivery"), status=sent["status"]))
    return out


@router.get("/credits", response_model=list[CreditRow])
def credits(runner: Runner = Depends(get_runner), session: Session = Depends(get_session)) -> list[CreditRow]:
    return [
        CreditRow(provider=p, used=credits_used(session, p, is_mock=False, today=True), budget=limit)
        for p, limit in runner.settings.web.daily_limits().items()
    ]


@router.get("/companies/{company_id}")
def company_detail(company_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    company = session.get(m.CompanyFound, company_id)
    if company is None:
        raise HTTPException(404, "Company not found")

    def rows(model: Any) -> list[Any]:
        return list(session.scalars(select(model).where(model.company_id == company_id)))

    e = session.get(m.CompanyEnrichment, company_id)
    result = next(iter(rows(m.ResearchResult)), None)
    return {
        "id": company.id, "name": company.name, "city": company.city, "domain": company.domain,
        "gst_number": company.gst_number, "phone": company.phone, "source": company.source,
        "found_at": iso(company.found_at),
        # Per-field verified / unverified / not_found, with the page each value was read from.
        "evidence": company.extra if company.source == "web" else None,
        "enrichment": e and {"city": e.city, "branches": e.branches, "staff_size": e.staff_size,
                             "business_type": e.business_type, "website": e.website},
        "result": result and result.status,
        "review_status": result and result.review_status,
        "handoff": handoffs(session, [company_id]).get(company_id),
        "fit": result and result.fit,
        "decision_makers": [
            {"name": d.name, "role": d.role, "phone": d.phone, "email": d.email,
             "phone_verified": d.phone_verified, "email_verified": d.email_verified,
             "source": d.source, "sourced_on": d.sourced_on.isoformat()}
            for d in rows(m.DecisionMaker)
        ],
        "buying_signals": [{"kind": s.kind, "evidence": s.evidence, "source": s.source} for s in rows(m.BuyingSignal)],
        "duplicate_matches": [
            {"matched_company_id": d.matched_company_id, "matched_on": d.matched_on} for d in rows(m.DuplicateMatch)
        ],
    }


# ---- the chat ------------------------------------------------------------------------------------------------------

log = logging.getLogger(__name__)
_TURNS: set[asyncio.Task[None]] = set()


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=8000)


@router.post("/chat/sessions/{session_id}/messages", tags=["chat"])
async def send_message(session_id: str, body: MessageIn) -> StreamingResponse:
    """The shared chat turn, with three additions the page needs: a `typing` event as soon as the turn starts, the reply
    streamed as `delta` pieces once it is checked, and a turn that finishes even if the browser goes away (so a search
    that started is never left without its reply)."""
    chat = ChatEngine(kit)
    await kit.db(lambda s: chat.get_session(s, session_id))  # 404 before streaming starts
    queue: asyncio.Queue[str | None] = asyncio.Queue()
    turn = brain.TurnLog()

    async def work() -> None:
        brain.SESSION.set(session_id)
        brain.TURN.set(turn)
        try:
            async for event in chat.stream(session_id, body.content):
                await queue.put(event)
        except Exception:
            log.exception("chat turn failed")
            await queue.put(sse("error", {"message": "Something went wrong. Nothing was changed. Please try again."}))
            await queue.put(sse("done", {}))
        finally:
            await queue.put(None)

    task = asyncio.create_task(work())
    _TURNS.add(task)
    task.add_done_callback(_TURNS.discard)

    async def stream() -> Any:
        while (event := await queue.get()) is not None:
            name = event.split("\n", 1)[0].removeprefix("event: ")
            if name == "started":
                yield event
                yield sse("typing", {})
            elif name == "result":
                data = json.loads(event.split("data: ", 1)[1])
                for piece in re.findall(r"\S+\s*", data.get("summary") or ""):
                    yield sse("delta", {"text": piece})
                    if brain.DELTA_PAUSE:
                        await _stream_pause(brain.DELTA_PAUSE)
                yield event
                for action in turn.events:
                    yield sse("action", action)
            else:
                yield event

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/chat/sessions/{session_id}/stop", tags=["chat"])
async def stop_turn(session_id: str) -> dict[str, bool]:
    """The Stop button: the message being answered runs no tool and changes nothing."""
    brain.request_stop(session_id)
    return {"stopping": True}
