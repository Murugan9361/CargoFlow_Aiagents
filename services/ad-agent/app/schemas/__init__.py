from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class LocalisedCopy(BaseModel):
    primary_text: str = Field(min_length=1, max_length=300, description="Main line above the image")
    headline: str = Field(min_length=1, max_length=100, description="Short line next to the button")
    cta: str = Field(min_length=1, max_length=30, description="Button label")


class AdCopy(BaseModel):
    english: LocalisedCopy
    tamil: LocalisedCopy
    hindi: LocalisedCopy
    image_brief: str = Field(min_length=1, max_length=600, description="What the ad image should show, in English")


class DraftCreate(BaseModel):
    category_id: str
    product: str | None = Field(None, description="Leave empty for an ad covering the whole category")


class DraftOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    category_id: str
    product: str | None
    status: Literal["draft", "approved", "rejected"]
    copy_source: Literal["mock", "live"]
    content: dict[str, Any]
    created_at: datetime
    updated_at: datetime
