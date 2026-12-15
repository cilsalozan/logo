# PyInstaller spec — one-folder build of Documentary Studio.
# Build:  pyinstaller packaging/documentary_studio.spec --noconfirm   (run from the documentary-studio folder)
# FFmpeg: if packaging/ffmpeg/bin contains ffmpeg(.exe) and ffprobe(.exe), they are bundled to <app>/_internal/ffmpeg/bin
#         where the app finds them automatically (see system/ffmpeg.py).
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

HERE = Path(SPECPATH)
ROOT = HERE.parent
WINDOWS = sys.platform == "win32"

binaries = []
ffmpeg_dir = HERE / "ffmpeg" / "bin"
for name in ("ffmpeg", "ffprobe"):
    exe = ffmpeg_dir / (name + (".exe" if WINDOWS else ""))
    if exe.is_file():
        binaries.append((str(exe), "ffmpeg/bin"))

datas = []
licenses = HERE / "ffmpeg" / "LICENSE.txt"
if licenses.is_file():
    datas.append((str(licenses), "ffmpeg"))

# Speech recognition (faster-whisper): its CTranslate2 libraries and the bundled voice-activity model.
hiddenimports_speech = []
for pkg in ("faster_whisper", "ctranslate2"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports_speech += h

hiddenimports = collect_submodules("keyring.backends") + hiddenimports_speech + [
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
]
if WINDOWS:
    hiddenimports += ["win32ctypes.core", "win32ctypes.pywin32.win32cred"]

# Large Qt modules the app does not use.
excludes = [
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick", "PySide6.Qt3DCore",
    "PySide6.Qt3DRender", "PySide6.QtQuick3D", "PySide6.QtCharts", "PySide6.QtDataVisualization",
    "PySide6.QtGraphs", "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtDesigner", "PySide6.QtBluetooth",
    "PySide6.QtLocation", "PySide6.QtPositioning", "PySide6.QtSensors", "PySide6.QtSerialPort",
    "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtTextToSpeech", "PySide6.QtWebSockets",
    "tkinter", "matplotlib", "IPython", "pytest", "pandas",
]

a = Analysis(
    [str(HERE / "launcher.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="DocumentaryStudio",
    console=False,
    disable_windowed_traceback=False,
    icon=str(HERE / "icon.ico") if (HERE / "icon.ico").is_file() else None,
    version=str(HERE / "version_info.txt") if (WINDOWS and (HERE / "version_info.txt").is_file()) else None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="DocumentaryStudio")
