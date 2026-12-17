from collections import Counter
from datetime import UTC, datetime

import pytest
from conftest import make_settings, new_run
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cargoflow_shared.events.bus import EventBus
from cargoflow_shared.events.models import Event, EventType

from app import models as m
from app.adapters import Contact, Enrichment, RawCompany, ResearchAdapter
from app.services import fit, pipeline, privacy
from app.services.runner import AgentOff, AlreadyRan, Runner, weekly_key


class OneCompany(ResearchAdapter):
    name = "apollo"
    is_mock = True

    async def healthcheck(self) -> bool:
        return True

    async def search(self, icp, city):
        if city != "Chennai":
            return []
        return [RawCompany("ext-1", "காவேரி சரக்கு", city=city, domain="kaveri.example")]

    async def enrich(self, company):
        return Enrichment(city="Chennai", staff_size=40, business_type="Forwarder")

    async def find_contacts(self, company):
        return [Contact("Arun", "MD", phone="+919840012345", email="arun@kaveri.example", phone_verified=True)]


async def run_once(engine, session, redis, prefix, icp, settings=None, adapters=None) -> m.ResearchRun:
    run_id = new_run(session)
    await pipeline.execute_run(
        engine, run_id, settings or make_settings(), icp, redis, fit.RuleBasedMockLLM(icp),
        adapters=adapters, prefix=prefix,
    )
    session.expire_all()
    return session.get_one(m.ResearchRun, run_id)


async def test_mock_run_produces_every_status(engine, session, redis, prefix, icp) -> None:
    run = await run_once(engine, session, redis, prefix, icp)
    assert (run.status, run.alert) == ("completed", None)
    counts = Counter(session.scalars(select(m.ResearchResult.status)))
    assert set(counts) == {s.value for s in fit.Status}
    total = sum(counts.values())
    assert 400 <= total <= 450
    assert 0.65 <= counts["Enriched"] / total <= 0.78
    assert session.scalar(select(func.count(m.DuplicateMatch.id))) == counts["Duplicate"]


async def test_events_are_published_once(engine, session, redis, prefix, icp) -> None:
    bus = EventBus(redis, "test", prefix=prefix)
    await run_once(engine, session, redis, prefix, icp, adapters=[OneCompany()])
    for event_type in (EventType.ACCOUNT_READY, EventType.LEAD_CREATED):
        assert await redis.xlen(bus.stream(event_type)) == 1

    assert await pipeline.publish_pending(session, bus) == 0
    again = await run_once(engine, session, redis, prefix, icp, adapters=[OneCompany()])
    assert again.status == "completed"
    for event_type in (EventType.ACCOUNT_READY, EventType.LEAD_CREATED):
        assert await redis.xlen(bus.stream(event_type)) == 1


async def test_run_is_not_completed_until_its_events_are_out(
    engine, session, redis, prefix, icp, monkeypatch
) -> None:
    seen: list[str] = []
    real = EventBus.publish

    async def spy(self, event):
        with Session(engine) as other:
            seen.append(other.scalars(select(m.ResearchRun.status)).one())
        return await real(self, event)

    monkeypatch.setattr(EventBus, "publish", spy)
    run = await run_once(engine, session, redis, prefix, icp, adapters=[OneCompany()])
    assert seen == ["running", "running"]
    assert run.status == "completed"


async def test_republish_after_a_crash_is_dropped_by_consumers(engine, session, redis, prefix, icp) -> None:
    await run_once(engine, session, redis, prefix, icp, adapters=[OneCompany()])
    result = session.scalars(select(m.ResearchResult)).one()
    result.published_at = None  # as if the process died after xadd and before the commit
    session.commit()
    bus = EventBus(redis, "consumer", prefix=prefix)
    assert await pipeline.publish_pending(session, bus) == 1

    seen: list[Event] = []

    async def handler(event: Event) -> None:
        seen.append(event)

    await bus.subscribe([EventType.LEAD_CREATED])
    await bus.consume_once({EventType.LEAD_CREATED: handler})
    assert await redis.xlen(bus.stream(EventType.LEAD_CREATED)) == 2
    assert len(seen) == 1


async def test_event_payload_has_no_personal_data(engine, session, redis, prefix, icp) -> None:
    await run_once(engine, session, redis, prefix, icp, adapters=[OneCompany()])
    [(_, fields)] = await redis.xrange(f"{prefix}:events:lead.created")
    event = Event.model_validate_json(fields[b"event"])
    assert set(event.payload) == {"company_id", "company_name", "city", "business_type", "mock"}


async def test_companies_that_are_not_enriched_are_not_published(engine, session, redis, prefix, icp) -> None:
    class NoContacts(OneCompany):
        async def find_contacts(self, company):
            return []

    await run_once(engine, session, redis, prefix, icp, adapters=[NoContacts()])
    assert session.scalars(select(m.ResearchResult.status)).all() == ["No decision maker"]
    assert await redis.xlen(f"{prefix}:events:lead.created") == 0


async def test_credit_guard_stops_the_run_before_the_budget_is_spent(engine, session, redis, prefix, icp) -> None:
    run = await run_once(engine, session, redis, prefix, icp, settings=make_settings(apollo=25))
    assert run.status == "budget_stopped"
    assert "25 of 25 credits used" in (run.alert or "")
    assert pipeline.credits_used(session, "apollo", is_mock=True) == 25


async def test_zero_budget_makes_no_call_at_all(engine, session, redis, prefix, icp) -> None:
    class Untouchable(OneCompany):
        async def search(self, icp, city):
            raise AssertionError("search must not be called")

    run = await run_once(engine, session, redis, prefix, icp, make_settings(apollo=0), [Untouchable()])
    assert run.status == "budget_stopped"


@pytest.mark.parametrize("budget,costs", [(None, {"search": 1}), (100, {}), (None, {})])
def test_live_call_is_refused_without_a_budget_and_a_cost(session, budget, costs) -> None:
    class Live(OneCompany):
        is_mock = False

    settings = make_settings(apollo=budget)
    settings.costs["apollo"] = costs
    guard = pipeline.CreditGuard(session, settings, session.get_one(m.ResearchRun, new_run(session)))
    with pytest.raises(pipeline.BudgetExceeded, match="must be set"):
        guard.spend(Live(), "search")


async def test_run_search_and_lookup_are_audited_without_personal_data(engine, session, redis, prefix, icp) -> None:
    await run_once(engine, session, redis, prefix, icp, adapters=[OneCompany()])
    entries = [fields for _, fields in await redis.xrange(pipeline.audit_stream(prefix))]
    assert {e[b"action"] for e in entries} == {b"run_started", b"search", b"contact_lookup", b"run_finished"}
    assert b"Arun" not in repr(entries).encode() and b"9840012345" not in repr(entries).encode()


async def test_delete_my_data_removes_the_person_and_keeps_them_out(engine, session, redis, prefix, icp) -> None:
    await run_once(engine, session, redis, prefix, icp, adapters=[OneCompany()])
    assert await privacy.delete_person(engine, redis, prefix, {"email": "ARUN@kaveri.example"}) == 1
    assert session.scalar(select(func.count(m.DecisionMaker.id))) == 0
    contacts = await OneCompany().find_contacts(None)
    assert await privacy.without_suppressed(redis, prefix, contacts) == []


def test_weekly_key_uses_the_week_in_india() -> None:
    # Sunday 19:00 UTC is already Monday 00:30 in India.
    assert weekly_key(datetime(2026, 12, 13, 19, 0, tzinfo=UTC)) == "weekly:2026-W51"
    assert weekly_key(datetime(2026, 12, 13, 17, 0, tzinfo=UTC)) == "weekly:2026-W50"


def test_a_week_can_only_run_once(engine) -> None:
    runner = Runner(make_settings(), engine=engine)
    run = runner._create_run("weekly", "weekly:2026-W51")
    with Session(engine) as s:
        s.get_one(m.ResearchRun, run.id).status = "completed"
        s.commit()
    with pytest.raises(AlreadyRan):
        runner._create_run("weekly", "weekly:2026-W51")


async def test_switched_off_agent_does_not_start(engine, redis, prefix) -> None:
    runner = Runner(make_settings(), engine=engine, redis=redis, prefix=prefix)
    await runner.set_enabled(False)
    with pytest.raises(AgentOff):
        await runner.start("manual")
