"""Find, back up and remove every lead that did not come from the Research Agent.

    python -m app.cleanup dry-run                   counts only; changes nothing
    python -m app.cleanup backup --dir DIR          writes every record that would be removed to a file in DIR
    python -m app.cleanup execute --backup FILE --confirm GO
                                                    the real delete (needs the backup, and the word GO)
    python -m app.cleanup restore FILE              puts a backup back

A lead is genuine only when the Research Agent's own record of the hand-off proves it: the event id, the run, who
approved it and when, the idempotency key and the evidence (app/services/origin.py). The Research Agent is asked for
that record over HTTP (GET /outbox); this service never reads its database. Every row is checked against it. A lead the
Research Agent did send but whose record is incomplete is UNCERTAIN: it is kept and listed, never deleted.

Everything works on plain SQL over the reflected tables, so it also runs before the schema has the newest columns.
"""

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import MetaData, Table, delete, insert, select, text, update
from sqlalchemy.engine import Connection, Engine

from app.services import origin

GO = "GO"


# ---- the Research Agent's record ---------------------------------------------------------------------------


OUTBOX_CAP = 200  # GET /outbox returns the newest 200 and no more


def fetch_ledger(url: str) -> list[dict[str, Any]]:
    """Every hand-off the Research Agent sent to Outreach (GET /outbox), as it records them.

    The answer is capped at the newest 200. A full answer may be hiding older genuine hand-offs, and a lead with no
    hand-off in the ledger counts as dummy, so a full answer is refused rather than trusted."""
    response = httpx.get(f"{url.rstrip('/')}/outbox", timeout=20.0)
    response.raise_for_status()
    rows = response.json()
    if len(rows) >= OUTBOX_CAP:
        raise SystemExit(
            f"The Research Agent's outbox answered {len(rows)} rows, which is its limit: older hand-offs may be missing "
            "and genuine leads would look like dummy ones. Nothing is classified. Save the complete list and pass it "
            "with --ledger FILE."
        )
    return [row for row in rows if row.get("to") == "outreach" and row.get("status") == "sent"]


def read_ledger(rows: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """company id -> {origin, lead_id, handoff_id} or {reason, ...} when the record is incomplete."""
    out: dict[int, dict[str, Any]] = {}
    for row in sorted(rows, key=lambda r: r.get("created_at") or ""):
        body = row.get("payload") or {}
        company = body.get("company_id")
        if not isinstance(company, int):
            continue
        entry: dict[str, Any] = {"lead_id": row.get("lead_id"), "handoff_id": row.get("id")}
        try:
            _, proof = origin.read({**row, "handoff_id": row.get("id")})
            entry["origin"] = proof
        except origin.Rejected as exc:
            entry["reason"] = str(exc)
            entry["partial"] = {"source": origin.SOURCE, "handoff_id": row.get("id"), "lead_id": row.get("lead_id"),
                                "company_id": company, "run_id": body.get("run_id"),
                                "approved_by": body.get("approved_by"), "approved_at": body.get("approved_at"),
                                "uncertain": str(exc)}  # fmt: skip
        if "origin" in out.get(company, {}) and "origin" not in entry:
            continue  # a complete hand-off is never replaced by a later incomplete one
        out[company] = entry
    return out


# ---- classification ----------------------------------------------------------------------------------------


def _tables(conn: Connection) -> dict[str, Table]:
    meta = MetaData()
    meta.reflect(bind=conn)
    return dict(meta.tables)


def classify(conn: Connection, ledger: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """Every prospect is genuine, uncertain or dummy, from the Research Agent's record. Never from a name pattern."""
    t = _tables(conn)["prospects"]
    cols = [t.c.id, t.c.research_company_id, t.c.lead_source, t.c.company_name, t.c.created_at]
    genuine, uncertain, dummy = {}, {}, {}
    for row in conn.execute(select(*cols).order_by(t.c.id)).mappings():
        entry = ledger.get(row["research_company_id"]) if row["research_company_id"] is not None else None
        info = {"id": row["id"], "company": row["company_name"], "source": row["lead_source"],
                "created_at": row["created_at"].isoformat() if row["created_at"] else None,
                "company_id": row["research_company_id"]}  # fmt: skip
        if entry is None:
            dummy[row["id"]] = info | {"why": "no hand-off from the Research Agent for it"}
        elif "origin" in entry:
            genuine[row["id"]] = info | {"origin": entry["origin"]}
        else:
            uncertain[row["id"]] = info | {"origin": entry["partial"], "why": entry["reason"]}
    return {"genuine": genuine, "uncertain": uncertain, "dummy": dummy}


def sources_of(conn: Connection, ids: list[int]) -> list[dict[str, Any]]:
    """The table the report asks for: source, record count, created by, date."""
    tables = _tables(conn)
    p, a = tables["prospects"], tables["activities"]
    by: dict[tuple[str, str], dict[str, Any]] = {}
    actors = {r.prospect_id: r.actor for r in conn.execute(
        select(a.c.prospect_id, a.c.actor).where(a.c.action == "prospect.received", a.c.prospect_id.in_(ids or [-1])))}
    for r in conn.execute(select(p.c.id, p.c.lead_source, p.c.created_at).where(p.c.id.in_(ids or [-1]))):
        key = (r.lead_source, actors.get(r.id, "unknown"))
        slot = by.setdefault(key, {"source": r.lead_source, "created_by": key[1], "records": 0,
                                   "first": r.created_at, "last": r.created_at})  # fmt: skip
        slot["records"] += 1
        slot["first"], slot["last"] = min(slot["first"], r.created_at), max(slot["last"], r.created_at)
    return [{**v, "first": v["first"].isoformat(), "last": v["last"].isoformat()} for v in by.values()]


# ---- what depends on a lead ---------------------------------------------------------------------------------


def plan(conn: Connection, ledger: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """Row ids per table that would be removed, and what is kept. Changes nothing."""
    t = _tables(conn)
    kinds = classify(conn, ledger)
    dummy = list(kinds["dummy"])
    kept = {**kinds["genuine"], **kinds["uncertain"]}
    kept_leads = {ledger[i["company_id"]]["lead_id"] for i in kept.values()}
    kept_events = {ledger[i["company_id"]]["handoff_id"] for i in kept.values()}
    rows: dict[str, list[Any]] = {}

    def ids(table: str, where: Any, col: str = "id") -> list[Any]:
        return [r[0] for r in conn.execute(select(t[table].c[col]).where(where))] if table in t else []

    emails = ids("emails", t["emails"].c.prospect_id.in_(dummy or [-1]))
    rows["email_events"] = ids("email_events", t["email_events"].c.email_id.in_(emails or [-1]))
    rows["emails"] = emails
    for name in ("responses", "handoffs", "activities"):
        if name in t:
            rows[name] = ids(name, t[name].c.prospect_id.in_(dummy or [-1]))
    out_ids = []
    dummy_set, email_set = set(dummy), set(emails)
    if "outbox_events" in t:
        for r in conn.execute(select(t["outbox_events"].c.id, t["outbox_events"].c.payload)):
            payload = r.payload if isinstance(r.payload, dict) else json.loads(r.payload or "{}")
            if payload.get("prospect_id") in dummy_set or payload.get("email_id") in email_set:
                out_ids.append(r.id)
    rows["outbox_events"] = out_ids
    if "inbox_items" in t:
        rows["inbox_items"] = [r.id for r in conn.execute(select(t["inbox_items"].c.id, t["inbox_items"].c.handoff_id))
                               if r.handoff_id not in kept_events]
    if "handoff_log" in t:
        rows["handoff_log"] = [r.id for r in conn.execute(select(t["handoff_log"].c.id, t["handoff_log"].c.lead_id))
                               if r.lead_id not in kept_leads and r.lead_id not in {str(k) for k in kept}]
    if "work_items" in t:
        rows["work_items"] = [r.id for r in conn.execute(select(t["work_items"].c.id, t["work_items"].c.lead_id))
                              if r.lead_id not in kept_leads]
    rows["prospects"] = dummy
    unsub = ids("unsubscribes", t["unsubscribes"].c.prospect_id.in_(dummy or [-1])) if "unsubscribes" in t else []
    return {"kinds": kinds, "rows": {k: v for k, v in rows.items() if v}, "unsubscribes_kept": unsub,
            "counts": {k: len(v) for k, v in rows.items()}}  # fmt: skip


def summary(conn: Connection, ledger: dict[int, dict[str, Any]]) -> dict[str, Any]:
    p = plan(conn, ledger)
    kinds = p["kinds"]
    return {
        "genuine": len(kinds["genuine"]),
        "uncertain": [{"id": i["id"], "company": i["company"], "why": i["why"]} for i in kinds["uncertain"].values()],
        "dummy": len(kinds["dummy"]),
        "sources_of_the_dummy_records": sources_of(conn, list(kinds["dummy"])),
        "would_delete": p["counts"],
        "kept_but_detached": {"unsubscribes (hash kept, link to the lead removed)": len(p["unsubscribes_kept"])},
    }


# ---- backup, delete, restore -------------------------------------------------------------------------------

ORDER = ["email_events", "emails", "responses", "handoffs", "activities", "outbox_events", "inbox_items",
         "handoff_log", "work_items", "prospects"]  # children first


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return {"__datetime__": value.isoformat()}
    return value


def backup(conn: Connection, ledger: dict[int, dict[str, Any]], directory: Path) -> Path:
    """Every record that the execute step would remove, in one file, outside the repository."""
    p = plan(conn, ledger)
    t = _tables(conn)
    data: dict[str, Any] = {"made_at": datetime.now(UTC).isoformat(), "counts": p["counts"], "tables": {}}
    for name in ORDER:
        ids_ = p["rows"].get(name)
        if not ids_:
            continue
        table = t[name]
        pk = table.primary_key.columns.values()[0]
        rows = [{k: _jsonable(v) for k, v in r.items()} for r in conn.execute(select(table).where(pk.in_(ids_))).mappings()]
        data["tables"][name] = {"pk": pk.name, "rows": rows}
    data["unsubscribes_detached"] = p["unsubscribes_kept"]
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"outreach-non-research-{datetime.now(UTC):%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(data, default=str), encoding="utf-8")
    return path


def execute(conn: Connection, ledger: dict[int, dict[str, Any]], backup_file: Path, confirm: str) -> dict[str, int]:
    """Deletes the dummy records, children first, after the backup is proven to hold them. Backfills the origin of
    the genuine and uncertain leads. One transaction: all or nothing."""
    if confirm != GO:
        raise SystemExit(f"Not confirmed: pass --confirm {GO} after reading the dry-run.")
    if not backup_file.exists():
        raise SystemExit(f"The backup {backup_file} does not exist. Run `backup` first.")
    saved = json.loads(backup_file.read_text(encoding="utf-8"))
    p = plan(conn, ledger)
    for name, ids_ in p["rows"].items():
        have = {r[saved["tables"][name]["pk"]] for r in saved["tables"].get(name, {"rows": [], "pk": "id"})["rows"]} \
            if name in saved["tables"] else set()
        if not set(ids_) <= have:
            raise SystemExit(f"The backup does not hold every {name} row that would be deleted. Make a new backup.")
    t = _tables(conn)
    for name in ORDER:
        if name not in p["rows"]:
            continue
        pk = t[name].primary_key.columns.values()[0]
        if name == "prospects":
            conn.execute(update(t["prospects"]).where(t["prospects"].c.duplicate_of_id.in_(p["rows"][name]))
                         .values(duplicate_of_id=None))
        conn.execute(delete(t[name]).where(pk.in_(p["rows"][name])))
    if p["unsubscribes_kept"] and "unsubscribes" in t:
        conn.execute(update(t["unsubscribes"]).where(t["unsubscribes"].c.id.in_(p["unsubscribes_kept"]))
                     .values(prospect_id=None))
    if "research_origin" in t["prospects"].c:
        for kind in ("genuine", "uncertain"):
            for pid, info in p["kinds"][kind].items():
                conn.execute(update(t["prospects"]).where(t["prospects"].c.id == pid).values(research_origin=info["origin"]))
    return p["counts"]


def _revive(table: Table, row: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for key, value in row.items():
        if isinstance(value, dict) and set(value) == {"__datetime__"}:
            value = datetime.fromisoformat(value["__datetime__"])
        out[key] = value
    return out


def restore(conn: Connection, backup_file: Path) -> dict[str, int]:
    """Puts a backup back, parents first, with the same ids."""
    saved = json.loads(backup_file.read_text(encoding="utf-8"))
    t = _tables(conn)
    done: dict[str, int] = {}
    for name in reversed(ORDER):
        block = saved["tables"].get(name)
        if not block:
            continue
        for row in block["rows"]:
            conn.execute(insert(t[name]).values(**_revive(t[name], row)))
        done[name] = len(block["rows"])
    for uid in saved.get("unsubscribes_detached", []):
        pass  # their link to the lead is not restored: a suppression never needs one
    return done


# ---- command line ------------------------------------------------------------------------------------------


def main(argv: list[str] | None = None, engine: Engine | None = None, ledger_rows: list[dict[str, Any]] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cleanup")
    parser.add_argument("command", choices=["dry-run", "backup", "execute", "restore"])
    parser.add_argument("file", nargs="?", help="the backup file (restore)")
    parser.add_argument("--research-url", default=None)
    parser.add_argument("--ledger", default=None, help="a saved copy of the Research Agent's /outbox")
    parser.add_argument("--dir", default="/backup")
    parser.add_argument("--backup", default=None)
    parser.add_argument("--confirm", default="")
    args = parser.parse_args(argv)
    if engine is None:
        from cargoflow_shared.db import make_engine

        engine = make_engine()
    if args.command != "restore":
        if ledger_rows is None:
            if args.ledger:
                ledger_rows = json.loads(Path(args.ledger).read_text(encoding="utf-8"))
            else:
                from app.config import Settings

                ledger_rows = fetch_ledger(args.research_url or Settings.from_env().research_url)
        ledger = read_ledger(ledger_rows)
    with engine.begin() as conn:
        if args.command == "dry-run":
            print(json.dumps(summary(conn, ledger), indent=2, default=str))
        elif args.command == "backup":
            print(f"Backup written: {backup(conn, ledger, Path(args.dir))}")
        elif args.command == "execute":
            counts = execute(conn, ledger, Path(args.backup or ""), args.confirm)
            print(json.dumps({"deleted": counts}, indent=2))
        else:
            print(json.dumps({"restored": restore(conn, Path(args.file or ""))}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
