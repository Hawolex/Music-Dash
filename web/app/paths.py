"""Path-traversal guard for every file the app touches.

Clients only ever send paths relative to the music root (the same relative
paths stored in tracks.path). `safe_path` resolves symlinks and `..` and
refuses anything that lands outside MUSIC_ROOT.
"""
import os
from pathlib import Path

from fastapi import HTTPException

from .config import MUSIC_ROOT


def safe_path(rel: str, *, want_dir: bool = False) -> Path:
    """Map a library-relative path to an absolute path under MUSIC_ROOT.

    Raises 400 for malformed input and 404 when the target is missing, is
    outside the root, or is not of the expected kind (file vs directory).
    """
    if not rel or "\x00" in rel or len(rel) > 4096:
        raise HTTPException(400, "Invalid path")
    if rel.startswith(("/", "\\")) or os.path.isabs(rel):
        raise HTTPException(400, "Path must be relative to the library")

    candidate = (MUSIC_ROOT / rel).resolve()
    try:
        candidate.relative_to(MUSIC_ROOT)
    except ValueError:
        # Escapes the root via ".." or a symlink: treat as non-existent.
        raise HTTPException(404, "Not found")

    if want_dir and not candidate.is_dir():
        raise HTTPException(404, "Not found")
    if not want_dir and not candidate.is_file():
        raise HTTPException(404, "Not found")
    return candidate
