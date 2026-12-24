"""Settings for the ad generators. Models live here, never in the generator code.

The OpenAI key is read from the environment (a local .env is loaded for development). It is never
printed, logged or put in an error message.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

SERVICE_NAME = "ad-agent"

# Checked against OpenAI's own model pages (developers.openai.com/api/docs/models and the image
# generation guide). gpt-6-luna is their efficient model; set OPENAI_TEXT_MODEL=gpt-6.3-astra for the flagship.
# Override with the environment variable when OpenAI renames a model.
OPENAI_TEXT_MODEL = os.environ.get("OPENAI_TEXT_MODEL") or "gpt-6-luna"
OPENAI_IMAGE_MODEL = os.environ.get("OPENAI_IMAGE_MODEL") or "gpt-image-2.5-flare"
OPENAI_IMAGE_QUALITY = os.environ.get("OPENAI_IMAGE_QUALITY") or "medium"

# Poster files (PNG) are written here. The folder is created on first use and is git-ignored.
OUTPUT_DIR = Path(os.environ.get("OUTPUT_DIR") or "./output")


def use_library_pictures() -> bool:
    """The 450 ready-made ad pictures. Off unless USE_LIBRARY_PICTURES=true."""
    return os.environ.get("USE_LIBRARY_PICTURES", "false").strip().lower() == "true"


def openai_key() -> str | None:
    """The key, or None when it is missing or still the placeholder from .env.example."""
    key = (os.environ.get("OPENAI_API_KEY") or "").strip()
    return None if key in ("", "your-key-here") else key


def mock_mode() -> bool:
    """No key means no paid call: the generators return labelled template output."""
    return openai_key() is None
