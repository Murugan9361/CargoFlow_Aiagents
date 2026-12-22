"""SEC1 and SEC2: the audit log, and what a delete-my-data event removes."""

import re
from pathlib import Path

from sqlalchemy import select
from test_review_handoff import published, rig  # noqa: F401

from app.kit import kit


def audit_actions(engine) -> list[str]:
    from sqlalchemy.orm import Session

    with Session(engine) as session:
        return [row.action for row in session.scalars(select(kit.m.AuditLog).order_by(kit.m.AuditLog.id))]


def test_SEC2_approval_and_send_are_written_to_the_audit_log(rig) -> None:  # noqa: F811
    client, engine, _ = rig
    client.post("/results/1/approve")
    actions = audit_actions(engine)
    assert "result.approved" in actions
    assert any(a.startswith("handoff") for a in actions)


def test_SEC1_the_service_only_connects_with_its_own_database_user() -> None:
    source = "".join(p.read_text(encoding="utf-8") for p in (Path(__file__).parents[1] / "app").rglob("*.py"))
    assert not re.search(r"cargoflow_(ads|outreach|whatsapp|calling|qualifier|handoff|nurture|closing|analytics|core)\b", source)
    assert not re.search(r"CF_(ADS|OUTREACH|WHATSAPP|CALLING|QUALIFIER|HANDOFF|NURTURE|CLOSING|ANALYTICS|CORE)_", source)
