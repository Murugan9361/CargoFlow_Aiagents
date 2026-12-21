"""Reads company and decision-maker details from the Research Agent's API."""

from datetime import date
from typing import Any

import httpx


class CompanyNotFound(Exception):
    pass


class ResearchClient:
    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._base_url = base_url
        self._transport = transport

    async def company(self, company_id: int) -> dict[str, Any]:
        async with httpx.AsyncClient(
            base_url=self._base_url, timeout=10.0, transport=self._transport
        ) as client:
            response = await client.get(f"/companies/{company_id}")
        if response.status_code == 404:
            raise CompanyNotFound(company_id)
        response.raise_for_status()
        return response.json()

    async def recent(self, limit: int = 50, since: date | None = None) -> list[dict[str, Any]]:
        """The newest companies the Research Agent found (GET /recent): id, company, city, business_type."""
        params: dict[str, Any] = {"limit": limit}
        if since is not None:
            params["from"] = since.isoformat()
        async with httpx.AsyncClient(
            base_url=self._base_url, timeout=10.0, transport=self._transport
        ) as client:
            response = await client.get("/recent", params=params)
        response.raise_for_status()
        rows = response.json()
        return [r for r in rows if isinstance(r, dict) and r.get("id")]
