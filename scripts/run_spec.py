"""Runs every suite and prints one table: test ID, result, notes.

  python scripts/run_spec.py            (needs: docker compose up, infra/.env)

A test ID passes only if at least one test for it ran and every test for it passed.
IDs whose feature is not built are reported NOT BUILT: they are never counted as passed.
Tests carry their ID in the name (test_R6_...); older tests are linked by ALIASES below.
"""

import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

root = Path(__file__).resolve().parents[1]
python = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
out = root / ".spec-results"
out.mkdir(exist_ok=True)

NOT_BUILT = {
    "AD4": "no poster step and no trade_flows.md",
    "AD5": "no poster step and no trade_flows.md",
    "AD7": "no Click-to-WhatsApp tracking",
    **{i: "Outreach logic not built (chat and drafts only)" for i in ("O1", "O2", "O3", "O4", "O5")},
    **{i: "WhatsApp logic not built (no clock, opt-in, 24h/72h windows)" for i in ("W1", "W3", "W6", "W7", "W8", "W9")},
    **{i: "Calling logic not built (no DND, cold_call_mode, callbacks, calendar)" for i in ("C1", "C2", "C3", "C5", "C6", "C7")},
    "Q2": "no deterministic scorer: points come from the model; only the total and route are computed in code",
    "Q5": "no re-score history",
    **{i: "Nurture schedule not built" for i in ("N1", "N2", "N5", "N6")},
    **{i: "Closing logic not built (no pricing sheet, ROI sheet)" for i in ("CL1", "CL2", "CL3", "CL4")},
    **{i: "Analytics report not built (only a live funnel count)" for i in ("AN1", "AN2", "AN4", "AN5")},
    "IN1": "no cold_call_mode or 140-series check",
    "IN2": "no DND check",
    "IN3": "no consent store",
    "IN4": "only Research has delete-my-data; no cross-service deletion",
}
PARTIAL = {  # covered only in part by the linked tests
    "W2": "AI line is in the prompt; not enforced in a sent message",
    "C4": "AI line is in the prompt; no call exists",
    "W4": "kit-level hand-over on a price request; no WhatsApp channel",
    "W5": "kit-level two-unanswered rule; no WhatsApp channel",
    "N3": "flow edge and kit routing only",
    "N4": "flow edge and score routing only",
    "H3": "Slack alert and calendar hold are mocks: recorded, nothing sent",
    "H6": "the message is written and stored; nothing sends it to the lead yet (no WhatsApp channel)",
    "CL5": "approval-gated pass to the salesperson only",
    "AN3": "the agent has no outgoing edge; no lead-changing code exists",
    "CB5": "UNVERIFIED for a live model: proves the locked rule is in the prompt",
    "CB7": "order is tested; there is no Stop button yet",
    "DB4": "kit tables on SQLite only; full Alembic round trip on MySQL not run",
    "IN5": "prompt-level only",
    "K11": "UNVERIFIED: no live test without a key",
}
ALIASES = {  # ID -> (suite prefix, regex on test name)
    "R1": [("services/research-agent", r"test_dedupe_scenarios|test_same_|test_names_of_the_same")],
    "R2": [("services/research-agent", r"test_hard_rules|test_result_statuses")],
    "R3": [("services/research-agent", r"test_result_statuses|test_companies_that_are_not_enriched_are_not_published")],
    "R4": [("services/research-agent", r"test_events_are_published_once|test_republish_after_a_crash")],
    "R5": [("services/research-agent", r"test_credit_guard_stops|test_zero_budget")],
    "AD6": [("infra/tests", r"test_saves_and_reads_tamil_text\[ads\]")],
    "AD3": [("services/ad-agent", r"test_a_draft_is_decided_once")],
    "K1": [("shared", r"test_key_is_stored_encrypted|test_round_trip_and_ciphertext")],
    "K3": [("shared", r"test_rotate_delete_and_back_to_mock")],
    "K4": [("shared", r"test_every_agent_starts_in_mock_mode")],
    "K7": [("shared", r"test_daily_token_cap_pauses")],
    "K8": [("shared", r"test_draft_publish_and_rollback")],
    "K10": [("shared", r"test_shared_key_is_off_by_default")],
    "K11": [("shared", r"test_openai_")],
    "F1": [("shared", r"test_flow_matches_the_image")],
    "F3": [("shared", r"test_a_route_not_in_the_config|test_a_route_outside_the_flow")],
    "F4": [("shared", r"test_escalation_needs_a_trigger")],
    "F6": [("shared", r"test_ad_to_whatsapp_waits|test_a_rejected_pass")],
    "F9": [("shared", r"test_analytics_has_no_outgoing")],
    "W2": [("shared", r"test_voice_and_whatsapp_prompts_carry")],
    "C4": [("shared", r"test_voice_and_whatsapp_prompts_carry")],
    "W4": [("shared", r"test_price_request_hands_over_at_once")],
    "W5": [("shared", r"test_two_unanswered_questions")],
    "N3": [("shared", r"test_nurture_reply_goes_back_to_the_qualifier")],
    "N4": [("shared", r"test_qualifier_score_routes")],
    "CL5": [("shared", r"test_a_rejected_pass_is_never_sent")],
    "AN3": [("shared", r"test_analytics_is_read_only")],
    "DB1": [("infra/tests", r"test_saves_and_reads_tamil_text")],
    "DB2": [("infra/tests", r"test_user_sees_only_its_own_database|test_user_is_denied_other_databases")],
    "DB4": [("infra/tests", r"test_migration_ran")],
    "IN6": [("services/ad-agent", r"test_AD2_")],
}
ALL = (
    [f"R{i}" for i in range(1, 8)] + [f"AD{i}" for i in range(1, 8)] + [f"O{i}" for i in range(1, 6)]
    + [f"W{i}" for i in range(1, 10)] + [f"C{i}" for i in range(1, 8)] + [f"Q{i}" for i in range(1, 7)]
    + [f"H{i}" for i in range(1, 8)] + [f"N{i}" for i in range(1, 7)] + [f"CL{i}" for i in range(1, 6)]
    + [f"AN{i}" for i in range(1, 6)] + [f"F{i}" for i in range(1, 11)] + [f"CB{i}" for i in range(1, 8)]
    + [f"K{i}" for i in range(1, 12)] + [f"IN{i}" for i in range(1, 7)] + [f"DB{i}" for i in range(1, 5)] + ["UI1", "UI2"]
)  # fmt: skip

env = os.environ.copy()
for line in (root / "infra/.env").read_text(encoding="utf-8").splitlines():
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        if k.startswith("CF_") or k in ("MYSQL_HOST_PORT", "REDIS_HOST_PORT"):
            env[k] = v
env["TEST_REDIS_URL"] = f"redis://127.0.0.1:{env.get('REDIS_HOST_PORT', '6380')}/15"

suites = ["shared", "gateway", *sorted(f"services/{p.name}" for p in (root / "services").iterdir()), "infra/tests", "e2e"]
results: list[tuple[str, str, str]] = []  # suite, test name, outcome
for suite in suites:
    xml = out / (suite.replace("/", "_") + ".xml")
    xml.unlink(missing_ok=True)
    cmd = [str(python), "-m", "pytest", "-q", "--tb=line", "-p", "no:cacheprovider", "-o", "asyncio_mode=auto",
           "-o", "asyncio_default_fixture_loop_scope=function", "-W", "ignore::DeprecationWarning", f"--junitxml={xml}"]  # fmt: skip
    print(f"== {suite}", flush=True)
    subprocess.call(cmd, cwd=root / suite, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if xml.exists():
        for case in ET.parse(xml).getroot().iter("testcase"):
            outcome = "fail" if case.find("failure") is not None or case.find("error") is not None else (
                "skip" if case.find("skipped") is not None else "pass")  # fmt: skip
            results.append((suite, case.get("name", ""), outcome))
    else:
        results.append((suite, "<suite did not run>", "fail"))

xml = out / "frontend.xml"
xml.unlink(missing_ok=True)
npx = "npx.cmd" if os.name == "nt" else "npx"
print("== frontend", flush=True)
subprocess.call([npx, "vitest", "run", "--reporter=junit", f"--outputFile={xml}"], cwd=root / "frontend", env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
if xml.exists():
    for case in ET.parse(xml).getroot().iter("testcase"):
        name = f"{case.get('classname', '')} {case.get('name', '')}"
        outcome = "fail" if case.find("failure") is not None or case.find("error") is not None else (
            "skip" if case.find("skipped") is not None else "pass")  # fmt: skip
        results.append(("frontend", name, outcome))

by_id: dict[str, list[str]] = {i: [] for i in ALL}
id_in_name = re.compile(r"(?<![A-Za-z0-9])(?:test_)?((?:[A-Z]{1,2}\d+_)+)")
for suite, name, outcome in results:
    for token in id_in_name.findall(name):
        for i in token.rstrip("_").split("_"):
            if i in by_id:
                by_id[i].append(outcome)
    for m in re.finditer(r"\b(UI\d)\b", name):
        by_id[m.group(1)].append(outcome)
    for i, rules in ALIASES.items():
        if any(suite == s and re.search(rx, name) for s, rx in rules):
            by_id[i].append(outcome)

rows = []
for i in ALL:
    outs = by_id[i]
    if i in NOT_BUILT and not outs:
        rows.append((i, "NOT BUILT", NOT_BUILT[i]))
    elif not outs:
        rows.append((i, "NOT RUN", "no test found"))
    elif "fail" in outs:
        rows.append((i, "FAIL", f"{outs.count('fail')} of {len(outs)} tests failed"))
    elif all(o == "skip" for o in outs):
        rows.append((i, "SKIPPED", PARTIAL.get(i, "")))
    else:
        rows.append((i, "PARTIAL" if i in PARTIAL else "PASS", PARTIAL.get(i, f"{outs.count('pass')} tests")))

print(f"\n{'ID':<5} {'RESULT':<10} NOTES")
for i, status, note in rows:
    print(f"{i:<5} {status:<10} {note}")
tally = {s: sum(1 for _, x, _ in rows if x == s) for s in ("PASS", "PARTIAL", "FAIL", "NOT BUILT", "SKIPPED", "NOT RUN")}
print("\n" + "  ".join(f"{k}: {v}" for k, v in tally.items()))
other = [(s, n) for s, n, o in results if o == "fail"]
print(f"Failing tests in total: {len(other)}")
for s, n in other[:30]:
    print(f"  {s}: {n}")
(out / "report.txt").write_text("\n".join(f"{i}\t{s}\t{n}" for i, s, n in rows), encoding="utf-8")
sys.exit(1 if tally["FAIL"] or tally["NOT RUN"] else 0)
