"""
utils/fonts.py — Font registry
===============================
Reads app/static/fonts/fonts.json (written by scripts/fetch_fonts.py) and
answers three questions for the renderer, the editor and validation:

- Which families exist, and does each have a bold / italic face?
- Which file (and weight, for variable fonts) renders family + bold + italic?
- What @font-face CSS lets the browser editor show the same fonts?

Only family names from this registry are accepted from users, so a layout
can never make the server open an arbitrary file.
"""

import json
import os
from functools import lru_cache

from PIL import ImageFont

FONTS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "fonts")
MANIFEST = os.path.join(FONTS_DIR, "fonts.json")

REGULAR, BOLD = 400, 700
DEFAULT_FONT = "Inter"


def _load_manifest() -> dict[str, dict]:
    with open(MANIFEST, encoding="utf-8") as fh:
        families = json.load(fh)["families"]
    return {f["name"]: f for f in families if f.get("faces")}


FAMILIES: dict[str, dict] = _load_manifest()
ALLOWED_FONTS = frozenset(FAMILIES)


def _faces(family: str, style: str) -> list[dict]:
    return [f for f in FAMILIES[family]["faces"] if f["style"] == style]


def _covers_weight(face: dict, weight: int) -> bool:
    return face["weight"][0] <= weight <= face["weight"][1]


@lru_cache(maxsize=None)
def capabilities(family: str) -> dict:
    """{'bold': bool, 'italic': bool}: whether real faces exist (no faking)."""
    if family not in FAMILIES:
        return {"bold": False, "italic": False}
    normal, italic = _faces(family, "normal"), _faces(family, "italic")
    return {
        "bold": any(f["weight"][1] >= 600 for f in normal),
        "italic": bool(italic),
    }


def resolve_face(family: str, bold: bool = False, italic: bool = False) -> tuple[str, int | None]:
    """Return (absolute path, weight to set or None for static fonts)."""
    if family not in FAMILIES:
        family = DEFAULT_FONT
    caps = capabilities(family)
    style = "italic" if italic and caps["italic"] else "normal"
    want = BOLD if bold and caps["bold"] else REGULAR
    faces = _faces(family, style) or FAMILIES[family]["faces"]

    exact = [f for f in faces if _covers_weight(f, want)]
    if exact:
        face = exact[0]
    else:  # nearest weight
        face = min(faces, key=lambda f: min(abs(f["weight"][0] - want), abs(f["weight"][1] - want)))
    weight = min(max(want, face["weight"][0]), face["weight"][1]) if face.get("variable") else None
    return os.path.join(FONTS_DIR, face["file"]), weight


@lru_cache(maxsize=512)
def load_font(family: str, size: int, bold: bool = False, italic: bool = False) -> ImageFont.FreeTypeFont:
    path, weight = resolve_face(family, bold, italic)
    font = ImageFont.truetype(path, size)
    if weight is not None:
        try:
            axes = font.get_variation_axes()
            values = [
                weight if (a.get("name") or b"").lower() in (b"weight", "weight") else a["default"]
                for a in axes
            ]
            font.set_variation_by_axes(values)
        except (OSError, AttributeError):
            pass  # FreeType without variation support: default instance
    return font


def editor_fonts() -> list[dict]:
    """Font list for the editor, grouped by category in manifest order."""
    return [
        {"name": name, "category": fam.get("category", "Other"), **capabilities(name)}
        for name, fam in FAMILIES.items()
    ]


@lru_cache(maxsize=1)
def fonts_css(static_prefix: str = "/static/fonts/") -> str:
    """@font-face rules so the browser editor uses the exact same font files."""
    rules = ["/* Generated from fonts.json: self-hosted fonts, no third-party CDN. */"]
    for name, fam in FAMILIES.items():
        for face in fam["faces"]:
            lo, hi = face["weight"]
            weight = f"{lo} {hi}" if face.get("variable") and lo != hi else str(lo)
            rules.append(
                "@font-face {"
                f' font-family: "{name}"; src: url("{static_prefix}{face["file"]}") format("truetype");'
                f" font-weight: {weight}; font-style: {face['style']}; font-display: swap; }}"
            )
    return "\n".join(rules) + "\n"
