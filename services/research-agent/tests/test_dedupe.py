import pytest

from app.services.dedupe import DedupeIndex, normalize_name, normalize_phone


@pytest.fixture
def index() -> DedupeIndex:
    index = DedupeIndex()
    index.add(1, "BlueWave Logistics Pvt Ltd", "Chennai", "bluewave.example", "33ABCDE1234F1Z5", "+91 98400 12345")
    index.add(2, "முருகன் சரக்கு போக்குவரத்து", "Tuticorin", None, None, None)
    return index


@pytest.mark.parametrize(
    "name,city,domain,gst,phone,matched_on",
    [
        ("Other", "Mumbai", "https://www.BlueWave.example/about", None, None, "domain"),
        ("Other", "Mumbai", None, "33abcde1234f1z5", None, "gst_number"),
        ("Other", "Mumbai", None, None, "098400-12345", "phone"),
        ("Bluewave Logistics Private Limited", "Chennai", None, None, None, "company_name"),
        ("BlueWave Logistcs", "Chennai", None, None, None, "company_name"),
    ],
)
def test_matches(index, name, city, domain, gst, phone, matched_on) -> None:
    match = index.find(name, city, domain, gst, phone)
    assert match is not None and (match.company_id, match.matched_on) == (1, matched_on)


def test_tamil_name_matches(index: DedupeIndex) -> None:
    match = index.find("முருகன்  சரக்கு போக்குவரத்து.", "Tuticorin", None, None, None)
    assert match is not None and match.company_id == 2


def test_different_tamil_name_does_not_match(index: DedupeIndex) -> None:
    assert index.find("காவேரி கப்பல் சேவை", "Tuticorin", None, None, None) is None


def test_same_name_in_another_city_is_not_a_duplicate(index: DedupeIndex) -> None:
    assert index.find("BlueWave Logistics", "Mumbai", None, None, None) is None


def test_same_name_with_a_different_gst_is_not_a_duplicate(index: DedupeIndex) -> None:
    assert index.find("BlueWave Logistics", "Chennai", None, "27ZZZZZ9999Z9Z9", None) is None


def test_missing_values_never_match_each_other() -> None:
    index = DedupeIndex()
    index.add(1, "Alpha Couriers", "Chennai", None, None, None)
    assert index.find("Zenith Clearing", "Chennai", None, None, None) is None


def test_normalisation() -> None:
    assert normalize_phone("+91 98400-12345") == normalize_phone("09840012345") == "9840012345"
    assert normalize_name("Coastal Cargo (India) Pvt. Ltd.") == "coastal cargo"
