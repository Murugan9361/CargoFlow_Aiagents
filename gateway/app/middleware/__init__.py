"""Fixed-window rate limit per client IP, counted in Redis. Fails open if Redis is down."""
import logging
import time

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

log = logging.getLogger(__name__)


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in ("/health", "/ready") or scope["method"] == "OPTIONS":
            await self.app(scope, receive, send)
            return
        state = scope["app"].state
        is_login = scope["path"].rstrip("/") == "/auth/login"
        limit = state.settings.login_rate_limit_per_minute if is_login else state.settings.rate_limit_per_minute
        client = scope["client"][0] if scope.get("client") else "unknown"
        key = f"cargoflow:ratelimit:{'login' if is_login else 'api'}:{client}:{int(time.time() // 60)}"
        try:
            async with state.redis.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, 120)
                count, _ = await pipe.execute()
        except Exception:
            log.warning("rate limiter unavailable; allowing request")
            count = 0
        if count > limit:
            response = JSONResponse({"detail": "Too many requests"}, status_code=429, headers={"Retry-After": "60"})
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
