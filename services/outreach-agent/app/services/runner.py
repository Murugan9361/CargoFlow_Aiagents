"""Owns the long-running parts: the Research Agent event consumer and the scheduler tick.

Automation here only ever prepares work: it receives prospects, writes drafts and schedules reminders.
Nothing is sent unless a person approved that exact email.
"""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from cargoflow_shared.agent_kit import AgentKit
from cargoflow_shared.db import make_engine, utcnow
from cargoflow_shared.events.bus import EventBus
from cargoflow_shared.events.models import Event, EventType
from redis.asyncio import Redis
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app import models as m
from app.adapters import EmailProvider
from app.adapters.handoff import HandoffClient
from app.adapters.imap import ImapMailbox, MailboxError
from app.adapters.mailer import make_mailer
from app.config import SERVICE_NAME, Settings
from app.services import crm, drafting, emails, handoffs, inbox, intake, origin, scheduling, sending
from app.services.common import (
    Conflict,
    NotEligible,
    approval_blockers,
    contact_blockers,
    email_hash,
    log,
    normalize_email,
    normalize_phone,
    runtime_settings,
)

log_ = logging.getLogger(__name__)
# Waits before trying a lead passed by another agent again: the kit itself does not retry it.
PASS_RETRY_SECONDS = (1.0, 5.0)


class Runner:
    def __init__(
        self,
        settings: Settings,
        engine: Engine | None = None,
        redis: Redis | None = None,
        writer: drafting.Writer | None = None,
        mailer: EmailProvider | None = None,
        kit: AgentKit | None = None,
        handoff_client: HandoffClient | None = None,
        prefix: str = "cargoflow",
    ) -> None:
        self.settings = settings
        self.prefix = prefix
        self._engine = engine
        self._redis = redis
        self.kit = kit
        self.handoff_client = (
            handoff_client if handoff_client is not None else HandoffClient(settings.handoff_url)
        )
        self.writer = writer or drafting.Writer(self._provider if kit is not None else None)
        self.mailer = mailer or make_mailer(settings)
        # "Draft all emails" runs in the background (the gateway gives a request 15 seconds); this is its state.
        self.draft_job: dict[str, Any] = {"state": "idle"}
        self._draft_task: asyncio.Task[None] | None = None
        # Leads a person approved while a job was running: drafted right after it, so an approval never fails.
        self._draft_queue: list[tuple[list[int], str]] = []
        # Mailbox messages that are not about an outreach email: left unread and skipped for this process.
        self._foreign_uids: set[bytes] = set()

    async def llm(self) -> Any | None:
        """The agent's model provider (Claude when a key is saved), or None. Never raises."""
        if self.kit is None:
            return None
        try:
            return await self._provider()
        except Exception:  # noqa: BLE001 - no key or no kit: the template writes
            log_.info("no LLM provider available; template and rules are used")
            return None

    async def _provider(self) -> Any:
        assert self.kit is not None
        return await self.kit.db(self.kit.make_provider)

    @property
    def engine(self) -> Engine:
        if self._engine is None:
            self._engine = self.kit.engine if self.kit is not None else make_engine()
        return self._engine

    @property
    def redis(self) -> Redis:
        if self._redis is None:
            if not self.settings.redis_url:
                raise RuntimeError("REDIS_URL is not set")
            self._redis = Redis.from_url(self.settings.redis_url)
        return self._redis

    # ---- intake -------------------------------------------------------------------------------

    async def receive(self, data: intake.ProspectIn, origin: dict[str, Any], raw: dict[str, Any] | None = None,
                      actor: str = "research_agent", draft: bool = True) -> tuple[int, bool]:  # fmt: skip
        """Stores the lead (it needs its Research origin) and, if it is valid, approved and has no email yet, writes
        its draft. A submission waiting for a person's approval is stored and never drafted.

        "No email yet" rather than "new": a retry after a failed draft must still write it.
        """

        def store() -> tuple[int, bool, bool]:
            with Session(self.engine) as session:
                prospect, created = intake.receive(session, data, origin=origin, raw=raw, actor=actor)
                if created and prospect.intake_status != m.IntakeStatus.DUPLICATE:
                    handoffs.queue_phone_data(session, prospect, actor)  # a number with no email: passed as data, consent none
                session.commit()
                return (prospect.id, created, prospect.intake_status == m.IntakeStatus.VALID
                        and prospect.approval_status == m.ApprovalStatus.APPROVED and not prospect.emails)

        prospect_id, created, needs_draft = await asyncio.to_thread(store)
        if draft and needs_draft:
            await self.draft(prospect_id)  # a draft only: a person approves its sector batch before it is sent
        return prospect_id, created

    async def on_pass(self, payload: dict[str, Any], correlation_id: str | None) -> None:
        """A hand-off arrived (the Research -> Outreach connection). It becomes a lead only if it is a complete,
        approved lead from the Research Agent; anything else is refused and the reason is shown in Events."""
        try:
            lead, proof = origin.read({**payload, "correlation_id": correlation_id})
        except origin.Rejected as exc:
            await asyncio.to_thread(self._refuse, payload, str(exc))
            return
        data = intake.from_event(lead, payload.get("lead_id"))
        for wait in PASS_RETRY_SECONDS:
            try:
                await self.receive(data, proof, raw=payload.get("payload"))
                return
            except Exception as exc:  # noqa: BLE001 - such as a database deadlock
                log_.warning("lead intake failed; trying again", extra={"lead_id": payload.get("lead_id"),
                                                                       "error": type(exc).__name__})  # fmt: skip
                await asyncio.sleep(wait)
        await self.receive(data, proof, raw=payload.get("payload"))

    def _refuse(self, payload: dict[str, Any], reason: str) -> None:
        log_.warning("lead refused: %s", reason, extra={"handoff_id": payload.get("handoff_id")})
        with Session(self.engine) as session:
            log(session, None, "research_intake", "lead.rejected", reason=reason, handoff_id=payload.get("handoff_id"),
                lead_id=payload.get("lead_id"), sender=payload.get("from"))  # fmt: skip
            session.commit()

    # ---- drafting -----------------------------------------------------------------------------

    async def draft(self, prospect_id: int, kind: str = m.EmailKind.INITIAL, attempt: int = 1,
                    actor: str = "outreach_agent") -> int | None:  # fmt: skip
        """Writes one draft. Returns the email id, or None if the prospect is not eligible or already has it."""

        def load() -> m.Prospect | None:
            with Session(self.engine, expire_on_commit=False) as session:
                p = session.get(m.Prospect, prospect_id)
                if p is not None:
                    # Everything the writer reads, loaded now: it runs after this session is closed.
                    _ = [e.sent_at for e in p.emails], list(p.responses)
                return p

        prospect = await asyncio.to_thread(load)
        if prospect is None:
            return None
        if prospect.approval_status != m.ApprovalStatus.APPROVED:
            return None  # a submission waits for a person's approval; no model call, no draft
        if kind == m.EmailKind.INITIAL and crm.sector_of(prospect) in crm.SECTORS:
            return await self._draft_crm(prospect_id, prospect, actor)
        try:
            written = await self.writer.write(prospect, kind, attempt)
        except drafting.InvalidDraft as exc:
            await asyncio.to_thread(self._mark_failed, prospect_id, f"draft could not be written: {exc}")
            return None

        def save() -> int | None:
            with Session(self.engine) as session:
                p = session.get_one(m.Prospect, prospect_id)
                try:
                    email = emails.add_draft(session, p, written, kind=kind, attempt=attempt, actor=actor)
                except (Conflict, NotEligible) as exc:
                    session.rollback()
                    log_.info("no draft written", extra={"prospect_id": prospect_id, "reason": str(exc)})
                    return None
                session.commit()
                return email.id

        return await asyncio.to_thread(save)

    async def _draft_crm(self, prospect_id: int, prospect: m.Prospect, actor: str) -> int | None:
        draft = await crm.write(prospect, await self.llm())

        def save() -> int | None:
            with Session(self.engine) as session:
                p = session.get_one(m.Prospect, prospect_id)
                try:
                    email = crm.save(session, p, draft, actor)
                except (Conflict, NotEligible) as exc:
                    session.rollback()
                    log_.info("no draft written", extra={"prospect_id": prospect_id, "reason": str(exc)})
                    return None
                session.commit()
                return email.id

        return await asyncio.to_thread(save)

    def draft_candidates(self, lead_ids: list[int] | None = None, only_missing: bool = False) -> list[int]:
        """Valid, approved leads whose initial email is missing or not yet approved (rewritten by Draft all).
        A lead that is still awaiting approval, or was rejected, is never a candidate. `only_missing` leaves out a
        lead that already has a draft (used for leads queued behind a running job)."""
        with Session(self.engine) as session:
            sent_or_queued = select(m.Email.prospect_id).where(m.Email.kind == m.EmailKind.INITIAL)
            if not only_missing:
                sent_or_queued = sent_or_queued.where(m.Email.status.notin_(crm.REWRITABLE))
            query = select(m.Prospect.id).where(
                m.Prospect.intake_status == m.IntakeStatus.VALID,
                m.Prospect.approval_status == m.ApprovalStatus.APPROVED,
                m.Prospect.id.notin_(sent_or_queued),
            )
            if lead_ids:
                query = query.where(m.Prospect.id.in_(lead_ids))
            return list(session.scalars(query.order_by(m.Prospect.id).limit(500)))

    def start_draft_all(self, lead_ids: list[int] | None, actor: str, queue: bool = False) -> dict[str, Any]:
        """Starts the background drafting job. While one is running it refuses (Conflict), or, with `queue`, keeps the
        leads and drafts them right after that job finishes (an approval must never fail because a job is busy)."""
        if self.draft_job.get("state") == "running":
            if queue and lead_ids:
                self._draft_queue.append((list(lead_ids), actor))
                return self.draft_job
            raise Conflict("Drafting is already running")
        return self._begin_draft_job(self.draft_candidates(lead_ids), actor)

    def _begin_draft_job(self, ids: list[int], actor: str) -> dict[str, Any]:
        self.draft_job = {
            "state": "running",
            "total": len(ids),
            "done": 0,
            "written": 0,
            "needs_review": 0,
            "skipped": [],
            "writer": None,
            "started_at": utcnow().isoformat(),
            "finished_at": None,
        }
        self._draft_task = asyncio.get_running_loop().create_task(self._draft_all(ids, actor))
        return self.draft_job

    def _start_queued(self) -> None:
        """Called as a job ends: starts one job for the leads queued behind it, so the next state a reader sees is
        the new job, never a gap."""
        queued, self._draft_queue = self._draft_queue, []
        if not queued:
            return
        ids = self.draft_candidates(sorted({i for batch, _ in queued for i in batch}), only_missing=True)
        if ids:
            self._begin_draft_job(ids, queued[-1][1])

    async def _draft_all(self, ids: list[int], actor: str) -> None:
        job = self.draft_job
        provider = await self.llm()
        job["writer"] = "claude" if provider is not None and not getattr(provider, "is_mock", True) else "template"
        limit = asyncio.Semaphore(3)
        db = asyncio.Lock()  # model calls run three at a time; database reads and writes one at a time

        async def one(prospect_id: int) -> None:
            async with limit:
                def load() -> m.Prospect:
                    with Session(self.engine, expire_on_commit=False) as session:
                        p = session.get_one(m.Prospect, prospect_id)
                        _ = list(p.emails)
                        return p

                async with db:
                    prospect = await asyncio.to_thread(load)
                try:
                    if prospect.approval_status != m.ApprovalStatus.APPROVED:
                        raise NotEligible("; ".join(approval_blockers(prospect)))  # before any model call
                    draft = await crm.write(prospect, provider)

                    def save() -> str:
                        with Session(self.engine) as session:
                            p = session.get_one(m.Prospect, prospect_id)
                            if blockers := contact_blockers(session, p):
                                raise NotEligible("; ".join(blockers))
                            crm.save(session, p, draft, actor)
                            session.commit()
                            return draft.meta["check"]

                    async with db:
                        check = await asyncio.to_thread(save)
                    job["written"] += 1
                    job["needs_review"] += check == "needs_review"
                except (Conflict, NotEligible) as exc:
                    job["skipped"].append({"lead_id": prospect_id, "reason": str(exc)[:200]})
                except Exception as exc:  # noqa: BLE001 - one lead must not stop the batch
                    log_.exception("draft failed", extra={"prospect_id": prospect_id})
                    job["skipped"].append({"lead_id": prospect_id, "reason": f"error: {type(exc).__name__}"})
                finally:
                    job["done"] += 1

        try:
            await asyncio.gather(*(one(i) for i in ids))
        finally:
            # "done" only after the audit entry is written, so a reader never races the last write.
            def audit() -> None:
                with Session(self.engine) as session:
                    log(
                        session,
                        None,
                        actor,
                        "drafts.generated",
                        total=job["total"],
                        written=job["written"],
                        needs_review=job["needs_review"],
                        skipped=len(job["skipped"]),
                        writer=job["writer"],
                    )
                    session.commit()

            try:
                await asyncio.to_thread(audit)
            finally:
                try:
                    self._start_queued()
                except Exception:  # noqa: BLE001 - the leads stay approved; process_pending drafts them later
                    log_.exception("queued drafting could not start; the scheduler will draft them")
                job["state"], job["finished_at"] = "done", utcnow().isoformat()

    def _mark_failed(self, prospect_id: int, reason: str) -> None:
        with Session(self.engine) as session:
            p = session.get_one(m.Prospect, prospect_id)
            p.intake_status = m.IntakeStatus.FAILED
            p.validation_errors = [*p.validation_errors, reason]
            log(session, p, "outreach_agent", "prospect.failed", reason=reason)
            session.commit()

    async def process_pending(
        self, sector: str | None = None, limit: int = 100, actor: str = "outreach_agent"
    ) -> list[int]:
        """Writes the initial draft for every valid prospect that has none yet (safe to repeat)."""

        def ids() -> list[int]:
            with Session(self.engine) as session:
                query = (
                    select(m.Prospect.id)
                    .where(
                        m.Prospect.intake_status == m.IntakeStatus.VALID,
                        m.Prospect.approval_status == m.ApprovalStatus.APPROVED,
                        m.Prospect.response_status == m.ResponseStatus.NONE,
                        m.Prospect.id.notin_(
                            select(m.Email.prospect_id).where(m.Email.kind == m.EmailKind.INITIAL)
                        ),
                    )
                    .order_by(m.Prospect.id)
                    .limit(limit)
                )
                if sector:
                    query = query.where(m.Prospect.sector == sector)
                return list(session.scalars(query))

        drafted = []
        for prospect_id in await asyncio.to_thread(ids):
            if (email_id := await self.draft(prospect_id, actor=actor)) is not None:
                drafted.append(email_id)
        return drafted

    # ---- sending --------------------------------------------------------------------------------

    # ---- events -----------------------------------------------------------------------------

    async def on_deletion(self, event: Event) -> None:
        deleted = await asyncio.to_thread(self.delete_person, event.payload)
        log_.info("delete-my-data handled", extra={"prospects_deleted": deleted})

    def delete_person(self, payload: dict[str, Any]) -> int:
        """Deletes the person's prospects and keeps only a hashed opt-out, so they are never emailed again."""
        email = normalize_email(payload.get("email"))
        phone = normalize_phone(payload.get("phone"))
        if not email and not phone:
            return 0
        deleted = 0
        with Session(self.engine) as session:
            if email and (h := email_hash(email)):
                session.add(m.Unsubscribe(hash=h, source="deletion_request"))
            for p in session.scalars(select(m.Prospect)):
                p_phone = normalize_phone(p.phone)
                same_email = email is not None and p.email == email
                same_phone = phone is not None and p_phone is not None and p_phone[-10:] == phone[-10:]
                if not (same_email or same_phone):
                    continue
                if p.email and p.email != email and (h := email_hash(p.email)):
                    session.add(m.Unsubscribe(hash=h, source="deletion_request"))
                session.delete(p)
                deleted += 1
            session.add(m.Activity(prospect_id=None, actor="compliance", action="prospect.deleted_on_request",
                                   detail={"count": deleted}))  # fmt: skip
            session.commit()
        return deleted

    async def flush_outbox(self) -> int:
        bus = EventBus(self.redis, SERVICE_NAME, prefix=self.prefix)
        published = 0
        with Session(self.engine) as session:
            rows = session.scalars(
                select(m.OutboxEvent)
                .where(m.OutboxEvent.published_at.is_(None))
                .order_by(m.OutboxEvent.id)
                .limit(100)
            ).all()
            for row in rows:
                await bus.publish(
                    Event(
                        type=EventType(row.type),
                        source=SERVICE_NAME,
                        payload=row.payload,
                        idempotency_key=row.idempotency_key,
                        occurred_at=row.created_at.replace(tzinfo=UTC),
                    )
                )
                row.published_at = utcnow()
                session.commit()
                published += 1
        return published

    async def consume(self, stop: asyncio.Event) -> None:
        handlers: dict[EventType, Any] = {
            EventType.LEAD_DELETION_REQUESTED: self.on_deletion,
        }
        await EventBus(self.redis, SERVICE_NAME, prefix=self.prefix).run(handlers, stop)

    # ---- scheduler ----------------------------------------------------------------------------

    async def tick(self, now: datetime | None = None) -> dict[str, int]:
        """One pass of all time-driven work. Each step is isolated: one failing step does not stop the rest."""
        now = now or utcnow()
        done: dict[str, int] = {}

        def plan() -> list[scheduling.DraftJob]:
            with Session(self.engine) as session:
                done["no_response"] = scheduling.mark_no_response(session, self.settings, now)
                jobs = scheduling.plan_reengagement(session, self.settings, now)
                jobs += scheduling.plan_follow_ups(session, self.settings, now)
                session.commit()
                return jobs

        steps: list[tuple[str, Any]] = [
            # One email per gap at most: the paced queue (send_loop) does the same between ticks.
            ("sent", lambda: asyncio.to_thread(sending.send_next, self.engine, self.settings, self.mailer, now)),
            ("drafted_initial", lambda: self._count(self.process_pending())),
        ]
        for name, step in steps:
            try:
                done[name] = await step()
            except Exception:  # noqa: BLE001
                log_.exception("scheduler step failed; will retry", extra={"step": name})
        try:
            jobs = await asyncio.to_thread(plan)
            done["drafted_scheduled"] = 0
            for job in jobs:
                if await self.draft(job.prospect_id, job.kind, job.attempt) is not None:
                    done["drafted_scheduled"] += 1
        except Exception:  # noqa: BLE001
            log_.exception("scheduling step failed; will retry")
        if self.kit is not None:
            try:
                done["handoffs_delivered"] = await handoffs.deliver_pending(self.kit, self.engine)
                done["handoffs_updated"] = await handoffs.refresh(self.kit, self.engine, self.handoff_client)
            except (httpx.HTTPError, Exception):  # noqa: BLE001
                log_.exception("handoff step failed; will retry")
        return done

    @staticmethod
    async def _count(coro: Any) -> int:
        return len(await coro)

    async def send_loop(self, stop: asyncio.Event, every: float = 5) -> None:
        """The paced send queue. Each step sends at most one email; pause, limit and gap are checked inside."""
        while not stop.is_set():
            try:
                await asyncio.to_thread(sending.send_next, self.engine, self.settings, self.mailer)
            except Exception:  # noqa: BLE001
                log_.exception("send step failed; will retry")
            try:
                await asyncio.wait_for(stop.wait(), timeout=every)
            except TimeoutError:
                pass

    async def inbox_loop(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            if self.settings.imap_configured:
                try:
                    await self.poll_inbox()
                except Exception:  # noqa: BLE001
                    log_.exception("mailbox poll failed; will retry")
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.settings.imap_poll_seconds)
            except TimeoutError:
                pass

    def _mailbox(self) -> ImapMailbox:
        s = self.settings
        return ImapMailbox(s.imap_host, s.imap_port, s.imap_username, s.imap_password, s.imap_folder)

    async def poll_inbox(self, mailbox: ImapMailbox | None = None) -> dict[str, Any]:
        """Reads unread mail once: bounces, auto-replies and replies to outreach emails are recorded."""
        if mailbox is None and not self.settings.imap_configured:
            return {"configured": False, "processed": 0, "result": "IMAP is not configured"}
        box = mailbox or self._mailbox()

        def since() -> Any:
            with Session(self.engine) as session:
                first = session.scalar(select(m.Email.sent_at).where(m.Email.sent_at.is_not(None))
                                       .order_by(m.Email.sent_at).limit(1))  # fmt: skip
            return (first - timedelta(days=1)).date() if first else None

        def fetch() -> list[tuple[bytes, bytes]]:
            with box:
                return box.unseen(since())

        counts: dict[str, int] = {}
        matched: list[bytes] = []
        try:
            messages = [x for x in await asyncio.to_thread(fetch) if x[0] not in self._foreign_uids]
        except MailboxError as exc:
            await asyncio.to_thread(self._poll_done, str(exc))
            raise
        provider = None
        for uid, raw in messages:
            item = inbox.parse(raw)
            hit = await asyncio.to_thread(self._lookup, item)
            if hit is None:
                self._foreign_uids.add(uid)
                continue
            email_id, organisation = hit
            result, by = None, "rules"
            if item.kind == "reply":
                provider = provider or await self.llm()
                result, by = await inbox.classify(item.text, organisation, provider)
            outcome = await asyncio.to_thread(self._store, email_id, item, result, by)
            counts[outcome] = counts.get(outcome, 0) + 1
            matched.append(uid)

        def mark() -> None:
            with box:
                for uid in matched:
                    box.mark_seen(uid)

        if matched:
            await asyncio.to_thread(mark)
        summary = ", ".join(f"{v} {k}" for k, v in counts.items()) or "no new outreach mail"
        await asyncio.to_thread(self._poll_done, summary)
        return {"configured": True, "processed": len(matched), "result": summary}

    def _lookup(self, item: inbox.Incoming) -> tuple[int, str] | None:
        with Session(self.engine) as session:
            found = inbox.match(session, item)
            return (found.id, found.prospect.company_name) if found else None

    def _store(self, email_id: int, item: inbox.Incoming, result: inbox.ReplyClass | None, by: str) -> str:
        with Session(self.engine) as session:
            row = session.get_one(m.Email, email_id)
            if item.kind == "bounce":
                outcome = inbox.apply_bounce(session, row, item)
            elif item.kind == "auto_reply":
                outcome = inbox.apply_auto_reply(session, row, item)
            else:
                assert result is not None
                outcome = inbox.apply_reply(session, row, item, result, by)
            session.commit()
            return outcome

    def _poll_done(self, result: str) -> None:
        with Session(self.engine) as session:
            cfg = runtime_settings(session, self.settings)
            cfg.imap_last_poll_at, cfg.imap_last_result = utcnow(), result[:255]
            session.commit()

    async def schedule(self, stop: asyncio.Event) -> None:
        recovered = False
        while not stop.is_set():
            if not recovered:
                try:
                    await asyncio.to_thread(sending.recover_interrupted, self.engine)
                    recovered = True
                except Exception:  # noqa: BLE001
                    log_.exception("recovery failed; will retry")
            await self.tick()
            try:
                await self.flush_outbox()
            except Exception:  # noqa: BLE001
                log_.exception("outbox flush failed; will retry")
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.settings.tick_seconds)
            except TimeoutError:
                pass
