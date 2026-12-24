"""Part 1: a row whose name is only the kind of organisation, a place, a list title or the query text is not an
organisation. The gate runs before anything is saved or shown; what it rejects is counted, never listed as a row."""

import pytest

from app.brief import SearchBrief
from app.services import validity

BRIEF = SearchBrief(what="hospitals")
QUERY = "find the hospital data in madurai"


def reason(name: str, **kw) -> str | None:
    return validity.not_an_organisation(name, brief=kw.pop("brief", BRIEF), city=kw.pop("city", "Madurai"), query=QUERY, **kw)


@pytest.mark.parametrize("name", [
    "Hospitals", "hospital", "Hospital Data", "Asia", "Southern Asia", "India", "Tamil Nadu", "madurai", "Madurai, Tamil Nadu",
    "Number of Hospitals", "Email addresses", "Phone numbers", "With Websites", "Top 10 hospitals in Madurai",
    "Best hospitals in Madurai", "List of hospitals in Madurai", "Hospitals in Madurai", "find the hospital data in madurai",
    "Contact us", "Directory", "Hospital directory", "Page 2", "12", "Read more", "Hospitals near me",
    "10 best hospitals in Madurai city", "Madurai Hospitals List", "Hospitals Data", "Compare hospitals",
])
def test_these_names_are_not_organisations(name: str) -> None:
    found = reason(name)
    assert found and found.startswith("not an organisation"), f"{name!r} was accepted"


@pytest.mark.parametrize("name", [
    "Meenakshi Mission Hospital", "Apollo Speciality Hospitals", "Velammal Medical College Hospital", "Vadamalayan Hospitals",
    "Madurai Meenakshi Hospital", "Devadoss Multispeciality Hospital", "A. R. Hospital", "Kaveri Hospital",
    "Tamil Nadu Government Multi Super Speciality Hospital", "Rajaji Government Hospital",
])
def test_real_organisations_pass_even_when_they_contain_the_kind_or_the_place(name: str) -> None:
    assert reason(name) is None, reason(name)


def test_a_name_with_no_site_address_or_place_evidence_is_not_accepted_from_a_list() -> None:
    # "Healthways" on a list page, with nothing but its name: nothing says it is an organisation in this place.
    assert reason("Healthways", listed=True, evidence_text="Healthways") is not None
    assert reason("Healthways", listed=True, evidence_text="Healthways, 45 Anna Nagar Main Road, Madurai 625020") is None
    assert reason("Healthways", listed=True, evidence_text="Healthways", has_site=True) is None


def test_a_published_ranking_entry_needs_no_place_text_because_the_ranking_is_about_the_place() -> None:
    assert reason("Healthways", listed=True, evidence_text="Healthways", ranked=True) is None
    assert reason("Hospitals", listed=True, evidence_text="Hospitals", ranked=True) is not None


def test_the_check_is_for_any_kind_of_organisation_and_any_place() -> None:
    brief = SearchBrief(what="cement producers")
    assert validity.not_an_organisation("Cement Producers", brief=brief, city="Brazil", query="top cement producers in Brazil") is not None
    assert validity.not_an_organisation("Brazil", brief=brief, city="Brazil", query="top cement producers in Brazil") is not None
    assert validity.not_an_organisation("Votorantim Cimentos", brief=brief, city="Brazil", query="top cement producers in Brazil") is None
