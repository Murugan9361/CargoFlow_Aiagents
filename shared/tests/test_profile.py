import pytest
from pydantic import ValidationError

from cargoflow_shared.agent_kit.context import base_rules
from cargoflow_shared.profile import BusinessProfile, list_profiles, load_profile

CARGO = ("freight", "cargo", "customs", "nvocc", "awb", "icegate", "tally", "trade_flows", "cargoflow")


def test_three_samples_load():
    assert {"sample_freight", "sample_garment_exporter", "sample_software"} <= set(list_profiles())
    for pid in list_profiles():
        assert sum(f.weight for f in load_profile(pid).scorecard) == 100


def test_weights_not_100_rejected():
    data = load_profile("sample_software").model_dump()
    data["scorecard"][0]["weight"] += 1
    with pytest.raises(ValidationError, match="add up to 100"):
        BusinessProfile.model_validate(data)


def test_thresholds_must_be_ordered():
    data = load_profile("sample_software").model_dump()
    data["thresholds"] = {"hand_over": 40, "nurture": 70}
    with pytest.raises(ValidationError):
        BusinessProfile.model_validate(data)


def test_switching_profile_changes_rules_and_scorecard():
    a, b = load_profile("sample_software"), load_profile("sample_garment_exporter")
    assert "Example Software" in base_rules("outreach", a) and "Example Knitwear" in base_rules("outreach", b)
    assert a.prompt_section() != b.prompt_section()
    assert [f.weight for f in a.scorecard] != [f.weight for f in b.scorecard]


def test_india_compliance_toggle():
    p = load_profile("sample_software")
    assert "Do Not Disturb" in base_rules("outreach", p)
    off = p.model_copy(update={"compliance": p.compliance.model_copy(update={"india": False})})
    assert "Do Not Disturb" not in base_rules("outreach", off)


def test_no_cargo_terms_in_prompts_or_other_profiles():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    files = [*(root / "shared/prompts").glob("*.md"), *root.glob("services/*/prompts/chat_*"),
             root / "shared/profiles/sample_garment_exporter.json", root / "shared/profiles/sample_software.json"]
    for f in files:
        text = f.read_text("utf-8").lower()
        for term in CARGO:
            assert term not in text, f"{term!r} in {f.relative_to(root)}"


# ---- flow workspace (agents 5 to 10) and the profile-driven checks ---------------------------------------------

from cargoflow_shared.agent_kit.actions import check_call_permission, route_target, score_total  # noqa: E402
from kit_helpers import Rig  # noqa: E402


@pytest.mark.parametrize("agent", ["calling", "qualifier", "handoff", "nurture", "closing", "analytics"])
def test_workspace_follows_the_flow_diagram_and_is_neutral(agent: str) -> None:
    w = Rig(agent).client.get("/agent/workspace").json()
    assert w["configured"] and w["agent"] == agent
    assert len(w["steps"]) == 5 and w["inputs"] and w["outputs"] and w["rule"]["title"] and w["tools"] and w["outcome"]
    assert "{{" not in str(w) and w["profile"]["id"]
    assert not any(t in str(w).lower() for t in CARGO)
    assert all(c["waiting"] in (None, 0) for c in w["inputs"])  # nothing invented on an empty service


def test_workspace_counts_come_from_the_inbox_and_outbox() -> None:
    rig = Rig("nurture")
    rig.kit.sync(lambda s: s.add(rig.kit.m.InboxItem(handoff_id="h1", lead_id="L1", from_agent="qualifier", kind="normal",
                                                     reason="score 55", payload={}, correlation_id="c1")))  # fmt: skip
    w = rig.client.get("/agent/workspace").json()
    q = next(c for c in w["inputs"] if c["name"] == "Qualifier Agent")
    assert q["waiting"] == 1 and q["done"] == 0


def test_call_permission_never_treats_unknown_as_yes() -> None:
    assert check_call_permission(None, None, None)[0] is False
    assert check_call_permission(True, None, None)[0] is True
    assert check_call_permission(None, True, None)[0] is True
    assert check_call_permission(True, True, True)[0] is False  # Do Not Disturb wins


def test_scores_route_by_the_profile_thresholds() -> None:
    p = load_profile("sample_software")
    assert route_target(p.thresholds.hand_over, p) == "handoff" and route_target(p.thresholds.hand_over - 1, p) == "nurture"
    strict = p.model_copy(update={"thresholds": p.thresholds.model_copy(update={"hand_over": 90})})
    assert route_target(80, strict) == "nurture" and score_total({"pain_need": 999}, strict) == 25
