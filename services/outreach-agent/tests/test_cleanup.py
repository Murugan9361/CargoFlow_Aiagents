"""The cleanup of leads that did not come from the Research Agent: classification, dry-run, backup, the confirmed
delete, restore, and the data migration that refuses to delete without a "go".

Only the Research Agent's own record of its hand-offs (its /outbox) decides what is genuine: never a name pattern."""

import importlib.util
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from app import cleanup, models as m
from app.kit import kit
from conftest import add_prospect, research_event
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

REPO = Path(__file__).resolve().parents[3]
MIGRATION = REPO / "services" / "outreach-agent" / "migrations" / "versions" / "0013_remove_non_research_leads.py"


def outbox_row(n: int, **body: Any) -> dict[str, Any]:
    """One row of the Research Agent's GET /outbox, as the Research Agent records a hand-off."""
    event = research_event(n, **body)
    return {"id": event["handoff_id"], "lead_id": event["lead_id"], "from": "research", "to": "outreach",
            "kind": "normal", "mode": "auto", "status": "sent", "reason": event["reason"],
            "created_at": f"2026-12-2{n % 9}T07:00:00+00:00", "payload": event["payload"]}  # fmt: skip


@pytest.fixture
def world(engine: Engine, session: Session) -> dict[str, Any]:
    """1 genuine lead, 1 that Research sent but with an incomplete record, 2 dummy leads with everything attached."""
    genuine = add_prospect(session, company_name="Dummy Demo Test Corp")  # a "dummy-looking" name is still genuine
    uncertain = add_prospect(session, company_name="Madras Institute", email="info@madras.example")
    dummy = []
    for i, source in enumerate(("research_agent:apollo", "csv_upload"), start=1):
        p = m.Prospect(company_name=f"Imported Co {i}", email=f"x{i}@imported{i}.example", lead_source=source,
                       research_company_id=100 + i if i == 1 else None, raw_research={})
        session.add(p)
        session.flush()
        e = m.Email(prospect_id=p.id, kind="initial", status="pending_approval", subject="s", body="b",
                    generated_subject="s", generated_body="b", generated_by="template")
        session.add(e)
        session.flush()
        e.events.append(m.EmailEvent(type="drafted", source="outreach_agent"))
        session.add(m.Activity(prospect_id=p.id, actor="research_agent", action="prospect.received", detail={}))
        session.add(m.OutboxEvent(type="sequence.draft_ready", payload={"prospect_id": p.id, "email_id": e.id}))
        dummy.append(p)
    session.add(kit.m.InboxItem(handoff_id="h-1", lead_id="R-1", from_agent="research", kind="normal", reason="r",
                                payload={}, correlation_id="c"))
    session.add(kit.m.InboxItem(handoff_id="test-1", lead_id="LEAD-1", from_agent="research", kind="normal",
                                reason="r", payload={}, correlation_id="c"))
    session.add(kit.m.HandoffLog(id="log-1", lead_id="e2e-1", from_agent="outreach", to_target="whatsapp",
                                 kind="normal", mode="auto", status="sent", reason="r", payload={},
                                 correlation_id="c"))
    session.commit()
    ledger = [outbox_row(1), outbox_row(2, run_id=None),
              {**outbox_row(3), "to": "whatsapp"},  # not a hand-off to Outreach
              {**outbox_row(4), "status": "pending_approval"}]  # not sent
    return {"genuine": genuine, "uncertain": uncertain, "dummy": dummy, "ledger": ledger}


def counts(session: Session) -> dict[str, int]:
    session.expire_all()
    tables = (m.Prospect, m.Email, m.EmailEvent, m.Activity, m.OutboxEvent, kit.m.InboxItem, kit.m.HandoffLog)
    return {t.__tablename__: session.scalar(select(func.count()).select_from(t)) or 0 for t in tables}


def test_only_the_research_record_decides_what_is_genuine(engine: Engine, world: dict[str, Any]) -> None:
    ledger = cleanup.read_ledger(world["ledger"])
    with engine.connect() as conn:
        kinds = cleanup.classify(conn, ledger)
    assert list(kinds["genuine"]) == [world["genuine"].id]  # by its hand-off, not by how its name sounds
    assert list(kinds["uncertain"]) == [world["uncertain"].id]  # Research sent it, the record is incomplete: kept
    assert "run_id" in kinds["uncertain"][world["uncertain"].id]["why"]
    assert sorted(kinds["dummy"]) == sorted(p.id for p in world["dummy"])
    proof = kinds["genuine"][world["genuine"].id]["origin"]
    assert cleanup.origin.is_genuine(proof) and proof["handoff_id"] == "h-1" and proof["run_id"] == 7


def test_a_complete_hand_off_is_not_replaced_by_a_later_incomplete_one() -> None:
    later = outbox_row(1, run_id=None) | {"id": "h-1-later", "created_at": "2026-12-29T07:00:00+00:00"}
    ledger = cleanup.read_ledger([outbox_row(1), later])
    assert "origin" in ledger[1] and ledger[1]["handoff_id"] == "h-1"


def test_dry_run_prints_the_counts_and_changes_nothing(engine: Engine, session: Session, world: dict[str, Any],
                                                       capsys: pytest.CaptureFixture[str]) -> None:
    before = counts(session)
    assert cleanup.main(["dry-run"], engine=engine, ledger_rows=world["ledger"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert (report["genuine"], report["dummy"]) == (1, 2) and report["uncertain"][0]["company"] == "Madras Institute"
    assert {k: v for k, v in report["would_delete"].items() if v} == {"email_events": 2, "emails": 2, "activities": 2, "outbox_events": 2,
                                      "inbox_items": 1, "handoff_log": 1, "prospects": 2}
    assert {s["source"] for s in report["sources_of_the_dummy_records"]} == {"research_agent:apollo", "csv_upload"}
    assert counts(session) == before  # nothing was deleted


def test_nothing_is_deleted_without_the_word_go_and_a_backup(engine: Engine, session: Session, world: dict[str, Any],
                                                             tmp_path: Path) -> None:
    ledger = cleanup.read_ledger(world["ledger"])
    before = counts(session)
    with engine.begin() as conn:
        saved = cleanup.backup(conn, ledger, tmp_path)
    for confirm in ("", "go", "yes", "GO "):
        with pytest.raises(SystemExit), engine.begin() as conn:
            cleanup.execute(conn, ledger, saved, confirm)
    with pytest.raises(SystemExit), engine.begin() as conn:
        cleanup.execute(conn, ledger, tmp_path / "missing.json", "GO")  # no backup, no delete
    assert counts(session) == before


def test_a_backup_that_misses_a_row_is_refused(engine: Engine, session: Session, world: dict[str, Any],
                                               tmp_path: Path) -> None:
    ledger = cleanup.read_ledger(world["ledger"])
    with engine.begin() as conn:
        saved = cleanup.backup(conn, ledger, tmp_path)
    session.add(m.Prospect(company_name="Added after the backup", email="late@late.example", raw_research={}))
    session.commit()
    before = counts(session)
    with pytest.raises(SystemExit) as error, engine.begin() as conn:
        cleanup.execute(conn, ledger, saved, "GO")
    assert "does not hold every" in str(error.value) and counts(session) == before


def test_execute_deletes_only_the_dummy_records_and_the_backup_restores_them(engine: Engine, session: Session,
                                                                              world: dict[str, Any],
                                                                              tmp_path: Path) -> None:
    ledger = cleanup.read_ledger(world["ledger"])
    before = counts(session)
    with engine.begin() as conn:
        saved = cleanup.backup(conn, ledger, tmp_path / "backups")
    assert REPO not in saved.parents  # outside the repository
    data = json.loads(saved.read_text(encoding="utf-8"))
    assert data["counts"]["prospects"] == 2 and len(data["tables"]["emails"]["rows"]) == 2

    with engine.begin() as conn:
        removed = cleanup.execute(conn, ledger, saved, "GO")
    assert removed["prospects"] == 2
    after = counts(session)
    assert after == {"prospects": 2, "emails": 0, "email_events": 0, "activities": before["activities"] - 2,
                     "outbox_events": 0, "inbox_items": 1, "handoff_log": 0}
    left = {p.company_name: p for p in session.scalars(select(m.Prospect))}
    assert set(left) == {"Dummy Demo Test Corp", "Madras Institute"}
    session.expire_all()
    assert left["Dummy Demo Test Corp"].research_origin["handoff_id"] == "h-1"
    assert left["Madras Institute"].research_origin["uncertain"]  # kept, and marked as uncertain

    with engine.begin() as conn:
        restored = cleanup.restore(conn, saved)
    assert restored["prospects"] == 2 and counts(session) == before  # the backup puts everything back


def test_fetch_ledger_keeps_only_sent_hand_offs_to_outreach(monkeypatch: pytest.MonkeyPatch,
                                                            world: dict[str, Any]) -> None:
    monkeypatch.setattr(httpx, "get", lambda url, **kw: httpx.Response(200, json=world["ledger"],
                                                                       request=httpx.Request("GET", url)))
    assert [r["lead_id"] for r in cleanup.fetch_ledger("http://research.test/")] == ["R-1", "R-2"]


def test_a_full_outbox_answer_is_refused_because_older_hand_offs_may_be_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [outbox_row(1) | {"id": f"h-{i}"} for i in range(cleanup.OUTBOX_CAP)]
    monkeypatch.setattr(httpx, "get", lambda url, **kw: httpx.Response(200, json=rows,
                                                                       request=httpx.Request("GET", url)))
    with pytest.raises(SystemExit) as error:
        cleanup.fetch_ledger("http://research.test")
    assert "limit" in str(error.value) and "--ledger" in str(error.value)


# ---- the data migration --------------------------------------------------------------------------------------


def migration() -> Any:
    spec = importlib.util.spec_from_file_location("migration_0013", MIGRATION)
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def run_migration(engine: Engine) -> None:
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        migration().upgrade()


def test_migration_refuses_to_delete_without_backup_ledger_and_go(engine: Engine, session: Session,
                                                                  world: dict[str, Any],
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    # The test database has the origin column; leads without a proof are what the migration looks for.
    session.execute(text("update prospects set research_origin = null"))
    session.commit()
    before = counts(session)
    for name in ("OUTREACH_CLEANUP_BACKUP", "OUTREACH_CLEANUP_LEDGER", "OUTREACH_CLEANUP_CONFIRM"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(RuntimeError) as error:
        run_migration(engine)
    assert "Run the dry-run" in str(error.value) and counts(session) == before
    monkeypatch.setenv("OUTREACH_CLEANUP_CONFIRM", "GO")  # the word alone is not enough
    with pytest.raises(RuntimeError):
        run_migration(engine)
    assert counts(session) == before


def test_migration_passes_when_every_lead_already_has_its_origin(engine: Engine, session: Session) -> None:
    add_prospect(session)
    run_migration(engine)  # nothing to remove, nothing needed
    assert counts(session)["prospects"] == 1


def test_migration_deletes_after_a_backup_and_go(engine: Engine, session: Session, world: dict[str, Any],
                                                 tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session.execute(text("update prospects set research_origin = null"))
    session.commit()
    ledger = cleanup.read_ledger(world["ledger"])
    with engine.begin() as conn:
        saved = cleanup.backup(conn, ledger, tmp_path)
    (tmp_path / "ledger.json").write_text(json.dumps(world["ledger"]), encoding="utf-8")
    monkeypatch.setenv("OUTREACH_CLEANUP_BACKUP", str(saved))
    monkeypatch.setenv("OUTREACH_CLEANUP_LEDGER", str(tmp_path / "ledger.json"))
    monkeypatch.setenv("OUTREACH_CLEANUP_CONFIRM", "GO")
    run_migration(engine)
    assert counts(session)["prospects"] == 2
