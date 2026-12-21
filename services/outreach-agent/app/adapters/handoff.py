"""Reads the Handoff Agent's assignments (read-only), to show whether a handed-off prospect was taken up."""

from typing import Any

import httpx


class HandoffClient:
    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._base_url = base_url
        self._transport = transport

    async def assignments(self) -> dict[str, dict[str, Any]]:
        """{lead_id: assignment}. Raises httpx.HTTPError when the Handoff Agent cannot be reached."""
        async with httpx.AsyncClient(
            base_url=self._base_url, timeout=5.0, transport=self._transport
        ) as client:
            response = await client.get("/assignments")
        response.raise_for_status()
        return {
            row["lead_id"]: row for row in response.json() if isinstance(row, dict) and row.get("lead_id")
        }
