"""
services/layout.py — Certificate layout validation & record building
=====================================================================
The editor sends a JSON layout; it is untrusted input.  `validate_layout`
checks every value and returns a normalised copy that the renderer
can rely on.  Coordinates are in template-image pixels.

Layout schema (after normalisation):
{
  "fields": [            # 1..MAX_FIELDS; fields[0] is the recipient name
    {"column": 0, "x": 100, "y": 200, "width": 800, "height": 80,
     "font": "Inter", "size": 48, "color": "#1f2937",
     "align": "center", "fit": true,
     "bold": false, "italic": false, "uppercase": false,
     "spacing": 0,                      # extra px between letters
     "outline": 0, "outline_color": "#ffffff",   # stroke width in px
     "shadow": false}
  ],
  "qr":   {"enabled": true, "x": 40, "y": 600, "size": 160},
  "code": {"enabled": true, "x": 20, "y": 700, "size": 14, "color": "#646464"},
  "email_column": 2 | null,
  "output_format": "png" | "pdf"
}
"""

import re

from app.utils.fonts import ALLOWED_FONTS, DEFAULT_FONT, capabilities

HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ALIGNMENTS = ("left", "center", "right")
MAX_FIELD_VALUE = 200


class LayoutError(ValueError):
    pass


def _int(value, name: str, lo: int, hi: int) -> int:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        raise LayoutError(f"{name} must be a number.") from None
    if number < lo or number > hi:
        raise LayoutError(f"{name} must be between {lo} and {hi}.")
    return number


def _color(value, name: str) -> str:
    if not isinstance(value, str) or not HEX_COLOR.match(value):
        raise LayoutError(f"{name} must be a hex colour like #1a2b3c.")
    return value.lower()


def validate_layout(raw, column_count: int, img_w: int, img_h: int, max_fields: int) -> dict:
    if not isinstance(raw, dict):
        raise LayoutError("Layout is missing or malformed.")
    fields_raw = raw.get("fields")
    if not isinstance(fields_raw, list) or not fields_raw:
        raise LayoutError("Add at least one text field.")
    if len(fields_raw) > max_fields:
        raise LayoutError(f"At most {max_fields} text fields are allowed.")

    fields = []
    for i, f in enumerate(fields_raw, start=1):
        if not isinstance(f, dict):
            raise LayoutError(f"Field {i} is malformed.")
        label = f"Field {i}"
        width = _int(f.get("width"), f"{label} width", 10, img_w)
        height = _int(f.get("height"), f"{label} height", 10, img_h)
        font = f.get("font") if f.get("font") in ALLOWED_FONTS else DEFAULT_FONT
        align = f.get("align") if f.get("align") in ALIGNMENTS else "center"
        caps = capabilities(font)
        outline_color = f.get("outline_color") or "#ffffff"
        fields.append({
            "column": _int(f.get("column"), f"{label} column", 0, max(0, column_count - 1)),
            "x": _int(f.get("x"), f"{label} X", 0, max(0, img_w - width)),
            "y": _int(f.get("y"), f"{label} Y", 0, max(0, img_h - height)),
            "width": width,
            "height": height,
            "font": font,
            "size": _int(f.get("size"), f"{label} font size", 8, 400),
            "color": _color(f.get("color"), f"{label} colour"),
            "align": align,
            "fit": bool(f.get("fit", True)),
            # Styles the font has no real face for are dropped, never faked.
            "bold": bool(f.get("bold")) and caps["bold"],
            "italic": bool(f.get("italic")) and caps["italic"],
            "uppercase": bool(f.get("uppercase")),
            "spacing": _int(f.get("spacing", 0) or 0, f"{label} letter spacing", 0, 200),
            "outline": _int(f.get("outline", 0) or 0, f"{label} outline", 0, 30),
            "outline_color": _color(outline_color, f"{label} outline colour"),
            "shadow": bool(f.get("shadow")),
        })

    qr_raw = raw.get("qr") or {}
    qr = {"enabled": bool(qr_raw.get("enabled"))}
    if qr["enabled"]:
        size = _int(qr_raw.get("size"), "QR size", 40, min(img_w, img_h))
        qr.update(
            size=size,
            x=_int(qr_raw.get("x"), "QR X", 0, img_w - size),
            y=_int(qr_raw.get("y"), "QR Y", 0, img_h - size),
        )

    code_raw = raw.get("code") or {}
    code = {"enabled": bool(code_raw.get("enabled"))}
    if code["enabled"]:
        code.update(
            x=_int(code_raw.get("x"), "Code X", 0, img_w),
            y=_int(code_raw.get("y"), "Code Y", 0, img_h),
            size=_int(code_raw.get("size"), "Code size", 8, 100),
            color=_color(code_raw.get("color", "#646464"), "Code colour"),
        )

    email_column = raw.get("email_column")
    if email_column in ("", None):
        email_column = None
    else:
        email_column = _int(email_column, "Email column", 0, max(0, column_count - 1))

    output_format = raw.get("output_format", "png")
    if output_format not in ("png", "pdf"):
        output_format = "png"

    return {
        "fields": fields,
        "qr": qr,
        "code": code,
        "email_column": email_column,
        "output_format": output_format,
    }


def _cell(row: list, index: int | None) -> str:
    if index is None or index >= len(row):
        return ""
    return (row[index] or "").strip()


def build_records(rows: list[list[str]], layout: dict, max_name_len: int):
    """
    Turn data rows into certificate records.

    Returns (records, warnings) where each record is
    {"row_index", "values", "name", "email"}.
    """
    records = []
    skipped_empty = skipped_long = bad_email = 0
    email_col = layout.get("email_column")

    for row_index, row in enumerate(rows):
        values = [_cell(row, f["column"])[:MAX_FIELD_VALUE] for f in layout["fields"]]
        name = values[0]
        if not name:
            skipped_empty += 1
            continue
        if len(name) > max_name_len:
            skipped_long += 1
            continue
        email = None
        if email_col is not None:
            raw_email = _cell(row, email_col).lower()
            if raw_email:
                if EMAIL_RE.match(raw_email) and len(raw_email) <= 254:
                    email = raw_email
                else:
                    bad_email += 1
        records.append({"row_index": row_index, "values": values, "name": name, "email": email})

    warnings = []
    if skipped_empty:
        warnings.append(f"{skipped_empty} row(s) skipped because the name was empty.")
    if skipped_long:
        warnings.append(f"{skipped_long} row(s) skipped because the name exceeds {max_name_len} characters.")
    if bad_email:
        warnings.append(f"{bad_email} row(s) have an invalid email address and will not be emailed.")
    return records, warnings
