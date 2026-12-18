"""The agent flow. shared/flow/agent_flow.json is the only place a connection may be defined.

Nothing in code names a route. An agent can pass a lead only along its own outgoing edges here.
"""

import json
from collections.abc import Mapping
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cargoflow_shared.paths import shared_file

Mode = Literal["auto", "needs_approval"]


class RouteNotAllowed(Exception):
    """A lead was sent along a connection that is not in agent_flow.json."""

    def __init__(self, message: str, *, allowed: list[str]) -> None:
        super().__init__(message)
        self.allowed = allowed


class ScoreRange(BaseModel):
    score_gte: int | None = None
    score_lte: int | None = None

    def contains(self, score: int) -> bool:
        return (self.score_gte is None or score >= self.score_gte) and (
            self.score_lte is None or score <= self.score_lte
        )


class FlowNode(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    n: int | None = None
    name: str
    tools: str = ""
    kind: Literal["agent", "human", "reader"] = "agent"


class FlowEdge(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    source: str = Field(alias="from")
    to: str
    label: str = ""
    kind: Literal["normal", "escalation"] = "normal"
    mode: Mode = "auto"
    when: ScoreRange | None = None
    triggers: list[str] = []
    sla_minutes: int | None = None
    note: str | None = None

    @property
    def key(self) -> str:
        return f"{self.source}>{self.to}"


class FlowConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")
    version: int
    escalation_triggers: list[str]
    nodes: list[FlowNode]
    edges: list[FlowEdge]

    @model_validator(mode="after")
    def _consistent(self) -> "FlowConfig":
        ids = {n.id for n in self.nodes}
        for e in self.edges:
            if e.source not in ids or e.to not in ids:
                raise ValueError(f"edge {e.key} names an unknown node")
            if e.kind == "escalation" and not e.triggers:
                raise ValueError(f"escalation edge {e.key} needs triggers")
            if e.kind == "normal" and e.triggers:
                raise ValueError(f"normal edge {e.key} must not have triggers")
            if not set(e.triggers) <= set(self.escalation_triggers):
                raise ValueError(f"edge {e.key} has an unknown trigger")
        return self

    def node(self, node_id: str) -> FlowNode | None:
        return next((n for n in self.nodes if n.id == node_id), None)

    def outgoing(self, agent: str) -> list[FlowEdge]:
        return [e for e in self.edges if e.source == agent]

    def incoming(self, agent: str) -> list[FlowEdge]:
        return [e for e in self.edges if e.to == agent]


@lru_cache
def load_flow() -> FlowConfig:
    return FlowConfig.model_validate(json.loads(shared_file("flow", "agent_flow.json").read_text("utf-8")))


def route_for_score(score: int, flow: FlowConfig | None = None) -> FlowEdge | None:
    """The Qualifier connection a score takes: 70+ Handoff, below 70 Nurture (40 to 69 normal, below 40 long track)."""
    flow = flow or load_flow()
    return next((e for e in flow.outgoing("qualifier") if e.when and e.when.contains(score)), None)


def check_route(
    sender: str,
    to: str,
    *,
    trigger: str | None = None,
    score: int | None = None,
    require_score: bool = True,
    flow: FlowConfig | None = None,
) -> FlowEdge:
    """Returns the edge a pass may use, or raises RouteNotAllowed with a plain reason."""
    flow = flow or load_flow()
    outgoing = flow.outgoing(sender)
    allowed = sorted({e.to for e in outgoing})
    options = [e for e in outgoing if e.to == to]
    if not options:
        raise RouteNotAllowed(
            f"{sender} cannot pass a lead to {to}. It may pass to: {', '.join(allowed) or 'nobody (read-only)'}.",
            allowed=allowed,
        )
    edge = options[0]
    if edge.kind == "escalation":
        if trigger not in edge.triggers:
            raise RouteNotAllowed(
                f"{sender} may hand over to {to} only for: {', '.join(edge.triggers)}.", allowed=allowed
            )
    elif trigger is not None:
        raise RouteNotAllowed(
            f"{sender} to {to} is a normal connection and takes no trigger.", allowed=allowed
        )
    if edge.when is not None and (score is not None or require_score):
        if score is None:
            raise RouteNotAllowed(f"{sender} to {to} needs the lead's score.", allowed=allowed)
        if not edge.when.contains(score):
            raise RouteNotAllowed(
                f"A score of {score} does not take the {sender} to {to} connection.", allowed=allowed
            )
    return edge


def effective_mode(edge: FlowEdge, overrides: Mapping[str, str] | None = None) -> Mode:
    """Escalations are always automatic: a hand-over must happen at once."""
    if edge.kind == "escalation":
        return "auto"
    value = (overrides or {}).get(edge.key)
    return value if value in ("auto", "needs_approval") else edge.mode  # type: ignore[return-value]
