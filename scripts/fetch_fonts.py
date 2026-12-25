"""
scripts/fetch_fonts.py — download certificate fonts from the Google Fonts repo
================================================================================
Downloads the families listed in FAMILIES from github.com/google/fonts (all
SIL Open Font License / Apache licensed) into app/static/fonts/ and writes
app/static/fonts/fonts.json, the manifest the app reads at runtime.

    python scripts/fetch_fonts.py            # fetch missing families
    python scripts/fetch_fonts.py --force    # re-download everything

Variable fonts (one file covering every weight) are preferred; for static
families only the Regular / Bold / Italic / BoldItalic files are fetched.
To add a family: append (display name, repo directory, category) below and rerun.
"""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from fontTools.ttLib import TTFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONT_DIR = os.path.join(ROOT, "app", "static", "fonts")
MANIFEST = os.path.join(FONT_DIR, "fonts.json")
API = "https://api.github.com/repos/google/fonts/contents/{}"
RAW = "https://raw.githubusercontent.com/google/fonts/main/{}"

FAMILIES = [
    # ── Sans serif ──────────────────────────────────────────────────
    ("Inter", "ofl/inter", "Sans serif"),
    ("Roboto", "ofl/roboto", "Sans serif"),
    ("Open Sans", "ofl/opensans", "Sans serif"),
    ("Lato", "ofl/lato", "Sans serif"),
    ("Montserrat", "ofl/montserrat", "Sans serif"),
    ("Poppins", "ofl/poppins", "Sans serif"),
    ("Raleway", "ofl/raleway", "Sans serif"),
    ("Nunito", "ofl/nunito", "Sans serif"),
    ("Work Sans", "ofl/worksans", "Sans serif"),
    ("Josefin Sans", "ofl/josefinsans", "Sans serif"),
    ("Quicksand", "ofl/quicksand", "Sans serif"),
    ("Manrope", "ofl/manrope", "Sans serif"),
    ("Source Sans 3", "ofl/sourcesans3", "Sans serif"),
    ("Rubik", "ofl/rubik", "Sans serif"),
    ("Oswald", "ofl/oswald", "Sans serif"),
    ("Bebas Neue", "ofl/bebasneue", "Sans serif"),
    # ── Serif ───────────────────────────────────────────────────────
    ("Playfair Display", "ofl/playfairdisplay", "Serif"),
    ("Lora", "ofl/lora", "Serif"),
    ("Merriweather", "ofl/merriweather", "Serif"),
    ("EB Garamond", "ofl/ebgaramond", "Serif"),
    ("Cormorant Garamond", "ofl/cormorantgaramond", "Serif"),
    ("Libre Baskerville", "ofl/librebaskerville", "Serif"),
    ("Crimson Text", "ofl/crimsontext", "Serif"),
    ("Spectral", "ofl/spectral", "Serif"),
    ("Bodoni Moda", "ofl/bodonimoda", "Serif"),
    ("Old Standard TT", "ofl/oldstandardtt", "Serif"),
    ("Noto Serif", "ofl/notoserif", "Serif"),
    # ── Formal / display serif ──────────────────────────────────────
    ("Cinzel", "ofl/cinzel", "Formal & display"),
    ("Cinzel Decorative", "ofl/cinzeldecorative", "Formal & display"),
    ("Marcellus", "ofl/marcellus", "Formal & display"),
    ("Prata", "ofl/prata", "Formal & display"),
    ("DM Serif Display", "ofl/dmserifdisplay", "Formal & display"),
    ("Abril Fatface", "ofl/abrilfatface", "Formal & display"),
    ("UnifrakturMaguntia", "ofl/unifrakturmaguntia", "Formal & display"),
    ("Righteous", "ofl/righteous", "Formal & display"),
    # ── Script & handwriting ────────────────────────────────────────
    ("Great Vibes", "ofl/greatvibes", "Script"),
    ("Dancing Script", "ofl/dancingscript", "Script"),
    ("Pinyon Script", "ofl/pinyonscript", "Script"),
    ("Alex Brush", "ofl/alexbrush", "Script"),
    ("Allura", "ofl/allura", "Script"),
    ("Parisienne", "ofl/parisienne", "Script"),
    ("Tangerine", "ofl/tangerine", "Script"),
    ("Sacramento", "ofl/sacramento", "Script"),
    ("Satisfy", "apache/satisfy", "Script"),
    ("Pacifico", "ofl/pacifico", "Script"),
    ("Kaushan Script", "ofl/kaushanscript", "Script"),
    ("Italianno", "ofl/italianno", "Script"),
    ("Petit Formal Script", "ofl/petitformalscript", "Script"),
    ("Mrs Saint Delafield", "ofl/mrssaintdelafield", "Script"),
    ("Monsieur La Doulaise", "ofl/monsieurladoulaise", "Script"),
    ("Rouge Script", "ofl/rougescript", "Script"),
    ("Herr Von Muellerhoff", "ofl/herrvonmuellerhoff", "Script"),
    # ── Multilingual (also used as automatic fallbacks) ─────────────
    ("Noto Sans", "ofl/notosans", "Multilingual"),
    ("Noto Sans Devanagari", "ofl/notosansdevanagari", "Multilingual"),
    ("Noto Serif Devanagari", "ofl/notoserifdevanagari", "Multilingual"),
    ("Tiro Devanagari Hindi", "ofl/tirodevanagarihindi", "Multilingual"),
]

STATIC_STYLES = {"Regular": (400, "normal"), "Bold": (700, "normal"),
                 "Italic": (400, "italic"), "BoldItalic": (700, "italic")}


def _get(url: str) -> bytes:
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "certissuer-font-fetch"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read()
        except Exception:
            if attempt == 2:
                raise
            time.sleep(2)
    raise RuntimeError(url)


def _exists(url: str) -> bool:
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "certissuer-font-fetch"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status == 200
    except Exception:
        return False


def _guess_listing(name: str, repo_dir: str) -> list[dict]:
    """Fallback when the GitHub API is rate limited: probe the usual file names."""
    base = name.replace(" ", "")
    candidates = []
    for axes in ("wght", "wdth,wght", "opsz,wght"):
        candidates += [f"{base}[{axes}].ttf", f"{base}-Italic[{axes}].ttf"]
    candidates += [f"{base}-{style}.ttf" for style in STATIC_STYLES]
    found = [c for c in candidates if _exists(RAW.format(f"{repo_dir}/{urllib.parse.quote(c)}"))]
    if any("[" in c for c in found):
        found = [c for c in found if "[" in c]
    return [{"type": "file", "name": c} for c in found]


def _local_name(name: str) -> str:
    """Inter[opsz,wght].ttf -> Inter-VF_opsz_wght.ttf (no brackets in URLs)."""
    return re.sub(r"\[([^\]]+)\]", lambda m: "-VF_" + m.group(1).replace(",", "_"), name)


def _faces_for(listing: list[dict]) -> list[tuple[str, str]]:
    """Return [(repo file name, style)] to download for one family."""
    ttfs = [f["name"] for f in listing if f["type"] == "file" and f["name"].endswith(".ttf")]
    variable = [n for n in ttfs if "[" in n]
    if variable:
        return [(n, "italic" if "Italic" in n else "normal") for n in variable]
    chosen = []
    for n in ttfs:
        suffix = n.rsplit("-", 1)[-1][:-4] if "-" in n else ""
        if suffix in STATIC_STYLES:
            chosen.append((n, STATIC_STYLES[suffix][1]))
    if not chosen and ttfs:  # single-file family with an unusual name
        chosen = [(ttfs[0], "normal")]
    return chosen


def _describe(path: str, style: str) -> dict:
    font = TTFont(path, lazy=True)
    face = {"file": os.path.basename(path), "style": style}
    if "fvar" in font:
        axes = {a.axisTag: (a.minValue, a.maxValue) for a in font["fvar"].axes}
        lo, hi = axes.get("wght", (400, 400))
        face.update(variable=True, weight=[int(lo), int(hi)])
    else:
        w = int(font["OS/2"].usWeightClass)
        face.update(variable=False, weight=[w, w])
    font.close()
    return face


def main(force: bool = False) -> None:
    os.makedirs(FONT_DIR, exist_ok=True)
    manifest = {}
    if os.path.exists(MANIFEST) and not force:
        with open(MANIFEST, encoding="utf-8") as fh:
            manifest = {f["name"]: f for f in json.load(fh)["families"]}

    failed = []
    for name, repo_dir, category in FAMILIES:
        if name in manifest and all(os.path.exists(os.path.join(FONT_DIR, f["file"])) for f in manifest[name]["faces"]):
            manifest[name]["category"] = category
            continue
        try:
            try:
                listing = json.loads(_get(API.format(repo_dir)))
            except urllib.error.HTTPError as exc:
                if exc.code != 403:
                    raise
                listing = _guess_listing(name, repo_dir)
            faces = []
            for repo_name, style in _faces_for(listing):
                local = _local_name(repo_name)
                dest = os.path.join(FONT_DIR, local)
                if force or not os.path.exists(dest):
                    data = _get(RAW.format(f"{repo_dir}/{urllib.parse.quote(repo_name)}"))
                    with open(dest, "wb") as fh:
                        fh.write(data)
                faces.append(_describe(dest, style))
            if not faces:
                raise RuntimeError("no .ttf files found")
            manifest[name] = {"name": name, "category": category, "source": f"google/fonts/{repo_dir}",
                              "faces": faces}
            print(f"ok   {name}: {', '.join(f['file'] for f in faces)}")
        except Exception as exc:  # keep going; report at the end
            failed.append(f"{name} ({exc})")
            print(f"FAIL {name}: {exc}")

    order = {n: i for i, (n, _, _) in enumerate(FAMILIES)}
    families = sorted((f for f in manifest.values() if f["name"] in order), key=lambda f: order[f["name"]])
    with open(MANIFEST, "w", encoding="utf-8") as fh:
        json.dump({"families": families}, fh, indent=1, ensure_ascii=False)
    print(f"\n{len(families)} families in {MANIFEST}")
    if failed:
        print("Failed:", "; ".join(failed))
        sys.exit(1)


if __name__ == "__main__":
    main(force="--force" in sys.argv)
