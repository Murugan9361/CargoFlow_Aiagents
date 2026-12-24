"""One chat turn: the lead's words in, a validated structured reply out, then the handoff if the flow says so."""

import json
import logging
import uuid
from contextvars import ContextVar
from collections.abc import AsyncIterator
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from cargoflow_shared.agent_kit.guards import HANDOVER_TEXT, contains_price, detect_triggers
from cargoflow_shared.agent_kit.kit import ActionError, AgentKit, KitError, iso
from cargoflow_shared.agent_kit.schemas import AgentReply, ResultCard
from cargoflow_shared.flow import RouteNotAllowed
from cargoflow_shared.llm.providers import ProviderError
from cargoflow_shared.logging import get_correlation_id, redact

HISTORY = 20
# The chat session an action is running for, so a run it starts can say which conversation it belongs to.
current_chat_session: ContextVar[str | None] = ContextVar("current_chat_session", default=None)
log = logging.getLogger(__name__)


def sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


# What an action may set on the reply: values computed in code win over what the model guessed.
_REPLY_UPDATE_KEYS = {"score", "suggested_next", "payload", "answerable", "summary"}


class ChatEngine:
    def __init__(self, kit: AgentKit) -> None:
        self.kit = kit
        self.m = kit.m

    # ---- sessions ----------------------------------------------------------------------------

    def create_session(
        self, s: Session, title: str | None, lead_id: str | None, use_draft: bool
    ) -> dict[str, Any]:
        row = self.m.ChatSession(
            id=str(uuid.uuid4()), title=(title or "New chat")[:200], lead_id=lead_id, use_draft=use_draft
        )
        s.add(row)
        s.flush()
        return self.session_view(row)

    def session_view(self, row: Any) -> dict[str, Any]:
        return {
            "id": row.id,
            "title": row.title,
            "lead_id": row.lead_id,
            "use_draft": row.use_draft,
            "unanswered_count": row.unanswered_count,
            "created_at": iso(row.created_at),
            "updated_at": iso(row.updated_at),
        }

    def message_view(self, row: Any) -> dict[str, Any]:
        return {
            "id": row.id,
            "role": row.role,
            "content": row.content,
            "result": row.result,
            "meta": row.meta,
            "correlation_id": row.correlation_id,
            "created_at": iso(row.created_at),
        }

    def list_sessions(self, s: Session) -> list[dict[str, Any]]:
        rows = s.scalars(select(self.m.ChatSession).order_by(self.m.ChatSession.updated_at.desc()).limit(100))
        return [self.session_view(r) for r in rows]

    def get_session(self, s: Session, session_id: str) -> dict[str, Any]:
        row = s.get(self.m.ChatSession, session_id)
        if row is None:
            raise KitError(404, "No such chat session")
        messages = s.scalars(
            select(self.m.ChatMessage)
            .where(self.m.ChatMessage.session_id == session_id)
            .order_by(self.m.ChatMessage.id)
        )
        return {**self.session_view(row), "messages": [self.message_view(m) for m in messages]}

    # ---- a turn ------------------------------------------------------------------------------

    async def stream(self, session_id: str, text: str) -> AsyncIterator[str]:
        kit, spec = self.kit, self.kit.spec
        cid = get_correlation_id()

        def begin(s: Session) -> dict[str, Any]:
            session = s.get(self.m.ChatSession, session_id)
            if session is None:
                raise KitError(404, "No such chat session")
            settings = kit.settings(s)
            if not settings.enabled:
                return {"error": "This agent is switched off. Leads sent to it wait in its inbox."}
            if (reason := kit.cap_reason(s)) is not None:
                return {"error": f"This agent is paused: {reason}", "alert": reason}
            s.add(self.m.ChatMessage(session_id=session_id, role="user", content=text, correlation_id=cid))
            prompt, version = kit.system_prompt(s, session.use_draft)
            history = s.scalars(
                select(self.m.ChatMessage)
                .where(self.m.ChatMessage.session_id == session_id)
                .order_by(self.m.ChatMessage.id.desc())
                .limit(HISTORY)
            ).all()
            s.flush()
            provider = kit.make_provider(s)
            return {
                "prompt": prompt,
                "version": version,
                "provider": provider,
                "max_tokens": settings.max_tokens,
                "lead_id": session.lead_id,
                "unanswered": session.unanswered_count,
                "messages": [{"role": m.role, "content": m.content} for m in reversed(history)],
                "edge_modes": dict(settings.edge_modes),
            }

        try:
            ctxt = await kit.db(begin)
        except KitError as exc:
            yield sse("error", {"message": exc.message})
            yield sse("done", {})
            return
        if "error" in ctxt:
            if ctxt.get("alert"):
                await kit.alert(ctxt["alert"])
            yield sse("error", {"message": ctxt["error"]})
            yield sse("done", {})
            return

        provider = ctxt["provider"]
        yield sse(
            "started",
            {
                "session_id": session_id,
                "mock": provider.is_mock,
                "provider": provider.name,
                "model": provider.model,
                "context_version": ctxt["version"],
            },
        )

        # The Handoff agent is where hand-overs end: "demo" or "price" in its work order is not a request to hand over.
        triggers = detect_triggers(text) if self.kit.spec.detect_triggers else []
        usage = None
        if triggers:
            reply = self._handover_reply(triggers[0], ctxt["lead_id"])
        else:
            try:
                completion = await provider.complete(
                    system=ctxt["prompt"],
                    messages=ctxt["messages"],
                    schema=spec.reply_schema,
                    max_tokens=ctxt["max_tokens"],
                )
            except ProviderError as exc:
                # `kind` (when the provider layer classified it) lets the panel offer "Test connection" or "Try again".
                kind = getattr(exc, "kind", None)
                yield sse("error", {"message": redact(str(exc))} | ({"kind": kind} if kind else {}))
                yield sse("done", {})
                return
            reply, usage = completion.parsed, completion.usage
            reply = self._enforce(reply, ctxt)

        action_event = None
        if reply.action is not None:
            reply, action_event = await self._run_action(reply, session_id)
        if reply.lead_id is None:
            reply = reply.model_copy(update={"lead_id": ctxt["lead_id"]})
        data = reply.model_dump(mode="json")

        def finish(s: Session) -> str | None:
            session = s.get(self.m.ChatSession, session_id)
            session.unanswered_count = 0 if reply.answerable else session.unanswered_count + 1
            s.add(
                self.m.ChatMessage(
                    session_id=session_id,
                    role="assistant",
                    content=reply.summary,
                    result=data,
                    correlation_id=cid,
                    meta={
                        "provider": provider.name,
                        "model": provider.model,
                        "mock": provider.is_mock,
                        "context_version": ctxt["version"],
                        "tokens": [usage.input_tokens, usage.output_tokens] if usage else None,
                    },
                )
            )
            if usage is not None:
                kit.record_usage(s, provider, usage, session_id)
                return kit.cap_reason(s)
            return None

        paused = await kit.db(finish)
        yield sse("result", data)
        if action_event is not None:
            yield sse("action", action_event)
        if paused:
            await kit.alert(paused)
            yield sse("paused", {"message": f"This agent is now paused: {paused}"})

        async for event in self._pass_on(reply, session_id, ctxt):
            yield event
        yield sse("done", {})

    async def _run_action(self, reply: AgentReply, session_id: str | None = None) -> tuple[AgentReply, dict[str, Any]]:
        """Runs the one action the agent asked for and records the real outcome on the reply."""
        call = reply.action
        assert call is not None
        action = next((a for a in self.kit.spec.actions if a.name == call.name), None)
        event: dict[str, Any] = {"name": call.name, "ok": False, "message": "", "refreshes": [], "result": {}}
        if action is None:
            event["message"] = f"{self.kit.spec.name} has no action called {call.name}."
        else:
            try:
                args = action.params.model_validate(call.args).model_dump() if action.params else {}
                token = current_chat_session.set(session_id)
                try:
                    result = await action.handler(args)
                finally:
                    current_chat_session.reset(token)
                event |= {"ok": True, "result": result, "refreshes": action.refreshes,
                          "message": str(result.get("message") or f"{action.name} started.")}  # fmt: skip
                update = {k: v for k, v in (result.get("reply_update") or {}).items() if k in _REPLY_UPDATE_KEYS}
                if update:
                    reply = reply.model_copy(update=update)
            except ValidationError:
                event["message"] = f"The details for {call.name} were not valid. Say what you want again."
            except ActionError as exc:
                event["message"] = redact(str(exc))
            except Exception:
                log.exception("action %s failed", call.name)
                event["message"] = f"{call.name} failed. Nothing was changed."
        card = ResultCard(kind="text", title=f"Done: {call.name}" if event["ok"] else f"Not done: {call.name}",
                          body=event["message"])  # fmt: skip
        return reply.model_copy(update={"cards": [*reply.cards, card]}), event

    def _handover_reply(self, trigger: str, lead_id: str | None) -> AgentReply:
        spec = self.kit.spec
        escalation = any(e.kind == "escalation" for e in self.kit.flow.outgoing(spec.agent_id))
        return AgentReply(
            summary=HANDOVER_TEXT,
            cards=[
                ResultCard(kind="handoff", title=HANDOVER_TEXT, body=f"Reason: {trigger.replace('_', ' ')}")
            ],
            answerable=True,
            handover_required=True,
            handover_reason=trigger,
            trigger=trigger,
            suggested_next="handoff" if escalation else None,
            lead_id=lead_id,
        )

    def _enforce(self, reply: AgentReply, ctxt: dict[str, Any]) -> AgentReply:
        """Rules applied to every model answer, whatever the model was told."""
        spec, flow = self.kit.spec, self.kit.flow
        updates: dict[str, Any] = {}
        if contains_price(reply.model_dump(mode="json")):
            return AgentReply(
                summary=HANDOVER_TEXT,
                cards=[
                    ResultCard(
                        kind="handoff", title=HANDOVER_TEXT, body="A price was removed from this answer."
                    )
                ],
                handover_required=True,
                handover_reason="asks_price",
                trigger="asks_price",
                lead_id=reply.lead_id,
                suggested_next=(
                    "handoff"
                    if any(e.to == "handoff" and e.kind == "escalation" for e in flow.outgoing(spec.agent_id))
                    else None
                ),
            )
        if reply.suggested_next and reply.suggested_next not in {e.to for e in flow.outgoing(spec.agent_id)}:
            updates["suggested_next"] = None
            updates["cards"] = [
                *reply.cards,
                ResultCard(
                    kind="text",
                    title="Not passed on",
                    body=f"{reply.suggested_next} is not one of {spec.name}'s connections.",
                ),
            ]
        if not reply.answerable and ctxt["unanswered"] + 1 >= 2 and not reply.handover_required:
            esc = any(e.to == "handoff" and e.kind == "escalation" for e in flow.outgoing(spec.agent_id))
            updates |= {
                "handover_required": True,
                "handover_reason": "cannot_answer_twice",
                "trigger": "cannot_answer_twice",
                "suggested_next": "handoff" if esc else None,
            }
        return reply.model_copy(update=updates) if updates else reply

    async def _pass_on(self, reply: AgentReply, session_id: str, ctxt: dict[str, Any]) -> AsyncIterator[str]:
        """Auto mode passes the lead along; needs_approval waits for a person."""
        if not reply.suggested_next or not reply.lead_id:
            return
        if not reply.answerable and not reply.trigger:
            return  # nothing useful to hand on
        try:
            result = await self.kit.pass_lead(
                lead_id=reply.lead_id,
                to=reply.suggested_next,
                reason=reply.handover_reason or reply.summary[:300],
                trigger=reply.trigger if reply.handover_required else None,
                payload={**reply.payload, **({"score": reply.score} if reply.score is not None else {})},
                session_id=session_id,
            )
        except RouteNotAllowed as exc:
            yield sse("route_rejected", {"message": str(exc), "allowed": exc.allowed})
            return
        yield sse("approval_required" if result["status"] == "pending_approval" else "handoff", result)
