import pytest

from cargoflow_shared.adapters import BaseAdapter


def test_base_is_abstract() -> None:
    with pytest.raises(TypeError):
        BaseAdapter()  # type: ignore[abstract]


async def test_mock_implementation() -> None:
    class MockIcegate(BaseAdapter):
        name = "mock"
        is_mock = True

        async def healthcheck(self) -> bool:
            return True

    assert await MockIcegate().healthcheck()
