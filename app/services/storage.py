"""
services/storage.py — Safe local file storage
==============================================
Every filesystem path built from database values goes through
`safe_join`, which resolves the result and confirms it is still
inside the storage root.  This replaces the earlier
`path.startswith(base)` checks, which wrongly accepted sibling
directories such as `storage2/`.

This module is the one place to change if files move to S3.
"""

import os
import shutil
import logging

from flask import current_app

logger = logging.getLogger(__name__)


class UnsafePathError(ValueError):
    """Raised when a path would escape its base directory."""


def safe_join(base: str, *parts: str) -> str:
    base_real = os.path.realpath(base)
    target = os.path.realpath(os.path.join(base_real, *[str(p) for p in parts]))
    try:
        common = os.path.commonpath([base_real, target])
    except ValueError:  # different drives on Windows
        raise UnsafePathError(target) from None
    if common != base_real:
        logger.warning("Blocked path traversal attempt: %s", target)
        raise UnsafePathError(target)
    return target


def storage_root() -> str:
    root = os.path.realpath(current_app.config["STORAGE_DIR"])
    os.makedirs(root, exist_ok=True)
    return root


def upload_root() -> str:
    root = os.path.realpath(current_app.config["UPLOAD_DIR"])
    os.makedirs(root, exist_ok=True)
    return root


def abs_path(relative: str) -> str:
    """Absolute path for a path stored relative to STORAGE_DIR."""
    return safe_join(storage_root(), relative)


def rel_path(*parts: str) -> str:
    """Relative storage path, always with forward slashes."""
    return "/".join(str(p) for p in parts)


def batch_dir(user_id, batch_id, create: bool = False) -> str:
    path = safe_join(storage_root(), str(user_id), str(batch_id))
    if create:
        os.makedirs(path, exist_ok=True)
    return path


def user_dir(user_id) -> str:
    return safe_join(storage_root(), str(user_id))


def remove_file(relative: str | None) -> None:
    if not relative:
        return
    try:
        path = abs_path(relative)
        if os.path.isfile(path):
            os.remove(path)
    except (OSError, UnsafePathError) as exc:
        logger.error("Failed to remove file %s: %s", relative, exc)


def remove_tree(path: str) -> None:
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)


def dir_size_bytes(path: str) -> int:
    total = 0
    if not os.path.isdir(path):
        return 0
    for dirpath, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(dirpath, name))
            except OSError:
                pass
    return total
