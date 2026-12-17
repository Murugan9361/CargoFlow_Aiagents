"""One authenticated route prefix per service, plus the aggregated health endpoint."""
import asyncio
import time
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from cargoflow_shared.logging import HEADER, get_correlation_id

from app.auth import current_user
from app.config import PREFIXES

router = APIRouter(dependencies=[Depends(current_user)])


class AgentHealth(BaseModel):
    service: str
    healthy: bool
    ready: bool
    latency_ms: int | None


async def _probe(client: httpx.AsyncClient, prefix: str, base: str) -> AgentHealth:
    started = time.perf_counter()

    async def ok(path: str) -> bool:
        try:
            return (await client.get(base + path, timeout=2.0)).status_code == 200
        except httpx.HTTPError:
            return False

    healthy, ready = await asyncio.gather(ok("/health"), ok("/ready"))
    latency = int((time.perf_counter() - started) * 1000) if healthy else None
    return AgentHealth(service=f"{prefix}-agent", healthy=healthy, ready=ready, latency_ms=latency)


@router.get("/api/agents/health", response_model=list[AgentHealth], tags=["agents"])
async def agents_health(request: Request) -> list[AgentHealth]:
    urls = request.app.state.settings.service_urls()
    return list(await asyncio.gather(*(_probe(request.app.state.http, p, u) for p, u in urls.items())))


def _make_proxy(prefix: str) -> Any:
    async def proxy(path: str, request: Request) -> Response:
        base = request.app.state.settings.service_urls()[prefix]
        headers = {k: v for k in ("content-type", "accept") if (v := request.headers.get(k))}
        if cid := get_correlation_id():
            headers[HEADER] = cid
        try:
            upstream = await request.app.state.http.request(
                request.method,
                f"{base}/{path}",
                params=request.query_params,
                content=await request.body(),
                headers=headers,
                timeout=15.0,
            )
        except httpx.TimeoutException:
            raise HTTPException(504, f"{prefix}-agent timed out") from None
        except httpx.HTTPError:
            raise HTTPException(503, f"{prefix}-agent is unavailable") from None
        return Response(upstream.content, upstream.status_code, media_type=upstream.headers.get("content-type"))

    return proxy


for _prefix in PREFIXES:
    router.add_api_route(
        f"/api/{_prefix}/{{path:path}}",
        _make_proxy(_prefix),
        methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        include_in_schema=False,
    )
