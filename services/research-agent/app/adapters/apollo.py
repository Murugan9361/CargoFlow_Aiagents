"""Apollo.io adapter.

UNVERIFIED: never run against the real API. Endpoint paths, request fields and response
fields are written from Apollo's public REST API as remembered and must be checked
against the current docs, with a real key, before RESEARCH_ADAPTER_MODE=live is used.
"""
import asyncio
import math
import os
from collections.abc import Awaitable, Callable
from typing import Any, ClassVar

import httpx

from cargoflow_shared.adapters import AdapterError, RetryableAdapterError

from app.adapters import Contact, Enrichment, ProviderAccessError, RawCompany, ResearchAdapter
from app.config import ICP

BASE_URL = "https://api.apollo.io/api/v1"
TITLES = ["owner", "managing director", "ceo", "cfo", "head of operations", "operations head"]
MAX_RETRIES = 3
BASE_DELAY_SECONDS = 2.0
MAX_DELAY_SECONDS = 60.0


def _delay(attempt: int, response: httpx.Response | None) -> float:
    if response is not None:
        try:
            asked = float(response.headers["retry-after"])
        except (KeyError, ValueError):
            pass
        else:
            if math.isfinite(asked):
                return min(max(asked, 0.0), MAX_DELAY_SECONDS)
    return min(BASE_DELAY_SECONDS * 2**attempt, MAX_DELAY_SECONDS)


class ApolloAdapter(ResearchAdapter):
    name: ClassVar[str] = "apollo"

    def __init__(
        self,
        api_key: str | None = None,
        client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._sleep = sleep
        key = api_key or os.environ.get("APOLLO_API_KEY")
        if not key:
            raise AdapterError("APOLLO_API_KEY is not set")
        self._client = client or httpx.AsyncClient(timeout=20.0)
        self._headers = {"X-Api-Key": key}

    async def _call(self, method: str, path: str, *, free: bool = False, **kwargs: Any) -> dict[str, Any]:
        """One Apollo request, retried only when a retry cannot charge us twice.

        A 429 was rejected and a failed connection never arrived, so both are retried. After a
        timeout or a 5xx Apollo may already have done (and billed) the work, so those are
        retried only for calls that cost no credits.
        """
        for attempt in range(MAX_RETRIES + 1):
            response: httpx.Response | None = None
            try:
                response = await self._client.request(method, BASE_URL + path, headers=self._headers, **kwargs)
            except httpx.TransportError as exc:
                problem = f"Apollo request failed: {type(exc).__name__}"
                retry = free or isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))
            else:
                status = response.status_code
                if status in (401, 402, 403):
                    raise ProviderAccessError(
                        f"Apollo returned {status}. Check the API key, its access, and the remaining credits."
                    )
                problem = f"Apollo returned {status}"
                if status == 429:
                    retry = True
                elif status >= 500:
                    retry = free
                elif status >= 400:
                    raise AdapterError(problem)
                else:
                    try:
                        body = response.json()
                    except ValueError:
                        raise AdapterError("Apollo returned a response that is not JSON") from None
                    if not isinstance(body, dict):
                        raise AdapterError("Apollo returned an unexpected response shape")
                    return body
            if not retry or attempt == MAX_RETRIES:
                raise RetryableAdapterError(problem)
            await self._sleep(_delay(attempt, response))
        raise AssertionError("unreachable")

    async def healthcheck(self) -> bool:
        return True

    async def aclose(self) -> None:
        await self._client.aclose()

    async def search(self, icp: ICP, city: str) -> list[RawCompany]:
        body = {
            "q_organization_keyword_tags": icp.business_types,
            "organization_locations": [f"{city}, India"],
            "organization_num_employees_ranges": [f"{icp.staff_min},{icp.staff_max}"],
            "per_page": 100,
        }
        data = await self._call("POST", "/mixed_companies/search", json=body)
        return [
            RawCompany(
                external_id=str(o["id"]),
                name=o["name"],
                city=o.get("city"),
                domain=o.get("primary_domain"),
                phone=o.get("phone"),
            )
            for o in data.get("organizations", [])
            if o.get("id") and o.get("name")
        ]

    async def enrich(self, company: RawCompany) -> Enrichment:
        if not company.domain:
            return Enrichment(city=company.city)
        data = await self._call("GET", "/organizations/enrich", params={"domain": company.domain})
        o = data.get("organization") or {}
        # business_type stays empty: the provider has no CHA / NVOCC classification to copy.
        return Enrichment(
            city=o.get("city") or company.city,
            staff_size=o.get("estimated_num_employees"),
            website=o.get("website_url"),
        )

    async def find_contacts(self, company: RawCompany) -> list[Contact]:
        if not company.domain:
            return []
        body = {"q_organization_domains_list": [company.domain], "person_titles": TITLES, "per_page": 5}
        data = await self._call("POST", "/mixed_people/api_search", free=True, json=body)
        contacts = []
        for p in data.get("people", []):
            name = p.get("name") or " ".join(x for x in (p.get("first_name"), p.get("last_name")) if x)
            if not name or not p.get("title"):
                continue
            email = p.get("email")
            contacts.append(
                Contact(
                    name=name,
                    role=p["title"],
                    email=email,
                    email_verified=bool(email) and p.get("email_status") == "verified",
                )
            )
        return contacts
