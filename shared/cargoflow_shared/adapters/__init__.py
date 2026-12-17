"""Base class for vendor adapters. Interfaces and implementations live in each service."""
from abc import ABC, abstractmethod
from typing import ClassVar


class AdapterError(Exception):
    """A vendor call failed."""


class RetryableAdapterError(AdapterError):
    """A vendor call failed in a way that is safe to retry (timeout, 429, 5xx)."""


class BaseAdapter(ABC):
    name: ClassVar[str]
    is_mock: ClassVar[bool] = False

    @abstractmethod
    async def healthcheck(self) -> bool:
        """True if the adapter can currently serve calls."""

    async def aclose(self) -> None:
        """Release connections. Override if the adapter holds any."""
