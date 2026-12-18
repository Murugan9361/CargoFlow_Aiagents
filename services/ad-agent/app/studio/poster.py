"""Draws a poster as SVG. animated=False gives the still frame."""
import unicodedata
from typing import Any
from xml.sax.saxutils import escape

from app.studio import data

THEMES = [  # background, panel, accent, ink: the light look of the dashboard
    ("#f5f8fb", "#ffffff", "#16a6a1", "#172b4d"),
    ("#e3f5f4", "#ffffff", "#015873", "#102a43"),
    ("#fef5e3", "#ffffff", "#0b7773", "#172b4d"),
]
_GLYPH = {"english": 0.56, "tamil": 0.98, "hindi": 0.68}


def icon_for(*, domain: str | None = None, poster_type: str | None = None) -> dict[str, Any]:
    return next(
        i for i in data.icons()
        if (poster_type and i["poster_type"] == poster_type) or (domain and i["domain"] == domain)
    )


def _wrap(text: str, width: float, size: int, language: str) -> list[str]:
    def measure(value: str) -> float:
        return sum(1 for ch in value if not unicodedata.category(ch).startswith("M")) * size * _GLYPH[language]

    lines: list[str] = []
    for word in text.split():
        if lines and measure(f"{lines[-1]} {word}") <= width:
            lines[-1] += f" {word}"
        else:
            lines.append(word)
    return lines


def _text(text: str, x: int, y: int, width: int, size: int, max_lines: int, language: str, fill: str, weight: int) -> tuple[str, int]:
    """Centred text that shrinks until it fits. Returns the SVG and the height used."""
    while True:
        lines = _wrap(text, width, size, language)
        too_wide = any(len(_wrap(line, width, size, language)) > 1 for line in lines)
        if (len(lines) <= max_lines and not too_wide) or size <= 22:
            break
        size -= 4
    height = int(size * 1.35)
    spans = "".join(f'<tspan x="{x}" y="{y + i * height}">{escape(line)}</tspan>' for i, line in enumerate(lines))
    return f'<text text-anchor="middle" font-size="{size}" font-weight="{weight}" fill="{fill}">{spans}</text>', len(lines) * height


def _icon(name: str, x: int, y: int, size: int, colour: str, animated: bool) -> str:
    raw = (data.ICONS / name).read_text(encoding="utf-8")
    inner = raw[raw.index(">") + 1 : raw.rindex("</svg>")]
    if not animated:
        inner = inner.replace('class="ic ', 'class="')
    return (
        f'<g transform="translate({x - size // 2} {y - size // 2}) scale({size / 100})" fill="none" '
        f'stroke="{colour}" stroke-width="5" stroke-linecap="round" stroke-linejoin="round">{inner}</g>'
    )


def render(*, domain: str, poster_type: str, product: str, copy: dict[str, str], language: str, size: str, variant: int = 0, animated: bool = True) -> str:
    w, h = data.platforms()["sizes"][size]
    background, panel, accent, ink = THEMES[variant % len(THEMES)]
    t = data.i18n(language)
    unit = min(w, h)
    cx = w // 2
    wide = w > h
    icon_size = int(unit * (0.2 if wide else 0.3))
    css = (data.ICONS / "icons.css").read_text(encoding="utf-8") if animated else ""
    teaser = animated and poster_type == "video_teaser"
    if teaser:
        css += (".scene{opacity:0;animation:show 12s infinite}.s2{animation-delay:2s}.s3{animation-delay:4s}"
                "@keyframes show{0%{opacity:0}8%,92%{opacity:1}100%{opacity:0}}"
                "@media (prefers-reduced-motion: reduce){.scene{opacity:1}}")

    def scene(n: int, body: str) -> str:
        return f'<g class="scene s{n}">{body}</g>' if teaser else body

    parts = [
        f'<rect width="{w}" height="{h}" fill="{background}"/>',
        f'<rect x="{unit // 20}" y="{unit // 20}" width="{w - unit // 10}" height="{h - unit // 10}" rx="{unit // 25}" fill="{panel}"/>',
        f'<rect x="{unit // 20}" y="{unit // 20}" width="{w - unit // 10}" height="{unit // 60}" fill="{accent}"/>',
    ]
    kicker, _ = _text(t["poster_types"][poster_type], cx, int(h * 0.13), int(w * 0.8), unit // 28, 1, language, accent, 600)
    parts.append(kicker)
    icon_y = int(h * (0.31 if wide else 0.32))
    parts.append(_icon(icon_for(domain=domain)["file"], cx, icon_y, icon_size, accent, animated))
    parts.append(_icon(icon_for(poster_type=poster_type)["file"], cx + icon_size, icon_y - icon_size // 3, icon_size // 2, ink, animated))
    y = int(h * (0.54 if wide else 0.52))
    headline, used = _text(copy["headline"], cx, y, int(w * 0.82), unit // 16, 2, language, ink, 700)
    parts.append(scene(1, headline))
    body, used_body = _text(copy["primary_text"], cx, y + used + unit // 40, int(w * 0.78), unit // 32, 3, language, ink, 400)
    parts.append(scene(2, body))
    bw, bh = int(unit * 0.5), int(unit * 0.085)
    by = int(h * 0.81)
    label, _ = _text(copy["cta"], cx, by + int(bh * 0.65), bw - 30, unit // 30, 1, language, "#ffffff", 700)
    parts.append(scene(3, f'<rect x="{cx - bw // 2}" y="{by}" width="{bw}" height="{bh}" rx="{bh // 2}" fill="{accent}"/>{label}'))
    brand, _ = _text(data.facts()["brand"], cx, h - unit // 14, w, unit // 36, 1, "english", ink, 600)
    parts.append(brand)
    title = escape(f"{t['poster_types'][poster_type]}: {product}")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        f"font-family=\"'Segoe UI', 'Nirmala UI', 'Noto Sans Tamil', 'Noto Sans Devanagari', sans-serif\">"
        f"<title>{title}</title><style>{css}</style>{''.join(parts)}</svg>"
    )
