"""Runs against the real Redis container."""
import asyncio
import os
import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from redis.asyncio import Redis

from cargoflow_shared.events import Event, EventBus, EventType

pytestmark = pytest.mark.integration
T = EventType.CALL_REQUESTED


@pytest_asyncio.fixture
async def redis() -> AsyncIterator[Redis]:
    client = Redis.from_url(os.environ["TEST_REDIS_URL"], decode_responses=True)
    yield client
    await client.aclose()


@pytest_asyncio.fixture
async def prefix(redis: Redis) -> AsyncIterator[str]:
    value = f"cargoflow-test-{uuid.uuid4().hex}"
    yield value
    keys = [k async for k in redis.scan_iter(f"{value}:*")]
    if keys:
        await redis.delete(*keys)


def bus_for(redis: Redis, prefix: str, group: str = "calling") -> EventBus:
    return EventBus(redis, group, prefix=prefix, max_attempts=3, retry_after_ms=50)


def event(**kwargs: str) -> Event:
    return Event(type=T, source="test", payload={"lane": "Chennai-Singapore"}, **kwargs)


async def test_publish_and_consume(redis: Redis, prefix: str) -> None:
    bus, seen = bus_for(redis, prefix), []

    async def handler(e: Event) -> None:
        seen.append(e)

    await bus.subscribe([T])
    sent = event(correlation_id="corr-1")
    await bus.publish(sent)
    assert await bus.consume_once({T: handler}) == 1
    assert seen == [sent]
    assert (await redis.xpending(bus.stream(T), "calling"))["pending"] == 0


async def test_each_service_gets_its_own_copy(redis: Redis, prefix: str) -> None:
    a, b, seen = bus_for(redis, prefix, "outreach"), bus_for(redis, prefix, "nurture"), []

    async def handler(e: Event) -> None:
        seen.append(e.id)

    await a.subscribe([T])
    await b.subscribe([T])
    await a.publish(event())
    await a.consume_once({T: handler})
    await b.consume_once({T: handler})
    assert len(seen) == 2


async def test_same_idempotency_key_runs_once(redis: Redis, prefix: str) -> None:
    bus, calls = bus_for(redis, prefix), 0

    async def handler(e: Event) -> None:
        nonlocal calls
        calls += 1

    await bus.subscribe([T])
    await bus.publish(event(idempotency_key="wamid.123"))
    await bus.publish(event(idempotency_key="wamid.123"))
    await bus.consume_once({T: handler})
    assert calls == 1
    assert (await redis.xpending(bus.stream(T), "calling"))["pending"] == 0


async def test_failed_handler_is_retried(redis: Redis, prefix: str) -> None:
    bus, calls = bus_for(redis, prefix), 0

    async def flaky(e: Event) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("temporary")

    await bus.subscribe([T])
    await bus.publish(event())
    assert await bus.consume_once({T: flaky}) == 0
    await asyncio.sleep(0.1)
    assert await bus.consume_once({T: flaky}) == 1
    assert calls == 2


async def test_goes_to_dead_letter_after_max_attempts(redis: Redis, prefix: str) -> None:
    bus, calls = bus_for(redis, prefix), 0

    async def broken(e: Event) -> None:
        nonlocal calls
        calls += 1
        raise RuntimeError("always")

    await bus.subscribe([T])
    await bus.publish(event())
    for _ in range(6):
        await bus.consume_once({T: broken})
        await asyncio.sleep(0.1)
    assert calls == 3
    dead = await redis.xrange(bus.dead_letter_stream)
    assert [fields["reason"] for _, fields in dead] == ["max_attempts_exceeded"]


async def test_malformed_event_goes_to_dead_letter(redis: Redis, prefix: str) -> None:
    bus = bus_for(redis, prefix)

    async def handler(e: Event) -> None:
        raise AssertionError("must not be called")

    await bus.subscribe([T])
    await redis.xadd(bus.stream(T), {"event": "not json"})
    await bus.consume_once({T: handler})
    dead = await redis.xrange(bus.dead_letter_stream)
    assert [fields["reason"] for _, fields in dead] == ["invalid_event"]
