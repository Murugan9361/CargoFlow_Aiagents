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

from cargoflow_shared.agent_kit import AgentKit
from cargoflow_shared.flow import RouteNotAllowed

from app import ai
from app.brief import from_conversation
from app.services import review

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

    # ---- the chat's AI -------------------------------------------------------------------------

    def _rules(self, said: list[str], schema: Any) -> Any:
        """Fixed rules over the conversation, so an answer to "which city?" finishes the order."""
        order = from_conversation(said)
        if order is not None:
            return self.order_reply(order)
        return (self.spec.mock_responder or self.default_mock)(said[-1] if said else "", schema)

    def _openai_in_use(self, s: Session) -> bool:
        """A key stored from the Settings page wins over OPENAI_API_KEY."""
        return bool(ai.enabled() and ai.api_key() and self.order_reply and self.websites) and self.resolve_key(s)[0] is None

    def make_provider(self, s: Session) -> Any:
        if not self._openai_in_use(s):
            provider = super().make_provider(s)
            return ai.RulesReader(self._rules) if provider.is_mock and self.order_reply else provider
        return ai.OpenAIReader(
            ai.api_key(),
            order_reply=self.order_reply,
            websites=self.websites,
            rules=self._rules,
            used_up=self.spend_today(s)[0] >= ai.daily_token_limit(),
        )

    def settings_view(self, s: Session) -> dict[str, Any]:
        view = super().settings_view(s)
        if self._openai_in_use(s):
            view |= {"llm_mode": "live", "llm_mode_note": f"OpenAI ({ai.model_name()}) reads your message"}
        return view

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
