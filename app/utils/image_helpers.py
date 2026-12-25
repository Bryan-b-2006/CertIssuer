"""
utils/image_helpers.py — Certificate rendering
===============================================
`render_certificate` is the single rendering function used by both the
editor preview and the background worker, so the preview is exactly
what gets generated.

Text placement: each field is a box (x, y, width, height).  Text is
vertically centred in the box and aligned left / centre / right,
matching the editor's CSS (flex, align-items: center).  With "fit"
enabled the font shrinks until the text (including letter spacing and
outline) fits the box width.

Text styles per field: bold, italic (only when the family has real
faces), UPPERCASE, letter spacing, outline (stroke) and a soft shadow.

Fonts: if the chosen font lacks glyphs for a name (e.g. Devanagari),
a bundled Noto fallback that covers it is used instead.
"""

import logging
import unicodedata
from functools import lru_cache

import qrcode
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFilter, features

from app.utils.fonts import (  # noqa: F401 — re-exported for callers
    ALLOWED_FONTS, DEFAULT_FONT, capabilities, load_font, resolve_face,
)

logger = logging.getLogger(__name__)

FALLBACK_FONTS = ("Noto Sans", "Noto Sans Devanagari")

# Scripts that need complex shaping (reordering, conjuncts, joining):
# Arabic/Hebrew/Syriac, Indic (Devanagari … Malayalam, Sinhala), Thai/Lao,
# Tibetan, Myanmar, Khmer.
_COMPLEX_RANGES = ((0x0590, 0x08FF), (0x0900, 0x0DFF), (0x0E00, 0x0EFF),
                   (0x0F00, 0x0FFF), (0x1000, 0x109F), (0x1780, 0x17FF))
HAS_RAQM = features.check("raqm")
SHAPING_WARNING = (
    "This server cannot shape complex scripts (e.g. Hindi, Arabic), so some letters may be "
    "misplaced. Install libraqm on the server to fix this."
)
SHADOW_ALPHA = 110


def needs_shaping(text: str) -> bool:
    return any(lo <= ord(ch) <= hi for ch in text for lo, hi in _COMPLEX_RANGES)


# ── Glyph coverage & fallback ───────────────────────────────────────
@lru_cache(maxsize=256)
def _codepoints(path: str) -> frozenset:
    try:
        font = TTFont(path, lazy=True)
        cmap = font.getBestCmap() or {}
        font.close()
        return frozenset(cmap)
    except Exception:  # unreadable font file: assume no coverage
        logger.exception("Could not read cmap for font %s", path)
        return frozenset()


def _covers(family: str, text: str, bold: bool = False, italic: bool = False) -> bool:
    points = _codepoints(resolve_face(family, bold, italic)[0])
    return all(ord(ch) in points or ch.isspace() for ch in text)


def resolve_font(family: str, text: str, bold: bool = False, italic: bool = False) -> tuple[str, bool]:
    """Return (family_to_use, fully_supported)."""
    if _covers(family, text, bold, italic):
        return family, True
    for fallback in FALLBACK_FONTS:
        if fallback != family and _covers(fallback, text, bold, italic):
            return fallback, True
    return family, False


def _hex_to_rgb(color: str) -> tuple[int, int, int]:
    color = color.lstrip("#")
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)


# ── Text layout ─────────────────────────────────────────────────────
def _clusters(text: str) -> list[str]:
    """Split into characters, keeping combining marks with their base."""
    out: list[str] = []
    for ch in text:
        if out and unicodedata.combining(ch):
            out[-1] += ch
        else:
            out.append(ch)
    return out


def _text_width(draw, text: str, font, spacing: int, stroke: int) -> float:
    gaps = max(0, len(_clusters(text)) - 1) if spacing else 0
    return draw.textlength(text, font=font) + spacing * gaps + 2 * stroke


def _runs(draw, text: str, font, field: dict, spacing: int, stroke: int):
    """Return [((x, y), chunk, anchor)] that draw *text* inside the field box."""
    x, w = field["x"], field["width"]
    cy = field["y"] + field["height"] / 2
    align = field["align"]
    if not spacing:
        if align == "left":
            return [((x + stroke, cy), text, "lm")]
        if align == "right":
            return [((x + w - stroke, cy), text, "rm")]
        return [((x + w / 2, cy), text, "mm")]

    clusters = _clusters(text)
    total = draw.textlength(text, font=font) + spacing * (len(clusters) - 1)
    if align == "left":
        start = x + stroke
    elif align == "right":
        start = x + w - stroke - total
    else:
        start = x + (w - total) / 2
    runs, prefix = [], ""
    for i, chunk in enumerate(clusters):
        runs.append(((start + draw.textlength(prefix, font=font) + spacing * i, cy), chunk, "lm"))
        prefix += chunk
    return runs


def _fit_size(draw, text, family, size, field, spacing, stroke, bold, italic) -> int:
    """Largest size <= *size* whose rendered width fits the box."""
    while size > 8:
        font = load_font(family, size, bold, italic)
        if _text_width(draw, text, font, spacing, stroke) <= field["width"]:
            return size
        size = max(8, int(size * 0.92))
    return 8


def _draw_shadow(img: Image.Image, draw, runs, font, size: int, stroke: int) -> None:
    """Soft drop shadow, composited only over the text's bounding box."""
    offset = max(1, round(size * 0.05))
    blur = max(1, round(size * 0.06))
    boxes = [draw.textbbox(p, chunk, font=font, anchor=a, stroke_width=stroke) for p, chunk, a in runs]
    pad = offset + blur * 3
    left = max(0, int(min(b[0] for b in boxes)) - pad)
    top = max(0, int(min(b[1] for b in boxes)) - pad)
    right = min(img.width, int(max(b[2] for b in boxes)) + pad)
    bottom = min(img.height, int(max(b[3] for b in boxes)) + pad)
    if right <= left or bottom <= top:
        return
    layer = Image.new("L", (right - left, bottom - top), 0)
    ld = ImageDraw.Draw(layer)
    for (px, py), chunk, anchor in runs:
        ld.text((px - left + offset, py - top + offset), chunk, fill=SHADOW_ALPHA, font=font,
                anchor=anchor, stroke_width=stroke, stroke_fill=SHADOW_ALPHA)
    layer = layer.filter(ImageFilter.GaussianBlur(blur))
    img.paste((0, 0, 0), (left, top, right, bottom), mask=layer)


def _draw_field(img: Image.Image, draw, field: dict, text: str, warnings: list) -> None:
    if not text:
        return
    if field.get("uppercase"):
        text = text.upper()
    bold, italic = bool(field.get("bold")), bool(field.get("italic"))
    family, supported = resolve_font(field["font"], text, bold, italic)
    if not supported:
        warnings.append(f"Some characters in “{text}” are not supported by the selected font.")
    complex_script = needs_shaping(text)
    if complex_script and not HAS_RAQM:
        warnings.append(SHAPING_WARNING)
    # Per-character spacing would break shaped scripts apart.
    spacing = 0 if complex_script else int(field.get("spacing", 0) or 0)
    stroke = int(field.get("outline", 0) or 0)

    size = field["size"]
    if field.get("fit", True):
        size = _fit_size(draw, text, family, size, field, spacing, stroke, bold, italic)
    font = load_font(family, size, bold, italic)
    runs = _runs(draw, text, font, field, spacing, stroke)

    if field.get("shadow"):
        _draw_shadow(img, draw, runs, font, size, stroke)
    fill = _hex_to_rgb(field["color"])
    stroke_fill = _hex_to_rgb(field.get("outline_color") or "#ffffff")
    for point, chunk, anchor in runs:
        draw.text(point, chunk, fill=fill, font=font, anchor=anchor,
                  stroke_width=stroke, stroke_fill=stroke_fill)


def _qr_image(data: str, size: int) -> Image.Image:
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=2, box_size=10)
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    return img.resize((size, size), Image.NEAREST)


def render_certificate(
    template: Image.Image,
    layout: dict,
    values: list[str],
    verify_url: str,
    verification_code: str,
) -> tuple[Image.Image, list[str]]:
    """
    Render one certificate onto a copy of *template*.

    Returns (image, warnings).  The caller owns and must close the image.
    """
    warnings: list[str] = []
    img = template.copy()
    draw = ImageDraw.Draw(img)

    for field, text in zip(layout["fields"], values, strict=False):
        _draw_field(img, draw, field, text, warnings)

    qr = layout.get("qr") or {}
    if qr.get("enabled"):
        qr_img = _qr_image(verify_url, qr["size"])
        img.paste(qr_img, (qr["x"], qr["y"]))
        qr_img.close()

    code = layout.get("code") or {}
    if code.get("enabled"):
        draw.text(
            (code["x"], code["y"]),
            f"Certificate ID: {verification_code}",
            fill=_hex_to_rgb(code.get("color", "#646464")),
            font=load_font(DEFAULT_FONT, code["size"]),
        )
    return img, warnings


def save_certificate(img: Image.Image, png_path: str, pdf_path: str | None, resolution: int = 150) -> None:
    """Always save a PNG (used for web display); optionally a PDF twin."""
    img.save(png_path, "PNG")
    if pdf_path:
        img.save(pdf_path, "PDF", resolution=float(resolution))


def default_layout(img_w: int, img_h: int) -> dict:
    """Sensible starting layout for a fresh batch."""
    size = max(16, img_h // 14)
    height = int(size * 1.6)
    width = int(img_w * 0.6)
    code_size = max(10, img_h // 60)
    qr_size = max(60, img_h // 7)
    return {
        "fields": [{
            "column": 0, "x": (img_w - width) // 2, "y": int(img_h * 0.45) - height // 2,
            "width": width, "height": height, "font": DEFAULT_FONT, "size": size,
            "color": "#111827", "align": "center", "fit": True,
            "bold": False, "italic": False, "uppercase": False, "spacing": 0,
            "outline": 0, "outline_color": "#ffffff", "shadow": False,
        }],
        "qr": {"enabled": False, "size": qr_size, "x": img_w - qr_size - 30, "y": img_h - qr_size - 30},
        "code": {"enabled": True, "x": 20, "y": max(0, img_h - code_size - 20),
                 "size": code_size, "color": "#646464"},
        "email_column": None,
        "output_format": "png",
    }


# ── Font picker previews ────────────────────────────────────────────
PREVIEW_SIZE = 34          # px font size for picker previews
PREVIEW_MAX = (560, 56)    # max preview image size (2x for crisp display)
PREVIEW_FALLBACK_SAMPLE = "नमस्ते"


@lru_cache(maxsize=128)
def font_preview_png(family: str) -> bytes:
    """
    A small transparent PNG of the font's name written in that font, for the
    editor's font picker.  Fonts without Latin letters (e.g. Devanagari-only)
    show a native sample followed by the name in the default font.
    """
    import io

    canvas = Image.new("LA", (1400, 160), (0, 0))
    draw = ImageDraw.Draw(canvas)
    ink = (17, 255)
    font = load_font(family, PREVIEW_SIZE)
    if _covers(family, family):
        # Fonts that also write Hindi show a Hindi sample so it is obvious.
        text = f"{PREVIEW_FALLBACK_SAMPLE}  {family}" if _covers(family, PREVIEW_FALLBACK_SAMPLE) else family
        draw.text((20, 80), text, font=font, fill=ink, anchor="lm")
    else:
        sample = PREVIEW_FALLBACK_SAMPLE if _covers(family, PREVIEW_FALLBACK_SAMPLE) else "Aa"
        draw.text((20, 80), sample, font=font, fill=ink, anchor="lm")
        x = 20 + draw.textlength(sample, font=font) + 16
        draw.text((x, 80), family, font=load_font(DEFAULT_FONT, int(PREVIEW_SIZE * 0.6)),
                  fill=(100, 255), anchor="lm")

    box = canvas.getchannel("A").getbbox() or (0, 0, 1, 1)
    pad = 4
    img = canvas.crop((max(0, box[0] - pad), max(0, box[1] - pad),
                       min(canvas.width, box[2] + pad), min(canvas.height, box[3] + pad)))
    img.thumbnail(PREVIEW_MAX, Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
