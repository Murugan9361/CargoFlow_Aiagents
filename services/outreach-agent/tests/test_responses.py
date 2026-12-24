"""Response classification and the cases: interested, follow up later, not interested, unsubscribed."""

from datetime import datetime, timedelta

import pytest
from app import models as m
from app.services import drafting, emails, handoffs, intake, responses, sending
from app.services.common import Conflict, NotEligible, is_unsubscribed
from cargoflow_shared.db import utcnow
from conftest import SETTINGS, FakeKit, RecordingMailer, add_prospect, drafted, handoff_returning, real, sent
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

NOW = datetime(2026, 12, 18, 10, 0)


@pytest.mark.parametrize(("text", "status"), [
    ("Yes, interested. Can we schedule a demo?", "interested"),
    ("Sounds good, please send a quotation.", "interested"),
    ("Please continue on WhatsApp.", "interested"),
    ("Busy now, get back to me in 3 weeks.", "follow_up_later"),
    ("Not interested right now, contact us next quarter.", "follow_up_later"),
    ("Thanks, but not interested.", "not_interested"),
    ("We already have a freight partner.", "not_interested"),
    ("Please unsubscribe me.", "unsubscribed"),
    ("Remove me from your list.", "unsubscribed"),
    ("Who is this?", "replied"),
])  # fmt: skip
def test_classification(text: str, status: str) -> None:
    assert responses.classify(text, NOW).status == status


def test_quoted_footer_does_not_count_as_unsubscribe() -> None:
    text = 'Interested, call me.\n\nOn Mon, Team CargoFlow wrote:\n> reply with "unsubscribe" and we will not email you'
    assert responses.classify(text, NOW).status == "interested"


@pytest.mark.parametrize(("text", "expected"), [
    ("in 3 weeks", NOW + timedelta(days=21)),
    ("next month", NOW + timedelta(days=30)),
    ("after 2027-02-10 please", datetime(2027, 2, 10, 9, 0)),
    ("reach out again in March", datetime(2027, 3, 1, 9, 0)),
])  # fmt: skip
def test_requested_dates(text: str, expected: datetime) -> None:
    assert responses.requested_date(text, NOW) == expected


def test_reply_needs_a_sent_email(session: Session) -> None:
    prospect = add_prospect(session)
    with pytest.raises(Conflict):
        responses.record(session, prospect.id, "Interested", source="manual", actor="t")


# ---- interested -> handoff -----------------------------------------------------------------------------


async def test_interested_prospect_is_handed_to_the_handoff_agent(
    engine: Engine, session: Session, kit: FakeKit
) -> None:
    prospect = sent(engine, session, email="asha@lotustest.co.in")
    responses.record(
        session, prospect.id, "Interested! Can we schedule a demo next week?", source="manual", actor="t"
    )
    session.commit()
    assert prospect.response_status == "interested" and prospect.qualification_status == "qualified"
    assert [(h.target, h.status, h.trigger) for h in prospect.handoffs] == [
        ("handoff", "pending", "asks_demo")
    ]

    assert await handoffs.deliver_pending(kit, engine) == 1
    session.expire_all()
    row = session.scalar(select(m.Handoff))
    assert row is not None and row.status == "sent" and row.kit_handoff_id
    event = kit.published[0]
    assert event.payload["to"] == "handoff" and event.payload["trigger"] == "asks_demo"
    summary = event.payload["payload"]
    assert summary["company"] == "Lotus Test Logistics" and summary["sector"] == "Logistics"
    assert summary["customer_response"].startswith("Interested!") and summary["research_summary"]
    assert summary["emails"] and summary["contact"]["email"] == "asha@lotustest.co.in"
    assert session.get_one(m.Prospect, prospect.id).qualification_status == "handed_off"


async def test_handoff_status_follows_the_handoff_agent(
    engine: Engine, session: Session, kit: FakeKit
) -> None:
    prospect = sent(engine, session, email="asha@lotustest.co.in")
    responses.record(session, prospect.id, "Interested, call me", source="manual", actor="t")
    session.commit()
    await handoffs.deliver_pending(kit, engine)
    lead = f"outreach-{prospect.id}"
    assert (
        await handoffs.refresh(
            kit, engine, handoff_returning([{"lead_id": lead, "status": "assigned", "team": "south"}])
        )
        == 1
    )
    assert (
        await handoffs.refresh(
            kit,
            engine,
            handoff_returning([{"lead_id": lead, "status": "picked_up", "team": "south", "owner": "Ravi"}]),
        )
        == 1
    )
    session.expire_all()
    row = session.scalar(select(m.Handoff))
    assert row is not None and row.status == "accepted" and "Ravi" in (row.detail or "")


async def test_unreachable_handoff_agent_changes_nothing(
    engine: Engine, session: Session, kit: FakeKit
) -> None:
    import httpx
    from app.adapters.handoff import HandoffClient

    prospect = sent(engine, session, email="asha@lotustest.co.in")
    responses.record(session, prospect.id, "Interested", source="manual", actor="t")
    session.commit()
    await handoffs.deliver_pending(kit, engine)
    down = HandoffClient(
        "http://h.test", httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("down")))
    )
    assert await handoffs.refresh(kit, engine, down) == 0


def test_whatsapp_needs_permission_and_a_valid_phone(engine: Engine, session: Session) -> None:
    prospect = sent(engine, session, email="asha@lotustest.co.in")
    responses.record(session, prospect.id, "Hmm, I have a question first.", source="manual", actor="t")
    session.commit()
    rows = {h.target: h for h in prospect.handoffs}
    assert rows["whatsapp"].status == "blocked" and "permission" in (rows["whatsapp"].detail or "")

    other = sent(
        engine, session, prospect_id="T-2", email="b@b.co.in", company_name="B Co", whatsapp_permission=True
    )
    responses.record(session, other.id, "Hmm, I have a question first.", source="manual", actor="t")
    session.commit()
    assert {h.target: h.status for h in other.handoffs}["whatsapp"] == "pending"

    keen = sent(engine, session, prospect_id="T-3", email="c@c.co.in", company_name="C Co", whatsapp_permission=True)
    responses.record(session, keen.id, "Interested, WhatsApp me", source="manual", actor="t")
    session.commit()
    assert {h.target for h in keen.handoffs} == {"handoff"}  # Interested goes to Handoff only


# ---- follow up later, not interested, unsubscribed --------------------------------------------------------


def test_follow_up_later_saves_the_requested_date(engine: Engine, session: Session) -> None:
    prospect = sent(engine, session)
    responses.record(session, prospect.id, "Please contact me in 2 weeks", source="manual", actor="t")
    session.commit()
    assert prospect.response_status == "follow_up_later" and prospect.follow_up_at is not None
    assert prospect.follow_up_at > utcnow() + timedelta(days=13)


def test_not_interested_stops_everything(engine: Engine, session: Session) -> None:
    prospect = sent(engine, session)
    responses.record(session, prospect.id, "Not interested, thanks.", source="manual", actor="t")
    session.commit()
    assert prospect.response_status == "not_interested" and prospect.qualification_status == "disqualified"
    assert prospect.handoffs == [] and prospect.next_reengage_at is None
    with pytest.raises(NotEligible):
        emails.add_draft(session, prospect, drafting.Written(drafting.DraftEmail(subject="s", body="b"), "t"),
                         kind="follow_up")  # fmt: skip


def test_unsubscribe_is_enforced_everywhere(engine: Engine, session: Session) -> None:
    prospect = sent(engine, session)
    responses.record(session, prospect.id, "Unsubscribe me please", source="manual", actor="t")
    session.commit()
    assert prospect.response_status == "unsubscribed" and is_unsubscribed(session, prospect.email)

    # A new record with the same address, from another research run, is blocked as well.
    again = add_prospect(
        session, prospect_id="T-new", company_name="Lotus Again", website="https://again.example",
        email="asha@lotustest.co.in"
    )
    assert again.intake_status == "duplicate"
    fresh = add_prospect(session, prospect_id="T-x", company_name="Other", email="ASHA@lotustest.co.in ")
    with pytest.raises(NotEligible):
        emails.add_draft(session, fresh, drafting.Written(drafting.DraftEmail(subject="s", body="b"), "t"))

    # Changing the case later is refused; only renewed permission reactivates.
    with pytest.raises(Conflict):
        responses.reclassify(session, prospect.responses[-1].id, "interested", "t")


def test_unsubscribe_cancels_an_approved_email_before_it_goes(engine: Engine, session: Session) -> None:
    email = drafted(session)
    emails.approve(session, email.id, "t", SETTINGS)
    session.commit()
    responses.unsubscribe(session, email.prospect, source="manual", actor="t")
    session.commit()
    assert email.status == "cancelled"
    assert sending.send_one(engine, SETTINGS, RecordingMailer(), email.id) == 0


def test_send_time_check_catches_an_unsubscribe_after_approval(engine: Engine, session: Session) -> None:
    email = drafted(session, email="asha@lotustest.co.in")
    emails.approve(session, email.id, "t", real())
    session.commit()
    from app.services.common import email_hash

    session.add(m.Unsubscribe(hash=email_hash(email.prospect.email), source="manual"))
    session.commit()
    mailer = RecordingMailer()
    assert sending.send_one(engine, real(), mailer, email.id) == 0 and mailer.sent == []
    session.expire_all()
    assert session.get_one(m.Email, email.id).status == "cancelled"


def test_reactivation_needs_evidence_and_lifts_the_block(engine: Engine, session: Session) -> None:
    prospect = sent(engine, session)
    responses.unsubscribe(session, prospect, source="manual", actor="t")
    session.commit()
    responses.reactivate(
        session, prospect.id, "Prospect emailed us on 2026-12-01 asking to be contacted again", "t"
    )
    session.commit()
    assert not is_unsubscribed(session, prospect.email) and prospect.response_status == "replied"
    row = session.scalar(select(m.Unsubscribe))
    assert row is not None and row.revoked_at is not None  # history kept


def test_person_can_reclassify_an_unclear_reply(engine: Engine, session: Session) -> None:
    prospect = sent(engine, session)
    response = responses.record(session, prospect.id, "Who is this?", source="manual", actor="t")
    session.commit()
    assert prospect.response_status == "replied"
    responses.reclassify(
        session, response.id, "follow_up_later", "owner", follow_up_at=utcnow() + timedelta(days=10)
    )
    session.commit()
    assert prospect.response_status == "follow_up_later" and prospect.follow_up_at is not None
