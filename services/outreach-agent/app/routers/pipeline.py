"""HTTP API for the 11-tab Outreach page. The gateway serves these as /api/outreach/* and authenticates.

Reads are free. Every change needs `confirm: true` and runs an operation from app.services.operations, the
same one the chat runs, which writes the audit log (activities) with who and when. The click-tracking link
(/track/c/...) is the one public route: recipients open it from an email.
"""

from typing import Any

from fastapi import APIRouter
from fastapi.responses import RedirectResponse
from pydantic import Field
from sqlalchemy.orm import Session

from app import models as m
from app import schemas as s
from app.routers import RunnerDep, SessionDep, SignedIn, who
from app.services import handoffs, operations, pipeline, sending, submissions
from app.services.common import log

router = APIRouter(tags=["outreach pipeline"])


# ---- leads ---------------------------------------------------------------------------------------------


@router.get("/leads")
def list_leads(session: SessionDep) -> list[dict[str, Any]]:
    return pipeline.leads(session)


@router.get("/research-inbox")
def research_inbox(runner: RunnerDep, session: SessionDep) -> dict[str, Any]:
    """What has arrived from the Research Agent (the only way a lead enters this service)."""
    return operations.research_inbox(session, runner)


# ---- submissions from the Research Agent: approved here by a signed-in person ---------------------------------------


@router.get("/submissions")
def list_submissions(runner: RunnerDep, session: SessionDep) -> dict[str, Any]:
    """Every Research run that submitted leads for approval, newest first, with what is waiting and what is drafted."""
    return submissions.list_all(session, runner)


@router.get("/submissions/{run_id}")
def read_submission(run_id: int, runner: RunnerDep, session: SessionDep) -> dict[str, Any]:
    return submissions.one(session, runner, run_id)


@router.post("/submissions/{run_id}/approve")
async def approve_submission(run_id: int, body: s.SubmissionApproveIn, runner: RunnerDep, person: SignedIn) -> dict[str, Any]:
    """A signed-in person approves the run's pending leads (the `x-user` header is the approver). Drafting then starts
    for exactly the leads approved. Nothing is sent: each draft still needs its own approval."""
    return await operations.approve_submission(runner, run_id, person, body.lead_ids, body.actor)


@router.post("/submissions/{run_id}/reject")
async def reject_submission(run_id: int, body: s.SubmissionRejectIn, runner: RunnerDep, person: SignedIn) -> dict[str, Any]:
    return await operations.reject_submission(runner, run_id, person, body.lead_ids, body.reason, body.actor)


@router.get("/leads/{lead_id}", response_model=s.LeadDetail)
def read_lead(lead_id: int, session: SessionDep) -> s.LeadDetail:
    """One lead for the Leads side panel: details, research, emails, replies, handoffs and the timeline."""
    return operations.lead_detail(session, lead_id)


@router.post("/leads/{lead_id}/fix", response_model=s.LeadDetail)
async def fix_lead(lead_id: int, body: s.FixIn, runner: RunnerDep) -> s.LeadDetail:
    fields = body.model_dump(exclude_unset=True, exclude={"confirm", "actor"})
    await operations.fix_lead(runner, who(body.actor), lead_id, fields)
    with Session(runner.engine) as session:
        return operations.lead_detail(session, lead_id)


@router.put("/leads/{lead_id}/eligibility", response_model=s.LeadDetail)
def set_eligibility(lead_id: int, body: s.EligibilityIn, session: SessionDep) -> s.LeadDetail:
    changes = body.model_dump(exclude_unset=True, exclude={"confirm", "actor"})
    operations.set_eligibility(session, who(body.actor), lead_id, changes)
    return operations.lead_detail(session, lead_id)


@router.post("/leads/{lead_id}/notes", response_model=s.LeadDetail)
def add_note(lead_id: int, body: s.NoteIn, session: SessionDep) -> s.LeadDetail:
    operations.add_note(session, who(body.actor), lead_id, body.text)
    return operations.lead_detail(session, lead_id)


@router.post("/leads/{lead_id}/draft", response_model=s.LeadDetail)
async def draft_one(lead_id: int, body: s.Action, runner: RunnerDep) -> s.LeadDetail:
    """Writes the one initial email if the lead has none yet. Nothing is sent."""
    await operations.draft_one(runner, who(body.actor), lead_id)
    with Session(runner.engine) as session:
        return operations.lead_detail(session, lead_id)


@router.post("/leads/{lead_id}/replies", response_model=s.LeadDetail)
def record_reply(lead_id: int, body: s.ResponseIn, session: SessionDep) -> s.LeadDetail:
    """Records a real reply the lead sent (pasted from the mailbox). The rules classify it unless overridden."""
    operations.record_reply(session, who(body.actor), lead_id, body)
    return operations.lead_detail(session, lead_id)


@router.post("/replies/{response_id}/reclassify", response_model=s.LeadDetail)
def reclassify(response_id: int, body: s.ReclassifyIn, session: SessionDep) -> s.LeadDetail:
    lead_id = operations.reclassify(session, who(body.actor), response_id, body.classification, body.follow_up_at)
    return operations.lead_detail(session, lead_id)


@router.post("/leads/{lead_id}/suppress", response_model=s.LeadDetail)
def suppress_lead(lead_id: int, body: s.SuppressLeadIn, runner: RunnerDep) -> s.LeadDetail:
    operations.suppress_leads(runner, who(body.actor), [lead_id], body.note)
    with Session(runner.engine) as session:
        return operations.lead_detail(session, lead_id)


@router.post("/leads/{lead_id}/reactivate", response_model=s.LeadDetail)
def reactivate(lead_id: int, body: s.ReactivateIn, session: SessionDep) -> s.LeadDetail:
    operations.reactivate(session, who(body.actor), lead_id, body.permission_evidence)
    return operations.lead_detail(session, lead_id)


class RouteIn(s.Action):
    lead_ids: list[int] = Field(min_length=1, max_length=200)


@router.post("/handoff")
async def create_handoff(body: RouteIn, runner: RunnerDep) -> dict[str, Any]:
    """Hands the leads to the Handoff Agent: one-page brief, a salesperson, a call within 15 business minutes."""
    return await operations.route_leads(runner, who(body.actor), body.lead_ids, "handoff")


@router.post("/whatsapp")
async def route_whatsapp(body: RouteIn, runner: RunnerDep) -> dict[str, Any]:
    """Routes the leads to the WhatsApp Agent. Without a number and consent the lead is blocked: Email only."""
    return await operations.route_leads(runner, who(body.actor), body.lead_ids, "whatsapp")


@router.post("/handoffs/{handoff_id}/retry", response_model=s.LeadDetail)
async def retry_handoff(handoff_id: int, body: s.Action, runner: RunnerDep) -> s.LeadDetail:
    lead_id = await operations.retry_handoff(runner, who(body.actor), handoff_id)
    with Session(runner.engine) as session:
        return operations.lead_detail(session, lead_id)


# ---- drafts --------------------------------------------------------------------------------------------


@router.get("/drafts")
def list_drafts(session: SessionDep) -> list[dict[str, Any]]:
    return pipeline.drafts(session)


class GenerateIn(s.Action):
    lead_ids: list[int] | None = Field(None, max_length=500)


@router.post("/drafts/generate", status_code=202)
async def generate_drafts(body: GenerateIn, runner: RunnerDep) -> dict[str, Any]:
    """Starts writing one email per eligible lead (the model, or the template without a key). Poll GET."""
    return operations.start_drafts(runner, who(body.actor), body.lead_ids)


@router.get("/drafts/generate")
def draft_job(runner: RunnerDep) -> dict[str, Any]:
    return runner.draft_job


class DraftEdit(s.Action):
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=5000)


@router.put("/drafts/{email_id}")
def edit_draft(email_id: int, body: DraftEdit, session: SessionDep) -> dict[str, Any]:
    """Saves the reviewer's text and checks it again (length, subject, mandatory lines, no price)."""
    return operations.edit_draft(session, who(body.actor), email_id, body.subject, body.body)


class DraftsIn(s.Action):
    email_ids: list[int] = Field(min_length=1, max_length=500)
    reason: str | None = Field(None, max_length=255)


@router.post("/drafts/approve")
def approve_drafts(body: DraftsIn, runner: RunnerDep) -> dict[str, Any]:
    """Queues the drafts for the paced sender. A draft that fails the server check is refused with the reason."""
    return operations.approve_drafts(runner, who(body.actor), body.email_ids)


@router.post("/drafts/reject")
def reject_drafts(body: DraftsIn, runner: RunnerDep) -> dict[str, Any]:
    return operations.reject_drafts(runner, who(body.actor), body.email_ids, body.reason)


class RejectIn(s.Action):
    reason: str | None = Field(None, max_length=255)


@router.post("/batches/{sector}/approve")
def approve_batch(sector: str, body: s.Action, runner: RunnerDep) -> dict[str, Any]:
    """Approves every waiting draft of the sector that passes the server check; the rest are listed."""
    return operations.approve_batch(runner, who(body.actor), sector)


@router.post("/batches/{sector}/reject")
def reject_batch(sector: str, body: RejectIn, runner: RunnerDep) -> dict[str, Any]:
    return operations.reject_batch(runner, who(body.actor), sector, body.reason)


# ---- sending -------------------------------------------------------------------------------------------


@router.get("/send-queue")
def send_queue(runner: RunnerDep, session: SessionDep) -> dict[str, Any]:
    data = pipeline.send_queue(session, runner.settings)
    session.commit()
    return data


@router.post("/send/pause")
def pause(body: s.Action, runner: RunnerDep) -> dict[str, Any]:
    return operations.set_paused(runner, who(body.actor), True)


@router.post("/send/resume")
def resume(body: s.Action, runner: RunnerDep) -> dict[str, Any]:
    """Starts (or resumes) the paced sender: approved emails go out one at a time within the daily limit."""
    return operations.set_paused(runner, who(body.actor), False)


class TestIn(s.Action):
    email_id: int | None = None


@router.post("/send/test")
async def send_test(body: TestIn, runner: RunnerDep) -> dict[str, Any]:
    """Sends one draft (or a short test text) to the configured test address only. Never to a lead."""
    return await operations.send_test(runner, who(body.actor), body.email_id)


@router.post("/emails/{email_id}/resolve", response_model=s.LeadDetail)
def resolve_email(email_id: int, body: s.ResolveIn, session: SessionDep) -> s.LeadDetail:
    """A failed or uncertain email: retry it, record that it did go out, or cancel it."""
    lead_id = operations.resolve_email(session, who(body.actor), email_id, body.action)
    return operations.lead_detail(session, lead_id)


@router.post("/emails/{email_id}/events", response_model=s.LeadDetail)
def record_email_event(email_id: int, body: s.EventIn, session: SessionDep) -> s.LeadDetail:
    """A verified delivery confirmation or bounce (e.g. from a DSN). A bounce suppresses the address."""
    lead_id = operations.record_email_event(session, who(body.actor), email_id, body.type, body.source, body.evidence)
    return operations.lead_detail(session, lead_id)


# ---- events and outcome views -------------------------------------------------------------------------------


@router.get("/events")
def list_events(runner: RunnerDep, session: SessionDep) -> Any:
    return pipeline.events(session, runner.settings)


@router.post("/events/poll")
async def poll_mailbox(body: s.Action, runner: RunnerDep) -> dict[str, Any]:
    """Reads the mailbox now (IMAP) instead of waiting for the next automatic poll."""
    return await operations.poll_mailbox(runner)


@router.get("/no-reply")
def list_no_reply(runner: RunnerDep, session: SessionDep) -> Any:
    return pipeline.no_reply(session, runner.settings)


@router.get("/bounced")
def list_bounced(session: SessionDep) -> Any:
    return pipeline.bounced(session)


@router.get("/viewed")
def list_viewed(session: SessionDep) -> Any:
    return pipeline.viewed(session)


@router.get("/handoff")
def list_handoff(runner: RunnerDep, session: SessionDep) -> Any:
    return pipeline.handoff(session, runner.settings)


@router.get("/whatsapp")
def list_whatsapp(runner: RunnerDep, session: SessionDep) -> Any:
    return pipeline.whatsapp(session, runner.settings)


# ---- suppression -----------------------------------------------------------------------------------------


@router.get("/suppression")
def list_suppression(session: SessionDep) -> Any:
    return pipeline.suppression(session)


class SuppressIn(s.Action):
    emails: list[str] = Field(min_length=1, max_length=200)
    reason: str | None = Field(None, max_length=200)


@router.post("/suppression")
def add_suppression(body: SuppressIn, runner: RunnerDep) -> dict[str, Any]:
    return operations.suppress_emails(runner, who(body.actor), body.emails, body.reason)


# ---- click tracking (public) -------------------------------------------------------------------------------


@router.get("/track/c/{token}", include_in_schema=False)
def track_click(token: str, runner: RunnerDep) -> RedirectResponse:
    """A click without a reply is Little ok: the lead goes to the WhatsApp tab (Email only without consent)."""
    settings = runner.settings
    target = settings.product_url or "about:blank"
    email_id = sending.click_email_id(settings, token)
    if email_id is not None:
        with Session(runner.engine) as session:
            email = session.get(m.Email, email_id)
            if email is not None and email.sent_at is not None:
                email.events.append(m.EmailEvent(type="clicked", source="tracking_link", detail="product link"))
                p = email.prospect
                p.follow_up_at, p.next_reengage_at = None, None
                log(session, p, "tracking_link", "email.clicked", email_id=email.id)
                log(session, p, "tracking_link", "sequence.paused", reason="click")
                if not p.responses:
                    handoffs.queue(session, p, "whatsapp", "tracking_link")
                session.commit()
    return RedirectResponse(target, status_code=302)
