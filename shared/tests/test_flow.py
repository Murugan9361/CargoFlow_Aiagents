import pytest
from cargoflow_shared.flow import RouteNotAllowed, check_route, effective_mode, load_flow, route_for_score

NORMAL = {
    "research>outreach",
    "outreach>whatsapp",
    "ad>whatsapp",
    "whatsapp>calling",
    "calling>qualifier",
    "calling>nurture",
    "qualifier>handoff",
    "qualifier>nurture",
    "nurture>qualifier",
    "handoff>salesperson",
    "closing>salesperson",
}
ESCALATION = {"whatsapp>handoff", "calling>handoff", "outreach>handoff", "nurture>handoff"}


def test_flow_matches_the_diagrams_plus_the_four_approved_escalations() -> None:
    flow = load_flow()
    assert {e.key for e in flow.edges if e.kind == "normal"} == NORMAL
    assert {e.key for e in flow.edges if e.kind == "escalation"} == ESCALATION
    assert len(flow.edges) == 15


def test_analytics_has_no_outgoing_connection_and_closing_has_no_input() -> None:
    flow = load_flow()
    assert flow.outgoing("analytics") == []
    assert flow.incoming("closing") == []


def test_default_modes() -> None:
    flow = load_flow()
    by_key = {e.key: e for e in flow.edges}
    assert effective_mode(by_key["ad>whatsapp"]) == "needs_approval"
    assert effective_mode(by_key["closing>salesperson"]) == "needs_approval"
    assert effective_mode(by_key["research>outreach"]) == "auto"
    assert (
        effective_mode(by_key["research>outreach"], {"research>outreach": "needs_approval"})
        == "needs_approval"
    )


def test_escalation_mode_cannot_be_turned_into_approval() -> None:
    edge = next(e for e in load_flow().edges if e.key == "whatsapp>handoff")
    assert effective_mode(edge, {"whatsapp>handoff": "needs_approval"}) == "auto"


@pytest.mark.parametrize(
    "sender,to",
    [("research", "whatsapp"), ("analytics", "handoff"), ("handoff", "qualifier"), ("closing", "handoff")],
)
def test_a_route_not_in_the_config_is_rejected_with_a_clear_message(sender: str, to: str) -> None:
    with pytest.raises(RouteNotAllowed, match="cannot pass a lead"):
        check_route(sender, to)


def test_escalation_needs_a_trigger() -> None:
    with pytest.raises(RouteNotAllowed, match="only for"):
        check_route("whatsapp", "handoff")
    with pytest.raises(RouteNotAllowed, match="only for"):
        check_route("whatsapp", "handoff", trigger="likes_cargo")
    assert check_route("whatsapp", "handoff", trigger="asks_price").kind == "escalation"


def test_a_normal_connection_takes_no_trigger() -> None:
    with pytest.raises(RouteNotAllowed, match="no trigger"):
        check_route("research", "outreach", trigger="asks_price")


@pytest.mark.parametrize(
    "score,target",
    [(100, "handoff"), (70, "handoff"), (69, "nurture"), (40, "nurture"), (39, "nurture"), (0, "nurture")],
)
def test_qualifier_score_routes(score: int, target: str | None) -> None:
    edge = route_for_score(score)
    assert (edge.to if edge else None) == target
    if target:
        assert check_route("qualifier", target, score=score).to == target
    else:
        for to in ("handoff", "nurture"):
            with pytest.raises(RouteNotAllowed):
                check_route("qualifier", to, score=score)


def test_qualifier_needs_a_score_and_the_wrong_one_is_refused() -> None:
    with pytest.raises(RouteNotAllowed, match="needs the lead's score"):
        check_route("qualifier", "handoff")
    with pytest.raises(RouteNotAllowed, match="does not take"):
        check_route("qualifier", "handoff", score=55)


def test_nurture_reply_goes_back_to_qualifier() -> None:
    assert check_route("nurture", "qualifier").key == "nurture>qualifier"
