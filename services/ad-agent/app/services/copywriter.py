"""Writes ad copy for a category or a single product. LLM_MODE picks Claude or the template."""
import json
import os
from pathlib import Path
from typing import Any

from cargoflow_shared.llm import get_llm_client

from app.catalog import Category
from app.schemas import AdCopy

PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / "system.md"


def template_copy(category: Category, product: str | None) -> dict[str, Any]:
    if category.direction == "both":
        subject, verb = "your goods", "Importing or exporting"
    else:
        subject, verb = product or category.name, f"{category.direction.title()}ing"
    return {
        "english": {
            "primary_text": f"{verb} {subject}? Plan your shipment with CargoFlow.",
            "headline": f"Move {subject} with CargoFlow"[:100],
            "cta": "WhatsApp us",
        },
        "tamil": {
            "primary_text": f"{subject} சரக்கு அனுப்ப வேண்டுமா? CargoFlow உடன் திட்டமிடுங்கள்.",
            "headline": "உங்கள் சரக்கு, CargoFlow உடன்",
            "cta": "WhatsApp",
        },
        "hindi": {
            "primary_text": f"{subject} भेजना है? CargoFlow के साथ अपनी शिपमेंट प्लान करें।",
            "headline": "आपका माल, CargoFlow के साथ",
            "cta": "WhatsApp करें",
        },
        "image_brief": f"{category.mode.title()} freight handling of {subject}, clean modern logistics setting.",
    }


async def write_copy(category: Category, product: str | None) -> tuple[AdCopy, str]:
    """Returns the copy and where it came from ('mock' or 'live'). Raises LLMError."""
    client = get_llm_client({"AdCopy": template_copy(category, product)})
    user = json.dumps(
        {**category.model_dump(exclude={"id"}), "product": product}, ensure_ascii=False, indent=2
    )
    copy = await client.complete_json(
        system=PROMPT_PATH.read_text(encoding="utf-8"), user=user, schema=AdCopy
    )
    return copy, os.environ.get("LLM_MODE", "mock")
