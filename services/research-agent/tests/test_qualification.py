"""A lead qualifies with a verified phone number or a verified business email."""
import pytest
from conftest import make_settings, new_run
from sqlalchemy import select

from app import models as m
from app.adapters import Contact, Enrichment, RawCompany, ResearchAdapter
from app.adapters.mock import MockApolloAdapter
from app.config import Settings
from app.services import fit, pipeline


def status_for(*contacts: Contact) -> str:
    return fit.decide_status(fit.FitResult(fit=True), [], list(contacts), require_verified_phone=False)


def email(address: str, verified: bool = True) -> Contact:
    return Contact("A", "MD", email=address, email_verified=verified)


def test_a_verified_phone_is_not_required_by_default(monkeypatch) -> None:
    monkeypatch.delenv("RESEARCH_REQUIRE_VERIFIED_PHONE", raising=False)
    assert Settings.from_env().require_verified_phone is False
    assert make_settings().require_verified_phone is False


def test_the_phone_requirement_can_be_switched_back_on(monkeypatch) -> None:
    monkeypatch.setenv("RESEARCH_REQUIRE_VERIFIED_PHONE", "true")
    assert Settings.from_env().require_verified_phone is True


def test_verified_business_email_alone_qualifies() -> None:
    assert status_for(email("arun@kaverifreight.in")) == "Enriched"


def test_verified_phone_alone_qualifies() -> None:
    assert status_for(Contact("A", "MD", phone="+919840012345", phone_verified=True)) == "Enriched"


def test_verified_phone_qualifies_even_with_a_personal_email() -> None:
    contact = Contact("A", "MD", phone="+919840012345", email="a@gmail.com", phone_verified=True, email_verified=True)
    assert status_for(contact) == "Enriched"


@pytest.mark.parametrize(
    "address",
    ["a@gmail.com", "a@GMail.com", "a@googlemail.com", "a@yahoo.com", "a@yahoo.co.in", "a@hotmail.com",
     "a@outlook.com", "a@live.com", "a@icloud.com", "a@rediffmail.com", "a@protonmail.com"],
)
def test_verified_personal_email_does_not_qualify(address: str) -> None:
    assert status_for(email(address)) == "No phone found"


@pytest.mark.parametrize("address", ["", "not-an-email", "a@"])
def test_a_malformed_email_does_not_qualify(address: str) -> None:
    assert status_for(email(address)) == "No phone found"


def test_unverified_business_email_does_not_qualify() -> None:
    assert status_for(email("arun@kaverifreight.in", verified=False)) == "No phone found"


def test_unverified_phone_does_not_qualify() -> None:
    assert status_for(Contact("A", "MD", phone="+919840012345")) == "No phone found"


def test_one_qualifying_contact_is_enough() -> None:
    assert status_for(email("a@gmail.com"), email("arun@kaverifreight.in")) == "Enriched"


class EmailOnly(ResearchAdapter):
    name = "apollo"
    is_mock = True

    async def healthcheck(self) -> bool:
        return True

    async def search(self, icp, city):
        return [RawCompany("e-1", "Kaveri Freight", city=city, domain="kaveri.example")] if city == "Chennai" else []

    async def enrich(self, company):
        return Enrichment(city="Chennai", staff_size=40, business_type="Forwarder")

    async def find_contacts(self, company):
        return [Contact("Arun", "MD", email="arun@kaveri.example", email_verified=True)]


async def test_an_email_only_lead_is_saved_as_enriched_and_published(engine, session, redis, prefix, icp) -> None:
    run_id = new_run(session)
    await pipeline.execute_run(
        engine, run_id, make_settings(), icp, redis, fit.RuleBasedMockLLM(icp), adapters=[EmailOnly()], prefix=prefix
    )
    session.expire_all()
    result = session.scalars(select(m.ResearchResult)).one()
    assert result.status == "Enriched"
    assert result.published_at is not None


async def test_mock_data_covers_both_email_only_and_no_usable_contact_details(icp) -> None:
    adapter = MockApolloAdapter(1)
    seen = set()
    for raw in await adapter.search(icp, "Chennai"):
        for c in await adapter.find_contacts(raw):
            seen.add((c.phone_verified, c.email_verified))
    assert {(True, True), (False, True), (False, False)} <= seen
