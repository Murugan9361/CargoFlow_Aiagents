from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis
from sqlalchemy import Engine

from cargoflow_shared.db import make_engine, ping
from cargoflow_shared.health import health_router
from cargoflow_shared.logging import CorrelationIdMiddleware, configure_logging

from app import auth, routing
from app.config import SERVICE_NAME, Settings
from app.middleware import RateLimitMiddleware


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()  # type: ignore[call-arg]
    engine: Engine | None = None

    def database_ready() -> bool:
        nonlocal engine
        if engine is None:
            engine = make_engine()
        return ping(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(SERVICE_NAME)
        app.state.http = httpx.AsyncClient()
        yield
        await app.state.http.aclose()
        await app.state.redis.aclose()
        if engine is not None:
            engine.dispose()

    app = FastAPI(title="CargoFlow gateway", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.redis = Redis.from_url(settings.redis_url, socket_connect_timeout=1, socket_timeout=1)

    async def redis_ready() -> bool:
        return bool(await app.state.redis.ping())

    app.include_router(health_router(SERVICE_NAME, {"mysql": database_ready, "redis": redis_ready}))
    app.include_router(auth.router)
    app.include_router(routing.router)

    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(CorrelationIdMiddleware)
    return app


