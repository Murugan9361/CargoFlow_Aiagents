"""The Research Agent's kit with one extra rule: only approved research results reach Outreach.

Every route to Outreach ends in pass_lead (the Send button, the chat, and the generic
/chat/sessions/{id}/handoff endpoint) and every publication ends in deliver (including retries and
/handoffs/{id}/approve). The rule is applied in both, so the shared kit needs no change.
"""

import asyncio
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cargoflow_shared.agent_kit import AgentKit, KitError
from cargoflow_shared.flow import RouteNotAllowed

from cargoflow_shared.db import utcnow
from cargoflow_shared.events.bus import EventBus
from cargoflow_shared.events.models import EventType

from app import ai, approvalmode, toolmodel
from app import models as rm
from app.services import gate, review

OUTREACH = "outreach"
# The pass is on its way or has arrived: it cannot be taken back, and is never made twice.
GONE = ("pending_delivery", "sent")


class ResearchKit(AgentKit):
    def __init__(
        self,
        *args: Any,
        order_reply: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        websites: Callable[[str], list[str]] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.order_reply, self.websites = order_reply, websites
        # One decision or send at a time, so a rejection cannot slip in between a check and its pass.
        # The service runs as a single process.
        self.review_lock = asyncio.Lock()
        # One approval or send per run at a time: a double click or a repeated chat message waits its turn and
        # then finds the work already done.
        self.gate_lock = asyncio.Lock()

    # ---- the chat's AI -------------------------------------------------------------------------

    def make_provider(self, s: Session) -> Any:
        """The agent's own key reads the owner's message. With no key there is no reader at all:
        the chat says so and returns no results. Nothing falls back to fixed rules or made-up data."""
        row = self.settings(s)
        key, _ = self.resolve_key(s)
        if key is None:
            raise KitError(409, ai.NO_KEY)
        shared = self.provider_factory(row.provider, row.model, key)
        # The chat needs a model that can call tools. A provider that already can (the tests') is used as it is.
        tool_model = shared if hasattr(shared, "turn") else toolmodel.build(row.provider, row.model, key)
        return ai.ModelReader(shared, order_reply=self.order_reply, websites=self.websites, tool_model=tool_model)

    def contact_provider(self, s: Session, model: str = "") -> Any:
        """The agent's own key and provider, for reading fetched page text. `model` (from config) may name a
        faster, cheaper model of the same provider. None if there is no key: then no model is used at all."""
        from cargoflow_shared.llm import providers as llm

        row = self.settings(s)
        key, _ = self.resolve_key(s)
        if key is None:
            return None
        chosen = model if model and model in llm.models_for(row.provider) else row.model
        return self.provider_factory(row.provider, chosen, key)

    def settings_view(self, s: Session) -> dict[str, Any]:
        view = super().settings_view(s)
        keyed = self.resolve_key(s)[0] is not None
        return view | {
            "llm_mode": "live" if keyed else "no_key",
            "llm_mode_note": "using the agent key" if keyed else ai.NO_KEY,
        }

    def passes(self, s: Session, lead: str) -> list[Any]:
        """This lead's passes to Outreach, newest first."""
        log = self.m.HandoffLog
        return list(
            s.scalars(select(log).where(log.lead_id == lead, log.to_target == OUTREACH).order_by(log.created_at.desc()))
        )

    def _outreach_payload(self, s: Session, lead: str) -> dict[str, Any]:
        company_id = review.company_id_of(lead)
        if company_id is None:
            raise review.ReviewError("Only approved research results can be sent to Outreach.")
        return review.outreach_payload(s, company_id)

    async def pass_lead(self, **kwargs: Any) -> dict[str, Any]:
        if kwargs["to"] != OUTREACH:
            return await super().pass_lead(**kwargs)
        async with self.review_lock:
            return await self._pass_to_outreach(**kwargs)

    async def _pass_to_outreach(self, **kwargs: Any) -> dict[str, Any]:
        lead = kwargs["lead_id"]

        def check(s: Session) -> tuple[dict[str, Any], dict[str, Any] | None]:
            payload = self._outreach_payload(s, lead)
            open_pass = next((p for p in self.passes(s, lead) if p.status != "rejected"), None)
            return payload, self.handoff_view(open_pass) if open_pass else None

        try:
            # Whatever payload the caller sent is thrown away: it is built from the database.
            kwargs["payload"], existing = await self.db(check)
        except review.ReviewError as exc:
            raise RouteNotAllowed(str(exc), allowed=[]) from None
        return existing or await super().pass_lead(**kwargs)

    async def deliver(self, handoff_id: str) -> dict[str, Any]:
        def stop_if_unapproved(s: Session) -> dict[str, Any] | None:
            row = s.get(self.m.HandoffLog, handoff_id)
            if row.to_target != OUTREACH:
                return None
            try:
                self._outreach_payload(s, row.lead_id)
            except review.ReviewError as exc:
                row.status = "rejected"
                self.audit(s, "system", "handoff.blocked", handoff_id=handoff_id, reason=str(exc))
                return self.handoff_view(row)
            return None

        return await self.db(stop_if_unapproved) or await super().deliver(handoff_id)

    async def decide_result(self, company_id: int, decision: str, actor: str) -> None:
        def go(s: Session) -> None:
            if decision == review.REJECTED:
                passes = self.passes(s, review.lead_id(company_id))
                if any(p.status in GONE for p in passes):
                    raise review.ReviewError("This lead has already been sent to Outreach and cannot be rejected.")
                for waiting in (p for p in passes if p.status == "pending_approval"):
                    waiting.status = "rejected"
            review.set_decision(s, company_id, decision, actor)
            self.audit(s, actor, f"result.{decision}", company_id=company_id)

        async with self.review_lock:
            await self.db(go)

    async def send_to_outreach(self, company_id: int, actor: str) -> dict[str, Any]:
        def check(s: Session) -> str:
            company, _ = review.find(s, company_id)
            return f"Approved research result: {company.name}"[:300]

        reason = await self.db(check)
        try:
            sent = await self.pass_lead(lead_id=review.lead_id(company_id), to=OUTREACH, reason=reason, actor=actor)
        except RouteNotAllowed as exc:
            raise review.ReviewError(str(exc)) from None
        if sent["status"] == "pending_approval":  # the connection asks for approval, and the owner just gave it
            sent = await self.decide(sent["id"], True, actor)
        return sent

    # ---- the approval gate: whole-run decisions ------------------------------------------------

    # Set by the service: async (company_ids) -> {company_id: why it could not be re-checked}. Reads again, before
    # sending, any organisation whose stored result is older than the configured age.
    rechecker: Any = None
    recheck_days: float = 30.0

    async def approve_run(
        self, run_id: int, company_ids: list[int] | None, actor: str, via: str = "page", batch: int | None = None,
    ) -> dict[str, Any]:
        """Approves Verified rows of a run and sends exactly those to Outreach, once each.

        `company_ids` None means every Verified row that is waiting. An Unverified row is never approved: it is
        skipped with its reason. Calling this again (double click, retry, a repeated chat message) sends nothing twice."""
        async with self.gate_lock:
            def plan(s: Session) -> dict[str, Any]:
                run = s.get(rm.ResearchRun, run_id)
                if run is None:
                    raise gate.GateError("No such run.", 404)
                state = gate.stored_state(s, run)
                rows = {r["id"]: r for r in gate.numbered(s, run_id)}
                early = False
                if batch is not None:
                    # One batch of a large search. Its Verified rows may be approved as soon as they are saved (Verify and
                    # Review are over for them), while later batches, or the rest of this one, are still being collected.
                    known = {b["number"]: b for b in gate.batches(s, run, list(rows.values()))}
                    if batch not in known and not any(r["batch"] == batch for r in rows.values()):
                        raise gate.GateError(f"There is no batch {batch} in this run.", 404)
                    if not any(r["batch"] == batch and r["approvable"] for r in rows.values()):
                        raise gate.GateError(f"0 verified rows in batch {batch}, so there is nothing in it to approve.")
                    early = state == gate.COLLECTING
                elif state == gate.COLLECTING:
                    raise gate.GateError("The search is still running. Nothing can be approved until it has finished.")
                if state in (gate.CANCELLED, gate.FAILED):
                    raise gate.GateError(f"This run was {state}, so nothing can be approved or sent.")
                in_batch = lambda r: batch is None or r["batch"] == batch  # noqa: E731
                waiting = [r for r in rows.values() if r["approvable"] and r["handoff"] not in ("sent", "pending_delivery")
                           and in_batch(r)]
                if company_ids is None:
                    chosen, skipped = waiting, []
                else:
                    chosen, skipped = [], []
                    for company_id in dict.fromkeys(company_ids):
                        row = rows.get(company_id)
                        if row is None:
                            raise gate.GateError(f"Organisation {company_id} is not part of this run.", 404)
                        if row["handoff"] in ("sent", "pending_delivery"):
                            skipped.append({**row, "why": "Already sent to the Outreach Agent."})
                        elif not row["approvable"]:
                            skipped.append({**row, "why": row["blocker"] or "Cannot be approved."})
                        elif not in_batch(row):
                            skipped.append({**row, "why": f"It is not in batch {batch}."})
                        else:
                            chosen.append(row)
                resume = [r for r in rows.values() if r["decision"] in review.SENDING_DECISIONS and r["approvable"]
                          and r["handoff"] not in ("sent", "pending_delivery") and in_batch(r)]
                targets = list({r["id"]: r for r in [*resume, *chosen]}.values())
                already = [r for r in rows.values() if r["handoff"] in ("sent", "pending_delivery") and in_batch(r)]
                if not targets and not already:
                    raise gate.GateError(
                        "Nothing is waiting for approval." if not skipped else
                        "None of those can be approved: " + "; ".join(f"row {r['number']}: {r['why']}" for r in skipped)
                    )
                # Where approval happens: here (the row is approved by this person) or in the Outreach Agent (the row is only
                # chosen, and arrives there as a submission to be approved).
                # A row with a phone and no email has no email to approve in Outreach: the person's click here is its approval,
                # and Outreach only passes the number on as data.
                in_outreach = approvalmode.where() == "outreach"
                for r in chosen:
                    review.set_decision(s, r["id"], review.SUBMITTED if in_outreach and r["email"] else review.APPROVED, actor)
                if targets:
                    if run.flow_state not in gate.IN_FLIGHT or run.approved_at is None:
                        run.approved_by, run.approved_at = actor, utcnow()
                    if not early:  # a batch approved while the search goes on leaves the run collecting
                        gate.set_state(run, gate.SENDING, f"Sending {len(targets)} to the Outreach Agent.")
                    self.audit(s, actor, "run.approved", run_id=run_id, via=via, company_ids=[r["id"] for r in chosen],
                               skipped=[r["id"] for r in skipped], batch=batch)
                return {"targets": [r["id"] for r in targets], "skipped": skipped, "already": len(already),
                        "where": approvalmode.where(), "numbers": {r["id"]: r["number"] for r in rows.values()}}

            try:
                done = await self.db(plan)
            except review.ReviewError as exc:
                raise gate.GateError(str(exc)) from None
            return await self._send_targets(run_id, done, actor, via)

    async def _send_targets(self, run_id: int, done: dict[str, Any], actor: str, via: str) -> dict[str, Any]:
        sent: list[int] = []
        failed: list[tuple[int, str]] = []
        stale = await self.db(lambda s: [i for i in done["targets"] if review.is_stale(s, i, self.recheck_days)])
        problems: dict[int, str] = {}
        if stale and self.rechecker is not None:
            # Older than the configured age: read again from its own website before it goes anywhere.
            problems = await self.rechecker(stale)
            await self.db(lambda s: self.audit(s, actor, "run.rechecked", run_id=run_id, company_ids=stale,
                                               failed=sorted(problems)))
        for company_id in done["targets"]:
            if company_id in problems:
                failed.append((company_id, problems[company_id]))
                continue
            try:
                out = await self.send_to_outreach(company_id, actor)
            except review.ReviewError as exc:
                failed.append((company_id, str(exc)))
                continue
            if out["status"] in ("sent", "pending_delivery"):
                sent.append(company_id)
            else:
                failed.append((company_id, f"The pass is {out['status']}."))

        def finish(s: Session) -> dict[str, Any]:
            run = s.get(rm.ResearchRun, run_id)
            totals = gate.contact_totals(s, sent)
            if done["targets"]:
                self.audit(s, actor, "run.sent", run_id=run_id, via=via, company_ids=sent, failed=[i for i, _ in failed])
            return {"state": gate.settle(s, run), **totals}

        after = await self.db(finish)
        return {
            "run_id": run_id, "sent": sent, "failed": failed, "skipped": done["skipped"], "already": done["already"],
            "where": done["where"], "numbers": done["numbers"], "state": after["state"],
            **{k: after[k] for k in ("emails", "phones", "with_email", "with_phone")},
        }

    async def resend(self, company_ids: list[int], reason: str, actor: str) -> dict[str, Any]:
        """Sends leads the owner approved and that already reached Outreach once more, because the owner said so.
        Each pass is a new hand-off with its own reference and the reason, so Outreach can tell it is a repeat and
        nothing is sent silently or twice by accident. Only leads that are still approved can be sent."""
        sent: list[int] = []
        failed: list[tuple[int, str]] = []
        async with self.gate_lock:
            for company_id in dict.fromkeys(company_ids):
                def build(s: Session) -> dict[str, Any]:
                    earlier = len([p for p in self.passes(s, review.lead_id(company_id)) if p.status == "sent"])
                    base = review.outreach_payload(s, company_id)
                    return base | {"idempotency_key": f"research-lead:{company_id}:resend-{earlier}", "resend_reason": reason}

                try:
                    payload = await self.db(build)
                    out = await AgentKit.pass_lead(
                        self, lead_id=review.lead_id(company_id), to=OUTREACH, reason=f"Sent again: {reason}"[:300],
                        payload=payload, actor=actor,
                    )
                except (review.ReviewError, RouteNotAllowed) as exc:
                    failed.append((company_id, str(exc)))
                    continue
                if out["status"] in ("sent", "pending_delivery"):
                    sent.append(company_id)
                    await self.db(lambda s, c=company_id, h=out["id"]: self.audit(
                        s, actor, "lead.resent", company_id=c, handoff_id=h, reason=reason))
                else:
                    failed.append((company_id, f"The pass is {out['status']}."))
        return {"sent": sent, "failed": failed}

    async def reject_rows(self, run_id: int, company_ids: list[int], actor: str) -> dict[str, Any]:
        async with self.gate_lock:
            def go(s: Session) -> dict[str, Any]:
                run = s.get(rm.ResearchRun, run_id)
                if run is None:
                    raise gate.GateError("No such run.", 404)
                if gate.stored_state(s, run) == gate.COLLECTING:
                    raise gate.GateError("The search is still running.")
                rows = {r["id"]: r for r in gate.numbered(s, run_id)}
                rejected, kept = [], []
                for company_id in dict.fromkeys(company_ids):
                    row = rows.get(company_id)
                    if row is None:
                        raise gate.GateError(f"Organisation {company_id} is not part of this run.", 404)
                    if row["handoff"] in ("sent", "pending_delivery"):
                        kept.append({**row, "why": "It was already sent to the Outreach Agent."})
                        continue
                    passes = self.passes(s, review.lead_id(company_id))
                    for waiting in (p for p in passes if p.status == "pending_approval"):
                        waiting.status = "rejected"
                    review.set_decision(s, company_id, review.REJECTED, actor)
                    rejected.append(row)
                if rejected:
                    self.audit(s, actor, "run.rejected", run_id=run_id, company_ids=[r["id"] for r in rejected])
                state = gate.stored_state(s, run)
                if state == gate.AWAITING and not gate.ready(s, run_id):
                    gate.set_state(run, gate.NOTHING, "Every organisation that could be sent was rejected, so nothing is waiting.")
                return {"rejected": rejected, "kept": kept}

            return await self.db(go)

    async def cancel_run(self, run_id: int, actor: str) -> dict[str, Any]:
        """Closes a run that is collecting or waiting. Nothing is sent. A run that has already sent cannot be cancelled."""
        async with self.gate_lock:
            def go(s: Session) -> dict[str, Any]:
                run = s.get(rm.ResearchRun, run_id)
                if run is None:
                    raise gate.GateError("No such run.", 404)
                state = gate.stored_state(s, run)
                if state in (gate.SENDING, gate.APPROVED, gate.SENT):
                    raise gate.GateError("This run was already approved, so it cannot be cancelled.")
                was_collecting = state == gate.COLLECTING
                if state in (gate.COLLECTING, gate.AWAITING, gate.NOTHING):
                    gate.set_state(run, gate.CANCELLED, "Cancelled by you. Nothing was sent.")
                    self.audit(s, actor, "run.cancelled", run_id=run_id, was=state)
                return {"was_collecting": was_collecting, "state": run.flow_state or state}

            return await self.db(go)

    async def not_now(self, run_id: int, actor: str) -> None:
        def go(s: Session) -> None:
            self.audit(s, actor, "run.not_now", run_id=run_id)

        await self.db(go)

    async def resume_sending(self) -> int:
        """After a restart: any run that was approved but not fully sent sends only the rest."""
        def runs(s: Session) -> list[int]:
            return list(s.scalars(select(rm.ResearchRun.id).where(rm.ResearchRun.flow_state.in_(gate.IN_FLIGHT))))

        resumed = 0
        for run_id in await self.db(runs):
            who = await self.db(lambda s, r=run_id: s.get(rm.ResearchRun, r).approved_by) or "owner"  # the original approver
            await self.approve_run(run_id, None, who, via="restart")
            resumed += 1
        return resumed

    async def outreach_online(self) -> bool | None:
        """True if an Outreach consumer has asked Redis for work in the last few seconds; None if it cannot be told."""
        redis = self.redis
        if redis is None:
            return None
        stream = EventBus(redis, self.spec.service, prefix=self.bus_prefix).stream(EventType.LEAD_HANDOFF)
        try:
            consumers = await redis.xinfo_consumers(stream, "outreach-agent")
        except Exception:
            return False  # no stream or no group yet: Outreach has never listened
        idle = [int(c.get("idle", c.get(b"idle", 10**9))) for c in consumers]
        return any(i < 15_000 for i in idle)

    async def outreach_queue(self, run_id: int) -> dict[str, Any]:
        """How many of this run's leads Outreach has taken in, and how many still wait in the stream."""
        def ids(s: Session) -> list[str]:
            log = self.m.HandoffLog
            leads = [review.lead_id(c.id) for c, _ in gate.run_rows(s, run_id)]
            if not leads:
                return []
            return list(s.scalars(select(log.id).where(log.lead_id.in_(leads), log.to_target == "outreach", log.status == "sent")))

        handoffs = await self.db(ids)
        redis = self.redis
        arrived = 0
        if redis is not None and handoffs:
            for h in handoffs:
                if await redis.exists(f"{self.bus_prefix}:done:outreach-agent:handoff:{h}"):
                    arrived += 1
        online = await self.outreach_online()
        return {"published": len(handoffs), "arrived": arrived, "queued": len(handoffs) - arrived, "online": online}
