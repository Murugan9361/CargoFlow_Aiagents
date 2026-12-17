import pytest

from cargoflow_shared.llm import LLMError, MockLLMClient

from app.adapters import Contact, Enrichment
from app.services import fit
from app.services.fit import FitResult, Status

GOOD = Enrichment(city="Chennai", staff_size=40, business_type="CHA", branches=2, website="https://x.example")


@pytest.mark.parametrize(
    "change,out",
    [
        ({}, False),
        ({"staff_size": 10}, False),
        ({"staff_size": 150}, False),
        ({"staff_size": 9}, True),
        ({"staff_size": 151}, True),
        ({"staff_size": None}, False),
        ({"city": "Bengaluru"}, True),
        ({"city": None}, False),
        ({"business_type": "Restaurant"}, True),
        ({"business_type": "Courier"}, False),
    ],
)
def test_hard_rules(icp, change, out) -> None:
    e = Enrichment(**{**GOOD.__dict__, **change})
    assert bool(fit.outside_hard_rules(e, icp)) is out


async def test_fit_check_uses_the_mock_llm(icp) -> None:
    llm = MockLLMClient({"FitResult": {"fit": True, "business_type": "CHA", "reasons": ["CHA in Chennai"]}})
    result = await fit.check_fit(llm, icp, "Test Clearing", GOOD, [])
    assert result.fit and result.business_type == "CHA"


async def test_model_cannot_invent_signals_or_hide_missing_fields(icp) -> None:
    llm = MockLLMClient({"FitResult": {"fit": True, "signals": ["new_branch"], "missing": []}})
    result = await fit.check_fit(llm, icp, "Sparse Cargo", Enrichment(city="Mumbai"), [])
    assert result.signals == []
    assert result.missing == ["branches", "staff_size", "business_type", "website"]
    assert result.business_type is None


@pytest.mark.parametrize(
    "payload",
    [{"fit": "perhaps"}, {"fit": True, "business_type": "Bakery"}, {"fit": True, "price": 100}, {}],
)
async def test_invalid_model_output_is_rejected(icp, payload) -> None:
    with pytest.raises(LLMError):
        await fit.check_fit(MockLLMClient({"FitResult": payload}), icp, "X", GOOD, [])


def test_signals() -> None:
    e = Enrichment(
        job_posts=["Accounts executive with Tally experience"],
        news=["Opened a new branch this quarter", "Started a new trade lane to Jebel Ali"],
    )
    assert [kind for kind, _ in fit.detect_signals(e)] == ["hiring", "excel_or_tally", "new_branch", "new_trade_lane"]
    assert fit.detect_signals(Enrichment()) == []


ok = FitResult(fit=True)
verified = Contact("A", "MD", phone="+919800000000", phone_verified=True)


@pytest.mark.parametrize(
    "result,hard,contacts,expected",
    [
        (ok, [], [verified], Status.ENRICHED),
        (ok, [], [Contact("A", "MD", email="a@x.example", email_verified=True)], Status.NO_PHONE),
        (ok, [], [Contact("A", "MD", phone="+919800000000")], Status.NO_PHONE),
        (ok, [], [], Status.NO_DECISION_MAKER),
        (FitResult(fit=False), [], [verified], Status.OUT_OF_PROFILE),
        (ok, ["too big"], [verified], Status.OUT_OF_PROFILE),
        (None, [], [], Status.OUT_OF_PROFILE),
    ],
)
def test_result_statuses(result, hard, contacts, expected) -> None:
    assert fit.decide_status(result, hard, contacts) == expected
