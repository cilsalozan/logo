"""FFmpeg / FFprobe discovery and capability checks (spec §15, §18 "detect missing FFmpeg").

Search order: explicit setting → ``ffmpeg/bin`` next to the application (bundled) → PATH.
NVENC is reported available only if the encoder is listed *and* a tiny test encode succeeds,
because builds can list ``h264_nvenc`` while the driver/GPU cannot actually use it.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_VERSION_RE = re.compile(r"^(ffmpeg|ffprobe) version (\S+)", re.MULTILINE)
_ENCODER_RE = re.compile(r"^\s*([VAS])[\w.]{5}\s+(\S+)\s+(.*)$", re.MULTILINE)


@dataclass
class FFmpegInfo:
    ffmpeg: Path | None = None
    ffprobe: Path | None = None
    version: str | None = None
    video_encoders: set[str] = field(default_factory=set)
    audio_encoders: set[str] = field(default_factory=set)
    nvenc_h264: bool = False
    nvenc_hevc: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.ffmpeg is not None and self.ffprobe is not None and "libx264" in self.video_encoders

    def summary(self) -> str:
        if self.ffmpeg is None:
            return "FFmpeg not found"
        enc = "NVENC available" if self.nvenc_h264 else "NVENC not available (CPU x264 will be used)"
        return f"FFmpeg {self.version or '?'} · {enc}"


def _run(args: list[str], timeout: float = 20) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
        creationflags=_CREATE_NO_WINDOW,
    )


def _bundled_dir() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[3]))
    return base / "ffmpeg" / "bin"


def find_executable(name: str, explicit: str | None = None) -> Path | None:
    if explicit:
        p = Path(explicit).expanduser()
        return p if p.is_file() else None
    exe = f"{name}.exe" if sys.platform == "win32" else name
    bundled = _bundled_dir() / exe
    if bundled.is_file():
        return bundled
    found = shutil.which(name)
    return Path(found) if found else None


def parse_version(output: str) -> str | None:
    m = _VERSION_RE.search(output)
    return m.group(2) if m else None


def parse_encoders(output: str) -> tuple[set[str], set[str]]:
    video: set[str] = set()
    audio: set[str] = set()
    started = False
    for line in output.splitlines():
        if line.strip().startswith("------"):
            started = True
            continue
        if not started:
            continue
        m = _ENCODER_RE.match(line)
        if not m:
            continue
        kind, name = m.group(1), m.group(2)
        (video if kind == "V" else audio if kind == "A" else set()).add(name)
    return video, audio


def _test_encode(ffmpeg: Path, encoder: str) -> bool:
    args = [
        str(ffmpeg),
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=256x256:d=0.2:r=30",
        "-c:v",
        encoder,
        "-frames:v",
        "3",
        "-f",
        "null",
        "-",
    ]
    try:
        res = _run(args, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if res.returncode != 0:
        log.info("%s test encode failed: %s", encoder, res.stderr.strip()[:300])
    return res.returncode == 0


def probe_ffmpeg(ffmpeg_path: str | None = None, ffprobe_path: str | None = None) -> FFmpegInfo:
    """Blocking (a few seconds at most). Call from a worker thread in the UI."""
    info = FFmpegInfo()
    info.ffmpeg = find_executable("ffmpeg", ffmpeg_path)
    info.ffprobe = find_executable("ffprobe", ffprobe_path)
    if info.ffmpeg is None:
        info.problems.append(
            "FFmpeg was not found. Install it (e.g. 'winget install Gyan.FFmpeg') or set its path in Settings."
        )
        return info
    if info.ffprobe is None:
        info.problems.append("FFprobe was not found next to FFmpeg or on PATH.")
    try:
        info.version = parse_version(_run([str(info.ffmpeg), "-hide_banner", "-version"]).stdout)
        enc = _run([str(info.ffmpeg), "-hide_banner", "-encoders"])
        info.video_encoders, info.audio_encoders = parse_encoders(enc.stdout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        info.problems.append(f"FFmpeg could not be executed: {exc}")
        return info
    if "libx264" not in info.video_encoders:
        info.problems.append("This FFmpeg build has no libx264 encoder; use a 'full' or 'essentials' build.")
    if "aac" not in info.audio_encoders:
        info.problems.append("This FFmpeg build has no AAC encoder.")
    if "h264_nvenc" in info.video_encoders:
        info.nvenc_h264 = _test_encode(info.ffmpeg, "h264_nvenc")
    if "hevc_nvenc" in info.video_encoders and info.nvenc_h264:
        info.nvenc_hevc = _test_encode(info.ffmpeg, "hevc_nvenc")
    return info
