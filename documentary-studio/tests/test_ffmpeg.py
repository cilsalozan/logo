import shutil

import pytest

from documentary_studio.system.ffmpeg import parse_encoders, parse_version, probe_ffmpeg

SAMPLE = """Encoders:
 V..... = Video
 ------
 V....D libx264              libx264 H.264 / AVC / MPEG-4 AVC (codec h264)
 V....D h264_nvenc           NVIDIA NVENC H.264 encoder (codec h264)
 A....D aac                  AAC (Advanced Audio Coding)
 S..... srt                  SubRip subtitle
"""


def test_parse_encoders():
    v, a = parse_encoders(SAMPLE)
    assert v == {"libx264", "h264_nvenc"}
    assert a == {"aac"}


def test_parse_version():
    assert parse_version("ffmpeg version 7.1-full_build-www.gyan.dev Copyright") == "7.1-full_build-www.gyan.dev"


def test_missing_ffmpeg_reported():
    info = probe_ffmpeg(ffmpeg_path="/nonexistent/ffmpeg")
    assert info.ffmpeg is None and not info.ok and info.problems


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_real_ffmpeg_probe():
    info = probe_ffmpeg()
    assert info.ffmpeg is not None and info.version
