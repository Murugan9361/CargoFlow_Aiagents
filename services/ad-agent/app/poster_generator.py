"""Poster pictures: an OpenAI background with no text, then the words added in code with Pillow.

The picture model is asked for a background only. Letters drawn by an image model are often misspelled,
and Tamil and Hindi would be wrong, so every word is written by overlay_text() instead.

generate_poster(prompt, size) -> path of the saved PNG in ./output/
compose_posters(background, copy) -> English poster now; Tamil and Hindi wait for a native reviewer.
"""
import base64
import hashlib
import logging
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from app import config, openai_client

log = logging.getLogger(__name__)
SIZES = {"1024x1024", "1536x1024", "1024x1536"}
MOCK_LABEL = "template poster (mock mode)"
# Tamil and Hindi need a font with their letters and proper shaping. Until a native reviewer approves the
# text and that overlay is built, only the English words are drawn.
TA_HI_OVERLAY_ENABLED = False
FONT_FILES = ("DejaVuSans-Bold.ttf", "arialbd.ttf", "Arial Bold.ttf", "LiberationSans-Bold.ttf")
BACKGROUND_PROMPT = (
    "Bold, scroll-stopping advertising background art that expresses this idea: \"{headline}\" - {tagline}. "
    "Vivid colour, a striking single focal subject, dramatic light, modern and premium. "
    "Keep the lower third calm and darker, with empty space for words added later. "
    "Absolutely no text, no letters, no numbers, no logos, no brand names, no watermarks, no signs."
)


def build_poster_prompt(headline: str, tagline: str) -> str:
    """The background prompt from the English headline and tagline, both kept short."""
    return BACKGROUND_PROMPT.format(headline=headline.strip()[:80], tagline=tagline.strip()[:80])


def _size(size: str) -> tuple[int, int]:
    if size not in SIZES:
        raise ValueError(f"size must be one of {', '.join(sorted(SIZES))}")
    w, h = size.split("x")
    return int(w), int(h)


def _target(prompt: str, suffix: str = "") -> Path:
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    return config.OUTPUT_DIR / f"poster-{hashlib.sha256(prompt.encode()).hexdigest()[:10]}{suffix}.png"


def _mock_background(path: Path, size: tuple[int, int]) -> None:
    """A plain gradient, so the rest of the flow can be tried without a key."""
    w, h = size
    image = Image.new("RGB", size)
    draw = ImageDraw.Draw(image)
    for y in range(h):
        t = y / h
        draw.line([(0, y), (w, y)], fill=(int(40 + 60 * t), int(60 + 20 * t), int(140 - 60 * t)))
    image.save(path, "PNG")


def generate_poster(prompt: str, size: str = "1024x1024") -> str:
    """Make the background picture and return the saved file path."""
    dims = _size(size)
    if not prompt.strip():
        raise openai_client.OpenAIError("The poster prompt is empty.")
    path = _target(prompt)
    if config.mock_mode():
        log.warning("OPENAI_API_KEY is not set: the poster is a %s", MOCK_LABEL)
        _mock_background(path, dims)
        return str(path)
    answer = openai_client.post(
        "/images/generations",
        {"model": config.OPENAI_IMAGE_MODEL, "prompt": prompt, "size": size, "quality": config.OPENAI_IMAGE_QUALITY,
         "output_format": "png"},
        timeout=170.0,
    )
    try:
        path.write_bytes(base64.b64decode(answer["data"][0]["b64_json"]))
    except (KeyError, IndexError, TypeError, ValueError):
        raise openai_client.OpenAIError("OpenAI sent back no picture. Try again.") from None
    return str(path)


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in FONT_FILES:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)  # Pillow's own scalable font


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: Any, width: int) -> list[str]:
    lines: list[str] = []
    for word in text.split():
        if lines and draw.textlength(f"{lines[-1]} {word}", font=font) <= width:
            lines[-1] += f" {word}"
        else:
            lines.append(word)
    return lines


def overlay_text(background: str, headline: str, tagline: str, suffix: str = "-en") -> str:
    """Draw the headline and tagline over the lower part of the picture. Returns the new file path."""
    image = Image.open(background).convert("RGB")
    w, h = image.size
    shade = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    shade_draw = ImageDraw.Draw(shade)
    top = int(h * 0.55)
    for y in range(top, h):  # a dark fade so the words can be read on any picture
        shade_draw.line([(0, y), (w, y)], fill=(0, 0, 0, int(215 * (y - top) / (h - top))))
    image = Image.alpha_composite(image.convert("RGBA"), shade).convert("RGB")
    draw = ImageDraw.Draw(image)
    margin = int(w * 0.07)
    head_font, tag_font = _font(int(w * 0.085)), _font(int(w * 0.04))
    head_lines = _wrap(draw, headline, head_font, w - 2 * margin)
    tag_lines = _wrap(draw, tagline, tag_font, w - 2 * margin)
    head_h, tag_h = int(w * 0.085 * 1.15), int(w * 0.04 * 1.3)
    y = h - margin - len(tag_lines) * tag_h - len(head_lines) * head_h - int(w * 0.02)
    for line in head_lines:
        draw.text((margin, y), line, font=head_font, fill=(255, 255, 255))
        y += head_h
    y += int(w * 0.02)
    for line in tag_lines:
        draw.text((margin, y), line, font=tag_font, fill=(255, 214, 102))
        y += tag_h
    out = Path(background).with_name(f"{Path(background).stem}{suffix}.png")
    image.save(out, "PNG")
    return str(out)


def compose_posters(background: str, copy: dict[str, Any]) -> dict[str, Any]:
    """English poster now. Tamil and Hindi are listed as waiting, with the reason."""
    en = copy["en"]
    result: dict[str, Any] = {"en": overlay_text(background, en["headline"], en["tagline"]), "pending": {}}
    for lang in ("ta", "hi"):
        if copy.get(lang, {}).get("needs_native_review", True):
            result["pending"][lang] = "waiting for native review of the text"
        elif not TA_HI_OVERLAY_ENABLED:
            result["pending"][lang] = "the Tamil and Hindi overlay is not built yet"
        else:  # pragma: no cover - switched on when the overlay exists
            result[lang] = overlay_text(background, copy[lang]["headline"], copy[lang]["tagline"], f"-{lang}")
    result["mock"] = config.mock_mode()
    result["label"] = MOCK_LABEL if result["mock"] else None
    return result

