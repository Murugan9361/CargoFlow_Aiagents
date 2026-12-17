"""Duplicate detection by name, domain, phone and GST number, and across research runs."""
import pytest
from conftest import make_settings, new_run
from sqlalchemy import select

from app import models as m
from app.adapters import Contact, Enrichment, RawCompany, ResearchAdapter
from app.services import fit, pipeline
from app.services.dedupe import DedupeIndex

C = "Chennai"
GST_A, GST_B = "33AAAAA1111A1Z1", "33BBBBB2222B1Z2"


def match(known: tuple, new: tuple):
    """Each tuple is (name, city, domain, gst, phone)."""
    index = DedupeIndex()
    index.add(1, *known)
    found = index.find(*new)
    return found and found.matched_on


def named(name: str, city: str = C) -> tuple:
    return (name, city, None, None, None)


@pytest.mark.parametrize(
    "a,b",
    [
        ("Kaveri Freight Pvt Ltd", "KAVERI FREIGHT PRIVATE LIMITED"),
        ("Kaveri Freight Forwarders", "Kaveri Freight Forwardrs"),
        ("Sea & Land Logistics", "Sea and Land Logistics"),
        ("A B C Logistics", "ABC Logistics"),
        ("SKS Shipping Services", "S.K.S. Shipping Services"),
        ("Balaji Freight Forwarders 2", "Balaji Freight Forwarders-2"),
        ("முருகன் சரக்கு போக்குவரத்து", "முருகன்,  சரக்கு போக்குவரத்து."),
    ],
)
def test_names_of_the_same_company_match(a: str, b: str) -> None:
    assert match(named(a), named(b)) == "company_name"


@pytest.mark.parametrize(
    "a,b",
    [
        ("SKS Shipping Services", "SKM Shipping Services"),
        ("Balaji Freight Forwarders 1", "Balaji Freight Forwarders 2"),
        ("Balaji Freight Forwarders", "Balaji Freight Forwarders 2"),
        ("Chennai Container Terminal 2024", "Chennai Container Terminal 2025"),
        ("முருகன் சரக்கு போக்குவரத்து", "காவேரி கப்பல் சேவை"),
    ],
)
def test_names_of_different_companies_do_not_match(a: str, b: str) -> None:
    assert match(named(a), named(b)) is None


def test_same_name_in_another_city_does_not_match() -> None:
    assert match(named("Kaveri Freight"), named("Kaveri Freight", "Mumbai")) is None


@pytest.mark.parametrize("domain", ["kaveri.example", "www.kaveri.example", "HTTPS://WWW.Kaveri.Example/contact"])
def test_same_domain_matches(domain: str) -> None:
    assert match(("Alpha", C, "kaveri.example", None, None), ("Zenith", "Mumbai", domain, None, None)) == "domain"


def test_different_domains_do_not_match() -> None:
    assert match(("Alpha", C, "kaveri.example", None, None), ("Zenith", C, "vaigai.example", None, None)) is None


@pytest.mark.parametrize("gst", [GST_A, GST_A.lower(), "33 AAAAA 1111 A1Z1", "33-AAAAA1111A-1Z1"])
def test_same_gst_matches(gst: str) -> None:
    assert match(("Alpha", C, None, GST_A, None), ("Zenith", "Mumbai", None, gst, None)) == "gst_number"


def test_different_gst_does_not_match() -> None:
    assert match(("Alpha", C, None, GST_A, None), ("Zenith", C, None, GST_B, None)) is None


@pytest.mark.parametrize(
    "phone", ["+91 98400 12345", "919840012345", "098400-12345", "9840012345", "0091 98400 12345", "00919840012345"]
)
def test_same_phone_matches_in_any_common_format(phone: str) -> None:
    assert match(("Alpha", C, None, None, "+91 98400 12345"), ("Zenith", "Mumbai", None, None, phone)) == "phone"


def test_different_phones_do_not_match() -> None:
    assert match(("Alpha", C, None, None, "9840012345"), ("Zenith", C, None, None, "9840054321")) is None


def test_a_shared_phone_does_not_merge_companies_with_different_gst_numbers() -> None:
    assert match(("Alpha", C, None, GST_A, "9840012345"), ("Zenith", C, None, GST_B, "9840012345")) is None


@pytest.mark.parametrize("known_gst,new_gst", [(None, None), (GST_A, None), (None, GST_B)])
def test_a_shared_phone_still_matches_when_gst_numbers_do_not_conflict(known_gst, new_gst) -> None:
    assert match(("Alpha", C, None, known_gst, "9840012345"), ("Zenith", C, None, new_gst, "9840012345")) == "phone"


def test_a_conflicting_company_does_not_hide_a_later_one_on_the_same_phone() -> None:
    index = DedupeIndex()
    index.add(1, "Alpha", C, None, GST_A, "9840012345")
    index.add(2, "Zenith", C, None, GST_B, "9840012345")
    found = index.find("Omega", C, None, None, "9840012345")
    assert found is not None and found.company_id == 1


# --- across separate research runs, through the real pipeline and database ---


class Finds(ResearchAdapter):
    name = "apollo"
    is_mock = True

    def __init__(self, raw: RawCompany) -> None:
        self.raw = raw

    async def healthcheck(self) -> bool:
        return True

    async def search(self, icp, city):
        return [self.raw] if city == C else []

    async def enrich(self, company):
        return Enrichment(city=C, staff_size=40, business_type="Forwarder")

    async def find_contacts(self, company):
        return [Contact("Arun", "MD", phone="+919800000000", phone_verified=True)]


@pytest.fixture
def run_finding(engine, session, redis, prefix, icp):
    async def go(raw: RawCompany, mode: str = "mock") -> None:
        run_id = new_run(session)
        session.get_one(m.ResearchRun, run_id).adapter_mode = mode
        session.commit()
        await pipeline.execute_run(
            engine, run_id, make_settings(), icp, redis, fit.RuleBasedMockLLM(icp), adapters=[Finds(raw)], prefix=prefix
        )
        session.expire_all()
        assert session.get_one(m.ResearchRun, run_id).status == "completed"

    return go


@pytest.mark.parametrize(
    "first,second,matched_on",
    [
        ({"name": "Alpha", "domain": "kaveri.example"}, {"name": "Zenith", "domain": "www.kaveri.example"}, "domain"),
        ({"name": "Alpha", "gst_number": GST_A}, {"name": "Zenith", "gst_number": GST_A.lower()}, "gst_number"),
        ({"name": "Alpha", "phone": "+91 98400 12345"}, {"name": "Zenith", "phone": "098400-12345"}, "phone"),
        ({"name": "Kaveri Freight Pvt Ltd"}, {"name": "Kaveri Freight Private Limited"}, "company_name"),
    ],
    ids=["domain", "gst", "phone", "name"],
)
async def test_a_company_found_again_in_a_later_run_is_a_duplicate(run_finding, session, first, second, matched_on) -> None:
    await run_finding(RawCompany("run1", city=C, **first))
    await run_finding(RawCompany("run2", city=C, **second))
    original, repeat = session.scalars(select(m.CompanyFound).order_by(m.CompanyFound.id)).all()
    found = session.scalars(select(m.DuplicateMatch)).one()
    assert (found.company_id, found.matched_company_id, found.matched_on) == (repeat.id, original.id, matched_on)
    statuses = session.scalars(select(m.ResearchResult.status).order_by(m.ResearchResult.company_id)).all()
    assert statuses == ["Enriched", "Duplicate"]


@pytest.mark.parametrize("earlier,later", [("mock", "live"), ("live", "mock")])
async def test_mock_and_live_companies_are_never_compared(run_finding, session, earlier, later) -> None:
    await run_finding(RawCompany("one", "Kaveri Freight", city=C, domain="kaveri.example"), mode=earlier)
    await run_finding(RawCompany("two", "Kaveri Freight", city=C, domain="kaveri.example"), mode=later)
    assert session.scalars(select(m.DuplicateMatch)).all() == []
