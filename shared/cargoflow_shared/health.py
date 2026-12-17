"""/health and /ready router factory."""
from collections.abc import Awaitable, Callable, Mapping
from inspect import isawaitable

from fastapi import APIRouter, Response
from starlette.concurrency import run_in_threadpool

from cargoflow_shared.schemas import HealthResponse, ReadyResponse

Check = Callable[[], bool] | Callable[[], Awaitable[bool]]


def health_router(service: str, checks: Mapping[str, Check]) -> APIRouter:
    router = APIRouter(tags=["health"])

    @router.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(service=service)

    @router.get("/ready", response_model=ReadyResponse, responses={503: {"model": ReadyResponse}})
    async def ready(response: Response) -> ReadyResponse:
        results: dict[str, bool] = {}
        for name, check in checks.items():
            try:
                value = await run_in_threadpool(check)
                results[name] = bool(await value) if isawaitable(value) else bool(value)
            except Exception:
                results[name] = False
        ok = all(results.values())
        response.status_code = 200 if ok else 503
        return ReadyResponse(status="ready" if ok else "not_ready", service=service, checks=results)

    return router
