"""Vibe Prospecting (Explorium) adapter.

UNVERIFIED: never run against the real API. Endpoint paths, request fields and response
fields are assumptions about Explorium's REST API and must be checked against the current
docs, with a real key, before RESEARCH_ADAPTER_MODE=live is used.
"""
import os
from typing import Any, ClassVar

import httpx

from cargoflow_shared.adapters import AdapterError, RetryableAdapterError

from app.adapters import Contact, Enrichment, RawCompany, ResearchAdapter
from app.config import ICP

BASE_URL = "https://api.explorium.ai/v1"


class VibeProspectingAdapter(ResearchAdapter):
    name: ClassVar[str] = "vibe"

    def __init__(self, api_key: str | None = None, client: httpx.AsyncClient | None = None) -> None:
        key = api_key or os.environ.get("VIBE_API_KEY")
        if not key:
            raise AdapterError("VIBE_API_KEY is not set")
        self._client = client or httpx.AsyncClient(timeout=20.0)
        self._headers = {"api_key": key}

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = await self._client.post(BASE_URL + path, headers=self._headers, json=body)
        except httpx.TransportError as exc:
            raise RetryableAdapterError(f"Vibe request failed: {type(exc).__name__}") from exc
        if response.status_code == 429 or response.status_code >= 500:
            raise RetryableAdapterError(f"Vibe returned {response.status_code}")
        if response.status_code >= 400:
            raise AdapterError(f"Vibe returned {response.status_code}")
        return response.json()

    async def healthcheck(self) -> bool:
        return True

    async def aclose(self) -> None:
        await self._client.aclose()

    async def search(self, icp: ICP, city: str) -> list[RawCompany]:
        data = await self._post(
            "/businesses",
            {
                "mode": "full",
                "page_size": 100,
                "page": 1,
                "filters": {
                    "country_code": {"values": ["in"]},
                    "city": {"values": [city]},
                    "website_keywords": {"values": icp.business_types},
                },
            },
        )
        return [
            RawCompany(external_id=str(b["business_id"]), name=b["name"], city=city, domain=b.get("domain"))
            for b in data.get("data", [])
            if b.get("business_id") and b.get("name")
        ]

    async def enrich(self, company: RawCompany) -> Enrichment:
        data = await self._post("/businesses/firmographics/enrich", {"business_id": company.external_id})
        b = data.get("data") or {}
        staff = b.get("number_of_employees")
        return Enrichment(
            city=b.get("city_name") or company.city,
            staff_size=staff if isinstance(staff, int) else None,  # a range is not turned into a number
            website=b.get("website"),
        )

    async def find_contacts(self, company: RawCompany) -> list[Contact]:
        data = await self._post(
            "/prospects",
            {
                "mode": "full",
                "page_size": 5,
                "page": 1,
                "filters": {
                    "business_id": {"values": [company.external_id]},
                    "job_level": {"values": ["owner", "cxo", "director"]},
                },
            },
        )
        # Contact details are a separate paid call and are not assumed to be verified here.
        return [
            Contact(name=p["full_name"], role=p["job_title"])
            for p in data.get("data", [])
            if p.get("full_name") and p.get("job_title")
        ]
