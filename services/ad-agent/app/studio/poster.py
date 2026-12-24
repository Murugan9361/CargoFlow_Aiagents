"""Draws a poster as SVG. animated=False gives the still frame."""
import hashlib
import math
import random
import unicodedata
from typing import Any
from xml.sax.saxutils import escape

from app.studio import creative, data

THEMES = [  # background, panel, accent, ink: the light look of the dashboard
    ("#f5f8fb", "#ffffff", "#16a6a1", "#172b4d"),
    ("#e3f5f4", "#ffffff", "#015873", "#102a43"),
    ("#fef5e3", "#ffffff", "#0b7773", "#172b4d"),
]
# Bold palettes for posters with no picture: background, accent, ink, glow. Dark and saturated, so the
# light words stay readable, with one loud accent.
PALETTES = [
    ("#1b0f3b", "#ff5ca8", "#fff4fb", "#6a3df0"),
    ("#04252e", "#2ee6c5", "#f2fffc", "#0b8f9c"),
    ("#2b0a12", "#ffb347", "#fff6ea", "#c2273d"),
    ("#0b1d4d", "#ffd23f", "#fffbea", "#2f6bff"),
    ("#10281c", "#c6ff3d", "#f6fff0", "#1e9e5a"),
    ("#2a1033", "#ff8a5c", "#fff3ee", "#b43fd1"),
    ("#07253f", "#ff6b6b", "#f5fbff", "#18a0e0"),
    ("#1f1a05", "#ffe14d", "#fffdf0", "#e07b00"),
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


def _art(domain: str, product: str, w: int, h: int) -> dict[str, Any]:
    """A loud, unique backdrop for one product: its own palette and one of five patterns, always the same for it."""
    seed = int(hashlib.sha256(f"{domain}|{product}".lower().encode()).hexdigest()[:8], 16)
    bg, accent, ink, glow = PALETTES[seed % len(PALETTES)]
    motif, rnd, unit = (seed >> 4) % 5, random.Random(seed), min(w, int(h * 1.1))
    cx, cy = w // 2, int(h * 0.3)
    shapes = [f'<circle cx="{rnd.randint(0, w)}" cy="{rnd.randint(0, int(h * 0.7))}" r="{int(unit * 0.6)}" fill="url(#glow)"/>']
    if motif == 0:  # soft blobs
        for i in range(6):
            r = rnd.randint(int(unit * 0.08), int(unit * 0.3))
            shapes.append(f'<circle cx="{rnd.randint(0, w)}" cy="{rnd.randint(0, int(h * 0.75))}" r="{r}" fill="{glow if i % 2 else accent}" opacity="0.22"/>')
    elif motif == 1:  # rays from the middle
        reach = w + h
        for i in range(0, 24, 2):
            a, b = i * 15, (i + 1) * 15
            p = [(cx, cy)] + [(cx + reach * math.cos(math.radians(t)), cy + reach * math.sin(math.radians(t))) for t in (a, b)]
            shapes.append(f'<polygon points="{" ".join(f"{x:.0f},{y:.0f}" for x, y in p)}" fill="{accent}" opacity="0.1"/>')
    elif motif == 2:  # rings
        for i in range(1, 8):
            shapes.append(f'<circle cx="{cx}" cy="{cy}" r="{int(unit * 0.12 * i)}" fill="none" stroke="{accent}" stroke-width="{max(2, unit // 160)}" opacity="{0.5 - i * 0.05:.2f}"/>')
    elif motif == 3:  # slanted bands
        shapes.append(f'<g transform="rotate(-18 {cx} {cy})">' + "".join(
            f'<rect x="{-w}" y="{int(h * 0.05) + i * int(unit * 0.16)}" width="{3 * w}" height="{int(unit * 0.07)}" fill="{glow if i % 2 else accent}" opacity="0.2"/>'
            for i in range(9)) + "</g>")
    else:  # dot grid
        step = int(unit * 0.055)
        shapes.append("".join(f'<circle cx="{x}" cy="{y}" r="{max(2, unit // 120)}" fill="{accent}" opacity="0.28"/>'
                              for x in range(step // 2, w, step) for y in range(step // 2, int(h * 0.7), step)))
    defs = f'<radialGradient id="glow"><stop offset="0" stop-color="{glow}" stop-opacity="0.8"/><stop offset="1" stop-color="{glow}" stop-opacity="0"/></radialGradient>'
    return {"bg": bg, "accent": accent, "ink": ink, "defs": defs, "svg": "".join(shapes)}


def _photo_poster(photo: str | None, product: str, copy: dict[str, str], language: str, w: int, h: int, animated: bool, brand: str,
                  art: dict[str, Any] | None = None, icon: str | None = None) -> str:
    """A framed photograph fading into deep navy, with a serif headline whose last line is gold."""
    unit, cx = min(w, int(h * 1.1)), w // 2
    gold, cream, navy = (art["accent"], art["ink"], art["bg"]) if art else ("#e9c87a", "#fbf6ea", "#07171f")
    sans = "'Segoe UI', 'Nirmala UI', 'Noto Sans Tamil', 'Noto Sans Devanagari', sans-serif"
    serif = "Georgia, 'Nirmala UI', 'Noto Serif Tamil', 'Noto Serif Devanagari', serif"

    def fit(text: str, size: int, width: int, most: int) -> tuple[list[str], int]:
        while True:
            lines = _wrap(text, width, size, language)
            if (len(lines) <= most and all(len(_wrap(x, width, size, language)) == 1 for x in lines)) or size <= 22:
                return lines, size
            size -= 4

    def line(text: str, y: int, size: int, fill: str, delay: float, extra: str = "", x: int = cx) -> str:
        motion = f' class="up" style="animation-delay:{delay:.2f}s"' if animated else ""
        return f'<text{motion} x="{x}" y="{y}" text-anchor="middle" font-size="{size}" fill="{fill}" {extra}>{escape(text)}</text>'

    head, head_size = fit(copy["headline"], unit // 9, int(w * 0.84), 3)
    body, body_size = fit(copy["primary_text"], unit // 32, int(w * 0.78), 3)
    head_step, body_step = int(head_size * 1.12), int(body_size * 1.45)
    button_w, button_h = int(unit * 0.34), int(unit * 0.068)
    # Laid out from the bottom up, so any length of wording stays above the button.
    button_y = h - int(unit * 0.062) - button_h
    body_y = button_y - int(unit * 0.035) - (len(body) - 1) * body_step
    rule_y = body_y - body_size - int(unit * 0.035)
    head_y = rule_y - int(unit * 0.04) - (len(head) - 1) * head_step
    kicker_y = head_y - head_size - int(unit * 0.012)
    solid = (head_y + (len(head) - 1) * head_step) / h
    start = max(0.3, (kicker_y - unit * 0.22) / h)

    words = []
    if brand:
        words.append(line(brand.upper(), int(unit * 0.104), min(unit // 36, int(w * 1.1 / len(brand))), cream, 0, f'font-weight="600" letter-spacing="{unit // 180}"'))
    words.append(line(product.upper(), kicker_y, unit // 45, gold, 0.1, f'font-weight="600" letter-spacing="{unit // 200}"'))
    for i, text in enumerate(head):
        accent = len(head) > 1 and i == len(head) - 1
        slant = ' font-style="italic"' if accent and language == "english" else ""
        words.append(line(text, head_y + i * head_step, head_size, gold if accent else cream, 0.25 + i * 0.18, f'font-family="{serif}"{slant}'))
    for i, text in enumerate(body):
        words.append(line(text, body_y + i * body_step, body_size, "#d9e4e6", 0.75 + i * 0.1))
    label, label_size = fit(copy["cta"], unit // 38, button_w - 30, 1)
    words.append(line(" ".join(label), button_y + int(button_h * 0.64), label_size, navy, 1.0, 'font-weight="700"'))

    # A slow zoom draws the eye and the words rise in one after another.
    motion = (
        "<style>.shot{transform-origin:55% 35%;animation:zoom 12s ease-in-out infinite alternate}"
        "@keyframes zoom{to{transform:scale(1.08)}}"
        ".up{animation:up 1s cubic-bezier(.2,.7,.2,1) both}@keyframes up{from{opacity:0;transform:translateY(22px)}}"
        "@media (prefers-reduced-motion:reduce){.shot,.up{animation:none}}</style>"
    ) if animated else ""
    frame = unit // 32
    if art:
        top, room = int(unit * 0.17), kicker_y - int(unit * 0.17) - int(unit * 0.05)
        size = min(int(unit * 0.36), room)
        hero = ""
        if icon and size > unit * 0.1:
            cy = top + room // 2
            hero = (f'<circle cx="{cx}" cy="{cy}" r="{int(size * 0.78)}" fill="{gold}" opacity="0.16"/>'
                    + _icon(icon, cx, cy, size, gold, animated))
        backdrop = f'<g class="shot">{art["svg"]}{hero}</g>'
    else:
        backdrop = f'<image class="shot" href="{photo}" width="{w}" height="{int(h * max(0.66, solid))}" preserveAspectRatio="xMidYMid slice"/>'
    stops = ((0, 0.6), (min(0.24, start), 0.3), (start, 0.5), ((start + solid) / 2, 0.88), (solid, 0.98), (1, 1))
    if art:  # the pattern stays bright up top and darkens only behind the words
        stops = ((0, 0.0), (start, 0.0), ((start + solid) / 2, 0.6), (solid, 0.82), (1, 0.9))
    fade = "".join(f'<stop offset="{o:.3f}" stop-color="{navy}" stop-opacity="{a}"/>' for o, a in stops)
    rule = f'<rect x="{cx - unit // 18}" y="{rule_y}" width="{unit // 9}" height="3" fill="{gold}"/>'
    edge = f'<rect x="{frame}" y="{frame}" width="{w - 2 * frame}" height="{h - 2 * frame}" fill="none" stroke="{gold}" stroke-width="2" opacity="0.8"/>'
    button = f'<rect x="{cx - button_w // 2}" y="{button_y}" width="{button_w}" height="{button_h}" rx="{button_h // 2}" fill="{gold}"/>'
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" font-family="{sans}">'
        f"<title>{escape(product)}</title>{motion}"
        f'<defs><linearGradient id="fade" x1="0" y1="0" x2="0" y2="1">{fade}</linearGradient>{art["defs"] if art else ""}</defs>'
        f'<rect width="{w}" height="{h}" fill="{navy}"/>'
        f'{backdrop}'
        f'<rect width="{w}" height="{h}" fill="url(#fade)"/>{edge}{"".join(words[:-1])}{rule}{button}{words[-1]}</svg>'
    )


def render(*, domain: str, poster_type: str, product: str, copy: dict[str, str], language: str, size: str, variant: int = 0, animated: bool = True, brand: str = "",
           picture: str | None = None) -> str:
    w, h = data.platforms()["sizes"][size]
    if poster_type == "product" and (photo := creative.photo(domain, product, picture)):
        if picture or creative.has_own_photo(product):  # a picture made or taken for this very product
            return _photo_poster(photo, product, copy, language, w, h, animated, brand)
        # The photo is only a stock picture of the whole domain and says little about the product: draw a loud backdrop.
        return _photo_poster(None, product, copy, language, w, h, animated, brand,
                             art=_art(domain, product, w, h), icon=icon_for(domain=domain)["file"])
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
    if brand:
        parts.append(_text(brand, cx, h - unit // 14, w, unit // 36, 1, "english", ink, 600)[0])
    title = escape(f"{t['poster_types'][poster_type]}: {product}")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        f"font-family=\"'Segoe UI', 'Nirmala UI', 'Noto Sans Tamil', 'Noto Sans Devanagari', sans-serif\">"
        f"<title>{title}</title><style>{css}</style>{''.join(parts)}</svg>"
    )
