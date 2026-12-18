"""Handoffs over the real Redis Streams: sender log, receiver inbox, and agents failing alone."""

import os
import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from cargoflow_shared.events import EventBus, EventType
from cargoflow_shared.flow import RouteNotAllowed
from redis.asyncio import Redis
from sqlalchemy import select
from tests.kit_helpers import Rig

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def redis() -> AsyncIterator[Redis]:
    client = Redis.from_url(os.environ["TEST_REDIS_URL"])
    yield client
    await client.aclose()


@pytest_asyncio.fixture
async def prefix(redis: Redis) -> AsyncIterator[str]:
    value = f"cargoflow-test-{uuid.uuid4().hex}"
    yield value
    keys = [k async for k in redis.scan_iter(f"{value}:*")]
    if keys:
        await redis.delete(*keys)


async def receive(rig: Rig, redis: Redis, prefix: str) -> int:
    bus = EventBus(redis, rig.kit.spec.service, prefix=prefix)
    await bus.subscribe([EventType.LEAD_HANDOFF])
    return await bus.consume_once({EventType.LEAD_HANDOFF: rig.kit.on_event})


async def inbox(rig: Rig) -> list:
    m = rig.kit.m
    return await rig.kit.db(
        lambda s: [
            (i.lead_id, i.from_agent, i.kind, i.trigger, i.correlation_id, i.status)
            for i in s.scalars(select(m.InboxItem))
        ]
    )


async def test_a_pass_lands_in_the_receivers_inbox_once(redis: Redis, prefix: str) -> None:
    sender, receiver = Rig("whatsapp", redis=redis, prefix=prefix), Rig("handoff", redis=redis, prefix=prefix)
    sent = await sender.kit.pass_lead(
        lead_id="L1", to="handoff", reason="lead asked for a price", trigger="asks_price"
    )
    assert sent["status"] == "sent"
    assert await receive(receiver, redis, prefix) == 1
    assert await inbox(receiver) == [
        ("L1", "whatsapp", "escalation", "asks_price", sent["correlation_id"], "waiting")
    ]
    assert await receive(receiver, redis, prefix) == 0  # already handled: no second copy


async def test_an_event_for_another_agent_is_ignored(redis: Redis, prefix: str) -> None:
    sender, other = Rig("research", redis=redis, prefix=prefix), Rig("calling", redis=redis, prefix=prefix)
    await sender.kit.pass_lead(lead_id="L1", to="outreach", reason="20 companies")
    await receive(other, redis, prefix)
    assert await inbox(other) == []


async def test_one_agent_being_down_does_not_stop_the_others(redis: Redis, prefix: str) -> None:
    whatsapp = Rig("whatsapp", redis=redis, prefix=prefix)
    calling, handoff = Rig("calling", redis=redis, prefix=prefix), Rig("handoff", redis=redis, prefix=prefix)
    first = await whatsapp.kit.pass_lead(lead_id="L1", to="calling", reason="wants a call")  # calling is down
    second = await whatsapp.kit.pass_lead(lead_id="L2", to="handoff", reason="upset", trigger="upset")
    assert first["status"] == second["status"] == "sent"
    assert await receive(handoff, redis, prefix) >= 1  # the others keep running
    assert [row[0] for row in await inbox(handoff)] == ["L2"]
    assert await inbox(calling) == []
    await receive(calling, redis, prefix)  # calling comes back and finds its lead waiting
    assert [row[0] for row in await inbox(calling)] == ["L1"]


async def test_a_switched_off_agent_still_collects_its_inbox(redis: Redis, prefix: str) -> None:
    sender, receiver = Rig("research", redis=redis, prefix=prefix), Rig(
        "outreach", redis=redis, prefix=prefix
    )
    receiver.client.put("/agent/settings", json={"enabled": False})
    await sender.kit.pass_lead(lead_id="L1", to="outreach", reason="list ready")
    await receive(receiver, redis, prefix)
    assert [r[0] for r in await inbox(receiver)] == ["L1"]
    assert receiver.client.get("/inbox").json()["waiting"] == 1


async def test_qualifier_nurture_loop(redis: Redis, prefix: str) -> None:
    qualifier, nurture = Rig("qualifier", redis=redis, prefix=prefix), Rig(
        "nurture", redis=redis, prefix=prefix
    )
    await qualifier.kit.pass_lead(lead_id="L1", to="nurture", reason="scored 55", payload={"score": 55})
    await receive(nurture, redis, prefix)
    assert [r[:3] for r in await inbox(nurture)] == [("L1", "qualifier", "normal")]
    await nurture.kit.pass_lead(
        lead_id="L1", to="qualifier", reason="lead replied, re-score"
    )  # re-score on reply
    await receive(qualifier, redis, prefix)
    assert [r[:3] for r in await inbox(qualifier)] == [("L1", "nurture", "normal")]


async def test_the_sender_log_and_the_receiver_inbox_share_one_correlation_id(
    redis: Redis, prefix: str
) -> None:
    sender, receiver = Rig("qualifier", redis=redis, prefix=prefix), Rig(
        "handoff", redis=redis, prefix=prefix
    )
    sent = await sender.kit.pass_lead(lead_id="L1", to="handoff", reason="scored 82", payload={"score": 82})
    await receive(receiver, redis, prefix)
    [(_, _, _, _, correlation_id, _)] = await inbox(receiver)
    assert correlation_id == sent["correlation_id"]


async def test_a_pass_outside_the_flow_never_reaches_redis(redis: Redis, prefix: str) -> None:
    sender = Rig("research", redis=redis, prefix=prefix)
    with pytest.raises(RouteNotAllowed):
        await sender.kit.pass_lead(lead_id="L1", to="whatsapp", reason="skip ahead")
    assert await redis.xlen(f"{prefix}:events:{EventType.LEAD_HANDOFF}") == 0
    assert await sender.kit.db(lambda s: s.scalar(select(sender.kit.m.HandoffLog.id))) is None
