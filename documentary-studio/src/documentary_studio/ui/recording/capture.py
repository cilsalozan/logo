"""Camera/microphone capture behind a small interface (ARCHITECTURE §D ``CaptureBackend``).

``QtCaptureBackend`` uses Qt Multimedia (FFmpeg backend on Windows). Takes are written as Matroska (.mkv/.mka)
with H.264 video and AAC audio: unlike MP4, a Matroska file that is cut off by a crash or power loss stays
playable, so a take is never lost because the app did not get to finish it.
"""

from __future__ import annotations

import array
import logging
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtWidgets import QWidget

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DeviceInfo:
    id: str
    name: str
    is_default: bool = False


@dataclass(frozen=True)
class CameraFormat:
    width: int
    height: int
    fps: float

    @property
    def key(self) -> str:
        return f"{self.width}x{self.height}@{round(self.fps)}"

    @property
    def label(self) -> str:
        return f"{self.width}×{self.height} · {round(self.fps)} fps"


class CaptureBackend(QObject):
    started = Signal()
    stopped = Signal(int)  # duration in ms
    failed = Signal(str)
    duration_changed = Signal(int)  # ms
    level = Signal(float)  # 0..1 peak of the selected microphone
    preview_error = Signal(str)

    def cameras(self) -> list[DeviceInfo]:
        raise NotImplementedError

    def microphones(self) -> list[DeviceInfo]:
        raise NotImplementedError

    def formats(self, camera_id: str) -> list[CameraFormat]:
        raise NotImplementedError

    def preview_widget(self) -> QWidget:
        raise NotImplementedError

    def configure(self, camera_id: str | None, fmt: CameraFormat | None, mic_id: str | None) -> None:
        raise NotImplementedError

    def start(self, path: Path) -> None:
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError

    def position_ms(self) -> int:
        raise NotImplementedError

    @property
    def recording(self) -> bool:
        raise NotImplementedError

    def shutdown(self) -> None:
        pass


def _dev_id(dev) -> str:
    return bytes(dev.id()).decode("utf-8", errors="replace")


class QtCaptureBackend(CaptureBackend):
    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        from PySide6.QtMultimedia import QMediaCaptureSession, QMediaDevices, QMediaRecorder

        self._devices = QMediaDevices(self)
        self._session = QMediaCaptureSession(self)
        self._recorder = QMediaRecorder(self)
        self._session.setRecorder(self._recorder)
        self._camera = None
        self._audio_in = None
        self._level_src = None
        self._level_io = None
        self._video = None
        self._recording = False
        self._last_duration = 0
        self._recorder.recorderStateChanged.connect(self._on_state)
        self._recorder.durationChanged.connect(self._on_duration)
        self._recorder.errorOccurred.connect(self._on_error)
        self._QMediaRecorder = QMediaRecorder

    # ---------------------------------------------------------------- devices

    def cameras(self) -> list[DeviceInfo]:
        from PySide6.QtMultimedia import QMediaDevices

        return [DeviceInfo(_dev_id(d), d.description(), d.isDefault()) for d in QMediaDevices.videoInputs()]

    def microphones(self) -> list[DeviceInfo]:
        from PySide6.QtMultimedia import QMediaDevices

        return [DeviceInfo(_dev_id(d), d.description(), d.isDefault()) for d in QMediaDevices.audioInputs()]

    def _camera_device(self, camera_id: str):
        from PySide6.QtMultimedia import QMediaDevices

        return next((d for d in QMediaDevices.videoInputs() if _dev_id(d) == camera_id), None)

    def formats(self, camera_id: str) -> list[CameraFormat]:
        dev = self._camera_device(camera_id)
        if dev is None:
            return []
        seen: dict[str, CameraFormat] = {}
        for f in dev.videoFormats():
            size = f.resolution()
            cf = CameraFormat(size.width(), size.height(), f.maxFrameRate())
            if cf.fps >= 14 and cf.key not in seen:
                seen[cf.key] = cf
        return sorted(seen.values(), key=lambda c: (c.width * c.height, c.fps), reverse=True)

    def preview_widget(self) -> QWidget:
        if self._video is None:
            from PySide6.QtMultimediaWidgets import QVideoWidget

            self._video = QVideoWidget()
            self._session.setVideoOutput(self._video)
        return self._video

    # ---------------------------------------------------------------- configuration

    def configure(self, camera_id: str | None, fmt: CameraFormat | None, mic_id: str | None) -> None:
        from PySide6.QtMultimedia import QAudioInput, QCamera, QMediaDevices

        if self._recording:
            raise RuntimeError("Cannot change devices while recording.")
        if self._camera is not None:
            self._camera.stop()
            self._camera.deleteLater()
            self._camera = None
        self._session.setCamera(None)
        if camera_id:
            dev = self._camera_device(camera_id)
            if dev is None:
                self.preview_error.emit("The selected camera is no longer connected.")
            else:
                cam = QCamera(dev, self)
                if fmt is not None:
                    match = next(
                        (
                            f
                            for f in dev.videoFormats()
                            if f.resolution().width() == fmt.width
                            and f.resolution().height() == fmt.height
                            and abs(f.maxFrameRate() - fmt.fps) < 0.6
                        ),
                        None,
                    )
                    if match is not None:
                        cam.setCameraFormat(match)
                cam.errorOccurred.connect(lambda _e, msg: self.preview_error.emit(_camera_hint(msg)))
                self._session.setCamera(cam)
                cam.start()
                self._camera = cam
        self._stop_level()
        self._session.setAudioInput(None)
        if self._audio_in is not None:
            self._audio_in.deleteLater()
            self._audio_in = None
        if mic_id:
            adev = next((d for d in QMediaDevices.audioInputs() if _dev_id(d) == mic_id), None)
            if adev is not None:
                self._audio_in = QAudioInput(adev, self)
                self._session.setAudioInput(self._audio_in)
                self._start_level(adev)
            else:
                self.preview_error.emit("The selected microphone is no longer connected.")
        if fmt is not None:
            self._recorder.setVideoResolution(fmt.width, fmt.height)
            self._recorder.setVideoFrameRate(fmt.fps)

    def _start_level(self, adev) -> None:
        from PySide6.QtMultimedia import QAudioFormat, QAudioSource

        fmt = QAudioFormat()
        fmt.setSampleRate(48000)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not adev.isFormatSupported(fmt):
            fmt = adev.preferredFormat()
        try:
            self._level_src = QAudioSource(adev, fmt, self)
            self._level_fmt = fmt
            self._level_io = self._level_src.start()
            if self._level_io is not None:
                self._level_io.readyRead.connect(self._read_level)
        except Exception:  # the meter is a convenience; recording must not depend on it
            log.warning("Level meter unavailable", exc_info=True)
            self._level_src = self._level_io = None

    def _read_level(self) -> None:
        from PySide6.QtMultimedia import QAudioFormat

        if self._level_io is None:
            return
        data = bytes(self._level_io.readAll())
        if not data:
            return
        sf = self._level_fmt.sampleFormat()
        if sf == QAudioFormat.SampleFormat.Int16:
            a = array.array("h", data[: len(data) // 2 * 2])
            peak = max((abs(x) for x in a), default=0) / 32768
        elif sf == QAudioFormat.SampleFormat.Float:
            a = array.array("f", data[: len(data) // 4 * 4])
            peak = max((abs(x) for x in a), default=0.0)
        elif sf == QAudioFormat.SampleFormat.Int32:
            a = array.array("i", data[: len(data) // 4 * 4])
            peak = max((abs(x) for x in a), default=0) / 2147483648
        else:
            peak = max((abs(x - 128) for x in data), default=0) / 128
        self.level.emit(min(1.0, peak))

    def _stop_level(self) -> None:
        if self._level_src is not None:
            self._level_src.stop()
            self._level_src.deleteLater()
        self._level_src = self._level_io = None

    # ---------------------------------------------------------------- recording

    def start(self, path: Path) -> None:
        from PySide6.QtMultimedia import QMediaFormat, QMediaRecorder

        if self._camera is None and self._audio_in is None:
            raise RuntimeError("No camera or microphone is active.")
        fmt = QMediaFormat(QMediaFormat.FileFormat.Matroska)
        if self._camera is not None:
            fmt.setVideoCodec(QMediaFormat.VideoCodec.H264)
        if self._audio_in is not None:
            fmt.setAudioCodec(QMediaFormat.AudioCodec.AAC)
        self._recorder.setMediaFormat(fmt)
        self._recorder.setQuality(QMediaRecorder.Quality.HighQuality)
        self._recorder.setAudioSampleRate(48000)
        self._recorder.setOutputLocation(QUrl.fromLocalFile(str(path)))
        self._last_duration = 0
        self._recorder.record()

    def stop(self) -> None:
        self._recorder.stop()

    def position_ms(self) -> int:
        return int(self._recorder.duration())

    @property
    def recording(self) -> bool:
        return self._recording

    def _on_state(self, state) -> None:
        if state == self._QMediaRecorder.RecorderState.RecordingState:
            if not self._recording:
                self._recording = True
                self.started.emit()
        elif state == self._QMediaRecorder.RecorderState.StoppedState and self._recording:
            self._recording = False
            self.stopped.emit(self._last_duration)

    def _on_duration(self, ms: int) -> None:
        self._last_duration = int(ms)
        self.duration_changed.emit(int(ms))

    def _on_error(self, _err, msg: str) -> None:
        was = self._recording
        self._recording = False
        self.failed.emit(msg or "The recorder reported an error.")
        if was:
            log.error("Recorder error while recording: %s", msg)

    def shutdown(self) -> None:
        if self._recording:
            self._recorder.stop()
        self._stop_level()
        if self._camera is not None:
            self._camera.stop()


def _camera_hint(msg: str) -> str:
    return (
        f"Camera error: {msg or 'unknown'}.\nIf the camera is used by another app (Zoom, Teams, browser), close it. "
        "On Windows also check Settings → Privacy & security → Camera → 'Let desktop apps access your camera'."
    )
