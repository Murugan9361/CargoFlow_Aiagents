"""Apollo error handling against fake HTTP. No network calls and no credits."""
import httpx
import pytest

from cargoflow_shared.adapters import AdapterError, RetryableAdapterError

from app.adapters import ProviderAccessError, RawCompany
from app.adapters.apollo import ApolloAdapter
from app.config import load_icp

COMPANY = RawCompany("o1", "Acme Freight", domain="acme.example")


def adapter_for(*outcomes):
    """Each outcome is an httpx.Response to return or an exception to raise, in order."""
    queue = list(outcomes)
    requests: list[httpx.Request] = []
    waits: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        outcome = queue.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    adapter = ApolloAdapter(
        api_key="fake", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)), sleep=sleep
    )
    return adapter, requests, waits


# The three calls: search and enrich cost credits, people search is free.
def search(a):
    return a.search(load_icp(), "Chennai")


def enrich(a):
    return a.enrich(COMPANY)


def contacts(a):
    return a.find_contacts(COMPANY)


ALL = [search, enrich, contacts]
PAID = [search, enrich]


def ok() -> httpx.Response:
    return httpx.Response(200, json={})


@pytest.mark.parametrize("call", ALL)
async def test_rate_limit_is_retried(call) -> None:
    adapter, requests, waits = adapter_for(httpx.Response(429), ok())
    await call(adapter)
    assert len(requests) == 2 and waits == [2.0]


async def test_delay_grows_and_retries_are_capped() -> None:
    adapter, requests, waits = adapter_for(*[httpx.Response(429)] * 4)
    with pytest.raises(RetryableAdapterError, match="429"):
        await enrich(adapter)
    assert len(requests) == 4 and waits == [2.0, 4.0, 8.0]


@pytest.mark.parametrize(
    "header,expected", [("7", 7.0), ("9999", 60.0), ("-5", 0.0), ("soon", 2.0), ("nan", 2.0)]
)
async def test_retry_after_is_respected_within_limits(header, expected) -> None:
    adapter, _, waits = adapter_for(httpx.Response(429, headers={"retry-after": header}), ok())
    await enrich(adapter)
    assert waits == [expected]


@pytest.mark.parametrize("failure", [httpx.Response(500), httpx.Response(503), httpx.ReadTimeout("slow")])
async def test_free_call_is_retried_after_a_server_error_or_timeout(failure) -> None:
    adapter, requests, _ = adapter_for(failure, ok())
    await contacts(adapter)
    assert len(requests) == 2


@pytest.mark.parametrize("call", PAID)
@pytest.mark.parametrize(
    "failure", [httpx.Response(500), httpx.Response(503), httpx.ReadTimeout("slow"), httpx.ReadError("reset")]
)
async def test_paid_call_is_not_retried_when_apollo_may_have_charged(call, failure) -> None:
    adapter, requests, waits = adapter_for(failure, ok())
    with pytest.raises(RetryableAdapterError):
        await call(adapter)
    assert len(requests) == 1 and waits == []


@pytest.mark.parametrize("failure", [httpx.ConnectError("refused"), httpx.ConnectTimeout("slow")])
async def test_paid_call_is_retried_if_the_request_never_reached_apollo(failure) -> None:
    adapter, requests, _ = adapter_for(failure, ok())
    await enrich(adapter)
    assert len(requests) == 2


@pytest.mark.parametrize("status", [401, 402, 403])
@pytest.mark.parametrize("call", ALL)
async def test_key_and_credit_errors_are_never_retried(call, status) -> None:
    adapter, requests, _ = adapter_for(httpx.Response(status), ok())
    with pytest.raises(ProviderAccessError, match=str(status)):
        await call(adapter)
    assert len(requests) == 1


@pytest.mark.parametrize("status", [400, 404, 422])
async def test_other_client_errors_are_not_retried(status) -> None:
    adapter, requests, _ = adapter_for(httpx.Response(status), ok())
    with pytest.raises(AdapterError) as error:
        await enrich(adapter)
    assert not isinstance(error.value, (RetryableAdapterError, ProviderAccessError))
    assert len(requests) == 1


@pytest.mark.parametrize(
    "response", [httpx.Response(200, text="<html>oops</html>"), httpx.Response(200, json=["not", "an", "object"])]
)
async def test_unreadable_response_is_an_adapter_error(response) -> None:
    adapter, _, _ = adapter_for(response)
    with pytest.raises(AdapterError):
        await enrich(adapter)


async def test_no_request_asks_apollo_for_a_phone_number() -> None:
    adapter, requests, _ = adapter_for(ok(), ok(), ok())
    for call in ALL:
        await call(adapter)
    for request in requests:
        sent = str(request.url) + request.content.decode()
        assert "reveal_phone_number" not in sent and "webhook" not in sent
