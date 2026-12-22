"""Agent context: starter files, versions (draft, publish, rollback) and the prompt sent to the model."""

import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from cargoflow_shared.flow import FlowConfig, effective_mode
from cargoflow_shared.paths import shared_file
from cargoflow_shared.profile import BusinessProfile, active_profile

FRONT_MATTER = re.compile(r"\A---\n.*?\n---\n", re.S)


class ContextContent(BaseModel):
    system_prompt: str = Field(min_length=1, max_length=20_000)
    rules: list[str] = Field(default_factory=list, max_length=50)
    allowed_tools: list[str] = Field(default_factory=list)
    knowledge_files: list[str] = Field(default_factory=list)
    examples: list[dict[str, str]] = Field(default_factory=list, max_length=20)
    starter: bool = False  # True until the owner publishes their own version


class ContextPatch(BaseModel):
    system_prompt: str | None = Field(default=None, min_length=1, max_length=20_000)
    rules: list[str] | None = None
    allowed_tools: list[str] | None = None
    knowledge_files: list[str] | None = None
    examples: list[dict[str, str]] | None = None
    note: str | None = Field(default=None, max_length=300)


def base_rules(agent_id: str | None = None, profile: BusinessProfile | None = None) -> str:
    """The locked rules, filled from the active Business Profile.

    An agent with its own prompts/base_rules.<agent>.md gets that instead. Lines that start with
    [india] are the India compliance rules: kept when the profile has them on, dropped when off.
    """
    profile = profile or active_profile()
    path = shared_file("prompts", "base_rules.md")
    if agent_id and (own := path.with_name(f"base_rules.{agent_id}.md")).is_file():
        path = own
    text = re.sub(r"<!--.*?-->\n?", "", path.read_text("utf-8"), flags=re.S)
    kept = []
    for line in text.splitlines():
        if line.startswith("- [india] "):
            if not profile.compliance.india:
                continue
            line = "- " + line[len("- [india] "):]
        kept.append(line)
    return profile.fill("\n".join(kept)).strip()


def load_starter(prompt_dir: Path) -> ContextContent:
    """prompts/chat_system.md plus prompts/chat_context.json. Both are drafts for the owner to review."""
    system = FRONT_MATTER.sub("", (prompt_dir / "chat_system.md").read_text("utf-8")).strip()
    extra: dict[str, Any] = json.loads((prompt_dir / "chat_context.json").read_text("utf-8"))
    return ContextContent(system_prompt=system, starter=True, **extra)


def knowledge_text(files: list[str], skip_missing: bool = False) -> str:
    """Reads only files inside shared/knowledge_base/ (English and Tamil).

    A saved context can still name a file that was later removed from the repo. When building a prompt
    (skip_missing=True) such a file is left out so the chat keeps working; saving still refuses it.
    """
    root = shared_file("knowledge_base").resolve()
    parts = []
    for name in files:
        path = (root / name).resolve()
        if root not in path.parents or not path.is_file():
            if skip_missing:
                continue
            raise ValueError(f"knowledge file {name!r} is not in shared/knowledge_base/")
        parts.append(f"### {name}\n{path.read_text('utf-8').strip()}")
    return "\n\n".join(parts)


def check_knowledge_files(files: list[str]) -> None:
    knowledge_text(files)


def render_system(
    content: ContextContent,
    *,
    agent_id: str,
    agent_name: str,
    flow: FlowConfig,
    edge_modes: dict[str, str] | None = None,
    actions: list[Any] | None = None,
    profile: BusinessProfile | None = None,
) -> str:
    profile = profile or active_profile()

    def edge_line(e: Any) -> str:
        target = flow.node(e.to)
        mode = (
            "hand over at once" if e.kind == "escalation" else effective_mode(e, edge_modes).replace("_", " ")
        )
        when = e.label or "always"
        return f"- {target.name if target else e.to} (`{e.to}`): {when}; {mode}"

    outgoing = flow.outgoing(agent_id)
    incoming = flow.incoming(agent_id)
    next_text = "\n".join(edge_line(e) for e in outgoing) or "- none: you only read and report"
    from_text = (
        "\n".join(f"- {flow.node(e.source).name}" for e in incoming if flow.node(e.source)) or "- none"
    )
    system = content.system_prompt.replace("{{agent_name}}", agent_name)
    system = system.replace("{{allowed_next}}", next_text).replace("{{inputs_from}}", from_text)
    system = profile.fill(system)
    sections = [system, profile.prompt_section()]
    if content.rules:
        sections.append(profile.fill("## Rules for this agent\n" + "\n".join(f"- {r}" for r in content.rules)))
    sections.append("## Locked rules (every agent, not editable)\n" + base_rules(agent_id, profile))
    if content.allowed_tools:
        sections.append("## Tools (listed for planning only: NOT connected, you cannot call them and must never invent their results)\n" + "\n".join(f"- {t}" for t in content.allowed_tools))
    if actions:
        lines = []
        for a in actions:
            args = json.dumps(a.params.model_json_schema().get("properties", {})) if a.params else "{}"
            lines.append(f"- `{a.name}` {args}: {a.description}")
        sections.append(
            "## Actions you can run (they are real and change the page the owner is looking at)\n"
            + "\n".join(lines)
            + "\nTo run one, set `action` to {name, args}. Run an action only when the owner asked for that work. "
            "Never describe a result you did not get: the service adds the real result after it runs."
        )
    sections.append("## You may pass a lead only to\n" + next_text)
    knowledge = knowledge_text(content.knowledge_files, skip_missing=True) if content.knowledge_files else ""
    if knowledge:
        sections.append("## Knowledge base (answer only from this)\n" + knowledge)
    if content.examples:
        shown = "\n\n".join(
            f"User: {e.get('user', '')}\nAgent: {e.get('assistant', '')}" for e in content.examples
        )
        sections.append(profile.fill("## Examples\n" + shown))
    return "\n\n".join(sections)
