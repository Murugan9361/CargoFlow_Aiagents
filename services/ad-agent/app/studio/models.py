"""Studio tables. Every row carries company_id."""
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from cargoflow_shared.db import TABLE_ARGS, TimestampMixin

from app.db import Base


class _Row(TimestampMixin):
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[str] = mapped_column(String(64), index=True)


class StudioAd(_Row, Base):
    __tablename__ = "studio_ads"
    __table_args__ = TABLE_ARGS

    domain: Mapped[str] = mapped_column(String(64))
    product: Mapped[str] = mapped_column(String(128))
    poster_type: Mapped[str] = mapped_column(String(32))
    season: Mapped[str | None] = mapped_column(String(16))
    channel: Mapped[str] = mapped_column(String(32))
    tone: Mapped[str] = mapped_column(String(16))
    current_version: Mapped[int] = mapped_column(Integer)  # the version number


class StudioVersion(_Row, Base):
    __tablename__ = "studio_versions"
    __table_args__ = (UniqueConstraint("ad_id", "number"), TABLE_ARGS)

    ad_id: Mapped[int] = mapped_column(Integer, index=True)
    number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(8))
    content: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_by: Mapped[str] = mapped_column(String(128))
    approved_by: Mapped[str | None] = mapped_column(String(300))
    approved_at: Mapped[datetime | None]
    reject_reason: Mapped[str | None] = mapped_column(String(500))


class StudioSignoff(_Row, Base):
    """One approval or one native-language review."""

    __tablename__ = "studio_signoffs"
    __table_args__ = (UniqueConstraint("version_id", "kind", "user"), TABLE_ARGS)

    version_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(24))  # approve | review:tamil | review:hindi
    user: Mapped[str] = mapped_column(String(128))


class StudioPost(_Row, Base):
    __tablename__ = "studio_posts"
    __table_args__ = (UniqueConstraint("company_id", "version_id", "platform"), TABLE_ARGS)

    version_id: Mapped[int] = mapped_column(Integer, index=True)
    platform: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16))  # scheduled | posting | dry_run | posted | failed | cancelled
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    scheduled_at: Mapped[datetime | None]
    posted_at: Mapped[datetime | None]
    link: Mapped[str | None] = mapped_column(String(500))
    error: Mapped[str | None] = mapped_column(String(500))
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class StudioConnection(_Row, Base):
    """A social account the admin has logged in to. The token is encrypted and never returned by the API."""

    __tablename__ = "studio_connections"
    __table_args__ = (UniqueConstraint("company_id", "platform"), TABLE_ARGS)

    platform: Mapped[str] = mapped_column(String(32))
    account_id: Mapped[str] = mapped_column(String(64))
    username: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(128), default="")  # the account's display name
    avatar_url: Mapped[str] = mapped_column(Text, default="")  # its picture, an https address on Meta's servers
    page_id: Mapped[str] = mapped_column(String(64))
    page_name: Mapped[str] = mapped_column(String(128))
    location_id: Mapped[str] = mapped_column(String(64), default="")  # the Page's id, kept only if the Page has a location
    location_name: Mapped[str] = mapped_column(String(256), default="")  # that location, as text, for the admin to read
    auth_kind: Mapped[str] = mapped_column(String(12), default="facebook")  # "facebook" (a Page token) or "instagram" (Instagram Login)
    account_type: Mapped[str] = mapped_column(String(20), default="")  # BUSINESS or MEDIA_CREATOR, for an Instagram Login
    token: Mapped[str] = mapped_column(Text)  # Fernet, with CARGOFLOW_MASTER_KEY
    connected_by: Mapped[str] = mapped_column(String(128))
