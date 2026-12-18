"""Partial failures: what is kept, what is retried, and what is never paid for twice."""
from collections import Counter

import pytest
from conftest import make_settings, new_run
from fastapi.testclient import TestClient
from sqlalchemy import select

from cargoflow_shared.adapters import AdapterError, RetryableAdapterError
from cargoflow_shared.llm import LLMError

from app import models as m
from app.adapters import Contact, Enrichment, RawCompany, ResearchAdapter
from app.main import app
from app.services import fit, pipeline
from app.services.runner import Runner


class Scripted(ResearchAdapter):
    """Returns `count` companies in Chennai. `fail` maps (operation, external_id) to an exception."""

    name = "apollo"
    is_mock = True

    def __init__(self, count: int = 3, fail=None, search_fail=None) -> None:
        self.count = count
        self.fail = dict(fail or {})
        self.search_fail = dict(search_fail or {})
        self.calls: list[tuple[str, str]] = []

    async def healthcheck(self) -> bool:
        return True

    async def search(self, icp, city):
        self.calls.append(("search", city))
        if city in self.search_fail:
            raise self.search_fail[city]
        if city != "Chennai":
            return []
        names = ["Kaveri Freight", "Vaigai Clearing", "Pothigai Lines", "Marina Couriers", "Adyar Logistics",
                 "Cooum Cargo", "Ennore Shipping", "Guindy Forwarders"]
        return [
            RawCompany(f"c{i}", names[i], city=city, domain=f"company{i}.example") for i in range(self.count)
        ]

    async def _call(self, operation: str, company: RawCompany) -> None:
        self.calls.append((operation, company.external_id))
        if exc := self.fail.get((operation, company.external_id)):
            raise exc

    async def enrich(self, company):
        await self._call("enrich", company)
        return Enrichment(city="Chennai", staff_size=40, business_type="Forwarder", job_posts=["Hiring an exporter"])

    async def find_contacts(self, company):
        await self._call("contacts", company)
        n = int(company.external_id[1:])
        return [Contact(f"Person {n}", "MD", phone=f"+9198400123{n:02}", phone_verified=True)]


class BrokenLLM:
    async def complete_json(self, **kwargs):
        raise LLMError("Claude timed out")


@pytest.fixture
def run_with(engine, session, redis, prefix, icp):
    async def go(adapter, llm=None, settings=None) -> m.ResearchRun:
        run_id = new_run(session)
        await pipeline.execute_run(
            engine, run_id, settings or make_settings(), icp, redis, llm or fit.RuleBasedMockLLM(icp),
            adapters=[adapter], prefix=prefix,
        )
        session.expire_all()
        return session.get_one(m.ResearchRun, run_id)

    return go


def companies(session) -> dict[str, m.CompanyFound]:
    session.expire_all()
    return {c.external_id: c for c in session.scalars(select(m.CompanyFound))}


def results(session) -> Counter:
    return Counter(session.scalars(select(m.ResearchResult.status)))


# --- paid-for data survives later failures ---


async def test_enrichment_is_kept_when_the_contact_lookup_fails(run_with, session) -> None:
    await run_with(Scripted(1, fail={("contacts", "c0"): RetryableAdapterError("Apollo returned 429")}))
    company = companies(session)["c0"]
    enrichment = session.get(m.CompanyEnrichment, company.id)
    assert enrichment is not None and enrichment.staff_size == 40
    assert (company.state, company.stage) == ("failed", "enriched")


async def test_contacts_are_kept_when_claude_fails(run_with, session) -> None:
    await run_with(Scripted(1), llm=BrokenLLM())
    company = companies(session)["c0"]
    assert session.scalars(select(m.DecisionMaker.name)).all() == ["Person 0"]
    assert (company.state, company.stage) == ("failed", "contacts")


async def test_signals_are_kept_with_the_enrichment(run_with, session) -> None:
    await run_with(Scripted(1, fail={("contacts", "c0"): AdapterError("Apollo returned 422")}))
    assert session.scalars(select(m.BuyingSignal.kind)).all() == ["hiring"]


# --- the next run continues where the last one stopped ---


async def test_retry_after_contact_failure_does_not_pay_for_enrichment_again(run_with, session) -> None:
    await run_with(Scripted(1, fail={("contacts", "c0"): RetryableAdapterError("Apollo returned 429")}))
    second = Scripted(1)
    run = await run_with(second)
    assert ("enrich", "c0") not in second.calls
    assert second.calls.count(("contacts", "c0")) == 1
    assert run.status == "completed"
    assert results(session) == {"Enriched": 1}


async def test_retry_after_claude_failure_makes_no_paid_company_call(run_with, session) -> None:
    await run_with(Scripted(1), llm=BrokenLLM())
    second = Scripted(1)
    await run_with(second)
    assert {op for op, _ in second.calls} == {"search"}
    assert results(session) == {"Enriched": 1}


async def test_an_unfinished_company_is_retried_even_if_search_no_longer_returns_it(run_with, session) -> None:
    await run_with(Scripted(1, fail={("contacts", "c0"): AdapterError("Apollo returned 422")}))
    await run_with(Scripted(0))
    assert results(session) == {"Enriched": 1}


async def test_a_company_is_given_up_on_after_three_attempts(run_with, session) -> None:
    failing = {("contacts", "c0"): AdapterError("Apollo returned 422")}
    for _ in range(3):
        await run_with(Scripted(1, fail=failing))
    fourth = Scripted(1, fail=failing)
    await run_with(fourth)
    assert ("contacts", "c0") not in fourth.calls
    assert companies(session)["c0"].attempts == 3


async def test_live_runs_do_not_pick_up_unfinished_mock_companies(run_with, session) -> None:
    await run_with(Scripted(1, fail={("contacts", "c0"): AdapterError("x")}))
    run = session.scalars(select(m.ResearchRun)).one()
    assert pipeline.unfinished_companies(session, "live", ["apollo"]) == []
    assert pipeline.unfinished_companies(session, run.adapter_mode, ["apollo"]) != []


# --- per-company error handling ---


@pytest.mark.parametrize("operation", ["enrich", "contacts"])
@pytest.mark.parametrize(
    "error", [AdapterError("Apollo returned 422"), RetryableAdapterError("Apollo returned 503"), KeyError("id")]
)
async def test_one_bad_company_does_not_stop_the_others(run_with, session, operation, error) -> None:
    run = await run_with(Scripted(3, fail={(operation, "c1"): error}))
    found = companies(session)
    assert [found[k].state for k in ("c0", "c1", "c2")] == ["succeeded", "failed", "succeeded"]
    assert run.status == "completed"
    assert "1 company could not be finished" in (run.alert or "")


async def test_run_fails_if_no_company_could_be_finished(run_with) -> None:
    run = await run_with(Scripted(1, fail={("enrich", "c0"): AdapterError("Apollo returned 422")}))
    assert run.status == "failed"


async def test_run_stops_after_five_failures_in_a_row(run_with, session) -> None:
    adapter = Scripted(8, fail={("enrich", f"c{i}"): AdapterError("Apollo returned 500") for i in range(8)})
    run = await run_with(adapter)
    assert [op for op, _ in adapter.calls].count("enrich") == 5
    assert run.status == "failed" and "in a row" in (run.alert or "")
    assert Counter(c.state for c in companies(session).values()) == {"failed": 5, "pending": 3}


async def test_one_failing_city_search_does_not_stop_the_run(run_with, session) -> None:
    adapter = Scripted(2, search_fail={"Tuticorin": RetryableAdapterError("Apollo returned 503")})
    run = await run_with(adapter)
    assert [city for op, city in adapter.calls if op == "search"] == ["Chennai", "Tuticorin", "Mumbai", "Nhava Sheva"]
    assert run.status == "completed" and "1 search failed" in (run.alert or "")
    assert results(session) == {"Enriched": 2}


async def test_error_text_from_unknown_exceptions_is_not_stored(run_with, session) -> None:
    await run_with(Scripted(1, fail={("contacts", "c0"): ValueError("Arun Kumar +919840012345")}))
    assert companies(session)["c0"].error == "ValueError"


# --- credits and keys: stop at once, keep what is done ---


async def test_credits_running_out_midway_stops_the_run_and_keeps_earlier_results(run_with, session) -> None:
    from app.adapters import ProviderAccessError

    adapter = Scripted(4, fail={("enrich", "c2"): ProviderAccessError("Apollo returned 402")})
    run = await run_with(adapter)
    assert run.status == "failed" and "402" in (run.alert or "")
    assert ("enrich", "c3") not in adapter.calls
    assert results(session) == {"Enriched": 2}
    found = companies(session)
    assert [found[k].state for k in ("c2", "c3")] == ["pending", "pending"]
    assert [found[k].attempts for k in ("c2", "c3")] == [0, 0]


async def test_rejected_key_during_search_stops_before_any_other_call(run_with) -> None:
    from app.adapters import ProviderAccessError

    adapter = Scripted(3, search_fail={"Chennai": ProviderAccessError("Apollo returned 401")})
    run = await run_with(adapter)
    assert run.status == "failed"
    assert adapter.calls == [("search", "Chennai")]


async def test_budget_stop_leaves_the_rest_pending_without_counting_an_attempt(run_with, session) -> None:
    # search + (enrich, contacts) for c0 = 3 credits
    run = await run_with(Scripted(3), settings=make_settings(apollo=3))
    assert run.status == "budget_stopped"
    found = companies(session)
    assert [found[k].state for k in ("c0", "c1", "c2")] == ["succeeded", "pending", "pending"]
    assert [found[k].attempts for k in ("c1", "c2")] == [0, 0]


async def test_results_saved_before_the_process_dies_survive(run_with, session) -> None:
    class Killed(BaseException):
        pass

    with pytest.raises(Killed):
        await run_with(Scripted(3, fail={("enrich", "c2"): Killed()}))
    assert results(session) == {"Enriched": 2}
    assert companies(session)["c2"].state == "pending"


# --- duplicates ---


async def test_retrying_does_not_create_a_second_company_row(run_with, session) -> None:
    failing = {("contacts", "c0"): AdapterError("Apollo returned 422")}
    await run_with(Scripted(1, fail=failing))
    await run_with(Scripted(1, fail=failing))
    assert len(session.scalars(select(m.CompanyFound)).all()) == 1


async def test_a_resumed_company_found_again_by_search_is_not_counted_as_a_duplicate(run_with, session) -> None:
    await run_with(Scripted(1, fail={("contacts", "c0"): AdapterError("Apollo returned 422")}))
    session.scalars(select(m.CompanyFound)).one().state = "pending"  # as if the run had died instead
    session.commit()
    await run_with(Scripted(1))
    assert results(session) == {"Enriched": 1}
    assert len(session.scalars(select(m.CompanyFound)).all()) == 1


async def test_the_same_company_twice_in_one_search_is_paid_for_once(run_with, session) -> None:
    class Twice(Scripted):
        async def search(self, icp, city):
            found = await super().search(icp, city)
            return found + found

    adapter = Twice(1)
    await run_with(adapter)
    assert adapter.calls.count(("enrich", "c0")) == 1


async def test_the_same_person_returned_twice_is_saved_once(run_with, session) -> None:
    class TwoCopies(Scripted):
        async def find_contacts(self, company):
            return [Contact("Arun", "MD", email="Arun@x.example"), Contact("Arun", "MD", email="arun@x.example")]

    await run_with(TwoCopies(1))
    assert len(session.scalars(select(m.DecisionMaker)).all()) == 1


# --- tracking and API ---


@pytest.fixture
def client(engine):
    original = app.state.runner
    app.state.runner = Runner(make_settings(), engine=engine)
    yield TestClient(app)
    app.state.runner = original


async def test_progress_counts_successful_failed_and_pending(run_with, client) -> None:
    fail = {("enrich", "c0"): AdapterError("Apollo returned 422")}
    run = await run_with(Scripted(3, fail=fail), settings=make_settings(apollo=4))
    assert client.get(f"/runs/{run.id}/progress").json() == {
        "succeeded": 1, "failed": 1, "pending": 1, "duplicates": 0
    }


def test_progress_for_an_unknown_run_is_404(client) -> None:
    assert client.get("/runs/9999/progress").status_code == 404


async def test_contacts_of_unfinished_companies_are_not_counted_in_stats(run_with, client) -> None:
    await run_with(Scripted(1), llm=BrokenLLM())
    assert client.get("/stats").json()["verified_contacts"] == 0


# --- phone settings ---


def test_phone_enrichment_is_off_and_verified_phone_is_not_required_by_default(monkeypatch) -> None:
    from app.config import Settings

    monkeypatch.delenv("APOLLO_PHONE_ENRICHMENT", raising=False)
    monkeypatch.delenv("RESEARCH_REQUIRE_VERIFIED_PHONE", raising=False)
    settings = Settings.from_env()
    assert settings.phone_enrichment is False
    assert settings.require_verified_phone is False


def test_a_mistyped_switch_is_rejected(monkeypatch) -> None:
    from app.config import Settings

    monkeypatch.setenv("APOLLO_PHONE_ENRICHMENT", "ture")
    with pytest.raises(ValueError, match="APOLLO_PHONE_ENRICHMENT"):
        Settings.from_env()


@pytest.mark.parametrize(
    "require_phone,contact,expected",
    [
        (True, Contact("A", "MD", email="a@x.example", email_verified=True), "No phone found"),
        (False, Contact("A", "MD", email="a@x.example", email_verified=True), "Enriched"),
        (False, Contact("A", "MD", email="a@x.example", email_verified=False), "No phone found"),
        (False, Contact("A", "MD", phone="+919840012345", phone_verified=True), "Enriched"),
    ],
)
def test_verified_phone_requirement_is_configurable(require_phone, contact, expected) -> None:
    status = fit.decide_status(fit.FitResult(fit=True), [], [contact], require_verified_phone=require_phone)
    assert status == expected
