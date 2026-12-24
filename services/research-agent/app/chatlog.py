"""The messages this service writes into the chat by itself when a run, or a second pass over a run, finishes.

A run takes seconds to minutes, so the reply to a search request can only say it started. When the run
ends, this module says what it produced, in the funnel's own numbers, and what comes next, with the buttons that
follow from the state. Written from the database, never by a model.
"""

import asyncio
import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cargoflow_shared.agent_kit.schemas import AgentReply
from cargoflow_shared.db import utcnow

from app import models as m
from app import workflow
from app.services import gate, known, progress
from app.workflow import State, plural

log = logging.getLogger(__name__)


def runs_phrase(runs: list[int]) -> str:
    if len(runs) == 1:
        return f"run {runs[0]}"
    return "runs " + ", ".join(str(r) for r in runs[:-1]) + f" and {runs[-1]}"


def dead_end_text(items: list[dict[str, Any]]) -> str:
    """Every organisation this search matched was already saved: say where they are and offer ways on."""
    n = len(items)
    sent = sum(1 for i in items if i["state"] == "sent")
    waiting = sum(1 for i in items if i["state"] == "waiting")
    where = runs_phrase(sorted({i["run_id"] for i in items}))
    head = f"I found {plural(n, 'matching organisation')}. "
    if sent == n:
        body = (f"All {n} were saved by {where} and are already with the Outreach Agent, so none are new." if n > 1
                else f"It was saved by {where} and is already with the Outreach Agent, so it is not new.")
    elif waiting == n:
        body = (f"All {n} were saved by {where} and are waiting for your approval there, so none are new." if n > 1
                else f"It was saved by {where} and is waiting for your approval there, so it is not new.")
    else:
        parts = [f"{sent} already with the Outreach Agent"] if sent else []
        parts += [f"{waiting} waiting for your approval"] if waiting else []
        rest = n - sent - waiting
        parts += [f"{rest} saved but not sendable"] if rest else []
        body = f"{n} were saved by earlier runs ({where}): {', '.join(parts)}. None are new."
    return head + body + " Here is what I can do:"


def _not_opened(s: Session, run_id: int) -> int:
    return s.scalar(
        select(func.count()).select_from(m.ResearchCandidate).where(
            m.ResearchCandidate.run_id == run_id, m.ResearchCandidate.drop_reason.like("website could not be opened%"))
    ) or 0


def _why_nothing(s: Session, run: m.ResearchRun, funnel: dict[str, Any]) -> str:
    reasons = [d for d in funnel["drops"] if d["stage"] in ("discover", "verify")][:2]
    if not reasons:
        return ""
    return " The main reasons: " + "; ".join(f"{d['n']} {d['reason']}" for d in reasons) + "."


def finished(s: Session, run: m.ResearchRun, mode: str | None = None) -> tuple[str, dict[str, Any]]:
    """(the words, the payload) for a run or pass that has just ended."""
    info = (run.report or {}).get("pass") or {}
    state = workflow.state_of(s, run, focus="verify" if mode == "verify" else "")
    funnel = progress.funnel(s, run)
    r = f"run {run.id}"
    rows, ready = state.rows, state.ready
    unverified = rows - ready - state.sent
    nothing_sent = " Nothing has been sent." if not state.sent else ""
    stage: str | None = None

    if mode == "fresh":
        checked, changed, failed = info.get("checked", 0), info.get("changed", 0), info.get("failed", 0)
        text = (f"Re-verified {plural(checked, 'organisation')}: {changed} {'has' if changed == 1 else 'have'} new contact details, "
                f"{checked - changed} unchanged" + (f", {failed} could not be re-checked" if failed else "") + ". Nothing was sent.")
        return text, workflow.payload(state, stage="verify")
    if mode == "verify":
        checked, passed = info.get("checked", 0), info.get("passed", 0)
        if not checked:
            text = f"Verify finished on {r}: nothing needed checking."
        else:
            text = f"Verify finished on {r}: {checked} checked, {passed} passed."
            left = _not_opened(s, run.id)
            if left:
                text += f" {plural(left, 'website')} still could not be opened."
            text += f" {ready} ready for your approval." if ready else " Nothing is ready to approve yet."
            text += nothing_sent
        if info.get("error"):
            text += f" The pass stopped early: {info['error']}"
        return text, workflow.payload(state, stage="verify", focus="verify")
    if mode == "more":
        before = info.get("rows_before", 0)
        if rows > before:
            text = (f"Run {run.id} now has {plural(rows, 'organisation')} ({rows - before} more than before): "
                    f"{ready} ready for your approval.{nothing_sent}")
        else:
            text = f"Run {run.id} still has {plural(rows, 'organisation')}: the search found nothing more that passes the checks."
        if info.get("error"):
            text += f" The pass stopped early: {info['error']}"
        return text, workflow.payload(state, stage="review" if ready else None)

    # A new search that has just ended.
    if run.status == "failed" or state.flow == gate.FAILED:
        return (f"Run {run.id} did not finish: {(run.alert or 'something went wrong').rstrip('.')}. "
                "I can try it again, or you can start a new search."), workflow.payload(state)
    early = f"Stopped early: {run.alert.rstrip('.')}. " if run.status == "budget_stopped" and run.alert else ""
    found = funnel["discovered"]
    items = known.for_run(s, run)
    if rows == 0 and items:
        return dead_end_text(items), workflow.payload(
            state, stage="discover", shown={"kind": "known", "rows": [], "ids": [i["company_id"] for i in items], "more": False},
            list={"items": known.listing(items)})
    if rows == 0:
        opened = _not_opened(s, run.id)
        if state.retryable:
            other = state.retryable - opened
            bits = [f"{plural(opened, 'website')} could not be opened"] if opened else []
            bits += [f"{other} could not be finished"] if other else []
            text = (f"Search finished ({r}). {early}Discover found {plural(found, 'website')}, but nothing can be sent: "
                    f"{' and '.join(bits)}. Run Verify tries them again.")
            stage = "verify"
        elif found:
            text = (f"Search finished ({r}). {early}Discover found {plural(found, 'website')}, but none could be confirmed, "
                    f"so nothing can be sent.{_why_nothing(s, run, funnel)} A wider area or another kind of organisation may help.")
        else:
            text = f"Search finished ({r}). {early}The search returned no websites, so nothing can be sent. A wider area or another kind of organisation may help."
        return text, workflow.payload(state, stage=stage)
    where = " worldwide" if state.world else (f" in {state.city}" if state.city and not state.area else (f" near {state.area}" if state.area else ""))
    if ready:
        text = f"Search finished ({r}). {early}Found {plural(rows, 'organisation')}{where}. {workflow.ready_line(state)}"
        text += f" {unverified} {'is' if unverified == 1 else 'are'} Unverified and cannot be sent." if unverified > 0 else ""
    else:
        text = (f"Search finished ({r}). {early}Found {plural(rows, 'organisation')}{where}, but none is Verified, so nothing "
                "can be sent. Open Review to see why.")
    if items:
        text += f" {len(items)} {'was' if len(items) == 1 else 'were'} already known from earlier runs."
    left = state.retryable
    if left and ready:
        text += f" {plural(left, 'website')} could not be checked: say run verify to try them again."
    asked = (run.query or {}).get("asked")
    if asked:
        text += f" You asked for {asked}; one run holds {(run.query or {}).get('limit')}, so the rest can come in a follow-up run."
    text += progress.ranking_note(run)
    return text + nothing_sent, workflow.payload(state, stage="review" if ready else None)


def _reply(text: str, payload: dict[str, Any]) -> dict[str, Any]:
    return AgentReply(summary=text, payload=payload).model_dump(mode="json")


async def _after_the_reply(s: Session, chat_id: str, seconds: float = 6.0) -> None:
    """A run can end before the reply to the message that started it is saved. Wait for it, so the two never swap places."""
    from app.kit import kit

    msg = kit.m.ChatMessage
    for _ in range(int(seconds / 0.1)):
        s.expire_all()
        last = s.scalar(select(msg.role).where(msg.session_id == chat_id).order_by(msg.id.desc()).limit(1))
        if last != "user":
            return
        await asyncio.sleep(0.1)


async def announce(s: Session, run: m.ResearchRun, mode: str | None = None) -> None:
    """Writes the end-of-run message into the chat the run belongs to. Never raises: a finished run stays finished."""
    chat_id = (((run.report or {}).get("pass") or {}).get("session_id") if mode else None) or run.session_id
    if not chat_id:
        return
    try:
        from app.kit import kit

        chat = s.get(kit.m.ChatSession, chat_id)
        if chat is None:
            return
        text, payload = finished(s, run, mode)
        await _after_the_reply(s, chat_id)
        s.add(kit.m.ChatMessage(
            session_id=chat_id, role="assistant", content=text, result=_reply(text, payload),
            meta={"by": "code", "provider": "none", "model": "none", "mock": False, "event": "run.finished"},
        ))
        chat.updated_at = utcnow()
        s.commit()
    except Exception:
        s.rollback()
        log.exception("could not write the end-of-run message", extra={"run_id": run.id})
