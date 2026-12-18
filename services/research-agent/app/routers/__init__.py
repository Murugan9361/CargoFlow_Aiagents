"""HTTP API. The gateway serves these as /api/research/* and does the authentication."""
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app import cities
from app import models as m
from app.services.fit import Status
from app.services.pipeline import credits_used
from app.services.runner import IST, AgentOff, InvalidCity, NotConfigured, RunInProgress, Runner

Mode = Literal["mock", "web"]

router = APIRouter(tags=["research"])


def get_runner(request: Request) -> Runner:
    return request.app.state.runner


def get_session(runner: Runner = Depends(get_runner)) -> Iterator[Session]:
    with Session(runner.engine) as session:
        yield session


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
            # Made-up development data and real companies are never counted together.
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
    city: str | None = None


class RunOut(BaseModel):
    id: int
    trigger: str
    status: str
    adapter_mode: str
    alert: str | None
    started_at: str
    finished_at: str | None

    @classmethod
    def of(cls, run: m.ResearchRun) -> "RunOut":
        return cls(id=run.id, trigger=run.trigger, status=run.status, adapter_mode=run.adapter_mode,
                   alert=run.alert, started_at=iso(run.started_at) or "", finished_at=iso(run.finished_at))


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


class ModeOut(BaseModel):
    mode: str
    # Names of settings that must be filled in before a real search can run. Never their values.
    missing: list[str]


class CreditRow(BaseModel):
    provider: str
    used: int
    budget: int | None


class AgentSettings(BaseModel):
    enabled: bool


@router.post("/runs", response_model=RunOut, status_code=202)
async def create_run(body: RunIn | None = None, runner: Runner = Depends(get_runner)) -> RunOut:
    try:
        return RunOut.of(await runner.start("manual", city=body.city if body else None))
    except NotConfigured as exc:
        raise HTTPException(409, str(exc)) from None
    except InvalidCity as exc:
        raise HTTPException(422, str(exc)) from None
    except AgentOff:
        raise HTTPException(409, "The Research Agent is switched off. Turn it on from the Agents page.") from None
    except RunInProgress:
        raise HTTPException(409, "A research run is already in progress.") from None


@router.get("/runs", response_model=list[RunOut])
def list_runs(
    mode: Mode | None = None, runner: Runner = Depends(get_runner), session: Session = Depends(get_session)
) -> list[RunOut]:
    runs = session.scalars(
        select(m.ResearchRun)
        .where(m.ResearchRun.adapter_mode == (mode or runner.settings.adapter_mode))
        .order_by(m.ResearchRun.id.desc())
        .limit(20)
    )
    return [RunOut.of(r) for r in runs]


@router.get("/mode", response_model=ModeOut)
def read_mode(runner: Runner = Depends(get_runner)) -> ModeOut:
    return ModeOut(mode=runner.settings.adapter_mode, missing=runner.settings.web.missing())


@router.get("/cities", response_model=list[str])
def list_cities(runner: Runner = Depends(get_runner)) -> list[str]:
    return sorted(runner.settings.web.allowed_cities or cities.load())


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


@router.get("/settings", response_model=AgentSettings)
async def read_settings(runner: Runner = Depends(get_runner)) -> AgentSettings:
    return AgentSettings(enabled=await runner.is_enabled())


@router.put("/settings", response_model=AgentSettings)
async def write_settings(body: AgentSettings, runner: Runner = Depends(get_runner)) -> AgentSettings:
    await runner.set_enabled(body.enabled)
    return body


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
    counts = dict(rows)
    order = ["Forwarder", "CHA", "NVOCC", "3PL", "Courier"]
    return [TypeCount(business_type=t, count=counts.get(t, 0)) for t in order]


@router.get("/recent", response_model=list[RecentRow])
def recent(
    w: Window = Depends(window),
    limit: int = Query(20, ge=1, le=100),
    session: Session = Depends(get_session),
) -> list[RecentRow]:
    rows = session.execute(
        w.apply(
            select(m.CompanyFound, m.ResearchResult.status, m.CompanyEnrichment.business_type)
            .join(m.ResearchResult, m.ResearchResult.company_id == m.CompanyFound.id)
            .outerjoin(m.CompanyEnrichment, m.CompanyEnrichment.company_id == m.CompanyFound.id)
        )
        .order_by(m.CompanyFound.found_at.desc(), m.CompanyFound.id.desc())
        .limit(limit)
    ).all()
    return [
        RecentRow(id=c.id, company=c.name, city=c.city, business_type=t, result=s, found_at=iso(c.found_at) or "",
                  evidence=c.extra if c.source == "web" else None)
        for c, s, t in rows
    ]


@router.get("/credits", response_model=list[CreditRow])
def credits(runner: Runner = Depends(get_runner), session: Session = Depends(get_session)) -> list[CreditRow]:
    if runner.settings.adapter_mode == "web":
        return [
            CreditRow(provider=p, used=credits_used(session, p, is_mock=False, today=True), budget=limit)
            for p, limit in runner.settings.web.daily_limits().items()
        ]
    is_mock = True
    return [
        CreditRow(provider=p, used=credits_used(session, p, is_mock), budget=b)
        for p, b in runner.settings.budgets.items()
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
