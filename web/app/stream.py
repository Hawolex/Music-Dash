"""Audio streaming with HTTP Range support (needed for seeking in <audio>).

Apple Lossless (.m4a with the ALAC codec) only plays in Safari, so those files are
converted once to FLAC (still lossless) in the cache and served from there.

Music apps can ask for a lower bit rate (Subsonic `maxBitRate`, e.g. on mobile
data): serve_audio then sends an MP3 copy at that rate, made once per file and
rate and kept in the same cache (mp3_copy).
"""
import hashlib
import logging
import os
import re
import subprocess
import threading
import urllib.parse
from pathlib import Path

import mutagen

from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse

from .config import CACHE_DIR
from .paths import safe_path

log = logging.getLogger(__name__)
TRANSCODE_DIR = CACHE_DIR / "transcode"
TRANSCODE_MAX_BYTES = int(os.environ.get("TRANSCODE_CACHE_MB", "4096")) * 1024 * 1024
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()

router = APIRouter()

MIME = {".mp3": "audio/mpeg", ".flac": "audio/flac", ".m4a": "audio/mp4"}
CHUNK = 256 * 1024
RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def parse_range(header: str, size: int) -> tuple[int, int] | None:
    """Parse a single-range `Range` header into inclusive (start, end).

    Returns None when the header is unusable, which the caller answers
    with 416. Multi-range requests are not supported (browsers never send them
    for media).
    """
    m = RANGE_RE.match(header.strip())
    if not m or (not m.group(1) and not m.group(2)):
        return None
    if m.group(1):
        start = int(m.group(1))
        end = int(m.group(2)) if m.group(2) else size - 1
    else:  # suffix range: last N bytes
        length = int(m.group(2))
        if length == 0:
            return None
        start, end = max(size - length, 0), size - 1
    end = min(end, size - 1)
    if start > end or start >= size:
        return None
    return start, end


def _file_iter(path, start: int, end: int):
    """Yield the bytes start..end (inclusive) of a file in CHUNK-sized pieces, so a
    large file is never read into memory at once."""
    with open(path, "rb") as fh:
        fh.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            chunk = fh.read(min(CHUNK, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def is_alac(file: Path) -> bool:
    """Whether an .m4a file holds Apple Lossless rather than AAC (read from the file
    with mutagen); False for other extensions and for files that cannot be read."""
    if file.suffix.lower() != ".m4a":
        return False
    try:
        f = mutagen.File(file)
        return bool(f) and getattr(f.info, "codec", "") == "alac"
    except Exception:
        return False


def _prune_cache() -> None:
    """Keep the transcode cache under its size cap, dropping least recently used files."""
    try:
        files = [(p, p.stat()) for p in [*TRANSCODE_DIR.glob("*.flac"), *TRANSCODE_DIR.glob("*.mp3")]]
    except OSError:
        return
    total = sum(st.st_size for _, st in files)
    for p, st in sorted(files, key=lambda x: x[1].st_atime):
        if total <= TRANSCODE_MAX_BYTES:
            break
        try:
            p.unlink()
            total -= st.st_size
        except OSError:
            pass


def flac_copy(file: Path) -> Path | None:
    """FLAC version of an ALAC file, made once and cached (keyed by path, size and mtime)."""
    st = file.stat()
    key = hashlib.sha1(f"{file}:{st.st_size}:{st.st_mtime_ns}".encode()).hexdigest()
    target = TRANSCODE_DIR / f"{key}.flac"
    if target.exists():
        os.utime(target)  # mark as recently used for pruning
        return target
    with _locks_guard:
        lock = _locks.setdefault(key, threading.Lock())
    with lock:
        if target.exists():
            return target
        TRANSCODE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(f".{os.getpid()}.tmp")
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(file),
               "-map", "0:a:0", "-c:a", "flac", "-compression_level", "1", "-f", "flac", str(tmp)]
        try:
            subprocess.run(cmd, check=True, timeout=300, capture_output=True)
            os.replace(tmp, target)
        except (OSError, subprocess.SubprocessError) as err:
            log.warning("ALAC to FLAC failed for %s: %s", file, err)
            tmp.unlink(missing_ok=True)
            return None
    _prune_cache()
    return target


def _bitrate(file: Path) -> int:
    """The file's bit rate in kbps (from mutagen), 0 when it cannot be read."""
    try:
        f = mutagen.File(file)
        return int(getattr(f.info, "bitrate", 0) or 0) // 1000 if f else 0
    except Exception:
        return 0


# MP3 rates a music app can get (kbps); a request is rounded down to one of these.
MP3_RATES = (320, 256, 192, 160, 128, 112, 96, 64, 48, 32)


def mp3_rate(max_kbps: int) -> int:
    """The highest MP3 rate in MP3_RATES that is not above max_kbps (the lowest when all are)."""
    return next((r for r in MP3_RATES if r <= max_kbps), MP3_RATES[-1])


def mp3_copy(file: Path, kbps: int) -> Path | None:
    """An MP3 version of an audio file at `kbps`, made once and cached (keyed by path,
    size, mtime and rate). None when ffmpeg fails."""
    st = file.stat()
    key = hashlib.sha1(f"{file}:{st.st_size}:{st.st_mtime_ns}:mp3:{kbps}".encode()).hexdigest()
    target = TRANSCODE_DIR / f"{key}.mp3"
    if target.exists():
        os.utime(target)  # mark as recently used for pruning
        return target
    with _locks_guard:
        lock = _locks.setdefault(key, threading.Lock())
    with lock:
        if target.exists():
            return target
        TRANSCODE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(f".{os.getpid()}.tmp")
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(file), "-map", "0:a:0",
               "-c:a", "libmp3lame", "-b:a", f"{kbps}k", "-ar", "44100", "-ac", "2",
               "-map_metadata", "0", "-id3v2_version", "3", "-f", "mp3", str(tmp)]
        try:
            subprocess.run(cmd, check=True, timeout=600, capture_output=True)
            os.replace(tmp, target)
        except (OSError, subprocess.SubprocessError) as err:
            log.warning("MP3 copy at %sk failed for %s: %s", kbps, file, err)
            tmp.unlink(missing_ok=True)
            return None
    _prune_cache()
    return target


def wants_mp3(file: Path, bitrate_kbps: int | None, max_kbps: int, fmt: str | None) -> int:
    """The MP3 rate to send instead of the file, or 0 to send the file (or its FLAC copy).

    `fmt` "raw" always means the original. "mp3" (or any format but raw) means an
    MP3 at max_kbps, or 320 without a limit. A limit alone converts lossless files
    and files above the limit; an MP3 already within it is sent as it is.
    """
    fmt = (fmt or "").lower()
    if fmt == "raw":
        return 0
    if fmt and fmt != file.suffix.lower().lstrip("."):
        return mp3_rate(max_kbps) if max_kbps > 0 else 320
    if max_kbps <= 0:
        return 0
    lossless = file.suffix.lower() == ".flac" or is_alac(file)
    if lossless or (bitrate_kbps or 0) > max_kbps:
        return mp3_rate(max_kbps)
    return 0


def serve_audio(path: str, request: Request, *, attachment: bool = False,
                max_kbps: int = 0, fmt: str | None = None) -> Response:
    """Send a library audio file, whole (200) or the byte range asked for (206).

    The shared body behind both /api/stream (the web player) and the Subsonic
    /rest/stream and /rest/download endpoints. Only .mp3, .flac and .m4a are
    served (415 otherwise). An ALAC file is sent as its cached FLAC copy; when
    the conversion fails the original goes out as it is. 416 for a Range header
    that cannot be used; HEAD gets the headers only. With `attachment`, a
    Content-Disposition names the file for download instead of playback.
    `max_kbps` / `fmt` are a music app's maxBitRate and format (see wants_mp3):
    when they ask for less than the file, an MP3 copy is sent instead.
    """
    file = safe_path(path)
    if file.suffix.lower() not in MIME:
        return Response("Not an audio file", status_code=415)
    media_type = MIME[file.suffix.lower()]
    original = file
    rate = wants_mp3(file, _bitrate(file), max_kbps, fmt) if (max_kbps or fmt) else 0
    converted = mp3_copy(file, rate) if rate else None
    if converted:
        file, media_type = converted, "audio/mpeg"
    elif is_alac(file):
        converted = flac_copy(file)
        if converted:
            file, media_type = converted, "audio/flac"
    size = file.stat().st_size
    headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, max-age=3600",
    }
    if attachment:
        # The library name, with the extension of what is actually sent (a cached copy has a hash for a name).
        name = urllib.parse.quote(original.stem + file.suffix)
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{name}"
    range_header = request.headers.get("range")

    if range_header:
        span = parse_range(range_header, size)
        if span is None:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        start, end = span
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        headers["Content-Length"] = str(end - start + 1)
        status = 206
    else:
        start, end, status = 0, size - 1, 200
        headers["Content-Length"] = str(size)

    if request.method == "HEAD":
        return Response(status_code=status, headers=headers, media_type=media_type)
    return StreamingResponse(_file_iter(file, start, end), status_code=status,
                             headers=headers, media_type=media_type)


@router.api_route("/api/stream", methods=["GET", "HEAD"])
def stream(path: str, request: Request):
    """Send a library file to the web player (see serve_audio)."""
    return serve_audio(path, request)
