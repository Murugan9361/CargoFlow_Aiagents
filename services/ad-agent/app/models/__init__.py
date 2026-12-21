from typing import Any

from sqlalchemy import JSON, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from cargoflow_shared.db import TABLE_ARGS, TimestampMixin

from app.db import Base


class AdDraft(TimestampMixin, Base):
    __tablename__ = "ad_drafts"
    __table_args__ = TABLE_ARGS

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category_id: Mapped[str] = mapped_column(String(64), index=True)
    product: Mapped[str | None] = mapped_column(String(128))  # None = whole-category ad
    company_id: Mapped[str] = mapped_column(String(64), default="default", server_default="default")
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    copy_source: Mapped[str] = mapped_column(String(8))
    content: Mapped[dict[str, Any]] = mapped_column(JSON)
