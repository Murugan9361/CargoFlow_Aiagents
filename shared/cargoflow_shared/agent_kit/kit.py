"""AgentKit: everything one agent service needs for chat, handoff, settings and keys.

A service builds one kit from its AgentSpec and its own declarative Base, then calls
kit.install(app). All state lives in that service's own database.
"""

import asyncio
import contextlib
import logging
import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from cargoflow_shared.agent_kit import context as ctx
from cargoflow_shared.agent_kit.guards import contains_price
from cargoflow_shared.agent_kit.models import KitModels, make_agent_models
from cargoflow_shared.agent_kit.schemas import AgentReply
from cargoflow_shared.db import make_engine
from cargoflow_shared.events import Event, EventBus, EventType
from cargoflow_shared.flow import FlowConfig, FlowEdge, check_route, effective_mode, load_flow
from cargoflow_shared.keystore import KeystoreError, SecretBox, last4
from cargoflow_shared.llm import providers as llm
from cargoflow_shared.logging import get_correlation_id, new_correlation_id

log = logging.getLogger(__name__)
IST = timezone(timedelta(hours=5, minutes=30))
T = TypeVar("T")
Responder = Callable[[str, type[BaseModel]], Mapping[str, Any]]


def ist_today() -> date:
    return datetime.now(IST).date()


def iso(value: datetime | None) -> str | None:
    return value.replace(tzinfo=UTC).isoformat() if value else None


class KitError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class ActionError(Exception):
    """An action could not run. The text is shown to the user, so it must be safe and plain."""


@dataclass
class Action:
    """Real work an agent can do from chat. The handler returns a small JSON-safe result."""

    name: str
    description: str
    handler: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]
    params: type[BaseModel] | None = None
    # Query-key roots the frontend refreshes after this action ran, e.g. ["research"].
    refreshes: list[str] = field(default_factory=list)


@dataclass
class AgentSpec:
    agent_id: str
    service: str
    name: str
    prompt_dir: Path
    tools: list[str] = field(default_factory=list)
    reply_schema: type[AgentReply] = AgentReply
    mock_responder: Responder | None = None
    actions: list[Action] = field(default_factory=list)
    # Runs after a pass has been saved to this agent's inbox: (payload of the pass, correlation id).
    detect_triggers: bool = True  # False only for the agent every hand-over ends at
    on_received: Callable[[dict[str, Any], str | None], Awaitable[None]] | None = None
    # Work-item kinds a person may save by hand from the agent's page (POST /agent/work-items).
    manual_kinds: tuple[str, ...] = ()
    # The providers this agent may use, the first being its default. None = every configured provider.
    providers: tuple[str, ...] | None = None
    # True: with no key the chat and the tools say so and do nothing. No mock provider, no canned answers.
    require_key: bool = False
    # The token limit a new settings row starts with (one chat turn or one email needs a few hundred).
    default_max_tokens: int = 2048


class AgentKit:
    def __init__(
        self,
        spec: AgentSpec,
        base: type,
        *,
        engine: Engine | None = None,
        box: SecretBox | None = None,
        redis: Redis | None = None,
        flow: FlowConfig | None = None,
        provider_factory: Callable[..., llm.LLMProvider] | None = None,
        bus_prefix: str = "cargoflow",
    ) -> None:
        self.bus_prefix = bus_prefix
        self.spec = spec
        self.m: KitModels = make_agent_models(base)
        self._engine = engine
        self.box = box or SecretBox.from_env()
        self._redis = redis
        self.flow = flow or load_flow()
        self.provider_factory = provider_factory or llm.build_provider
        if self.flow.node(spec.agent_id) is None:
            raise ValueError(f"{spec.agent_id} is not in agent_flow.json")

    # ---- plumbing ----------------------------------------------------------------------------

    @property
    def engine(self) -> Engine:
        if self._engine is None:
            self._engine = make_engine()
        return self._engine

    @property
    def redis(self) -> Redis | None:
        if self._redis is None and (url := os.environ.get("REDIS_URL")):
            self._redis = Redis.from_url(url, socket_connect_timeout=2, socket_timeout=5)
        return self._redis

    def _run(self, fn: Callable[[Session], T]) -> T:
        with Session(self.engine) as session:
            try:
                result = fn(session)
                session.commit()
                return result
            except Exception:
                session.rollback()
                raise

    async def db(self, fn: Callable[[Session], T]) -> T:
        return await run_in_threadpool(self._run, fn)

    def sync(self, fn: Callable[[Session], T]) -> T:
        return self._run(fn)

    def audit(self, s: Session, actor: str, action: str, **detail: Any) -> None:
        """Detail must never hold a key: use last4 only."""
        s.add(self.m.AuditLog(actor=actor, action=action, detail=detail, correlation_id=get_correlation_id()))

    # ---- settings ----------------------------------------------------------------------------

    def settings(self, s: Session) -> Any:
        row = s.get(self.m.AgentSettings, 1)
        if row is None:
            provider = self.allowed_providers()[0]
            row = self.m.AgentSettings(
                id=1,
                provider=provider,
                model=llm.default_model(provider),
                max_tokens=self.spec.default_max_tokens,
                use_shared_key=False,
                enabled=True,
                paused=False,
                edge_modes={},
            )
            s.add(row)
            s.flush()
        return row

    def allowed_providers(self) -> list[str]:
        configured = llm.providers()
        if self.spec.providers is None:
            return configured
        return [p for p in self.spec.providers if p in configured]

    def update_settings(self, s: Session, patch: Mapping[str, Any], actor: str) -> Any:
        row = self.settings(s)
        before = self.settings_view(s)
        if "provider" in patch and patch["provider"] != row.provider:
            if patch["provider"] not in self.allowed_providers():
                raise KitError(422, f"Unknown provider. Choose one of: {', '.join(self.allowed_providers())}")
            row.provider = patch["provider"]
            row.model = llm.default_model(row.provider)
        if "model" in patch and patch["model"] is not None:
            if patch["model"] not in llm.models_for(row.provider):
                raise KitError(
                    422, f"Model not in config for {row.provider}: {', '.join(llm.models_for(row.provider))}"
                )
            row.model = patch["model"]
        for name in ("max_tokens", "daily_spend_cap_usd", "daily_token_cap", "use_shared_key", "enabled"):
            if name in patch:
                value = patch[name]
                setattr(
                    row,
                    name,
                    Decimal(str(value)) if name == "daily_spend_cap_usd" and value is not None else value,
                )
        if "paused" in patch and patch["paused"] is False:
            row.paused, row.paused_reason, row.paused_on = False, None, None
        if "edge_modes" in patch:
            own = {e.key: e for e in self.flow.outgoing(self.spec.agent_id)}
            for key, mode in patch["edge_modes"].items():
                if key not in own or own[key].kind == "escalation":
                    raise KitError(422, f"{key} is not a connection whose mode can be changed")
                if mode not in ("auto", "needs_approval"):
                    raise KitError(422, "mode must be auto or needs_approval")
            row.edge_modes = {**row.edge_modes, **patch["edge_modes"]}
        s.flush()
        after = self.settings_view(s)
        changed = {k: [before[k], after[k]] for k in after if before.get(k) != after[k]}
        self.audit(s, actor, "settings.update", changed=changed)
        return row

    def settings_view(self, s: Session) -> dict[str, Any]:
        row = self.settings(s)
        tokens, cost = self.spend_today(s)
        key = self.secret_status(s)
        provider, source = self.resolve_key(s)
        return {
            "agent": self.spec.agent_id,
            "provider": row.provider,
            "provider_verified": llm.is_verified(row.provider),
            "model": row.model,
            "max_tokens": row.max_tokens,
            "daily_spend_cap_usd": (
                float(row.daily_spend_cap_usd) if row.daily_spend_cap_usd is not None else None
            ),
            "daily_token_cap": row.daily_token_cap,
            "use_shared_key": row.use_shared_key,
            "enabled": row.enabled,
            "paused": row.paused,
            "paused_reason": row.paused_reason,
            "pricing_mode": "handoff_only",
            "llm_mode": ("no_key" if self.spec.require_key else "mock") if provider is None else "live",
            "llm_mode_note": (
                ("No API key is set for the " + self.spec.name + ". Add one in the key settings.")
                if provider is None and self.spec.require_key
                else "no key, running in mock mode"
                if provider is None
                else f"using the {source} key"
                + (f" · {llm.label_of(row.provider)}" if self.spec.providers else "")
            ),
            "key": key,
            "master_key_configured": self.box.configured,
            "spend_today": {"tokens": tokens, "cost_usd": cost, "prices_configured": self._prices_known(row)},
            "providers": {p: llm.models_for(p) for p in self.allowed_providers()},
            "provider_label": llm.label_of(row.provider),
            "edge_modes": {
                e.key: effective_mode(e, row.edge_modes) for e in self.flow.outgoing(self.spec.agent_id)
            },
        }

    def _prices_known(self, row: Any) -> bool:
        probe = llm.cost_usd(row.provider, row.model, llm.Usage(1, 1))
        return probe is not None

    # ---- keys --------------------------------------------------------------------------------

    def secret_status(self, s: Session) -> dict[str, Any]:
        rows = {r.slot: r for r in s.scalars(select(self.m.AgentSecret))}

        def one(slot: str) -> dict[str, Any]:
            r = rows.get(slot)
            return {
                "configured": r is not None,
                "last4": r.last4 if r else None,
                "provider": r.provider if r else None,
                "rotated_at": iso(r.rotated_at) if r else None,
            }

        return {"agent": one("agent"), "shared": one("shared")}

    def set_secret(self, s: Session, api_key: str, *, slot: str, actor: str, rotate: bool = False) -> None:
        if slot not in ("agent", "shared"):
            raise KitError(422, "slot must be agent or shared")
        try:
            token = self.box.encrypt(api_key)
        except KeystoreError as exc:
            raise KitError(503, str(exc)) from None
        row = s.scalar(select(self.m.AgentSecret).where(self.m.AgentSecret.slot == slot))
        provider = self.settings(s).provider
        if row is None:
            s.add(self.m.AgentSecret(slot=slot, provider=provider, ciphertext=token, last4=last4(api_key)))
        else:
            row.provider, row.ciphertext, row.last4, row.rotated_at = (
                provider,
                token,
                last4(api_key),
                datetime.now(UTC).replace(tzinfo=None),
            )
        self.audit(
            s,
            actor,
            "key.rotate" if rotate or row is not None else "key.set",
            slot=slot,
            provider=provider,
            last4=last4(api_key),
        )

    def delete_secret(self, s: Session, *, slot: str, actor: str) -> None:
        row = s.scalar(select(self.m.AgentSecret).where(self.m.AgentSecret.slot == slot))
        if row is None:
            raise KitError(404, "No key stored")
        s.delete(row)
        self.audit(s, actor, "key.delete", slot=slot, last4=row.last4)

    def resolve_key(self, s: Session) -> tuple[str | None, str | None]:
        """(plaintext key, 'agent' | 'shared') or (None, None) to run in mock mode."""
        row = self.settings(s)
        rows = {r.slot: r for r in s.scalars(select(self.m.AgentSecret))}
        order = ["agent"] + (["shared"] if row.use_shared_key else [])
        for slot in order:
            secret = rows.get(slot)
            if secret is not None and secret.provider == row.provider and self.box.configured:
                try:
                    return self.box.decrypt(secret.ciphertext), slot
                except KeystoreError:
                    log.error("stored key could not be decrypted", extra={"slot": slot})
        return None, None

    def make_provider(self, s: Session) -> llm.LLMProvider:
        row = self.settings(s)
        key, _ = self.resolve_key(s)
        if key is None:
            if self.spec.require_key:
                raise KitError(409, f"No API key is set for the {self.spec.name}. Add one in the key settings.")
            return llm.MockProvider(self.spec.mock_responder or self.default_mock)
        return self.provider_factory(row.provider, row.model, key)

    def default_mock(self, text: str, schema: type[BaseModel]) -> dict[str, Any]:
        """Canned reply for mock mode. Writing '-> outreach' in the message suggests passing the lead there."""
        import re

        target = re.search(r"->\s*([a-z]+)", text)
        return {
            "summary": f"[mock] {self.spec.name} received: {text[:200]}",
            "cards": [
                {"kind": "text", "title": "Mock mode", "body": "No API key is set, so this reply is canned."}
            ],
            "suggested_next": target.group(1) if target else None,
        }

    # ---- spend -------------------------------------------------------------------------------

    def spend_today(self, s: Session) -> tuple[int, float | None]:
        u = self.m.LlmUsage
        tokens = s.scalar(
            select(func.coalesce(func.sum(u.input_tokens + u.output_tokens), 0)).where(
                u.day == ist_today(), u.mock.is_(False)
            )
        )
        cost = s.scalar(select(func.sum(u.cost_usd)).where(u.day == ist_today(), u.mock.is_(False)))
        return int(tokens or 0), (float(cost) if cost is not None else None)

    def record_usage(
        self, s: Session, provider: llm.LLMProvider, usage: llm.Usage, session_id: str | None
    ) -> None:
        cost = None if provider.is_mock else llm.cost_usd(provider.name, provider.model, usage)
        s.add(
            self.m.LlmUsage(
                day=ist_today(),
                provider=provider.name,
                model=provider.model,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cost_usd=Decimal(str(cost)) if cost is not None else None,
                mock=provider.is_mock,
                session_id=session_id,
            )
        )

    def cap_reason(self, s: Session) -> str | None:
        """Pauses the agent if today's spend reached a cap. Returns the reason when it is paused."""
        row = self.settings(s)
        if (
            row.paused
            and row.paused_on
            and row.paused_on < ist_today()
            and (row.paused_reason or "").startswith("Daily")
        ):
            row.paused, row.paused_reason, row.paused_on = False, None, None
        if row.paused:
            return row.paused_reason or "Paused"
        tokens, cost = self.spend_today(s)
        reason = None
        if row.daily_token_cap is not None and tokens >= row.daily_token_cap:
            reason = f"Daily token cap reached ({tokens} of {row.daily_token_cap})"
        elif (
            row.daily_spend_cap_usd is not None
            and cost is not None
            and cost >= float(row.daily_spend_cap_usd)
        ):
            reason = f"Daily spend cap reached (${cost:.2f} of ${float(row.daily_spend_cap_usd):.2f})"
        if reason:
            row.paused, row.paused_reason, row.paused_on = True, reason, ist_today()
            self.audit(s, "system", "agent.paused", reason=reason)
            return reason
        return None

    async def alert(self, reason: str) -> None:
        await self._publish(
            Event(
                type=EventType.AGENT_ALERT,
                source=self.spec.service,
                payload={"agent": self.spec.agent_id, "reason": reason},
            )
        )

    # ---- context -----------------------------------------------------------------------------

    def ensure_context(self, s: Session) -> None:
        if s.scalar(select(func.count()).select_from(self.m.ContextVersion)) == 0:
            starter = ctx.load_starter(self.spec.prompt_dir)
            s.add(
                self.m.ContextVersion(
                    version=1,
                    status="published",
                    content=starter.model_dump(),
                    created_by="system",
                    note="Starter draft written by the developer. Not yet reviewed by the owner.",
                    published_at=datetime.now(UTC).replace(tzinfo=None),
                )
            )
            s.flush()

    def _version(self, s: Session, status: str) -> Any | None:
        cv = self.m.ContextVersion
        return s.scalar(select(cv).where(cv.status == status).order_by(cv.version.desc()))

    def context_view(self, s: Session) -> dict[str, Any]:
        self.ensure_context(s)
        cv = self.m.ContextVersion

        def one(row: Any) -> dict[str, Any] | None:
            if row is None:
                return None
            return {
                "version": row.version,
                "status": row.status,
                "content": row.content,
                "note": row.note,
                "created_by": row.created_by,
                "created_at": iso(row.created_at),
                "published_at": iso(row.published_at),
            }

        published, draft = self._version(s, "published"), self._version(s, "draft")
        versions = s.scalars(select(cv).order_by(cv.version.desc())).all()
        return {
            "agent": self.spec.agent_id,
            "published": one(published),
            "draft": one(draft),
            "versions": [
                {
                    "version": v.version,
                    "status": v.status,
                    "note": v.note,
                    "created_by": v.created_by,
                    "created_at": iso(v.created_at),
                    "published_at": iso(v.published_at),
                }
                for v in versions
            ],
            "locked_rules": ctx.base_rules(self.spec.agent_id),
            "available_tools": self.spec.tools,
            "starter_not_reviewed": bool(published and published.content.get("starter")),
        }

    def put_draft(self, s: Session, patch: ctx.ContextPatch, actor: str) -> None:
        self.ensure_context(s)
        draft = self._version(s, "draft")
        source = draft or self._version(s, "published")
        content = dict(source.content)
        for name in ("system_prompt", "rules", "allowed_tools", "knowledge_files", "examples"):
            value = getattr(patch, name)
            if value is not None:
                content[name] = value
        content["starter"] = False
        try:
            valid = ctx.ContextContent.model_validate(content)
            ctx.check_knowledge_files(valid.knowledge_files)
        except ValueError as exc:
            raise KitError(422, str(exc).splitlines()[0]) from None
        unknown = [t for t in valid.allowed_tools if t not in self.spec.tools]
        if unknown:
            raise KitError(
                422,
                f"Unknown tools: {', '.join(unknown)}. This agent has: {', '.join(self.spec.tools) or 'none'}",
            )
        if draft is None:
            top = s.scalar(select(func.max(self.m.ContextVersion.version)))
            draft = self.m.ContextVersion(
                version=int(top or 0) + 1, status="draft", content=valid.model_dump(), created_by=actor
            )
            s.add(draft)
        draft.content, draft.note = valid.model_dump(), patch.note or draft.note
        self.audit(s, actor, "context.draft", version=draft.version)

    def publish(self, s: Session, actor: str) -> int:
        draft = self._version(s, "draft")
        if draft is None:
            raise KitError(409, "There is no draft to publish")
        current = self._version(s, "published")
        if current is not None:
            current.status = "archived"
        draft.status, draft.published_at = "published", datetime.now(UTC).replace(tzinfo=None)
        self.audit(s, actor, "context.publish", version=draft.version)
        return int(draft.version)

    def discard_draft(self, s: Session, actor: str) -> None:
        draft = self._version(s, "draft")
        if draft is None:
            raise KitError(404, "There is no draft")
        s.delete(draft)
        self.audit(s, actor, "context.discard", version=draft.version)

    def rollback(self, s: Session, version: int, actor: str) -> int:
        old = s.scalar(select(self.m.ContextVersion).where(self.m.ContextVersion.version == version))
        if old is None:
            raise KitError(404, f"Version {version} does not exist")
        if old.status == "draft":
            raise KitError(409, "A draft cannot be rolled back to; publish it instead")
        current = self._version(s, "published")
        if current is not None:
            current.status = "archived"
        top = s.scalar(select(func.max(self.m.ContextVersion.version)))
        new = self.m.ContextVersion(
            version=int(top or 0) + 1,
            status="published",
            content={**old.content, "starter": False},
            created_by=actor,
            note=f"Rolled back to version {version}",
            published_at=datetime.now(UTC).replace(tzinfo=None),
        )
        s.add(new)
        s.flush()
        self.audit(s, actor, "context.rollback", to_version=version, new_version=new.version)
        return int(new.version)

    def active_content(self, s: Session, use_draft: bool = False) -> tuple[ctx.ContextContent, int]:
        self.ensure_context(s)
        row = (self._version(s, "draft") if use_draft else None) or self._version(s, "published")
        return ctx.ContextContent.model_validate(row.content), int(row.version)

    def system_prompt(self, s: Session, use_draft: bool = False) -> tuple[str, int]:
        content, version = self.active_content(s, use_draft)
        text = ctx.render_system(
            content,
            agent_id=self.spec.agent_id,
            agent_name=self.spec.name,
            flow=self.flow,
            edge_modes=self.settings(s).edge_modes, actions=self.spec.actions,
        )
        return text, version

    # ---- work items --------------------------------------------------------------------------

    def save_work_item(
        self, kind: str, title: str, content: dict[str, Any], *, lead_id: str | None = None, status: str = "draft"
    ) -> dict[str, Any]:
        """Saves what an agent made. A price anywhere in it is refused: pricing is for the salesperson."""
        if contains_price(content) or contains_price(title):
            raise ActionError("A draft must not contain a price. Leave pricing to the salesperson and try again.")

        def go(s: Session) -> dict[str, Any]:
            row = self.m.WorkItem(
                kind=kind, title=title[:200], lead_id=lead_id, content=content, status=status,
                correlation_id=get_correlation_id(),
            )  # fmt: skip
            s.add(row)
            s.flush()
            self.audit(s, "agent", "work_item.create", id=row.id, kind=kind, status=status)
            return self.work_item_view(row)

        return self.sync(go)

    def work_item_view(self, row: Any) -> dict[str, Any]:
        return {
            "id": row.id, "kind": row.kind, "title": row.title, "lead_id": row.lead_id, "content": row.content,
            "status": row.status, "decided_by": row.decided_by, "created_at": iso(row.created_at),
            "decided_at": iso(row.decided_at),
        }  # fmt: skip

    def decide_work_item(self, s: Session, item_id: int, approve: bool, actor: str) -> dict[str, Any]:
        row = s.get(self.m.WorkItem, item_id)
        if row is None:
            raise KitError(404, "No such item")
        if row.status != "draft":
            raise KitError(409, f"This item is {row.status}, not waiting for approval")
        row.status = "approved" if approve else "rejected"
        row.decided_by, row.decided_at = actor, datetime.now(UTC).replace(tzinfo=None)
        self.audit(s, actor, "work_item.approve" if approve else "work_item.reject", id=item_id)
        return self.work_item_view(row)

    # ---- handoff -----------------------------------------------------------------------------

    def workspace_view(self, s: Session) -> dict[str, Any]:
        """The agent's flow page: its fixed spec (prompts/workspace.json) with live counts from its own tables.

        Inputs count the inbox by sender, outputs count the leads this agent passed on by target. A card that has
        no data source (an outside tool or a person) shows no count rather than a made-up one.
        """
        import json as _json
        from collections import Counter

        from cargoflow_shared.profile import active_profile

        profile = active_profile()
        path = self.spec.prompt_dir / "workspace.json"
        spec = _json.loads(profile.fill(path.read_text("utf-8"))) if path.is_file() else {}
        m = self.m
        inbox = Counter((r.from_agent, r.status) for r in s.query(m.InboxItem).all())
        sent = Counter((r.to_target, r.status) for r in s.query(m.HandoffLog).all())
        work = Counter((r.kind, r.status) for r in s.query(m.WorkItem).all())
        tracks: Counter[str] = Counter()
        for r in s.query(m.WorkItem).filter(m.WorkItem.kind == "score").limit(1000):
            if isinstance(r.content, dict) and r.content.get("track"):
                tracks[r.content["track"]] += 1

        def in_card(c: dict[str, Any]) -> dict[str, Any]:
            agents = c.get("agents") or []
            if agents:
                waiting = sum(inbox[(a, "waiting")] for a in agents)
                done = sum(n for (a, st), n in inbox.items() if a in agents and st != "waiting")
                return {**c, "waiting": waiting, "done": done}
            return {**c, "waiting": None, "done": None}

        def out_card(c: dict[str, Any]) -> dict[str, Any]:
            if c.get("track"):
                return {**c, "total": tracks[c["track"]], "pending": None}
            if c.get("agent"):
                rows = {st: n for (t, st), n in sent.items() if t == c["agent"]}
                return {**c, "total": sum(rows.values()), "pending": rows.get("pending_approval", 0)}
            if c.get("work_kind"):
                rows = {st: n for (k, st), n in work.items() if k == c["work_kind"]}
                return {**c, "total": sum(rows.values()), "pending": rows.get("draft", 0)}
            return {**c, "total": None, "pending": None}

        return {
            "agent": self.spec.agent_id,
            "name": self.spec.name,
            "profile": {
                "id": profile.id, "name": profile.name, "languages": profile.company.languages,
                "scorecard": [{"key": f.key, "label": f.label, "weight": f.weight} for f in profile.scorecard],
            },
            **{k: spec.get(k) for k in ("number", "title", "subtitle", "steps", "rule", "tools", "outcome")},
            "inputs": [in_card(c) for c in spec.get("inputs", [])],
            "outputs": [out_card(c) for c in spec.get("outputs", [])],
            "configured": bool(spec),
            "work": {"draft": sum(n for (k, st), n in work.items() if st == "draft"), "total": sum(work.values())},
        }

    def edges_view(self, s: Session) -> dict[str, Any]:
        modes = self.settings(s).edge_modes

        def edge(e: FlowEdge) -> dict[str, Any]:
            node = self.flow.node(e.to if e.source == self.spec.agent_id else e.source)
            return {
                "from": e.source,
                "to": e.to,
                "other": node.name if node else None,
                "label": e.label,
                "kind": e.kind,
                "default_mode": e.mode,
                "mode": effective_mode(e, modes),
                "editable": e.kind == "normal",
                "triggers": e.triggers,
                "note": e.note,
            }

        return {
            "agent": self.spec.agent_id,
            "tools": self.spec.tools,
            "outgoing": [edge(e) for e in self.flow.outgoing(self.spec.agent_id)],
            "incoming": [edge(e) for e in self.flow.incoming(self.spec.agent_id)],
        }

    async def pass_lead(
        self,
        *,
        lead_id: str,
        to: str,
        reason: str,
        trigger: str | None = None,
        payload: dict[str, Any] | None = None,
        session_id: str | None = None,
        actor: str = "agent",
    ) -> dict[str, Any]:
        """Passes a lead along one allowed connection: log it, then publish it unless approval is needed."""
        payload = payload or {}
        edge = check_route(
            self.spec.agent_id, to, trigger=trigger, score=payload.get("score"), flow=self.flow
        )
        cid = get_correlation_id() or new_correlation_id()

        def create(s: Session) -> dict[str, Any]:
            mode = effective_mode(edge, self.settings(s).edge_modes)
            row = self.m.HandoffLog(
                id=str(uuid.uuid4()),
                lead_id=lead_id,
                from_agent=self.spec.agent_id,
                to_target=to,
                kind=edge.kind,
                mode=mode,
                status="pending_approval" if mode == "needs_approval" else "pending_delivery",
                reason=reason,
                trigger=trigger,
                payload=payload,
                session_id=session_id,
                correlation_id=cid,
            )
            s.add(row)
            self.audit(s, actor, "handoff.create", handoff_id=row.id, to=to, mode=mode, lead_id=lead_id)
            s.flush()
            return self.handoff_view(row)

        view = await self.db(create)
        if view["status"] == "pending_delivery":
            return await self.deliver(view["id"])
        return view

    def handoff_view(self, row: Any) -> dict[str, Any]:
        return {
            "id": row.id,
            "lead_id": row.lead_id,
            "from": row.from_agent,
            "to": row.to_target,
            "kind": row.kind,
            "mode": row.mode,
            "status": row.status,
            "reason": row.reason,
            "trigger": row.trigger,
            "payload": row.payload,
            "session_id": row.session_id,
            "correlation_id": row.correlation_id,
            "decided_by": row.decided_by,
            "created_at": iso(row.created_at),
            "decided_at": iso(row.decided_at),
        }

    async def deliver(self, handoff_id: str) -> dict[str, Any]:
        """Publishes the pass on Redis Streams. If that fails the row stays pending_delivery and is retried."""
        row = await self.db(lambda s: self.handoff_view(s.get(self.m.HandoffLog, handoff_id)))
        event = Event(
            type=EventType.LEAD_HANDOFF,
            source=self.spec.service,
            idempotency_key=f"handoff:{handoff_id}",
            correlation_id=row["correlation_id"],
            payload={
                "handoff_id": handoff_id,
                "lead_id": row["lead_id"],
                "from": row["from"],
                "to": row["to"],
                "kind": row["kind"],
                "reason": row["reason"],
                "trigger": row["trigger"],
                "payload": row["payload"],
            },
        )
        ok = await self._publish(event)

        def mark(s: Session) -> dict[str, Any]:
            r = s.get(self.m.HandoffLog, handoff_id)
            if ok and r.status in ("pending_delivery", "pending_approval"):
                r.status = "sent"
            return self.handoff_view(r)

        return await self.db(mark)

    async def _publish(self, event: Event) -> bool:
        redis = self.redis
        if redis is None:
            return False
        try:
            await EventBus(redis, self.spec.service, prefix=self.bus_prefix).publish(event)
            return True
        except Exception:
            log.warning("could not publish %s; it will be retried", event.type, exc_info=False)
            return False

    async def decide(self, handoff_id: str, approve: bool, actor: str) -> dict[str, Any]:
        def go(s: Session) -> dict[str, Any]:
            row = s.get(self.m.HandoffLog, handoff_id)
            if row is None:
                raise KitError(404, "No such handoff")
            if row.status != "pending_approval":
                raise KitError(409, f"This handoff is {row.status}, not waiting for approval")
            row.decided_by, row.decided_at = actor, datetime.now(UTC).replace(tzinfo=None)
            row.status = "pending_delivery" if approve else "rejected"
            self.audit(s, actor, "handoff.approve" if approve else "handoff.reject", handoff_id=handoff_id)
            return self.handoff_view(row)

        view = await self.db(go)
        return await self.deliver(handoff_id) if approve else view

    async def flush_undelivered(self) -> int:
        ids = await self.db(
            lambda s: list(
                s.scalars(select(self.m.HandoffLog.id).where(self.m.HandoffLog.status == "pending_delivery"))
            )
        )
        for handoff_id in ids:
            await self.deliver(handoff_id)
        return len(ids)

    async def on_event(self, event: Event) -> None:
        """Receives a pass from the stream into this agent's inbox. Safe to run twice for one event."""
        p = event.payload
        if p.get("to") != self.spec.agent_id:
            return

        def save(s: Session) -> None:
            if (
                s.scalar(select(self.m.InboxItem.id).where(self.m.InboxItem.handoff_id == p["handoff_id"]))
                is None
            ):
                s.add(
                    self.m.InboxItem(
                        handoff_id=p["handoff_id"],
                        lead_id=p["lead_id"],
                        from_agent=p["from"],
                        kind=p["kind"],
                        reason=p["reason"],
                        trigger=p.get("trigger"),
                        payload=p.get("payload") or {},
                        correlation_id=event.correlation_id,
                        status="waiting",
                    )
                )

        await self.db(save)
        if self.spec.on_received is not None:
            try:
                await self.spec.on_received(p, event.correlation_id)
            except Exception:
                # The pass is safe in the inbox as "waiting"; a person or a retry can still act on it.
                log.exception("on_received failed for %s", p.get("handoff_id"))

    @contextlib.asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        """Run the inbox consumer while the service is up. Without Redis (unit tests) it does nothing."""
        stop = asyncio.Event()
        tasks: list[asyncio.Task[None]] = []
        if self.redis is not None:
            bus = EventBus(self.redis, self.spec.service, prefix=self.bus_prefix)

            async def retry_loop() -> None:
                while not stop.is_set():
                    try:
                        await self.flush_undelivered()
                    except Exception:
                        log.exception("retrying undelivered handoffs failed")
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(stop.wait(), 15)

            tasks = [
                asyncio.create_task(bus.run({EventType.LEAD_HANDOFF: self.on_event}, stop)),
                asyncio.create_task(retry_loop()),
            ]
        try:
            yield
        finally:
            stop.set()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    def dispose(self) -> None:
        if self._engine is not None:
            self._engine.dispose()
