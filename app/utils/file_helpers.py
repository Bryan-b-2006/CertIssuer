"""
utils/file_helpers.py — Upload validation
==========================================
Rules:
1. Never use a user-supplied filename on disk.
2. Check extension AND content (magic bytes / real parsing).
3. Enforce byte, pixel and decompressed-size limits before heavy work.
"""

import io
import os
import zipfile
import logging

from PIL import Image, UnidentifiedImageError
from werkzeug.utils import secure_filename

logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = {"png", "jpg", "jpeg"}
DATA_EXTENSIONS = {"xlsx", "csv"}
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
ZIP_MAGIC = b"PK\x03\x04"


class UploadError(ValueError):
    """User-facing validation error."""


def extension(filename: str) -> str:
    return filename.rsplit(".", 1)[1].lower() if filename and "." in filename else ""


def display_filename(filename: str) -> str:
    """Sanitised original filename, only ever used for display."""
    return (secure_filename(filename) or "template")[:255]


def load_template_image(data: bytes, max_pixels: int, min_side: int) -> Image.Image:
    """
    Validate template bytes and return an RGB image.

    Checks magic bytes, then reads only the header to enforce the
    pixel limit before decoding (decompression-bomb protection).
    """
    if not (data.startswith(PNG_MAGIC) or data.startswith(JPEG_MAGIC)):
        raise UploadError("Template must be a PNG or JPEG image.")
    try:
        with Image.open(io.BytesIO(data)) as probe:
            width, height = probe.size
            if width * height > max_pixels:
                raise UploadError(
                    f"Template is {width}×{height} pixels; the maximum is "
                    f"{max_pixels // 1_000_000} megapixels."
                )
            if width < min_side or height < min_side:
                raise UploadError(f"Template must be at least {min_side}×{min_side} pixels.")
            probe.verify()
        img = Image.open(io.BytesIO(data))
        img.load()
    except UploadError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
        logger.info("Rejected template image: %s", exc.__class__.__name__)
        raise UploadError("The template image is corrupt or unsupported.") from None

    # Flatten transparency onto white and drop metadata.
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        background = Image.new("RGB", img.size, (255, 255, 255))
        background.paste(img, mask=img.split()[-1])
        return background
    return img.convert("RGB")


def validate_xlsx(path: str, max_uncompressed: int) -> None:
    """Confirm the file is a real .xlsx and not a zip bomb."""
    with open(path, "rb") as fh:
        if fh.read(4) != ZIP_MAGIC:
            raise UploadError("The spreadsheet is not a valid .xlsx file.")
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            if "[Content_Types].xml" not in names or "xl/workbook.xml" not in names:
                raise UploadError("The spreadsheet is not a valid .xlsx file.")
            total = sum(info.file_size for info in zf.infolist())
            if total > max_uncompressed:
                raise UploadError("The spreadsheet is too large once decompressed.")
    except zipfile.BadZipFile:
        raise UploadError("The spreadsheet is corrupt.") from None


def write_bytes(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
