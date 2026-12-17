"""Redis Streams event bus.

One stream per event type, one consumer group per service, so every subscribed
service gets its own copy of an event. Delivery is at-least-once:

* a handler that raises leaves the message pending; it is reclaimed and retried
  after `retry_after_ms`, up to `max_attempts`, then moved to a dead-letter stream
* an idempotency key that a group has already completed is acknowledged and skipped
* a crash after the handler finished but before the key was saved re-runs the
  handler, so handlers with external side effects must still be idempotent
"""
import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from pydantic import ValidationError
from redis.asyncio import Redis
from redis.exceptions import ResponseError

from cargoflow_shared.events.models import Event, EventType
from cargoflow_shared.logging import correlation_scope

log = logging.getLogger(__name__)
Handler = Callable[[Event], Awaitable[None]]


class EventBus:
    def __init__(
        self,
        redis: Redis,
        group: str,
        *,
        consumer: str | None = None,
        prefix: str = "cargoflow",
        max_attempts: int = 5,
        retry_after_ms: int = 30_000,
        lock_ttl_ms: int = 300_000,
        dedupe_ttl_s: int = 7 * 24 * 3600,
    ) -> None:
        self.redis = redis
        self.group = group
        self.consumer = consumer or f"{group}-{uuid.uuid4().hex[:8]}"
        self.prefix = prefix
        self.max_attempts = max_attempts
        self.retry_after_ms = retry_after_ms
        self.lock_ttl_ms = lock_ttl_ms
        self.dedupe_ttl_s = dedupe_ttl_s

    def stream(self, event_type: EventType | str) -> str:
        return f"{self.prefix}:events:{event_type}"

    @property
    def dead_letter_stream(self) -> str:
        return f"{self.prefix}:dead:{self.group}"

    async def publish(self, event: Event) -> str:
        message_id = await self.redis.xadd(self.stream(event.type), {"event": event.model_dump_json()})
        return _text(message_id)

    async def subscribe(self, event_types: list[EventType]) -> None:
        for event_type in event_types:
            try:
                await self.redis.xgroup_create(self.stream(event_type), self.group, id="0", mkstream=True)
            except ResponseError as exc:
                if "BUSYGROUP" not in str(exc):
                    raise

    async def consume_once(
        self, handlers: Mapping[EventType, Handler], *, count: int = 10, block_ms: int | None = None
    ) -> int:
        """Retries due messages, then reads new ones. Returns how many were handled successfully."""
        handled = 0
        for event_type, handler in handlers.items():
            stream = self.stream(event_type)
            claimed = await self.redis.xautoclaim(
                stream, self.group, self.consumer, min_idle_time=self.retry_after_ms, count=count
            )
            for message_id, fields in claimed[1]:
                pending = await self.redis.xpending_range(
                    stream, self.group, min=message_id, max=message_id, count=1
                )
                deliveries = pending[0]["times_delivered"] if pending else 1
                if deliveries > self.max_attempts:
                    await self._dead_letter(stream, message_id, fields, "max_attempts_exceeded")
                else:
                    handled += await self._process(stream, message_id, fields, handler)

        by_stream = {self.stream(t): h for t, h in handlers.items()}
        batches = await self.redis.xreadgroup(
            self.group, self.consumer, {s: ">" for s in by_stream}, count=count, block=block_ms
        )
        for raw_stream, messages in batches or []:
            stream = _text(raw_stream)
            for message_id, fields in messages:
                handled += await self._process(stream, message_id, fields, by_stream[stream])
        return handled

    async def run(self, handlers: Mapping[EventType, Handler], stop: asyncio.Event) -> None:
        subscribed = False
        while not stop.is_set():
            try:
                if not subscribed:
                    await self.subscribe(list(handlers))
                    subscribed = True
                await self.consume_once(handlers, block_ms=1000)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("event loop error; retrying")
                subscribed = False
                await asyncio.sleep(1)

    async def _process(self, stream: str, message_id: Any, fields: Mapping[Any, Any], handler: Handler) -> int:
        raw = fields.get("event", fields.get(b"event"))
        try:
            event = Event.model_validate_json(raw)
        except (ValidationError, TypeError):
            await self._dead_letter(stream, message_id, fields, "invalid_event")
            return 0

        done_key = f"{self.prefix}:done:{self.group}:{event.idempotency_key}"
        lock_key = f"{self.prefix}:lock:{self.group}:{event.idempotency_key}"
        if await self.redis.exists(done_key):
            await self.redis.xack(stream, self.group, message_id)
            return 0
        if not await self.redis.set(lock_key, self.consumer, nx=True, px=self.lock_ttl_ms):
            return 0  # another worker has it; stays pending and is looked at again later

        try:
            with correlation_scope(event.correlation_id):
                try:
                    await handler(event)
                except Exception:
                    log.exception("handler failed", extra={"event_type": str(event.type), "event_id": str(event.id)})
                    return 0
            async with self.redis.pipeline(transaction=True) as pipe:
                pipe.set(done_key, "1", ex=self.dedupe_ttl_s)
                pipe.xack(stream, self.group, message_id)
                await pipe.execute()
            return 1
        finally:
            await self.redis.delete(lock_key)

    async def _dead_letter(self, stream: str, message_id: Any, fields: Mapping[Any, Any], reason: str) -> None:
        entry = {_text(k): _text(v) for k, v in (fields or {}).items()}
        entry |= {"reason": reason, "source_stream": stream, "source_id": _text(message_id)}
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.xadd(self.dead_letter_stream, entry)
            pipe.xack(stream, self.group, message_id)
            await pipe.execute()
        log.error("event moved to dead letter", extra={"reason": reason, "stream": stream})


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)
