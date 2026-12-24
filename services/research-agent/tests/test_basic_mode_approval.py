"""Verified means approvable, decided by code alone: the organisation's own website shows its name (or address or
place) and a public email or phone with its evidence. A model is never needed. Every count shown anywhere comes from
one place, and "ready" can never exceed "verified".

Fake websites, a fake search engine and a fake model live here, in tests only.
"""
import pytest
from sqlalchemy import select
from test_general_search import FILLER, general_run, org  # noqa: F401
from test_original_data import LAGOS, OFFICE, FakeContactModel, place
from test_web_pipeline import FakeSearch, FakeWeb, run_web  # noqa: F401
from web_helpers import no_network  # noqa: F401

from app import models as m
from app import workflow
from app.adapters.geocode import Place
from app.brief import SearchBrief, from_message, requirements_in, tidy_place
from app import places
from app.services import confidence, contacts, gate, gate_text, location, progress

QUIET = ("Our team answers every enquiry on the same working day and has served families for many years. "
         "Visitors are welcome from Monday to Saturday. Ask at the front desk for any department.")


def hospital(domain="kaverihospital.in", name="Kaveri Hospital", **kw):
    return org(domain, name, "We are a multispeciality hospital.", **kw)


# ---- the request: "With Contact" is a filter, "Tamilnadu" is Tamil Nadu ------------------------------------------


@pytest.mark.parametrize(
    "text,place",
    [
        ("Hospitals in Tamilnadu With Contact", "Tamilnadu"),
        ("hospitals in tamil nadu with contact", "Tamil Nadu"),
        ("find hospitals in Tamilnadu with contact details", "Tamilnadu"),
        ("hospitals in Tamilnadu with email or phone", "Tamilnadu"),
    ],
)
def test_with_contact_is_a_filter_and_never_part_of_the_place_or_the_title(text, place) -> None:
    order = from_message(text)
    assert order["what"] == "hospitals" and order["city"] == place
    assert order["require"] == ["contact"]  # require_contact: keep only rows that have an email or a phone
    assert workflow.title_of(order) == f"Hospitals in {place}"  # no filter words in the title


def test_a_model_that_puts_the_filter_into_the_place_is_corrected_in_code() -> None:
    assert tidy_place("Tamilnadu With Contact") == ("Tamilnadu", ["contact"])
    assert tidy_place("Madurai") == ("Madurai", [])
    assert tidy_place("Withernsea") == ("Withernsea", [])


def test_the_owners_spelling_is_matched_whatever_the_spacing() -> None:
    # No list of places is kept: "Tamilnadu" and "Tamil Nadu" are the same place because the letters are the same.
    assert location._has("Office: 12 Anna Salai, Chennai, Tamil Nadu 600002", "Tamilnadu")
    assert location._has("Office: 12 Anna Salai, Chennai, Tamilnadu 600002", "Tamil Nadu")
    assert not location._has("Office: 12 Anna Salai, Chennai, Tamil Nadua 600002", "Tamilnadu")


async def test_the_geocoder_gives_the_canonical_spelling_when_one_is_set() -> None:
    class Geocoder:  # a fake place lookup in tests only
        async def lookup(self, name, country, language):
            return [Place(name="Tamil Nadu", label="Tamil Nadu, India", country="IN", region="Tamil Nadu", locality=None,
                          lat=11.1, lon=78.6, importance=0.7, kind="state")]

    done = await places.settle({"what": "hospitals", "city": "Tamilnadu"}, Geocoder())
    assert done["order"]["city"] == "Tamil Nadu" and done["order"]["country"] == "IN"
    other = await places.settle({"what": "hospitals", "city": "Madurai"}, Geocoder())
    assert other["order"]["city"] == "Madurai"  # a different name is never replaced


def test_the_filter_is_shown_as_a_tag_not_in_the_title(session) -> None:
    run = m.ResearchRun(trigger="chat", adapter_mode="web", query={"what": "hospitals", "city": "Tamil Nadu", "require": ["contact"]})
    session.add(run)
    session.commit()
    query = progress.query_of(run)
    assert query["title"] == "Hospitals in Tamil Nadu" and query["require"] == ["contact"]


def test_other_requirements_still_read_and_contact_is_one_more() -> None:
    assert requirements_in("find hotels in Pune with phone numbers and website") == ["website", "phone"]
    assert requirements_in("hospitals in Pune with contact") == ["contact"]
    assert requirements_in("hospitals in Pune with email") == ["email"]
    assert SearchBrief(what="hospitals", require=["contact"]).require == ["contact"]


def test_a_place_that_merely_contains_the_word_with_is_left_alone() -> None:
    assert from_message("find hotels in Withernsea")["city"] == "Withernsea"


# ---- the approval rule needs no model ---------------------------------------------------------------------------


def evidence(**fields) -> dict:
    """The stored evidence of one organisation, each field as the pipeline writes it."""
    def one(value, status="verified", source_type="primary"):
        if not value:
            return {"status": "not_found", "value": None, "source_url": None}
        return {"status": status, "value": value, "source_url": "https://x.in/contact", "source_type": source_type}

    base = {"company_name": one("Kaveri Hospital"), "location": one(None), "address": one(None),
            "email": one(None), "phone": one("+91 44 2345 6789"), "website": one("https://x.in/")}
    return {"searched_city": "Tamil Nadu", "fields": base | fields}


def test_name_and_phone_on_its_own_site_are_enough_even_when_the_searched_place_is_not_shown() -> None:
    assert confidence.approvable(evidence()) is None


@pytest.mark.parametrize("shown", ["address", "location"])
def test_its_address_or_place_confirms_the_site_when_the_name_is_not_read(shown) -> None:
    ev = evidence(company_name={"status": "unverified", "value": "Kaveri", "source_url": "https://x.in/"},
                  **{shown: {"status": "verified", "value": "12 Anna Salai, Chennai", "source_url": "https://x.in/", "source_type": "primary"}})
    assert confidence.approvable(ev) is None


def test_a_contact_with_no_name_address_or_place_match_is_not_verified_and_says_why() -> None:
    ev = evidence(company_name={"status": "unverified", "value": None, "source_url": None})
    assert "name, address or place" in confidence.approvable(ev)


def test_a_contact_known_only_from_a_directory_stays_unconfirmed() -> None:
    listed = {"status": "unverified", "value": "info@kaveri.in", "source_url": "https://dir.in/x", "source_type": "secondary"}
    ev = evidence(email=listed, phone={"status": "not_found", "value": None, "source_url": None})
    assert "secondary source" in confidence.approvable(ev)


def test_nothing_on_the_site_means_nothing_to_approve() -> None:
    ev = evidence(phone={"status": "not_found", "value": None, "source_url": None})
    assert confidence.approvable(ev) == "No email or phone was found on its official website."


async def test_a_site_with_its_name_and_a_phone_is_verified_in_basic_mode(general_run, session) -> None:
    run = await general_run(SearchBrief(what="hospitals"), FakeWeb(hospital()), FakeSearch(["https://kaverihospital.in/"]), city="Tamil Nadu")
    (row,) = gate.numbered(session, run.id)
    assert row["approvable"] and row["blocker"] is None
    assert run.flow_state == gate.AWAITING and "None of the organisations" not in (run.flow_note or "")
    company = session.get(m.CompanyFound, row["id"])
    assert company.extra["checked_by"] == "code"  # no model was used: the row says so
    assert progress.rows(session, run)[0]["checked_by"] == "code"


def written_but_unread(domain, name):
    """A page that shows an email in its text, and a code reader that (in this test) cannot read it: only a model's copy,
    checked against the page text by code, can bring it in."""
    return place(domain, name, "We are a teaching hospital.", "4 Creek Road, Lagos 101233, Nigeria.",
                 extra=f"Enquiries desk: frontdesk@{domain}")


async def test_the_model_may_improve_extraction_but_the_rule_and_the_outcome_are_the_same(run_web, session, monkeypatch) -> None:
    monkeypatch.setattr(contacts, "collect", lambda *args, **kw: ([], []))  # the code reader finds nothing in this test
    plain = await run_web(FakeSearch(["https://delta-hospital.ng/"]), FakeWeb(written_but_unread("delta-hospital.ng", "Delta Hospital")),
                          city="Lagos", brief=LAGOS)
    (row,) = gate.numbered(session, plain.id)
    assert not row["approvable"] and "no email or phone" in row["blocker"].lower()  # basic mode: nothing is invented
    model = FakeContactModel(**{"sigma-hospital.ng": {"emails": ["frontdesk@sigma-hospital.ng", "ceo@elsewhere.com"], "phones": []}})
    with_model = await run_web(FakeSearch(["https://sigma-hospital.ng/"]), FakeWeb(written_but_unread("sigma-hospital.ng", "Sigma Hospital")),
                               city="Lagos", brief=LAGOS, contact_model=model)
    (row,) = gate.numbered(session, with_model.id)
    company = session.get(m.CompanyFound, row["id"])
    assert row["approvable"] and company.extra["checked_by"] == "code and model"  # the same rule, one more way to read the page
    assert company.extra["fields"]["email"]["value"] == "frontdesk@sigma-hospital.ng"  # a value the page does not show is dropped


async def test_a_site_with_a_visible_contact_is_verified_with_or_without_a_model(run_web, session) -> None:
    for domain, name, phone, model in (("kaveri-hospital.ng", "Kaveri Hospital", "+234 803 123 4567", None),
                                       ("eko-hospital.ng", "Eko Hospital", "+234 803 765 4321", FakeContactModel())):
        site = place(domain, name, "We are a multispeciality hospital.", OFFICE, phone=phone, email=f"info@{domain}")
        run = await run_web(FakeSearch([f"https://{domain}/"]), FakeWeb(site), city="Lagos", brief=LAGOS, contact_model=model)
        (row,) = gate.numbered(session, run.id)
        assert row["approvable"] and session.get(m.CompanyFound, row["id"]).extra["checked_by"] == "code"


async def test_without_a_contact_the_row_is_saved_unverified_with_its_reason(general_run, session) -> None:
    silent = org("palarhospital.in", "Palar Hospital", "We are a hospital.", office="", body=QUIET)
    run = await general_run(SearchBrief(what="hospitals"), FakeWeb(silent), FakeSearch(["https://palarhospital.in/"]), city="Chennai")
    (row,) = gate.numbered(session, run.id)
    assert not row["approvable"] and row["blocker"] == "There is no email or phone for this organisation, so it cannot be approved or sent."
    assert run.flow_state == gate.NOTHING


async def test_with_the_contact_filter_a_site_without_one_is_left_out_and_says_so(general_run, session) -> None:
    silent = org("palarhospital.in", "Palar Hospital", "We are a hospital.", office="", body=QUIET)
    search = FakeSearch(["https://kaverihospital.in/", "https://palarhospital.in/"])
    run = await general_run(SearchBrief(what="hospitals", require=["contact"]), FakeWeb(hospital(), silent), search, city="Tamil Nadu")
    assert [r["name"] for r in gate.numbered(session, run.id)] == ["Kaveri Hospital"]
    reasons = session.scalars(select(m.ResearchCandidate.drop_reason).where(m.ResearchCandidate.status == "dropped")).all()
    assert any("email or phone" in (r or "") and "asked for" in r for r in reasons)


# ---- one query behind every count ---------------------------------------------------------------------------------


async def test_every_count_comes_from_the_same_rows(general_run, session) -> None:
    silent = org("palarhospital.in", "Palar Hospital", "We are a hospital.", office="", body=QUIET)
    search = FakeSearch(["https://kaverihospital.in/", "https://palarhospital.in/"])
    run = await general_run(SearchBrief(what="hospitals"), FakeWeb(hospital(), silent), search, city="Chennai")
    snap = progress.snapshot(session, run)
    tally = gate.tally(session, run.id)
    assert tally["saved"] == 2 and tally["verified"] == 1 and tally["ready"] == 1 and tally["sent"] == 0
    assert snap["counts"]["verified"] == tally["verified"] == snap["gate"]["ready"] == snap["funnel"]["ready"]
    review = next(s for s in snap["stages"] if s["key"] == "review")
    assert review["counts"]["ready"] == tally["ready"] and review["counts"]["saved"] == tally["saved"]
    verify = next(s for s in snap["stages"] if s["key"] == "verify")
    assert verify["counts"]["verified"] == tally["verified"] and verify["counts"]["with_contact"] == 1
    assert snap["rows"] and sum(1 for r in snap["rows"] if r["verified"]) == tally["verified"]
    gate.assert_consistent(tally)


def test_ready_can_never_exceed_verified_and_100_ready_with_0_verified_is_impossible() -> None:
    for bad in ({"saved": 100, "verified": 0, "ready": 100, "sent": 0}, {"saved": 5, "verified": 3, "ready": 4, "sent": 0},
                {"saved": 2, "verified": 3, "ready": 3, "sent": 0}):
        with pytest.raises(gate.CountsInconsistent):
            gate.assert_consistent(bad)
    gate.assert_consistent({"saved": 100, "verified": 29, "ready": 29, "sent": 0})
    gate.assert_consistent({"saved": 100, "verified": 29, "ready": 21, "sent": 8})


async def test_a_run_whose_counts_disagree_fails_loudly(general_run, session, monkeypatch) -> None:
    real = gate.tally
    monkeypatch.setattr(gate, "tally", lambda s, rid: real(s, rid) | {"ready": 99})
    with pytest.raises(gate.CountsInconsistent):
        await general_run(SearchBrief(what="hospitals"), FakeWeb(hospital()), FakeSearch(["https://kaverihospital.in/"]), city="Chennai")


# ---- what is said about the numbers -------------------------------------------------------------------------------


def test_the_sentence_uses_the_real_numbers() -> None:
    assert gate_text.contact_line(checked=148, with_contact=29, verified=29, not_checked=287) == (
        "29 of 148 checked sites have a public email or phone and can be approved. 119 have none. 287 were not checked.")
    assert gate_text.contact_line(checked=10, with_contact=4, verified=3, not_checked=0).startswith(
        "4 of 10 checked sites have a public email or phone. 3 can be approved and 1 cannot")


def test_none_has_a_contact_is_said_only_when_the_count_is_truly_zero() -> None:
    zero = gate_text.contact_line(checked=148, with_contact=0, verified=0, not_checked=287)
    assert zero.startswith("None of the 148 checked sites has a public email or phone, so none can be approved.")
    for n in (1, 29):
        assert "None of" not in gate_text.contact_line(checked=148, with_contact=n, verified=n, not_checked=0)


async def test_a_run_with_a_contact_never_says_none_has_one(general_run, session) -> None:
    run = await general_run(SearchBrief(what="hospitals"), FakeWeb(hospital()), FakeSearch(["https://kaverihospital.in/"]), city="Tamil Nadu")
    snap = progress.snapshot(session, run)
    texts = [run.flow_note or "", progress.summary(run, snap["counts"], snap["gate"]), snap["gate"]["note"] or ""]
    assert not any("none has a public email" in t.lower() or "None of the organisations" in t for t in texts)
    assert "can be approved" in progress.summary(run, snap["counts"], snap["gate"])
