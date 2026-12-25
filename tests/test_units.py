import io
import os

import pytest
from PIL import Image

from app.routes.certificates import _csv_safe, safe_download_name
from app.services import storage
from app.services.layout import validate_layout, build_records, LayoutError
from app.utils.image_helpers import (
    render_certificate, resolve_font, default_layout, HAS_RAQM, SHAPING_WARNING,
)
from tests.conftest import simple_layout


def test_safe_join_blocks_traversal(tmp_path):
    base = tmp_path / "storage"
    base.mkdir()
    (tmp_path / "storage2").mkdir()
    assert storage.safe_join(str(base), "a", "b.png").startswith(str(base))
    for bad in ("../storage2/x", "..", "a/../../etc/passwd", str(tmp_path / "storage2")):
        with pytest.raises(storage.UnsafePathError):
            storage.safe_join(str(base), bad)


def test_layout_validation():
    layout = validate_layout(simple_layout(), 3, 800, 600, 8)
    assert layout["fields"][0]["color"] == "#112233"
    assert layout["qr"]["size"] == 120

    with pytest.raises(LayoutError):
        validate_layout({"fields": []}, 3, 800, 600, 8)
    bad = simple_layout()
    bad["fields"][0]["column"] = 7
    with pytest.raises(LayoutError):
        validate_layout(bad, 3, 800, 600, 8)
    bad = simple_layout()
    bad["fields"][0]["color"] = "red; background:url(x)"
    with pytest.raises(LayoutError):
        validate_layout(bad, 3, 800, 600, 8)
    with pytest.raises(LayoutError):
        validate_layout(simple_layout(fields=[simple_layout()["fields"][0]] * 9), 3, 800, 600, 8)
    # Unknown fonts fall back instead of loading arbitrary files.
    sneaky = simple_layout()
    sneaky["fields"][0]["font"] = "../../etc/passwd"
    assert validate_layout(sneaky, 3, 800, 600, 8)["fields"][0]["font"] == "Inter"


def test_build_records_skips_and_warns():
    layout = validate_layout(simple_layout(), 3, 800, 600, 8)
    rows = [["Ada", "X", "ada@example.com"], ["", "Y", ""], ["Bob", "Z", "not-an-email"], ["C" * 500, "", ""]]
    records, warnings = build_records(rows, layout, 120)
    assert [r["name"] for r in records] == ["Ada", "Bob"]
    assert records[1]["email"] is None
    assert len(warnings) == 3


def test_render_fit_and_fallback_font():
    template = Image.new("RGB", (800, 600), "white")
    layout = validate_layout(simple_layout(), 3, 800, 600, 8)
    img, warnings = render_certificate(template, layout, ["अदिति शर्मा", "Course"], "http://x/c/1", "code")
    # Devanagari is covered by the Noto fallback (no missing-glyph warning);
    # a shaping warning appears only where Pillow lacks libraqm.
    assert not [w for w in warnings if "not supported" in w]
    assert (SHAPING_WARNING in warnings) == (not HAS_RAQM)
    assert resolve_font("Great Vibes", "अदिति") == ("Noto Sans", True) or \
        resolve_font("Great Vibes", "अदिति") == ("Noto Sans Devanagari", True)
    img.close()

    img, warnings = render_certificate(template, layout, ["😀 emoji", ""], "http://x/c/1", "code")
    assert warnings  # unsupported glyphs are reported
    img.close()


def test_default_layout_is_valid():
    for w, h in ((200, 200), (3508, 2480), (800, 1131)):
        validate_layout(default_layout(w, h), 1, w, h, 8)


def test_csv_safe_and_download_names():
    assert _csv_safe("=cmd") == "'=cmd" and _csv_safe("Ada") == "Ada"
    risky = safe_download_name('../../evil"\r\n.png', "png")
    assert not any(ch in risky for ch in '/\\"\r\n') and not risky.startswith(".")
    assert safe_download_name("", "pdf") == "certificate.pdf"
    assert safe_download_name("Zoë Ångström", "png") == "Zoë Ångström.png"
    assert safe_download_name("अदिति शर्मा", "pdf") == "अदिति शर्मा.pdf"  # combining marks kept


def test_security_headers(client):
    resp = client.get("/login")
    csp = resp.headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert resp.headers["X-Content-Type-Options"] == "nosniff"


def test_healthz(client):
    data = client.get("/healthz").get_json()
    assert data["status"] == "ok" and data["database"] is True


def test_production_config_refuses_weak_secret(monkeypatch):
    from app.config import ProductionConfig
    monkeypatch.setenv("SECRET_KEY", "CHANGE-ME-IN-PRODUCTION")
    monkeypatch.setenv("DATABASE_URL", "postgresql://x")
    with pytest.raises(RuntimeError):
        ProductionConfig.validate()
    monkeypatch.setenv("SECRET_KEY", os.urandom(32).hex())
    ProductionConfig.validate()


# ── Fonts & text styles ─────────────────────────────────────────────
def test_font_registry_and_capabilities():
    from app.utils.fonts import FAMILIES, capabilities, resolve_face
    assert len(FAMILIES) >= 50
    for name in FAMILIES:
        path, _ = resolve_face(name)
        assert os.path.isfile(path), name
    assert capabilities("Inter") == {"bold": True, "italic": True}
    assert capabilities("Great Vibes") == {"bold": False, "italic": False}
    # Variable font: bold resolves to the same file with weight 700.
    assert resolve_face("Inter", bold=True)[1] == 700
    assert "Italic" in resolve_face("Inter", italic=True)[0]
    # Static family: bold resolves to its own file.
    assert resolve_face("Poppins", bold=True)[0].endswith("Poppins-Bold.ttf")


def test_style_validation_drops_unavailable_faces():
    styled = simple_layout()
    styled["fields"][0].update(font="Great Vibes", bold=True, italic=True, uppercase=True,
                               spacing=12, outline=3, outline_color="#FDE68A", shadow=True)
    field = validate_layout(styled, 3, 800, 600, 8)["fields"][0]
    assert field["bold"] is False and field["italic"] is False  # never faked
    assert field["uppercase"] and field["shadow"] and field["spacing"] == 12
    assert field["outline"] == 3 and field["outline_color"] == "#fde68a"

    bad = simple_layout()
    bad["fields"][0]["outline"] = 99
    with pytest.raises(LayoutError):
        validate_layout(bad, 3, 800, 600, 8)


def test_every_font_and_style_renders():
    from app.utils.fonts import FAMILIES
    template = Image.new("RGB", (800, 600), "white")
    for name in FAMILIES:
        layout = simple_layout()
        layout["fields"][0].update(font=name, bold=True, italic=True, uppercase=True,
                                   spacing=4, outline=2, outline_color="#ffcc00", shadow=True)
        layout = validate_layout(layout, 3, 800, 600, 8)
        img, warnings = render_certificate(template, layout, ["Ada Lovelace", "Course"], "u", "c")
        assert img.getbbox() is not None, name
        img.close()


def test_fonts_css_route(client):
    resp = client.get("/fonts.css")
    assert resp.status_code == 200 and resp.mimetype == "text/css"
    css = resp.data.decode()
    assert 'font-family: "Cinzel"' in css and "font-weight: 400 900" in css and "font-style: italic" in css


def test_font_preview_route(client):
    resp = client.get("/fonts/preview/Great Vibes.png")
    assert resp.status_code == 200 and resp.mimetype == "image/png"
    img = Image.open(io.BytesIO(resp.data))
    assert img.height <= 56 and img.width > 20
    assert client.get("/fonts/preview/Comic Sans.png").status_code == 404
    assert client.get("/fonts/preview/../../app/config.py.png").status_code == 404
