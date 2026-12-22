"""Settings come from the environment. infra/docker-compose.yml injects them."""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel

from app import cities

SERVICE_NAME = "research-agent"
ICP_PATH = Path(__file__).with_name("icp.json")


class ICP(BaseModel):
    business_types: list[str]
    staff_min: int
    staff_max: int
    cities: list[str]


def load_icp() -> ICP:
    return ICP.model_validate(json.loads(ICP_PATH.read_text(encoding="utf-8")))


def _optional_int(name: str) -> int | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    value = int(raw)
    if value < 0:
        raise ValueError(f"{name} must not be negative")
    return value


def _switch(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw not in ("true", "false"):
        raise ValueError(f"{name} must be 'true' or 'false', got {raw!r}")
    return raw == "true"


def _allowed_cities(name: str, default: str) -> tuple[str, ...]:
    raw = os.environ.get(name, "").strip() or default
    if raw.casefold() == "all":
        return ()
    resolved = []
    for part in raw.split(","):
        city = cities.resolve(part)
        if not city:
            raise ValueError(f"{name}: {part.strip()!r} is not a supported city")
        resolved.append(city)
    return tuple(dict.fromkeys(resolved))


def _positive_int(name: str, default: int) -> int:
    value = _optional_int(name)
    if value is None:
        return default
    if value < 1:
        raise ValueError(f"{name} must be 1 or more")
    return value


def _seconds(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number") from None
    if value < 0:
        raise ValueError(f"{name} must not be negative")
    return value


def _list(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.environ.get(name, "").strip()
    return tuple(x.strip().lower() for x in raw.split(",") if x.strip()) if raw else tuple(default)


def _extractor(name: str) -> str:
    value = os.environ.get(name, "").strip().lower() or "rules"
    if value not in ("rules", "openrouter"):
        raise ValueError(f"{name} must be 'rules' or 'openrouter', got {value!r}")
    return value


@dataclass(frozen=True)
class WebSettings:
    """Real-time company discovery. Only used when RESEARCH_ADAPTER_MODE=web. Free services only."""

    searxng_url: str = ""
    # "rules" needs no key and calls nobody. "openrouter" asks a free model and needs a key.
    extractor: str = "rules"
    max_sites_per_run: int = 60
    openrouter_api_key: str = field(default="", repr=False)
    openrouter_model: str = ""
    max_companies_per_run: int = 10
    max_searches_per_run: int = 10
    max_ai_calls_per_run: int = 20
    daily_search_limit: int = 40
    # OpenRouter allows 50 free requests a day. Stay under it.
    daily_ai_limit: int = 40
    # Cities a real search may be run for. Empty means every supported city.
    allowed_cities: tuple[str, ...] = ()
    # OpenStreetMap: a free public map. Its operators ask for slow, cached, identified requests.
    osm_enabled: bool = False
    # Each source can be switched off on its own.
    searxng_enabled: bool = True
    # The external research API still to be provided. Nothing calls it until its connector is written.
    research_api_url: str = ""
    research_api_key: str = field(default="", repr=False)
    wikidata_enabled: bool = False
    daily_wikidata_limit: int = 200
    websites_enabled: bool = True
    nominatim_url: str = "https://nominatim.openstreetmap.org"
    # Tried in this order; the next is used when one fails. Set OVERPASS_URL (comma separated) to change the list.
    # Checked from this machine on 2026-12-22: maps.mail.ru answered JSON; overpass-api.de answered 502 (at capacity);
    # kumi.systems and private.coffee answered 200 with an HTML page. Public servers change: UNVERIFIED beyond that day.
    overpass_url: str = (
        "https://maps.mail.ru/osm/tools/overpass/api/interpreter,https://overpass-api.de/api/interpreter,"
        "https://overpass.kumi.systems/api/interpreter,https://overpass.private.coffee/api/interpreter"
    )
    max_osm_requests_per_run: int = 4
    daily_osm_limit: int = 100
    # --- speed (every wait in a run is set here, none is hard-coded in the pipeline) ---
    search_timeout: float = 7.0  # one SearXNG request
    search_concurrency: int = 4  # query variants asked at the same time
    search_engines: tuple[str, ...] = ("bing", "yahoo", "startpage")
    engine_failures_before_skip: int = 2  # an engine that fails this many times in a row is skipped...
    engine_rest_seconds: float = 600.0  # ...for this long
    page_timeout: float = 8.0  # one website page, redirects included
    site_pages: int = 5  # contact, about, admissions and enquiry pages read after the home page
    site_page_pause: float = 0.3  # between two pages of the same website
    contact_searches_per_run: int = 10  # "site:domain contact" searches for sites that show no contact
    verify_workers: int = 8  # organisations verified at the same time
    discover_max_seconds: float = 60.0  # Discover stops here and keeps what it found
    verify_grace_seconds: float = 20.0  # extra time for organisations already being verified when it stops
    candidate_multiplier: int = 2  # candidates gathered for each organisation wanted
    cache_days: float = 7.0  # search results, fetched pages and extracted contacts, by domain
    extraction_model: str = ""  # a faster, cheaper model for the one batched contact-extraction call; "" = the agent's own
    # Never an organisation's own website: directories, news, social, Q&A and aggregators. Added to the built-in list.
    blocked_domains: tuple[str, ...] = (
        "wikipedia.org", "facebook.com", "instagram.com", "linkedin.com", "youtube.com", "x.com", "twitter.com",
        "quora.com", "reddit.com", "answers.com", "stackexchange.com", "askubuntu.com", "stackoverflow.com",
        "zhihu.com", "whatsapp.com", "lowyat.net", "careerindia.com", "universityguru.com", "icbse.com",
        "globaladmissions.com", "shikshan.org", "studyabroadaide.com", "microsoft.com", "sky.com", "medium.com",
        "timesofindia.indiatimes.com", "thehindu.com", "indianexpress.com", "ndtv.com", "hindustantimes.com",
        "collegedunia.com", "shiksha.com", "careers360.com", "collegedekho.com", "getmyuni.com", "justdial.com",
        "sulekha.com", "indiamart.com", "naukri.com", "glassdoor.com", "ambitionbox.com", "edufever.com",
    )

    @classmethod
    def from_env(cls) -> "WebSettings":
        def text(name: str) -> str:
            return os.environ.get(name, "").strip()

        return cls(
            searxng_url=text("SEARXNG_URL"),
            extractor=_extractor("WEB_EXTRACTOR"),
            max_sites_per_run=_positive_int("WEB_MAX_SITES_PER_RUN", 60),
            openrouter_api_key=text("OPENROUTER_API_KEY"),
            openrouter_model=text("OPENROUTER_MODEL"),
            max_companies_per_run=_positive_int("WEB_MAX_COMPANIES_PER_RUN", 10),
            max_searches_per_run=_positive_int("WEB_MAX_SEARCHES_PER_RUN", 10),
            max_ai_calls_per_run=_positive_int("WEB_MAX_AI_CALLS_PER_RUN", 20),
            daily_search_limit=_positive_int("WEB_DAILY_SEARCH_LIMIT", 40),
            daily_ai_limit=_positive_int("WEB_DAILY_AI_LIMIT", 40),
            allowed_cities=_allowed_cities("WEB_ALLOWED_CITIES", "Chennai"),
            osm_enabled=_switch("OSM_ENABLED", default=True),
            searxng_enabled=_switch("SEARXNG_ENABLED", default=True),
            wikidata_enabled=_switch("WIKIDATA_ENABLED", default=True),
            research_api_url=text("RESEARCH_API_URL"),
            research_api_key=text("RESEARCH_API_KEY"),
            websites_enabled=_switch("WEBSITES_ENABLED", default=True),
            nominatim_url=text("NOMINATIM_URL") or cls.nominatim_url,
            overpass_url=text("OVERPASS_URL") or cls.overpass_url,
            daily_osm_limit=_positive_int("WEB_DAILY_OSM_LIMIT", 100),
            search_timeout=_seconds("WEB_SEARCH_TIMEOUT", 7.0),
            search_concurrency=_positive_int("WEB_SEARCH_CONCURRENCY", 4),
            search_engines=_list("SEARXNG_ENGINES", cls.search_engines),
            engine_failures_before_skip=_positive_int("WEB_ENGINE_FAILURES_BEFORE_SKIP", 2),
            engine_rest_seconds=_seconds("WEB_ENGINE_REST_SECONDS", 600.0),
            page_timeout=_seconds("WEB_PAGE_TIMEOUT", 8.0),
            site_pages=_positive_int("WEB_SITE_PAGES", 5),
            site_page_pause=_seconds("WEB_SITE_PAGE_PAUSE", 0.3),
            contact_searches_per_run=_positive_int("WEB_CONTACT_SEARCHES_PER_RUN", 10),
            verify_workers=_positive_int("WEB_VERIFY_WORKERS", 8),
            discover_max_seconds=_seconds("WEB_DISCOVER_MAX_SECONDS", 60.0),
            verify_grace_seconds=_seconds("WEB_VERIFY_GRACE_SECONDS", 20.0),
            candidate_multiplier=_positive_int("WEB_CANDIDATE_MULTIPLIER", 2),
            cache_days=_seconds("WEB_CACHE_DAYS", 7.0),
            extraction_model=text("WEB_EXTRACTION_MODEL"),
            blocked_domains=(*cls.blocked_domains, *_list("WEB_BLOCKED_DOMAINS", ())),
        )

    def missing(self) -> list[str]:
        from app.adapters.web.extract import is_free  # here, because app.adapters imports this module

        required = {"SEARXNG_URL": self.searxng_url}
        if self.extractor == "openrouter":
            required |= {"OPENROUTER_API_KEY": self.openrouter_api_key, "OPENROUTER_MODEL": self.openrouter_model}
        missing = [name for name, value in required.items() if not value]
        if self.extractor == "openrouter" and self.openrouter_model and not is_free(self.openrouter_model):
            missing.append("OPENROUTER_MODEL set to openrouter/free or a model ending in :free (paid models are not allowed)")
        return missing

    def per_run_limits(self) -> dict[str, int]:
        ai = {"openrouter": self.max_ai_calls_per_run} if self.extractor == "openrouter" else {}
        osm = {"osm": self.max_osm_requests_per_run} if self.osm_enabled else {}
        wikidata = {"wikidata": 4} if self.wikidata_enabled else {}
        return {"searxng": self.max_searches_per_run + self.contact_searches_per_run, **osm, **wikidata, **ai}

    def daily_limits(self) -> dict[str, int]:
        ai = {"openrouter": self.daily_ai_limit} if self.extractor == "openrouter" else {}
        osm = {"osm": self.daily_osm_limit} if self.osm_enabled else {}
        wikidata = {"wikidata": self.daily_wikidata_limit} if self.wikidata_enabled else {}
        return {"searxng": self.daily_search_limit, **osm, **wikidata, **ai}


@dataclass(frozen=True)
class Settings:
    adapter_mode: str
    redis_url: str | None
    weekly_hour_ist: int
    budgets: dict[str, int | None]
    # Credits charged per call, keyed by provider then operation. Only used by the real adapters.
    costs: dict[str, dict[str, int | None]]
    # Paid mobile-number lookup at Apollo. Not implemented yet; whatever adds it must check this.
    phone_enrichment: bool = False
    # If False, a verified business email is enough for a company to count as Enriched.
    require_verified_phone: bool = False
    web: WebSettings = field(default_factory=WebSettings)

    @classmethod
    def from_env(cls) -> "Settings":
        mode = os.environ.get("RESEARCH_ADAPTER_MODE") or "web"
        if mode != "web":
            # There is no mock mode and no made-up data: the only source is real search.
            raise ValueError(f"RESEARCH_ADAPTER_MODE must be 'web' (the only mode), got {mode!r}")
        providers = {"apollo": "APOLLO", "vibe": "VIBE"}
        return cls(
            adapter_mode=mode,
            web=WebSettings.from_env(),
            redis_url=os.environ.get("REDIS_URL") or None,
            weekly_hour_ist=int(os.environ.get("RESEARCH_WEEKLY_HOUR_IST") or 9),
            phone_enrichment=_switch("APOLLO_PHONE_ENRICHMENT", default=False),
            require_verified_phone=_switch("RESEARCH_REQUIRE_VERIFIED_PHONE", default=False),
            budgets={p: _optional_int(f"{e}_CREDIT_BUDGET") for p, e in providers.items()},
            costs={
                p: {op: _optional_int(f"{e}_COST_{op.upper()}") for op in ("search", "enrich", "contacts")}
                for p, e in providers.items()
            },
        )
