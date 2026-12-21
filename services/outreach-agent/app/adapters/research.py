"""Reads company and decision-maker details from the Research Agent's API."""

import asyncio
from datetime import date
from typing import Any

import httpx

# Results the Research Agent itself allows to be sent on. Duplicates and out-of-profile companies are not leads.
USABLE = ("Enriched", "Needs review")

PAGES_AT_ONCE = 2
_SSL = httpx.create_ssl_context()  # loading it for every request takes longer than the request


class CompanyNotFound(Exception):
    pass


class ResearchClient:
    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._base_url = base_url
        self._transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._base_url, timeout=10.0, transport=self._transport, verify=_SSL
        )

    async def company(self, company_id: int) -> dict[str, Any]:
        async with self._client() as client:
            response = await client.get(f"/companies/{company_id}")
        if response.status_code == 404:
            raise CompanyNotFound(company_id)
        response.raise_for_status()
        return response.json()

    async def new_results(
        self, known: set[int], limit: int, since: date
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
        """The newest usable results (GET /results) that are not in `known`: (at most `limit` to import, real
        companies still waiting for approval, how many known ones were passed over). Pages back through the
        list, so older companies are reached too."""
        found: list[dict[str, Any]] = []
        waiting: list[dict[str, Any]] = []
        skipped, size = 0, 100
        async with self._client() as client:

            async def read(page: int) -> dict[str, Any]:
                params: dict[str, Any] = {"from": since.isoformat(), "page": page, "page_size": size}
                response = await client.get("/results", params=params)
                response.raise_for_status()
                return response.json()

            first = await read(1)
            pages, last = [first], -(-first["total"] // size)
            for start in range(2, last + 1, PAGES_AT_ONCE):
                pages += await asyncio.gather(*(read(n) for n in range(start, min(start + PAGES_AT_ONCE, last + 1))))
        for row in (row for page in pages for row in page["items"]):
            if row["result"] not in USABLE:
                continue
            if row["id"] in known:
                skipped += 1
            # Only real companies carry evidence; they need a person's approval first.
            elif row.get("evidence") is not None and row.get("review_status") != "approved":
                waiting.append(row)
            elif len(found) < limit:
                found.append(row)
        return found, waiting, skipped
