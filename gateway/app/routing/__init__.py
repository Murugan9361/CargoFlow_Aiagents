"""One authenticated route prefix per service, plus the aggregated health endpoint."""

import asyncio
import json
import re
import time
from typing import Any

import httpx
from cargoflow_shared.flow import RouteNotAllowed, check_route
from cargoflow_shared.logging import HEADER, get_correlation_id
from cargoflow_shared.paths import shared_file
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from app.auth import current_user
from app.config import PREFIXES

router = APIRouter(dependencies=[Depends(current_user)])
public = APIRouter()  # the only routes that need no login

_PICTURE = re.compile(r"^[A-Za-z0-9_-]{20,100}$")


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


@public.api_route("/public/instagram/{name}.jpg", methods=["GET", "HEAD"], include_in_schema=False)
async def instagram_picture(name: str, request: Request) -> Response:
    """The picture Instagram fetches while it publishes a post, which has no login to give.

    The ad agent has it for a few minutes only, under a name nobody can guess. Nothing else is public.
    """
    if not _PICTURE.match(name):
        raise HTTPException(404)
    base = request.app.state.settings.service_urls()["ad"]
    try:
        upstream = await request.app.state.http.get(f"{base}/public/instagram/{name}.jpg", timeout=15.0)
    except httpx.HTTPError:
        raise HTTPException(503, "ad-agent is unavailable") from None
    if upstream.status_code != 200:
        raise HTTPException(404)
    return Response(upstream.content, media_type="image/jpeg", headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/api/agents/health", response_model=list[AgentHealth], tags=["agents"])
async def agents_health(request: Request) -> list[AgentHealth]:
    urls = request.app.state.settings.service_urls()
    return list(await asyncio.gather(*(_probe(request.app.state.http, p, u) for p, u in urls.items())))


@router.get("/api/flow", tags=["flow"])
async def flow() -> Response:
    """The one flow definition (shared/flow/agent_flow.json), including the diagram layout."""
    return Response(shared_file("flow", "agent_flow.json").read_bytes(), media_type="application/json")


class SharedKey(BaseModel):
    api_key: str = Field(min_length=20, max_length=300, pattern=r"^\S+$", repr=False)


async def _fan_out(request: Request, method: str, body: dict[str, str] | None) -> dict[str, int | str]:
    """Sends the shared default key to every agent, which stores it encrypted in its own database."""
    urls = request.app.state.settings.service_urls()

    async def one(prefix: str, base: str) -> tuple[str, int | str]:
        try:
            r = await request.app.state.http.request(
                method, f"{base}/agent/secret/shared", json=body, timeout=10.0
            )
            return prefix, r.status_code
        except httpx.HTTPError:
            return prefix, "unavailable"

    return dict(await asyncio.gather(*(one(p, u) for p, u in urls.items())))


@router.put("/api/shared-key", tags=["flow"])
async def set_shared_key(body: SharedKey, request: Request) -> dict[str, int | str]:
    """Write-only. Off for every agent until its own use_shared_key setting is switched on."""
    return await _fan_out(request, "PUT", {"api_key": body.api_key})


@router.delete("/api/shared-key", tags=["flow"])
async def delete_shared_key(request: Request) -> dict[str, int | str]:
    return await _fan_out(request, "DELETE", None)


_HANDOFF = re.compile(r"^chat/sessions/[^/]+/handoff$")
_MESSAGES = re.compile(r"^chat/sessions/[^/]+/messages$")


def _guard_route(prefix: str, body: bytes) -> JSONResponse | None:
    """Rejects a pass that is not in agent_flow.json before it reaches the agent."""
    try:
        data = json.loads(body or b"{}")
        to, trigger = data["to"], data.get("trigger")
        score = (data.get("payload") or {}).get("score")
        check_route(prefix, to, trigger=trigger, score=score, require_score=False)
    except RouteNotAllowed as exc:
        return JSONResponse(
            {"detail": str(exc), "code": "route_not_allowed", "allowed": exc.allowed}, status_code=422
        )
    except (ValueError, KeyError, TypeError):
        return None  # a malformed body gets the agent's own validation error
    return None


def _make_proxy(prefix: str) -> Any:
    async def proxy(path: str, request: Request, user: str = Depends(current_user)) -> Response:
        base = request.app.state.settings.service_urls()[prefix]
        headers = {k: v for k in ("content-type", "accept") if (v := request.headers.get(k))}
        # Set here from the signed-in user, never copied from the client.
        headers["x-user"] = user
        headers["x-company-id"] = request.app.state.settings.company_id
        if cid := get_correlation_id():
            headers[HEADER] = cid
        if request.method == "POST" and _HANDOFF.match(path):
            body = await request.body()
            if (rejected := _guard_route(prefix, body)) is not None:
                return rejected
        if request.method == "POST" and _MESSAGES.match(path):
            # The chat reply is a server-sent event stream: pass it through as it arrives.
            try:
                upstream = await request.app.state.http.send(
                    request.app.state.http.build_request(
                        "POST", f"{base}/{path}", content=await request.body(), headers=headers, timeout=120.0
                    ),
                    stream=True,
                )
            except httpx.HTTPError:
                raise HTTPException(503, f"{prefix}-agent is unavailable") from None
            return StreamingResponse(
                upstream.aiter_bytes(),
                status_code=upstream.status_code,
                media_type=upstream.headers.get("content-type"),
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
                background=BackgroundTask(upstream.aclose),
            )
        try:
            upstream = await request.app.state.http.request(
                request.method,
                f"{base}/{path}",
                params=request.query_params,
                content=await request.body(),
                headers=headers,
                timeout=90.0 if path.startswith("studio/") else 15.0,  # writing an ad waits on the AI
            )
        except httpx.TimeoutException:
            raise HTTPException(504, f"{prefix}-agent timed out") from None
        except httpx.HTTPError:
            raise HTTPException(503, f"{prefix}-agent is unavailable") from None
        return Response(
            upstream.content, upstream.status_code, media_type=upstream.headers.get("content-type")
        )

    return proxy


for _prefix in PREFIXES:
    router.add_api_route(
        f"/api/{_prefix}/{{path:path}}",
        _make_proxy(_prefix),
        methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        include_in_schema=False,
    )
