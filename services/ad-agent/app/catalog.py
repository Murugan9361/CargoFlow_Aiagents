"""Product categories the agent can advertise. Add a category by adding it to catalog.json."""
import json
from functools import cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, TypeAdapter


class Category(BaseModel):
    id: str
    direction: Literal["import", "export", "both"]
    name: str
    products: list[str]
    mode: Literal["sea", "air", "both"]
    handling_notes: str


@cache
def load_catalog() -> dict[str, Category]:
    raw = json.loads(Path(__file__).with_name("catalog.json").read_text(encoding="utf-8"))
    return {c.id: c for c in TypeAdapter(list[Category]).validate_python(raw)}
