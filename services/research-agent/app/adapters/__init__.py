"""What a company data provider must be able to do. Implementations: mock, apollo, vibe."""
from abc import abstractmethod
from dataclasses import dataclass, field
from datetime import datetime

from cargoflow_shared.adapters import AdapterError, BaseAdapter

from app.config import ICP


class ProviderAccessError(AdapterError):
    """The provider refused us (bad key, no access, no credits). Trying another company will not help."""


class QuotaExhausted(ProviderAccessError):
    """A free service says we have had our share for now. The run stops; nothing is retried or paid for."""


@dataclass
class RawCompany:
    external_id: str
    name: str
    city: str | None = None
    domain: str | None = None
    gst_number: str | None = None
    phone: str | None = None
    found_at: datetime | None = None  # naive UTC; None means "now"


@dataclass
class Enrichment:
    city: str | None = None
    branches: int | None = None
    staff_size: int | None = None
    business_type: str | None = None
    website: str | None = None
    job_posts: list[str] = field(default_factory=list)
    news: list[str] = field(default_factory=list)


@dataclass
class Contact:
    name: str
    role: str
    phone: str | None = None
    email: str | None = None
    phone_verified: bool = False
    email_verified: bool = False


class ResearchAdapter(BaseAdapter):
    @abstractmethod
    async def search(self, icp: ICP, city: str) -> list[RawCompany]: ...

    @abstractmethod
    async def enrich(self, company: RawCompany) -> Enrichment: ...

    @abstractmethod
    async def find_contacts(self, company: RawCompany) -> list[Contact]: ...
