"""Part 1: the request is understood correctly. "find the hospital data in madurai" asks for hospitals in Madurai:
"data", "information", "details", "list" and "contacts" are filler, not part of the kind of organisation."""

import pytest

from app import brief, workflow
from app.kit import order_reply


def order_of(text: str) -> dict:
    found = brief.from_message(text)
    assert found is not None, f"{text!r} was not read as a search"
    return found


@pytest.mark.parametrize("text", [
    "find the hospital data in madurai",
    "hospital information in Madurai",
    "list of hospitals in madurai",
    "find hospital details in Madurai",
    "get me the contact list of hospitals in Madurai",
    "find the hospital database in madurai",
    "collect the hospitals contacts in Madurai",
    "give me hospital data and contacts in Madurai",
    "find the hospitals report in Madurai",
])
def test_filler_words_are_not_part_of_the_kind(text: str) -> None:
    order = order_of(text)
    assert order["what"] == "hospitals", text
    assert order["city"] == "Madurai", text
    assert "limit" not in order, "no number was given"


def test_the_title_is_the_kind_and_the_place_without_the_filler() -> None:
    order = order_of("find the hospital data in madurai")
    assert workflow.title_of(order | {"limit": 10}) == "Hospitals in Madurai"
    assert workflow.title_of({"what": "hospitals", "city": "Madurai", "ranking": "top", "limit": 10}) == "Top 10 hospitals in Madurai"


def test_a_mistyped_kind_is_mended_and_the_correction_is_kept_for_the_title() -> None:
    order = order_of("find the hostipal data in Madurai")
    assert order["what"] == "hospitals"
    assert {"typed": "hostipal", "used": "hospitals"} in order["corrected"]


@pytest.mark.parametrize("text, kind", [
    ("find data centres in Pune", "data centres"),
    ("find information technology companies in Pune", "information technology companies"),
    ("find the contact lens shops in Pune", "contact lens shops"),
])
def test_a_kind_that_contains_a_filler_word_keeps_it(text: str, kind: str) -> None:
    assert order_of(text)["what"] == kind


def test_a_request_that_is_only_filler_asks_for_the_kind_instead_of_searching_for_data() -> None:
    found = brief.from_message("find the data in Madurai")
    assert found is None or not found.get("what")


@pytest.mark.parametrize("phrase", [
    "datos de hospitales", "liste des hôpitaux", "hospital தகவல்", "अस्पताल जानकारी", "医院 数据", "Krankenhaus Daten",
])
def test_the_same_filler_in_other_languages_is_known(phrase: str) -> None:
    kept, removed = brief.strip_filler(phrase)
    assert removed, f"no filler word was found in {phrase!r}"
    assert {w.casefold() for w in removed} & set(phrase.casefold().split()), phrase


def test_the_first_line_of_the_reply_restates_the_request_in_plain_words() -> None:
    reply = order_reply({"what": "hospitals", "city": "Madurai", "country": "IN", "region": "Tamil Nadu"})
    text = reply["summary"]
    assert text.startswith("I understand: find 10 hospitals in Madurai, Tamil Nadu, India.")
    assert "Say a number to change it" in text
    assert text.count("default of 10") == 1 and "no number" in text, "the default note appears once, because the default was used"
    assert reply["action"]["args"]["limit"] == 10


def test_the_default_note_is_left_out_when_a_number_was_given_or_already_said() -> None:
    given = order_reply({"what": "hospitals", "city": "Madurai", "limit": 25})["summary"]
    assert given.startswith("I understand: find 25 hospitals in Madurai.") and "default" not in given
    said_before = order_reply({"what": "hospitals", "city": "Madurai"}, note=False)["summary"]
    assert "default" not in said_before and said_before.startswith("I understand: find 10 hospitals in Madurai.")
