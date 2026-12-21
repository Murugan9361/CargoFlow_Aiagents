"""Reads company and decision-maker details from the Research Agent's API."""

from datetime import date
from typing import Any

import httpx

# Results the Research Agent itself allows to be sent on. Duplicates and out-of-profile companies are not leads.
USABLE = ("Enriched", "Needs review")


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

    async def new_results(
        self, known: set[int], limit: int, since: date
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
        """The newest usable results (GET /results) that are not in `known`: (at most `limit` to import, real
        companies still waiting for approval, how many known ones were passed over). Pages back through the
        list, so older companies are reached too."""
        found: list[dict[str, Any]] = []
        waiting: list[dict[str, Any]] = []
        skipped, page, size = 0, 1, 100
        async with httpx.AsyncClient(
            base_url=self._base_url, timeout=10.0, transport=self._transport
        ) as client:
            while True:
                params: dict[str, Any] = {"from": since.isoformat(), "page": page, "page_size": size}
                response = await client.get("/results", params=params)
                response.raise_for_status()
                body = response.json()
                for row in body["items"]:
                    if row["result"] not in USABLE:
                        continue
                    if row["id"] in known:
                        skipped += 1
                        continue
                    # Only real companies carry evidence; they need a person's approval first.
                    if row.get("evidence") is not None and row.get("review_status") != "approved":
                        waiting.append(row)
                        continue
                    found.append(row)
                    if len(found) == limit:
                        return found, waiting, skipped
                if not body["items"] or page * size >= body["total"]:
                    return found, waiting, skipped
                page += 1
