"""Background loops: send queued replies, publish outbox events, consume deletion requests."""
import asyncio
import logging

from redis.asyncio import Redis
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from cargoflow_shared.db import utcnow
from cargoflow_shared.events.bus import EventBus
from cargoflow_shared.events.models import Event, EventType

from app import models as m
from app.config import SERVICE_NAME
from app.services import conversations, followups

log = logging.getLogger(__name__)


async def publish_pending(engine: Engine, bus: EventBus) -> None:
    with Session(engine) as session:
        rows = session.scalars(
            select(m.OutboxEvent)
            .where(m.OutboxEvent.published_at.is_(None))
            .order_by(m.OutboxEvent.id)
            .with_for_update(skip_locked=True)
        ).all()
        for row in rows:
            await bus.publish(Event(
                type=EventType(row.type), source=SERVICE_NAME,
                payload=row.payload, idempotency_key=row.idempotency_key,
            ))
            row.published_at = utcnow()
        session.commit()


async def run(engine: Engine, redis_url: str, provider, stop: asyncio.Event) -> None:
    redis = Redis.from_url(redis_url)
    bus = EventBus(redis, SERVICE_NAME)

    async def on_deletion(event: Event) -> None:
        conversations.delete_person(engine, event.payload.get("phone"))

    async def queue_followups() -> None:
        nonlocal next_followup_check
        now = asyncio.get_running_loop().time()
        if now >= next_followup_check:
            next_followup_check = now + 60
            followups.queue_due(engine, provider=provider.name)

    next_followup_check = 0.0

    async def loop() -> None:
        while not stop.is_set():
            for job in (lambda: conversations.send_pending(engine, provider), lambda: publish_pending(engine, bus), queue_followups):
                try:
                    await job()
                except Exception:
                    log.exception("background job failed; will retry")
            await asyncio.sleep(1)

    try:
        await asyncio.gather(loop(), bus.run({EventType.LEAD_DELETION_REQUESTED: on_deletion}, stop))
    finally:
        await redis.aclose()
