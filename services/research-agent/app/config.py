"""Settings come from the environment. infra/docker-compose.yml injects them."""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

SERVICE_NAME = "research-agent"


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


def _listed_sources() -> tuple[str, ...]:
    """The websites app/sources.json lists as never an organisation's own or never read: the default blocked list."""
    data = json.loads(Path(__file__).with_name("sources.json").read_text(encoding="utf-8"))
    return tuple(dict.fromkeys([*data["never_fetch"], *data["secondary"]]))


def _codes(name: str) -> tuple[str, ...]:
    """Two-letter country codes from a comma-separated setting, in capitals."""
    found = []
    for part in os.environ.get(name, "").split(","):
        code = part.strip().upper()
        if not code:
            continue
        if len(code) != 2 or not code.isalpha():
            raise ValueError(f"{name}: {part.strip()!r} is not a two-letter country code")
        found.append(code)
    return tuple(dict.fromkeys(found))


@dataclass(frozen=True)
class WebSettings:
    """Real-time discovery of organisations on the open web. Only used when RESEARCH_ADAPTER_MODE=web."""

    searxng_url: str = ""
    max_sites_per_run: int = 60  # for each batch of a run
    max_searches_per_run: int = 12  # for each batch of a run
    daily_search_limit: int = 1000
    # Each source can be switched off on its own.
    searxng_enabled: bool = True
    # The external research API still to be provided. Nothing calls it until its connector is written.
    research_api_url: str = ""
    research_api_key: str = field(default="", repr=False)
    websites_enabled: bool = True
    # --- speed (every wait in a run is set here, none is hard-coded in the pipeline) ---
    search_timeout: float = 10.0  # one SearXNG request: longer than SearXNG's own limit, so it can name the slow engine
    search_retry_pause: float = 2.5  # a query that met only slow or paused engines waits this long, then asks once more
    search_concurrency: int = 4  # query variants asked at the same time
    search_engines: tuple[str, ...] = ("bing", "yahoo")
    engine_failures_before_skip: int = 2  # an engine that fails this many times in a row is skipped...
    engine_rest_seconds: float = 600.0  # ...for this long
    page_timeout: float = 8.0  # one website page, redirects included
    site_pages: int = 5  # contact, about, admissions and enquiry pages read after the home page
    site_page_pause: float = 0.3  # between two pages of the same website
    contact_searches_per_run: int = 10  # "site:domain contact" searches for sites that show no contact
    verify_workers: int = 8  # organisations verified at the same time
    discover_max_seconds: float = 60.0  # for each batch: Discover stops here and keeps what it found
    verify_grace_seconds: float = 20.0  # extra time for organisations already being verified when it stops
    candidate_multiplier: int = 2  # candidates gathered for each organisation wanted
    cache_days: float = 7.0  # search results, fetched pages and extracted contacts, by domain
    extraction_model: str = ""  # a faster, cheaper model for the one batched contact-extraction call; "" = the agent's own
    # Websites that are never an organisation's own (directories, news, social). The default is the lists in
    # app/sources.json; WEB_BLOCKED_DOMAINS names more.
    blocked_domains: tuple[str, ...] = field(default_factory=_listed_sources)
    # Extra websites that are never fetched at all, because their terms do not allow automated reading.
    never_fetch_domains: tuple[str, ...] = ()
    # --- worldwide search ---
    default_count: int = 10  # used only when the owner gives no number, and the chat says so once
    max_per_run: int = 200  # the most organisations one run may save; a higher request is cut to this, and said
    batch_size: int = 25  # a large request is collected, shown and approved in batches of this size
    listing_pages_per_batch: int = 6  # list, ranking and directory pages opened to take organisation links from
    site_searches_per_batch: int = 25  # searches for the official website of an organisation a list only names
    ranking_pages: int = 6  # search results opened while looking for a published ranking
    # Publishers whose rankings are widely recognised, beside government and accreditation bodies (by web address).
    ranking_publishers: tuple[str, ...] = ()
    user_agent: str = "CargoFlowResearchBot/1.0 (organisation contact research; honours robots.txt)"
    domain_min_interval: float = 0.5  # seconds between two requests to the same website
    # A place-lookup (geocoding) server chosen by the owner. Empty, the default, means places are used exactly as typed.
    geocoder_url: str = ""
    geocoder_min_interval: float = 1.1  # seconds between two lookups: public services allow one a second at most
    geocoder_cache_days: float = 30.0
    geocoder_per_run: int = 25  # addresses checked for distance in one "near X" run
    near_radius_km: float = 10.0  # how far from the named place a "near X" result may be
    recheck_days: float = 30.0  # a stored result older than this is read again before it is sent
    # Country codes whose leads are never sent to the Outreach Agent (the page's setting can add more).
    blocked_countries: tuple[str, ...] = ()
    answer_pages: int = 5  # pages read to answer one plain research question
    answer_searches: int = 2
    answer_daily_searches: int = 100  # searches a day spent on plain questions

    @classmethod
    def from_env(cls) -> "WebSettings":
        def text(name: str) -> str:
            return os.environ.get(name, "").strip()

        return cls(
            searxng_url=text("SEARXNG_URL"),
            max_sites_per_run=_positive_int("WEB_MAX_SITES_PER_RUN", 60),
            max_searches_per_run=_positive_int("WEB_MAX_SEARCHES_PER_RUN", 12),
            daily_search_limit=_positive_int("WEB_DAILY_SEARCH_LIMIT", 1000),
            searxng_enabled=_switch("SEARXNG_ENABLED", default=True),
            research_api_url=text("RESEARCH_API_URL"),
            research_api_key=text("RESEARCH_API_KEY"),
            websites_enabled=_switch("WEBSITES_ENABLED", default=True),
            search_timeout=_seconds("WEB_SEARCH_TIMEOUT", 10.0),
            search_retry_pause=_seconds("WEB_SEARCH_RETRY_PAUSE", 2.5),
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
            blocked_domains=_list("WEB_BLOCKED_DOMAINS", _listed_sources()),
            never_fetch_domains=_list("WEB_NEVER_FETCH_DOMAINS", ()),
            default_count=_positive_int("WEB_DEFAULT_COUNT", 10),
            max_per_run=_positive_int("WEB_MAX_PER_RUN", 200),
            batch_size=_positive_int("WEB_BATCH_SIZE", 25),
            listing_pages_per_batch=_positive_int("WEB_LISTING_PAGES_PER_BATCH", 6),
            site_searches_per_batch=_positive_int("WEB_SITE_SEARCHES_PER_BATCH", 25),
            ranking_pages=_positive_int("WEB_RANKING_PAGES", 6),
            ranking_publishers=_list("WEB_RANKING_PUBLISHERS", ()),
            user_agent=text("WEB_USER_AGENT") or cls.user_agent,
            domain_min_interval=_seconds("WEB_DOMAIN_MIN_INTERVAL", 0.5),
            geocoder_url="" if text("GEOCODER_URL").lower() in ("off", "none", "false") else text("GEOCODER_URL"),
            geocoder_min_interval=_seconds("GEOCODER_MIN_INTERVAL", 1.1),
            geocoder_cache_days=_seconds("GEOCODER_CACHE_DAYS", 30.0),
            geocoder_per_run=_positive_int("GEOCODER_PER_RUN", 25),
            near_radius_km=_seconds("WEB_NEAR_RADIUS_KM", 10.0),
            recheck_days=_seconds("WEB_RECHECK_DAYS", 30.0),
            blocked_countries=_codes("RESEARCH_BLOCKED_COUNTRIES"),
            answer_pages=_positive_int("WEB_ANSWER_PAGES", 5),
            answer_searches=_positive_int("WEB_ANSWER_SEARCHES", 2),
            answer_daily_searches=_positive_int("WEB_ANSWER_DAILY_SEARCHES", 100),
        )

    def missing(self) -> list[str]:
        return [] if self.searxng_url else ["SEARXNG_URL"]

    def count_for(self, asked: int | None) -> int:
        """How many organisations a run looks for: what was asked, the default when no number was given, and
        never more than one run may hold."""
        return min(asked or self.default_count, self.max_per_run)

    def batches(self, count: int) -> int:
        """How many batches a request for `count` organisations is collected in."""
        return max(1, -(-min(count, self.max_per_run) // self.batch_size))

    def per_run_limits(self, batches: int = 1) -> dict[str, int]:
        each = self.max_searches_per_run + self.contact_searches_per_run + self.site_searches_per_batch
        return {"searxng": each * max(1, batches) + 4}  # and the few asked while looking for a published ranking

    def daily_limits(self) -> dict[str, int]:
        return {"searxng": self.daily_search_limit}


@dataclass(frozen=True)
class ModelSettings:
    """How the agent talks to its model provider. Nothing here is hard-coded in the calling code."""

    # One chat turn is a tool call or a few sentences: a few hundred tokens. A larger limit raises the cost a provider
    # estimates for one request (OpenRouter checks it against credits and an in-flight budget, and answers 402).
    max_tokens: int = 400
    extract_max_tokens: int = 1500  # reading contact details out of a batch of websites' text
    attempts: int = 3  # tries for a 429, 408 or 5xx: 1 + 2 retries. 401, 402 and 403 are never retried
    retry_cap_seconds: float = 20.0  # the longest wait between two tries, even if the provider asks for more
    retry_after_seconds: float = 300.0  # how long basic mode lasts before the model is tried again
    base_url: str = ""  # "" = the provider's own address; set it for a proxy or a compatible service

    @classmethod
    def from_env(cls) -> "ModelSettings":
        return cls(
            max_tokens=_positive_int("MODEL_MAX_TOKENS", cls.max_tokens),
            extract_max_tokens=_positive_int("MODEL_EXTRACT_MAX_TOKENS", cls.extract_max_tokens),
            attempts=_positive_int("MODEL_ATTEMPTS", cls.attempts),
            retry_cap_seconds=_seconds("MODEL_RETRY_CAP_SECONDS", cls.retry_cap_seconds),
            retry_after_seconds=_seconds("MODEL_BASIC_MODE_SECONDS", cls.retry_after_seconds),
            base_url=os.environ.get("MODEL_BASE_URL", "").strip().rstrip("/"),
        )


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
