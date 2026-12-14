"""FFprobe metadata, FFmpeg thumbnails and perceptual hashes (Qt-free, blocking: call from worker threads)."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


@dataclass
class MediaInfo:
    kind: str  # video|image|audio
    duration_us: int | None
    width: int | None
    height: int | None
    fps: float | None
    codec: str | None
    format_name: str | None


def _run(args: list[str], timeout: float = 60, text: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        capture_output=True,
        text=text,
        timeout=timeout,
        check=False,
        creationflags=_NO_WINDOW,
        **({"encoding": "utf-8", "errors": "replace"} if text else {}),
    )


_IMAGE_CODECS = {"mjpeg", "png", "webp", "bmp", "tiff", "gif", "jpeg2000"}


def probe(ffprobe: Path, path: Path) -> MediaInfo:
    res = _run([str(ffprobe), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    if res.returncode != 0:
        raise ValueError(f"Not a readable media file: {res.stderr.strip()[:200] or path.name}")
    data = json.loads(res.stdout or "{}")
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    dur = fmt.get("duration") or (v or a or {}).get("duration")
    duration_us = int(float(dur) * 1_000_000) if dur not in (None, "N/A") else None
    if v is None:
        if a is None:
            raise ValueError("The file contains no video, image or audio stream.")
        return MediaInfo("audio", duration_us, None, None, None, a.get("codec_name"), fmt.get("format_name"))
    fps = None
    rate = v.get("avg_frame_rate") or v.get("r_frame_rate")
    if rate and "/" in rate:
        n, d = rate.split("/")
        fps = round(float(n) / float(d), 3) if float(d) else None
    is_image = v.get("codec_name") in _IMAGE_CODECS and (
        "image2" in (fmt.get("format_name") or "")
        or "_pipe" in (fmt.get("format_name") or "")
        or (duration_us or 0) < 50_000
    )
    return MediaInfo(
        "image" if is_image else "video",
        None if is_image else duration_us,
        v.get("width"),
        v.get("height"),
        None if is_image else fps,
        v.get("codec_name"),
        fmt.get("format_name"),
    )


def make_thumbnail(ffmpeg: Path, src: Path, dest: Path, at_s: float = 1.0, width: int = 320) -> bool:
    dest.parent.mkdir(parents=True, exist_ok=True)
    for seek in [at_s, 0.0] if at_s else [0.0]:
        args = [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-y"]
        if seek:
            args += ["-ss", str(seek)]
        args += ["-i", str(src), "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "4", str(dest)]
        try:
            if _run(args).returncode == 0 and dest.is_file() and dest.stat().st_size > 0:
                return True
        except (OSError, subprocess.TimeoutExpired):
            return False
    return False


def dhash(ffmpeg: Path, image: Path) -> str | None:
    """64-bit difference hash of an image (9x8 grayscale), as 16 hex chars. None if FFmpeg cannot read it."""
    args = [
        str(ffmpeg),
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(image),
        "-frames:v",
        "1",
        "-vf",
        "scale=9:8:flags=area,format=gray",
        "-f",
        "rawvideo",
        "-",
    ]
    try:
        res = _run(args, timeout=20, text=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    px = res.stdout
    if res.returncode != 0 or len(px) < 72:
        return None
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (px[row * 9 + col] > px[row * 9 + col + 1])
    return f"{bits:016x}"


def hamming(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")
