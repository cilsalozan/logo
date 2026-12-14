from documentary_studio.ai.base import LLMProvider, LLMRequest, LLMResponse, ProviderHealth


class FakeProvider(LLMProvider):
    provider_type = "fake"
    model = "fake-model"

    def __init__(self, responder):
        self.responder = responder
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        data = self.responder(request)
        return LLMResponse(text="{}", data=data, model="fake")

    def health(self) -> ProviderHealth:
        return ProviderHealth(ok=True, message="ok")


class FakeCaptureBackend:
    """Stand-in for the Qt camera/microphone backend in UI tests: writes a short real clip on stop."""

    @staticmethod
    def create():
        import subprocess
        import time

        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QLabel

        from documentary_studio.ui.recording.capture import CameraFormat, CaptureBackend, DeviceInfo

        class _Fake(CaptureBackend):
            def __init__(self):
                super().__init__()
                self._rec = False
                self._path = None
                self._t0 = 0.0
                self.configured = None
                self._preview = None

            def cameras(self):
                return [DeviceInfo("cam-1", "Test Camera", True)]

            def microphones(self):
                return [DeviceInfo("mic-1", "Test Microphone", True)]

            def formats(self, camera_id):
                return [CameraFormat(3840, 2160, 30), CameraFormat(1920, 1080, 30), CameraFormat(1280, 720, 30)]

            def preview_widget(self):
                if self._preview is None:
                    self._preview = QLabel("fake preview")
                return self._preview

            def configure(self, camera_id, fmt, mic_id):
                self.configured = (camera_id, fmt, mic_id)

            def start(self, path):
                self._path = path
                self._t0 = time.monotonic()
                self._rec = True
                QTimer.singleShot(0, self.started.emit)

            def stop(self):
                ms = max(1000, self.position_ms())
                subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-loglevel",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        "testsrc=d=1:s=160x90:r=25",
                        "-f",
                        "lavfi",
                        "-i",
                        "sine=d=1",
                        "-c:v",
                        "libx264",
                        "-c:a",
                        "aac",
                        "-shortest",
                        "-f",
                        "matroska",
                        str(self._path),
                    ],
                    check=True,
                )
                self._rec = False
                QTimer.singleShot(0, lambda: self.stopped.emit(ms))

            def position_ms(self):
                return int((time.monotonic() - self._t0) * 1000) if self._rec else 0

            @property
            def recording(self):
                return self._rec

        return _Fake()
