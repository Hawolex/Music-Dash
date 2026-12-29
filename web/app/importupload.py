"""Uploads for the Import page: a zip of an album (or single audio files)
sent from the browser lands in UPLOADS_ROOT, a folder of its own per upload,
and shows up as the "Uploads" source. From there the ordinary import moves
it into the library (like a CD rip) and removes the upload folder.

POST /api/import/upload?name=<file name>   body: the file (X-MD-Upload: 1)
"""

import logging
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from starlette.concurrency import run_in_threadpool

from .auth import require_admin
from .config import ALLOW_SORT, UPLOADS_ROOT, may_sort, refusal
from .importer import KEEP_SIDECARS
from .sorter import AUDIO, clean_name

log = logging.getLogger("musicweb.importupload")
router = APIRouter()

MAX_UPLOAD = 8 * 1024 ** 3          # one request
MAX_UNPACKED = 16 * 1024 ** 3       # a zip's content
KEEP = AUDIO | KEEP_SIDECARS | {".txt", ".nfo", ".m3u", ".m3u8"}


def uploads_enabled() -> bool:
    """The Uploads source exists when the folder is mounted and the library is writable."""
    return may_sort() and UPLOADS_ROOT.is_dir()


def _free_dir(stem: str) -> Path:
    """A new folder under UPLOADS_ROOT named after the upload ("Album", "Album (2)", ...)."""
    base = clean_name(stem) or "upload"
    for n in range(1, 1000):
        d = UPLOADS_ROOT / (base if n == 1 else f"{base} ({n})")
        if not d.exists():
            d.mkdir(parents=True)
            return d
    raise HTTPException(409, "Too many uploads with this name.")


def _safe_member(name: str) -> Path | None:
    """The relative path a zip member may be written to, or None to skip it."""
    parts = [p for p in re.split(r"[\\/]+", name) if p and p not in (".", "..")]
    if not parts or any(p.startswith("__MACOSX") or p.startswith(".") for p in parts):
        return None
    if Path(parts[-1]).suffix.lower() not in KEEP:
        return None
    return Path(*parts)


def unpack(zip_path: Path, dest: Path) -> tuple[int, int]:
    """Extract the audio and sidecar files of a zip into dest; (kept, skipped)."""
    kept = skipped = 0
    total = 0
    with zipfile.ZipFile(zip_path) as z:
        members = [(info, _safe_member(info.filename)) for info in z.infolist() if not info.is_dir()]
        # A zip of one folder ("Album/01.mp3", ...): drop that folder, dest is named after it already.
        tops = {rel.parts[0] for _, rel in members if rel is not None and len(rel.parts) > 1}
        strip = len(tops) == 1 and all(rel is None or len(rel.parts) > 1 for _, rel in members)
        for info, rel in members:
            if rel is None:
                skipped += 1
                continue
            if strip:
                rel = Path(*rel.parts[1:])
            total += info.file_size
            if total > MAX_UNPACKED:
                raise HTTPException(413, "The zip unpacks to more than 16 GiB.")
            out = dest / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(out, "wb") as fh:
                shutil.copyfileobj(src, fh, 1024 * 1024)
            kept += 1
    return kept, skipped


@router.post("/api/import/upload")
async def upload(request: Request, name: str = Query(min_length=1, max_length=255), user: dict = Depends(require_admin)):
    """Receive one file. A .zip is unpacked into a folder of its own; an audio
    file goes into a folder named after it. Returns {folder, files, skipped}."""
    if not uploads_enabled():
        raise HTTPException(403, refusal("Uploading", "ALLOW_SORT", ALLOW_SORT))
    if request.headers.get("x-md-upload") != "1":
        raise HTTPException(415, "Missing upload header.")
    fname = Path(name).name
    ext = Path(fname).suffix.lower()
    if ext != ".zip" and ext not in AUDIO:
        raise HTTPException(400, "Send a .zip of an album, or an audio file.")
    size = 0
    fd, tmp_name = tempfile.mkstemp(prefix=".upload-", dir=UPLOADS_ROOT)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, "File too large (8 GiB at most).")
                fh.write(chunk)
        if size < 1024:
            raise HTTPException(400, "Empty file.")
        dest = _free_dir(Path(fname).stem)
        if ext == ".zip":
            try:
                # Unpacking gigabytes blocks; keep the event loop free for other requests.
                kept, skipped = await run_in_threadpool(unpack, tmp, dest)
            except zipfile.BadZipFile:
                shutil.rmtree(dest, ignore_errors=True)
                raise HTTPException(400, "Not a zip file.")
            if not kept:
                shutil.rmtree(dest, ignore_errors=True)
                raise HTTPException(400, "No audio files in the zip.")
        else:
            os.replace(tmp, dest / clean_name(fname))
            kept, skipped = 1, 0
    finally:
        tmp.unlink(missing_ok=True)
    log.info("upload by user %s: %s -> %s (%d files, %d skipped, %d bytes)", user["id"], fname, dest.name, kept, skipped, size)
    return {"folder": dest.name, "files": kept, "skipped": skipped}
