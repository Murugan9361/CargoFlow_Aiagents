"""Any place, any kind of organisation, any number: nothing in the code limits where a search may run.

No network: the search engine, the websites, the geocoder and the model in these tests are fakes that live in /tests.
"""
import re
from pathlib import Path

import pytest

from app import geo
from app.brief import SearchBrief, from_conversation, from_message
from app.kit import order_reply

ROOT = Path(__file__).resolve().parents[3]
AGENT = ROOT / "services" / "research-agent"


# --- 1. no allow-list anywhere -------------------------------------------------------------------------------

def _runtime_files() -> list[Path]:
    """Everything that runs or is shown: the service's code, data and prompts, its page, and the settings files."""
    found = [p for p in (AGENT / "app").rglob("*") if p.suffix in (".py", ".json", ".md", ".txt")]
    found += [p for p in (AGENT / "prompts").rglob("*") if p.is_file()]
    page = ROOT / "frontend" / "src"
    found += [p for p in (page / "research").rglob("*") if p.suffix in (".ts", ".tsx") and ".test." not in p.name]
    found += [page / "pages" / "Research.tsx", page / "api" / "research.ts"]
    found += [ROOT / "infra" / "docker-compose.yml", ROOT / "infra" / ".env.example", AGENT / ".env.example",
              AGENT / "Dockerfile", AGENT / "requirements.txt"]
    env = ROOT / "infra" / ".env"
    return [p for p in [*found, env] if p.is_file() and "__pycache__" not in p.parts]


# Words that would mean a search is tied to one place or one industry.
FORBIDDEN = [
    r"Real search is currently limited", r"is not a supported city", r"Choose a city to search",
    r"allowed_cities", r"ALLOWED_CITIES", r"allowed_countries", r"ALLOWED_COUNTRIES", r"SUPPORTED_CITIES",
    r"supported_cities", r"Literal\[\"IN\"\]", r"\bIndian city\b", r"India only", r"\bcities\.json\b",
    r"city_pins", r"nearby_areas", r"icp\.json", r"\bTARGET_TYPES\b", r"\bLOGISTICS_WORDS\b", r"BusinessType\s*=",
    r"useSearchCities", r"\bCITIES\b", r"_is_indian", r"NOT_COMPANY_SITES",
]
# A sample of place names from five continents. None may be written into code, a prompt or the page: the place
# always comes from the owner's own message.
PLACES = [
    "Chennai", "Mumbai", "Delhi", "Bengaluru", "Bangalore", "Hyderabad", "Kolkata", "Coimbatore", "Pune", "Tiruppur",
    "Adyar", "Guindy", "Madurai", "Tuticorin", "Nhava Sheva", "Lagos", "Nairobi", "Berlin", "London", "Paris",
    "New York", "Tokyo", "Dubai", "Singapore", "Sao Paulo", "São Paulo", "Toronto", "Sydney", "Springfield",
]
# The country a law belongs to is named in the compliance notes, and the clock shows the owner's own time zone.
MAY_NAME_A_COUNTRY = {"compliance.json", "clock.py"}


def test_no_place_or_industry_allow_list_is_left_anywhere() -> None:
    files = _runtime_files()
    assert len(files) > 40, "the scan did not find the service's files"
    problems = []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="ignore")
        name = path.relative_to(ROOT).as_posix()
        for pattern in FORBIDDEN:
            if re.search(pattern, text):
                problems.append(f"{name}: {pattern}")
        for place in PLACES:
            if re.search(rf"(?<![\w-]){re.escape(place)}(?![\w-])", text):
                problems.append(f"{name}: names the place {place!r}")
        if path.name not in MAY_NAME_A_COUNTRY and re.search(r"\bIndia(?:n)?\b", text):
            problems.append(f"{name}: names India")
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("name", ["cities.py", "cities.json", "city_pins.json", "nearby_areas.json", "icp.json",
                                  "services/nearby.py", "adapters/web/extract.py"])
def test_the_files_that_held_the_lists_are_gone(name) -> None:
    assert not (AGENT / "app" / name).exists()


def test_the_settings_have_no_place_limit() -> None:
    from app.config import WebSettings

    web = WebSettings.from_env()
    assert not any("cit" in f or "countr" in f for f in web.__dataclass_fields__ if f.startswith("allowed"))
    assert web.default_count == 10 and web.max_per_run == 200 and web.batch_size == 25
    assert web.blocked_countries == ()  # the only country setting: where leads may NOT be sent, empty by default


# --- 2. numbers and "top" ------------------------------------------------------------------------------------

def test_the_request_from_the_screenshot_is_read_in_full() -> None:
    order = from_message("find the topest 100 hospital in india")
    assert order == {"what": "hospitals", "city": "India", "country": "IN", "limit": 100, "ranking": "top"}


@pytest.mark.parametrize(
    "text,limit",
    [
        ("find top 100 hospitals in Kenya", 100),
        ("find a hundred hospitals in Kenya", 100),
        ("find one hundred and fifty schools in Peru", 150),
        ("find two hundred hotels in Spain", 200),
        ("find fifty dentists in Lagos", 50),
        ("find 50 to 100 hospitals in Kenya", 100),
        ("find between 50 and 100 hospitals in Kenya", 100),
        ("find 50-100 hospitals in Kenya", 100),
        ("find 1,000 hospitals in Kenya", 1000),
        ("find 2k suppliers in Vietnam", 2000),
        ("find a dozen bakeries in Lyon", 12),
        ("100 hospitals in Kenya", 100),
        ("top 100 hospitals in Kenya", 100),
        ("find hospitals in Kenya, limit 75", 75),
    ],
)
def test_any_way_of_writing_a_number_is_read(text, limit) -> None:
    assert from_message(text)["limit"] == limit


def test_a_range_keeps_both_ends() -> None:
    order = from_message("find 50 to 100 hospitals in Kenya")
    assert order["limit"] == 100 and order["at_least"] == 50


@pytest.mark.parametrize("text", ["find as many hospitals as possible in Kenya", "find all the hospitals in Kenya",
                                  "find every hospital in Kenya", "list as many dentists as you can in Lagos"])
def test_as_many_as_possible_asks_for_the_most_a_run_may_hold(text) -> None:
    order = from_message(text)
    assert order["as_many"] is True and "limit" not in order
    reply = order_reply(order)
    assert reply["action"]["args"]["limit"] == 200 and "200" in reply["summary"]


@pytest.mark.parametrize(
    "text,what,ranking",
    [
        ("find the topest 100 hospital in india", "hospitals", "top"),
        ("find the toppest 20 colleges in Ghana", "colleges", "top"),
        ("find top-rated hotels in Bali", "hotels", "top"),
        ("find the best 5 software companies in Poland", "software companies", "best"),
        ("find the largest cement producers in Brazil", "cement producers", "largest"),
        ("find the bigest banks in Egypt", "banks", "largest"),
        ("find leading law firms in Canada", "law firms", "leading"),
        ("leading universities in Chile", "universities", "leading"),
    ],
)
def test_ranking_words_are_read_even_when_misspelt(text, what, ranking) -> None:
    order = from_message(text)
    assert (order["what"], order["ranking"]) == (what, ranking)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("fnd 30 hospitl in inda", {"what": "hospitals", "city": "India", "country": "IN", "limit": 30}),
        ("serach for 20 univercities in germny", {"what": "universities", "city": "Germany", "country": "DE", "limit": 20}),
        ("fidn 15 restarants in Lisbon", {"what": "restaurants", "city": "Lisbon", "limit": 15}),
        ("lst 40 colege in Accra", {"what": "colleges", "city": "Accra", "limit": 40}),
    ],
)
def test_typos_do_not_lose_the_request(text, expected) -> None:
    got = from_message(text)
    got.pop("corrected", None)  # which words were mended is checked in test_model_failures
    assert got == expected


def test_a_given_number_is_never_replaced_by_the_default() -> None:
    reply = order_reply(from_message("find the topest 100 hospital in india"))
    assert reply["action"]["args"]["limit"] == 100
    assert "default" not in reply["summary"] and "100" in reply["summary"] and " 10 " not in reply["summary"]


def test_the_default_is_used_only_when_no_number_is_given_and_said_once() -> None:
    reply = order_reply(from_message("find hospitals in Kenya"))
    assert reply["action"]["args"]["limit"] == 10 and "default of 10" in reply["summary"]
    again = order_reply(from_message("find hotels in Kenya"), note=False)
    assert again["action"]["args"]["limit"] == 10 and "default" not in again["summary"]


def test_more_than_one_run_may_hold_is_said_and_a_follow_up_is_offered() -> None:
    reply = order_reply(from_message("find 500 hospitals in Kenya"))
    args = reply["action"]["args"]
    assert args["limit"] == 200 and args["asked"] == 500
    assert "500" in reply["summary"] and "200" in reply["summary"] and "follow-up" in reply["summary"]


# --- 3. any place -------------------------------------------------------------------------------------------

@pytest.mark.parametrize(
    "text,expected",
    [
        ("find hospitals in Coimbatore", {"what": "hospitals", "city": "Coimbatore"}),
        ("find hospitals in Lagos", {"what": "hospitals", "city": "Lagos"}),
        ("find universities in Berlin", {"what": "universities", "city": "Berlin"}),
        ("find hospitals in Sao Paulo", {"what": "hospitals", "city": "Sao Paulo"}),
        ("find hospitals in São Paulo", {"what": "hospitals", "city": "São Paulo"}),
        ("find pharmacies in Lagos, Nigeria", {"what": "pharmacies", "city": "Lagos", "country": "NG"}),
        ("find clinics in Kreuzberg, Berlin, Germany",
         {"what": "clinics", "area": "Kreuzberg", "city": "Berlin", "country": "DE"}),
        ("find hotels near Shibuya, Tokyo", {"what": "hotels", "area": "Shibuya", "city": "Tokyo"}),
        ("find hotels near Bandra", {"what": "hotels", "area": "Bandra"}),
        ("find vineyards in Bordeaux district", {"what": "vineyards", "city": "Bordeaux district"}),
        ("find hospitals in Deutschland", {"what": "hospitals", "city": "Germany", "country": "DE"}),
        ("find hospitals in the UK", {"what": "hospitals", "city": "United Kingdom", "country": "GB"}),
        ("find the top 100 hospitals in the world", {"what": "hospitals", "limit": 100, "ranking": "top", "world": True}),
        ("find solar panel makers worldwide", {"what": "solar panel makers", "world": True}),
        ("list licensed pharmacies in Lagos", {"what": "licensed pharmacies", "city": "Lagos"}),
        ("find dentists within 5 km of Alexanderplatz", {"what": "dentists", "area": "Alexanderplatz", "radius_km": 5.0}),
    ],
)
def test_any_place_is_read_as_typed(text, expected) -> None:
    assert from_message(text) == expected


@pytest.mark.parametrize("place", ["Coimbatore", "Lagos", "Berlin", "Sao Paulo", "Ulaanbaatar", "Kraków", "Nuuk"])
def test_no_place_is_refused(place) -> None:
    reply = order_reply(from_message(f"find 5 hospitals in {place}"))
    assert reply["action"]["args"] == {"what": "hospitals", "city": place, "limit": 5}
    assert "limited" not in reply["summary"]


def test_a_search_of_the_whole_world_needs_no_place() -> None:
    reply = order_reply(from_message("find the top 20 universities in the world"))
    assert reply["action"]["args"] == {"what": "universities", "limit": 20, "ranking": "top", "world": True}
    assert "worldwide" in reply["summary"]


def test_a_kind_nobody_listed_is_searched_like_any_other() -> None:
    order = from_message("find 12 glassblowing studios in Murano")
    assert order == {"what": "glassblowing studios", "city": "Murano", "limit": 12}
    brief = SearchBrief(**{k: v for k, v in order.items() if k != "city"})
    assert brief.what == "glassblowing studios" and brief.country is None


def test_the_place_alone_completes_an_earlier_request_anywhere() -> None:
    assert from_conversation(["find 30 hotels", "Lisbon"]) == {"what": "hotels", "limit": 30, "city": "Lisbon"}
    assert from_conversation(["find 30 hotels", "in Nigeria"]) == {"what": "hotels", "limit": 30, "city": "Nigeria", "country": "NG"}


def test_missing_place_is_asked_for_without_naming_any() -> None:
    reply = order_reply(from_message("find hospitals"))
    assert "action" not in reply and reply["summary"].startswith("Where should I search for hospitals?")
    assert not any(place in reply["summary"] for place in PLACES)


# --- countries come from data, not from a list in the code ---

def test_country_names_are_known_in_many_languages() -> None:
    assert geo.country_code("Germany") == geo.country_code("Deutschland") == geo.country_code("Allemagne") == "DE"
    assert geo.country_code("भारत") == "IN" and geo.country_code("Brasil") == "BR" and geo.country_code("USA") == "US"
    assert geo.country_code("Lagos") is None and geo.country_code("Lagos", typos=True) is None
    assert geo.country_code("inda", typos=True) == "IN" and geo.country_code("inda") is None
    assert len(geo.codes()) > 200


def test_web_addresses_tell_public_bodies_and_countries() -> None:
    assert geo.suffix_country("charite.de") == "DE" and geo.suffix_country("example.io") is None
    assert geo.suffix_country("apollohospitals.com") is None
    for domain in ("health.gov.za", "mit.edu", "ox.ac.uk", "sante.gouv.fr", "salud.gob.mx", "who.int", "moh.go.ke"):
        assert geo.is_public_body(domain), domain
    for domain in ("espn.go.com", "goverment-jobs.com", "edu-consultants.net", "charite.de"):
        assert not geo.is_public_body(domain), domain
