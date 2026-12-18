# /// script
# requires-python = "==3.12.*"
# dependencies = ["anthropic==0.34.2", "httpx==0.27.2", "pydantic==2.11.7", "SQLAlchemy==2.0.43", "PyMySQL==1.1.1"]
# ///
"""Writes one real ad with Claude and prints it. Needs no Docker or database. Nothing is saved.

  uv run services/ad-agent/try_ad.py             ad for the whole Electronics category
  uv run services/ad-agent/try_ad.py Laptops     ad for one product

Reads ANTHROPIC_API_KEY and CLAUDE_MODEL from infra/.env.
"""
import asyncio
import os
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
root = here.parents[1]
sys.path[:0] = [str(here), str(root / "shared")]

from anthropic import AnthropicError, AuthenticationError  # noqa: E402

from cargoflow_shared.llm import LLMError  # noqa: E402

from app.catalog import load_catalog  # noqa: E402
from app.services.copywriter import write_copy  # noqa: E402


def main() -> None:
    env_file = root / "infra" / ".env"
    lines = env_file.read_text(encoding="utf-8").splitlines() if env_file.exists() else []
    for line in lines:
        key, _, value = line.partition("=")
        if key in ("ANTHROPIC_API_KEY", "CLAUDE_MODEL") and value.strip():
            os.environ.setdefault(key, value.strip())
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("No API key yet. Open infra/.env, paste your key after ANTHROPIC_API_KEY= and save.")
    os.environ["LLM_MODE"] = "live"

    category = load_catalog()["import-electronics"]
    product = " ".join(sys.argv[1:]) or None
    if product and product not in category.products:
        sys.exit("Choose one of: " + ", ".join(category.products))

    try:
        copy, _ = asyncio.run(write_copy(category, product))
    except AuthenticationError:
        sys.exit("Anthropic rejected the API key. Check it in infra/.env.")
    except (AnthropicError, LLMError) as exc:
        sys.exit(f"Could not write the ad: {exc}")

    sys.stdout.reconfigure(encoding="utf-8")
    print(f"\n{product or category.name}")
    for label, ad in (("English", copy.english), ("Tamil", copy.tamil), ("Hindi", copy.hindi)):
        print(f"\n--- {label}\nText:     {ad.primary_text}\nHeadline: {ad.headline}\nButton:   {ad.cta}")
    print(f"\n--- Image idea\n{copy.image_brief}")


if __name__ == "__main__":
    main()
