"""Media Library page (spec §8): per-scene discovery, review, license gate, downloads, import, drag & drop."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import ClassVar

from PySide6.QtCore import QMimeData, QObject, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from documentary_studio.media.download import DownloadCancelled
from documentary_studio.media.filters import QUALITY_STEPS, MediaFilter
from documentary_studio.media.licenses import known
from documentary_studio.media.service import (
    LOCAL_LICENSE_CHOICES,
    AssetDTO,
    DiscoveryReport,
    LicenseAcknowledgementRequired,
    SceneCoverage,
)
from documentary_studio.ui.pages.base import ProjectPage
from documentary_studio.ui.pages.media_settings import MediaSourcesDialog, sources_summary
from documentary_studio.ui.theme import BAD, MUTED, OK, WARN
from documentary_studio.ui.widgets.common import (
    Card,
    HintBar,
    muted,
    primary_button,
    set_base_tooltip,
    set_enabled_why,
    show_error,
)
from documentary_studio.ui.workers import run_in_background

log = logging.getLogger(__name__)

ASSET_MIME = "application/x-docstudio-asset"
RISK_COLORS = {"green": OK, "amber": WARN, "red": BAD}
RISK_LABEL = {"green": "OK to use", "amber": "Conditions", "red": "Not usable"}
THUMB = QSize(192, 108)
FILTERS = [
    ("scene", "This scene — all"),
    ("candidate", "This scene — to review"),
    ("approved", "This scene — approved"),
    ("rejected", "This scene — rejected"),
    ("library", "Whole library"),
]


def fmt_s(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    s = round(seconds)
    return f"{s // 60}:{s % 60:02d}"


def report_text(rep: DiscoveryReport) -> str:
    lines = [f"{rep.stable_key.replace('_', ' ').title()}: {rep.added} new suggestion(s) from {rep.found} results."]
    if rep.needs_attention:
        lines.append("No relevant media found — the scene is flagged for manual attention.")
    extra = []
    if rep.excluded_license:
        extra.append(f"{rep.excluded_license} skipped (license not usable)")
    if rep.duplicates:
        extra.append(f"{rep.duplicates} duplicate(s) removed")
    if rep.below_relevance:
        extra.append(f"{rep.below_relevance} not relevant enough")
    if rep.filtered_out:
        extra.append(f"{rep.filtered_out} did not match your footage filter ({rep.filter_text})")
    if extra:
        lines.append("; ".join(extra) + ".")
    lines.append("Searched: " + ", ".join(rep.queries) + (" (AI-assisted)" if rep.used_ai_queries else ""))
    lines += rep.errors
    return "\n".join(lines)


def badge_pixmap(a: AssetDTO) -> QPixmap:
    pm = QPixmap(THUMB)
    pm.fill(QColor("#0F1115"))
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    if a.thumbnail:
        src = QPixmap(a.thumbnail)
        if not src.isNull():
            scaled = src.scaled(THUMB, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap((THUMB.width() - scaled.width()) // 2, (THUMB.height() - scaled.height()) // 2, scaled)
    else:
        p.setPen(QColor(MUTED))
        p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, "no preview")
    f = QFont()
    f.setPointSize(7)
    f.setBold(True)
    p.setFont(f)

    def pill(x: int, y: int, text: str, bg: str, fg: str = "#15181E", right: bool = False) -> None:
        w = p.fontMetrics().horizontalAdvance(text) + 10
        if right:
            x = THUMB.width() - w - x
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(bg))
        p.drawRoundedRect(x, y, w, 16, 4, 4)
        p.setPen(QColor(fg))
        p.drawText(x, y, w, 16, Qt.AlignmentFlag.AlignCenter, text)

    pill(4, 4, RISK_LABEL[a.license.risk].upper(), RISK_COLORS[a.license.risk])
    state = a.link_approval or a.approval
    if state == "approved":
        pill(4, 4, "✓ APPROVED", OK, right=True)
    elif state == "rejected":
        pill(4, 4, "✕ REJECTED", BAD, "#FFFFFF", right=True)
    label = a.kind.upper() + (f" {fmt_s(a.duration_s)}" if a.kind == "video" and a.duration_s else "")
    pill(4, THUMB.height() - 20, label, "#000000", "#FFFFFF", right=True)
    if a.download_status == "done":
        pill(4, THUMB.height() - 20, "⬇ LOCAL", "#262B36", "#FFFFFF")
    elif a.download_status in ("queued", "downloading", "failed", "cancelled"):
        bg = BAD if a.download_status == "failed" else "#262B36"
        pill(4, THUMB.height() - 20, a.download_status.upper(), bg, "#FFFFFF")
    if state == "rejected":
        p.fillRect(pm.rect(), QColor(0, 0, 0, 120))
    p.end()
    return pm


# ----------------------------------------------------------------------------------------------- widgets


class Gallery(QListWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setIconSize(THUMB)
        self.setGridSize(QSize(THUMB.width() + 14, THUMB.height() + 46))
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setWordWrap(True)
        self.setSpacing(4)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)

    def mimeData(self, items):
        md = QMimeData()
        if items:
            md.setData(ASSET_MIME, str(items[0].data(Qt.ItemDataRole.UserRole)).encode())
        return md

    def mimeTypes(self):
        return [ASSET_MIME]


class SceneList(QListWidget):
    asset_dropped = Signal(str, str)  # asset_id, scene_id

    def __init__(self) -> None:
        super().__init__()
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.setWordWrap(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat(ASSET_MIME):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if e.mimeData().hasFormat(ASSET_MIME) and self.itemAt(e.position().toPoint()) is not None:
            e.acceptProposedAction()
        else:
            e.ignore()

    def dropEvent(self, e):
        item = self.itemAt(e.position().toPoint())
        if item is None or not e.mimeData().hasFormat(ASSET_MIME):
            e.ignore()
            return
        asset_id = bytes(e.mimeData().data(ASSET_MIME)).decode()
        self.asset_dropped.emit(asset_id, item.data(Qt.ItemDataRole.UserRole))
        e.acceptProposedAction()


class _Bridge(QObject):
    progress = Signal(str, object, object)  # asset_id, done, total
    status = Signal(str)


class ImportDialog(QDialog):
    LICENSE_NAMES: ClassVar[dict[str, str]] = {
        "own": "My own material / I hold the rights",
        "pd": "Public domain",
        "cc0": "CC0",
        "cc-by-4.0": "CC BY 4.0 (attribution required)",
        "cc-by-sa-4.0": "CC BY-SA 4.0 (attribution + share-alike)",
        "pexels": "Downloaded from Pexels (Pexels License)",
        "pixabay": "Downloaded from Pixabay (Pixabay Content License)",
        "unknown": "Unknown — cannot be approved for use",
    }

    def __init__(self, parent: QWidget, files: list[str], scenes: list[SceneCoverage], scene_id: str | None):
        super().__init__(parent)
        self.setWindowTitle("Import media files")
        self.resize(560, 300)
        lay = QVBoxLayout(self)
        lay.addWidget(
            muted(
                f"{len(files)} file(s) will be copied into the project. The originals are not moved or changed. "
                "Declare the license honestly — it decides whether the files may be used in the video."
            )
        )
        form = QFormLayout()
        self.license = QComboBox()
        for code in LOCAL_LICENSE_CHOICES:
            self.license.addItem(self.LICENSE_NAMES.get(code, code), code)
        self.creator = QLineEdit()
        self.creator.setPlaceholderText("Required for CC BY / CC BY-SA")
        self.scene = QComboBox()
        self.scene.addItem("No scene (library only)", None)
        for c in scenes:
            self.scene.addItem(f"{c.order_index + 1:03d} · {c.title}", c.scene_id)
            if c.scene_id == scene_id:
                self.scene.setCurrentIndex(self.scene.count() - 1)
        form.addRow("License", self.license)
        form.addRow("Creator", self.creator)
        form.addRow("Assign to scene", self.scene)
        lay.addLayout(form)
        self.note = muted("")
        lay.addWidget(self.note)
        self.license.currentIndexChanged.connect(self._lic)
        self._lic()
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Import")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _lic(self) -> None:
        code = self.license.currentData()
        if code.startswith("cc-"):
            from documentary_studio.media.licenses import from_creative_commons

            info = from_creative_commons(code)
        else:
            info = known(code)
        self.note.setText(info.notes)


class CreditsDialog(QDialog):
    def __init__(self, parent: QWidget, text: str) -> None:
        super().__init__(parent)
        self.setWindowTitle("Media credits")
        self.resize(760, 420)
        lay = QVBoxLayout(self)
        lay.addWidget(
            muted(
                "Attribution for all approved third-party media, in scene order. Paste it into the video description."
            )
        )
        self.edit = QPlainTextEdit(text or "No approved third-party media yet.")
        self.edit.setReadOnly(True)
        lay.addWidget(self.edit, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        copy = bb.addButton("Copy", QDialogButtonBox.ButtonRole.ActionRole)
        copy.clicked.connect(lambda: (self.edit.selectAll(), self.edit.copy()))
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class DetailPanel(QWidget):
    """Preview + metadata + actions for the selected item."""

    def __init__(self) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.preview_stack = QStackedWidget()
        self.preview_stack.setMinimumHeight(200)
        self.image = QLabel("Select an item")
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setStyleSheet("background:#0F1115;border-radius:8px;")
        self.image.setMinimumHeight(200)
        self.image.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.image.setFixedHeight(220)
        self.preview_stack.addWidget(self.image)
        lay.addWidget(self.preview_stack)
        prow = QHBoxLayout()
        self.btn_play = QPushButton("▶ Play preview")
        self.btn_stop = QPushButton("■ Stop")
        prow.addWidget(self.btn_play)
        prow.addWidget(self.btn_stop)
        prow.addStretch(1)
        lay.addLayout(prow)

        self.title = QLabel("")
        self.title.setWordWrap(True)
        self.title.setStyleSheet("font-weight:600;font-size:11pt;")
        lay.addWidget(self.title)
        self.meta = muted("")
        lay.addWidget(self.meta)
        self.license = QLabel("")
        self.license.setWordWrap(True)
        self.license.setOpenExternalLinks(True)
        self.license.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.license)
        self.attribution = muted("")
        lay.addWidget(self.attribution)
        self.query = muted("")
        lay.addWidget(self.query)
        self.dl_status = QLabel("")
        self.dl_status.setWordWrap(True)
        lay.addWidget(self.dl_status)
        self.progress = QProgressBar()
        self.progress.setTextVisible(True)
        self.progress.hide()
        lay.addWidget(self.progress)

        self.btn_approve = primary_button("Approve")
        self.btn_reject = QPushButton("Reject")
        self.btn_reset = QPushButton("Undo decision")
        self.btn_download = QPushButton("Download")
        self.btn_cancel = QPushButton("Cancel download")
        self.btn_unlink = QPushButton("Remove from scene")
        self.btn_page = QPushButton("Source page")
        self.btn_folder = QPushButton("Show file")
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        for i, b in enumerate(
            (
                self.btn_approve,
                self.btn_reject,
                self.btn_reset,
                self.btn_download,
                self.btn_cancel,
                self.btn_unlink,
                self.btn_page,
                self.btn_folder,
            )
        ):
            grid.addWidget(b, i // 2, i % 2)
        lay.addLayout(grid)
        lay.addStretch(1)
        self.player = None
        self.video_widget = None
        self.show_asset(None)

    def show_asset(self, a: AssetDTO | None, downloading: bool = False) -> None:
        self.stop()
        self.asset = a
        for w in (
            self.btn_approve,
            self.btn_reject,
            self.btn_reset,
            self.btn_download,
            self.btn_cancel,
            self.btn_unlink,
            self.btn_page,
            self.btn_folder,
            self.btn_play,
            self.btn_stop,
        ):
            set_enabled_why(w, False, "select an item in the gallery first")
        self.progress.hide()
        if a is None:
            self.image.setPixmap(QPixmap())
            self.image.setText("Select an item to see its details, license and preview.")
            for lbl in (self.title, self.meta, self.license, self.attribution, self.query, self.dl_status):
                lbl.setText("")
            return
        pm = QPixmap(a.thumbnail) if a.thumbnail else QPixmap()
        if pm.isNull():
            self.image.setPixmap(QPixmap())
            self.image.setText("No preview image")
        else:
            self.image.setPixmap(
                pm.scaled(
                    QSize(max(200, self.image.width()), 220),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        self.title.setText(a.title or "(untitled)")
        size = f"{a.width}×{a.height}" if a.width and a.height else "size unknown"
        dur = f" · {fmt_s(a.duration_s)}" if a.duration_s else ""
        by = f" · by {a.creator}" if a.creator else ""
        self.meta.setText(f"{a.kind.title()} · {a.provider_name} · {size}{dur}{by}")
        lic = a.license
        col = RISK_COLORS[lic.risk]
        name = f'<a href="{lic.url}" style="color:{col}">{lic.name}</a>' if lic.url else lic.name
        flags = []
        if lic.commercial_ok is False:
            flags.append("no commercial use")
        if lic.modifications_ok is False:
            flags.append("no modifications")
        if lic.attribution_required:
            flags.append("attribution required")
        if lic.share_alike:
            flags.append("share-alike")
        self.license.setText(
            f'<span style="color:{col};font-weight:600">● {RISK_LABEL[lic.risk]}</span> — {name}'
            + (f" ({', '.join(flags)})" if flags else "")
            + (f"<br><span style='color:{MUTED}'>{lic.notes}</span>" if lic.notes else "")
            + ("<br>✓ License conditions acknowledged" if lic.risk == "amber" and a.license_acknowledged else "")
        )
        self.attribution.setText(f"Credit: {a.attribution}" if a.attribution else "")
        self.query.setText(
            f"Found with: {a.query_used} · relevance {a.relevance:.2f}" if a.query_used and a.relevance else ""
        )
        st = {
            "not_downloaded": "Not downloaded (downloads start after approval).",
            "queued": "Waiting to download…",
            "downloading": "Downloading…",
            "done": f"Downloaded: {Path(a.local_path).name}" if a.local_path else "Downloaded (file missing!)",
            "failed": f"Download failed: {a.download_error or ''}",
            "cancelled": a.download_error or "Download cancelled.",
        }.get(a.download_status, a.download_status)
        if a.origin == "local":
            st = f"Imported file: {Path(a.local_path).name if a.local_path else '(missing)'}"
        self.dl_status.setText(st)
        self.dl_status.setToolTip(a.local_path or "")
        self.dl_status.setStyleSheet(f"color:{BAD}" if a.download_status == "failed" else "")
        in_scene = a.scene_id is not None
        not_in_scene = "this view shows the whole library; select a scene on the left to decide for that scene"
        set_base_tooltip(self.btn_approve, "")
        set_enabled_why(
            self.btn_approve,
            in_scene and a.link_approval != "approved" and lic.risk != "red",
            "its license does not allow use in your video"
            if lic.risk == "red"
            else not_in_scene
            if not in_scene
            else "it is already approved for this scene",
        )
        set_enabled_why(
            self.btn_reject,
            in_scene and a.link_approval != "rejected",
            not_in_scene if not in_scene else "it is already rejected for this scene",
        )
        set_enabled_why(
            self.btn_reset,
            in_scene and a.link_approval in ("approved", "rejected"),
            not_in_scene if not in_scene else "nothing to undo: it is neither approved nor rejected yet",
        )
        set_enabled_why(self.btn_unlink, in_scene, not_in_scene)
        can_dl = a.origin == "provider" and a.approval == "approved" and a.download_status != "done"
        if a.origin != "provider":
            dl_why = "imported files are already in the project"
        elif a.download_status == "done":
            dl_why = "it is already downloaded"
        elif a.approval != "approved":
            dl_why = "approve it first; nothing is downloaded before approval"
        else:
            dl_why = "the download is running"
        set_enabled_why(self.btn_download, can_dl and not downloading, dl_why)
        self.btn_download.setText("Resume download" if a.download_status in ("failed", "cancelled") else "Download")
        set_enabled_why(self.btn_cancel, downloading, "no download is running")
        if downloading:
            self.progress.show()
            self.progress.setRange(0, 0)
        set_enabled_why(self.btn_page, bool(a.page_url), "the source gave no web page for this item")
        set_enabled_why(self.btn_folder, bool(a.local_path), "it is not downloaded yet")
        set_enabled_why(
            self.btn_play,
            a.kind == "video" and bool(a.local_path or a.preview_url or a.provider == "nasa"),
            "images have no video preview" if a.kind != "video" else "the source offers no preview for this clip",
        )

    def set_progress(self, done: int, total: int | None) -> None:
        self.progress.show()
        if total:
            self.progress.setRange(0, 1000)
            self.progress.setValue(int(done * 1000 / total))
            self.progress.setFormat(f"{done / 1e6:.1f} / {total / 1e6:.1f} MB")
        else:
            self.progress.setRange(0, 0)

    def play(self, source: str) -> None:
        if self.player is None:
            try:
                from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
                from PySide6.QtMultimediaWidgets import QVideoWidget
            except ImportError as exc:  # pragma: no cover - depends on platform plugins
                show_error(self, "Preview unavailable", f"Video playback is not available on this system: {exc}")
                return
            self.video_widget = QVideoWidget()
            self.video_widget.setMinimumHeight(200)
            self.preview_stack.addWidget(self.video_widget)
            self.player = QMediaPlayer(self)
            self.audio = QAudioOutput(self)
            self.audio.setVolume(0.6)
            self.player.setAudioOutput(self.audio)
            self.player.setVideoOutput(self.video_widget)
            self.player.errorOccurred.connect(lambda _e, msg: self.dl_status.setText(f"Preview failed: {msg}"))
        url = QUrl.fromLocalFile(source) if Path(source).exists() else QUrl(source)
        self.preview_stack.setCurrentWidget(self.video_widget)
        self.player.setSource(url)
        self.player.play()
        self.btn_stop.setEnabled(True)

    def stop(self) -> None:
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())
        self.preview_stack.setCurrentIndex(0)
        self.btn_stop.setEnabled(False)


# ----------------------------------------------------------------------------------------------- page


class MediaPage(ProjectPage):
    title_text = "Media Library"

    def __init__(self, state) -> None:
        super().__init__(state)
        self.coverage: list[SceneCoverage] = []
        self.assets: dict[str, AssetDTO] = {}
        self._downloading: set[str] = set()
        self._resumed_for: str | None = None
        self._find_cancel: threading.Event | None = None
        self.bridge = _Bridge()
        self.bridge.progress.connect(self._on_progress)
        self.bridge.status.connect(lambda t: self.busy_label.setText(t))

        root = QVBoxLayout(self.content)
        root.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.btn_find = primary_button("Find media for scene")
        self.btn_find_all = QPushButton("Find for all scenes")
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.hide()
        self.btn_import = QPushButton("Import files…")
        self.btn_credits = QPushButton("Credits…")
        self.btn_sources = QPushButton("Media sources && keys…")
        self.btn_sources.setToolTip("Switch sources on or off and add your free Pexels / Pixabay API keys.")
        self.filter = QComboBox()
        for key, label in FILTERS:
            self.filter.addItem(label, key)
        for w in (self.btn_find, self.btn_find_all, self.btn_stop, self.btn_import):
            bar.addWidget(w)
        bar.addStretch(1)
        bar.addWidget(QLabel("Show"))
        bar.addWidget(self.filter)
        bar.addWidget(self.btn_credits)
        bar.addWidget(self.btn_sources)
        root.addLayout(bar)
        root.addLayout(self._build_filter_row())
        self.sources_line = muted("")
        root.addWidget(self.sources_line)
        self.hint = HintBar()
        root.addWidget(self.hint)

        split = QSplitter(Qt.Orientation.Horizontal)
        left = Card("Scenes")
        self.scene_list = SceneList()
        left.body.addWidget(self.scene_list, 1)
        left.body.addWidget(muted("Drag an item from the gallery onto a scene to use it there too."))
        split.addWidget(left)
        mid = Card()
        self.gallery_title = QLabel("")
        self.gallery_title.setObjectName("CardTitle")
        mid.body.addWidget(self.gallery_title)
        self.gallery = Gallery()
        mid.body.addWidget(self.gallery, 1)
        self.result = muted("")
        mid.body.addWidget(self.result)
        split.addWidget(mid)
        right = Card("Details")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # Always reserve the scrollbar: wrapped labels otherwise make the width flip and clip the panel.
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.detail = DetailPanel()
        scroll.setWidget(self.detail)
        right.body.addWidget(scroll, 1)
        split.addWidget(right)
        split.setSizes([250, 640, 400])
        split.setStretchFactor(1, 1)
        root.addWidget(split, 1)
        self.register_busy(self.btn_find, self.btn_find_all, self.btn_import)

        self.scene_list.currentRowChanged.connect(
            lambda _r: (self.result.setText(""), self._load_gallery(), self.update_actions())
        )
        self.scene_list.asset_dropped.connect(self._assign)
        self.filter.currentIndexChanged.connect(lambda _i: self._load_gallery())
        self.gallery.currentItemChanged.connect(lambda *_: self._show_selected())
        self.btn_find.clicked.connect(self.find_for_scene)
        self.btn_find_all.clicked.connect(self.find_all)
        self.btn_stop.clicked.connect(self._stop_find)
        self.btn_import.clicked.connect(self.import_files)
        self.btn_credits.clicked.connect(self.show_credits)
        self.btn_sources.clicked.connect(self.open_sources)
        d = self.detail
        d.btn_approve.clicked.connect(self.approve)
        d.btn_reject.clicked.connect(lambda: self._decide("reject"))
        d.btn_reset.clicked.connect(lambda: self._decide("reset"))
        d.btn_unlink.clicked.connect(self.unlink)
        d.btn_download.clicked.connect(lambda: self.start_download(self.detail.asset.id))
        d.btn_cancel.clicked.connect(lambda: self.state.ctx.media.cancel_download(self.detail.asset.id))
        d.btn_page.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.detail.asset.page_url)))
        d.btn_folder.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self.detail.asset.local_path).parent)))
        )
        d.btn_play.clicked.connect(self.play_preview)
        d.btn_stop.clicked.connect(d.stop)

    # ------------------------------------------------------------------ loading

    @property
    def scene_id(self) -> str | None:
        item = self.scene_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def reload(self) -> None:
        if not self.pid:
            return
        keep = self.scene_id
        try:
            self.coverage = self.state.ctx.media.coverage(self.pid)
        except Exception as exc:
            show_error(self, "Could not load media", exc)
            return
        self.scene_list.blockSignals(True)
        self.scene_list.clear()
        row = 0
        for i, c in enumerate(self.coverage):
            item = QListWidgetItem()
            _style_scene_item(item, c)
            self.scene_list.addItem(item)
            if c.scene_id == keep:
                row = i
        self.scene_list.blockSignals(False)
        total = len(self.coverage)
        self._update_summary()
        if total:
            self.scene_list.setCurrentRow(row)
        self.update_actions()
        self._load_gallery()
        if self._resumed_for != self.pid:
            self._resumed_for = self.pid
            self._resume_pending()

    def _load_gallery(self, select_id: str | None = None) -> None:
        if not self.pid:
            return
        keep = select_id or (self.detail.asset.id if self.detail.asset else None)
        mode = self.filter.currentData()
        sid = self.scene_id
        try:
            if mode == "library":
                items = self.state.ctx.media.list_assets(self.pid)
                self.gallery_title.setText("Whole library")
            elif sid is None:
                items = []
                self.gallery_title.setText("No scene selected")
            else:
                approval = "all" if mode == "scene" else mode
                items = self.state.ctx.media.list_assets(self.pid, sid, approval)
                cov = next((c for c in self.coverage if c.scene_id == sid), None)
                self.gallery_title.setText(f"{cov.order_index + 1:03d} · {cov.title}" if cov else "")
        except Exception as exc:
            show_error(self, "Could not load media", exc)
            return
        flt = self.state.ctx.settings.settings.media_filter
        hidden = 0
        if flt.active:
            shown = []
            for a in items:
                decided = (a.link_approval if mode != "library" else a.approval) == "approved"
                if decided or flt.rejects(a.kind, a.width, a.height, a.duration_s, a.license.risk) is None:
                    shown.append(a)
                else:
                    hidden += 1
            items = shown
        self.assets = {a.id: a for a in items}
        self.gallery.blockSignals(True)
        self.gallery.clear()
        select_row = -1
        for i, a in enumerate(items):
            it = QListWidgetItem(QIcon(badge_pixmap(a)), _short(a.title, 34) + f"\n{a.provider_name}")
            it.setData(Qt.ItemDataRole.UserRole, a.id)
            it.setToolTip(f"{a.title}\n{a.license.name} — {RISK_LABEL[a.license.risk]}")
            self.gallery.addItem(it)
            if a.id == keep:
                select_row = i
        self.gallery.blockSignals(False)
        self.filter_note = (
            f"{hidden} item(s) hidden by the footage filter ({flt.describe()}). Approved items always stay visible."
            if hidden
            else ""
        )
        if hidden:
            self.result.setText(self.filter_note)
        if not items and not hidden:
            cov = next((c for c in self.coverage if c.scene_id == sid), None)
            if mode == "library":
                self.result.setText("The library is empty.")
            elif cov is not None and cov.needs_attention:
                self.result.setText(
                    "No suitable media was found for this scene, so nothing was suggested. Add more specific search "
                    "keywords or a visual description in Script & Scenes and search again, or import your own files."
                )
            elif not self.result.text():
                self.result.setText("No media yet. Use “Find media for scene”, or import your own files.")
        if select_row >= 0:
            self.gallery.setCurrentRow(select_row)
        else:
            self.detail.show_asset(None)

    def _show_selected(self) -> None:
        it = self.gallery.currentItem()
        a = self.assets.get(it.data(Qt.ItemDataRole.UserRole)) if it else None
        self.detail.show_asset(a, downloading=bool(a and a.id in self._downloading))

    def _refresh_after_change(self, select_id: str | None = None) -> None:
        try:
            self.coverage = self.state.ctx.media.coverage(self.pid)
        except Exception:
            log.exception("coverage")
            return
        if self.scene_list.count() != len(self.coverage):
            self.reload()
        else:
            by_id = {c.scene_id: c for c in self.coverage}
            for i in range(self.scene_list.count()):
                item = self.scene_list.item(i)
                c = by_id.get(item.data(Qt.ItemDataRole.UserRole))
                if c is not None:
                    _style_scene_item(item, c)
            self._update_summary()
        self._load_gallery(select_id)
        self.state.project_changed.emit(self.pid)

    # ------------------------------------------------------------------ footage filter

    def _build_filter_row(self) -> QHBoxLayout:
        f = self.state.ctx.settings.settings.media_filter
        row = QHBoxLayout()
        row.addWidget(QLabel("Footage filter:"))
        self.f_kind = QComboBox()
        for key, label in (("any", "Videos & images"), ("video", "Videos only"), ("image", "Images only")):
            self.f_kind.addItem(label, key)
        self.f_quality = QComboBox()
        for h, label in QUALITY_STEPS:
            self.f_quality.addItem(label if h else "Any definition", h)
        self.f_min = QSpinBox()
        self.f_min.setRange(0, 600)
        self.f_min.setSuffix(" s")
        self.f_min.setSpecialValueText("any")
        self.f_min.setToolTip("Shortest video clip to suggest (images are not affected).")
        self.f_max = QSpinBox()
        self.f_max.setRange(0, 3600)
        self.f_max.setSuffix(" s")
        self.f_max.setSpecialValueText("no limit")
        self.f_max.setToolTip("Longest video clip to suggest (images are not affected).")
        self.f_green = QCheckBox("Only “OK to use”")
        self.f_green.setToolTip("Only 'OK to use' licences (green): no attribution or other conditions to check.")
        self.f_landscape = QCheckBox("Landscape only")
        self.f_unknown = QCheckBox("Hide unknown size")
        self.f_unknown.setToolTip("Some sources do not report size or clip length; tick to hide such items.")
        self.f_reset = QPushButton("Reset")
        self.f_reset.setToolTip("Show everything again.")
        self.f_kind.setCurrentIndex(max(0, self.f_kind.findData(f.kind)))
        self.f_quality.setCurrentIndex(max(0, self.f_quality.findData(f.min_height)))
        self.f_min.setValue(int(f.min_duration_s))
        self.f_max.setValue(int(f.max_duration_s))
        self.f_green.setChecked(f.green_only)
        self.f_landscape.setChecked(f.landscape_only)
        self.f_unknown.setChecked(f.exclude_unknown)
        row.addWidget(self.f_kind)
        row.addWidget(self.f_quality)
        row.addWidget(QLabel("Clip length"))
        row.addWidget(self.f_min)
        row.addWidget(QLabel("to"))
        row.addWidget(self.f_max)
        for w in (self.f_landscape, self.f_green, self.f_unknown):
            row.addSpacing(6)
            row.addWidget(w)
        row.addStretch(1)
        row.addWidget(self.f_reset)
        for combo in (self.f_kind, self.f_quality):
            combo.currentIndexChanged.connect(lambda _i: self._filter_changed())
        for spin in (self.f_min, self.f_max):
            spin.valueChanged.connect(lambda _v: self._filter_changed())
        for cb in (self.f_green, self.f_landscape, self.f_unknown):
            cb.toggled.connect(lambda _on: self._filter_changed())
        self.f_reset.clicked.connect(self.reset_filter)
        self.f_reset.setEnabled(f.active)
        return row

    def current_filter(self) -> MediaFilter:
        return MediaFilter(
            kind=self.f_kind.currentData(),
            min_height=self.f_quality.currentData(),
            min_duration_s=self.f_min.value(),
            max_duration_s=self.f_max.value(),
            green_only=self.f_green.isChecked(),
            landscape_only=self.f_landscape.isChecked(),
            exclude_unknown=self.f_unknown.isChecked(),
        )

    def _filter_changed(self) -> None:
        if getattr(self, "_filter_loading", False):
            return
        if self.f_max.value() and self.f_max.value() < self.f_min.value():
            self.f_max.setValue(self.f_min.value())
            return
        self.state.ctx.settings.update(media_filter=self.current_filter())
        self.f_reset.setEnabled(self.current_filter().active)
        self._load_gallery()

    def reset_filter(self) -> None:
        self._filter_loading = True
        for combo in (self.f_kind, self.f_quality):
            combo.setCurrentIndex(0)
        self.f_min.setValue(0)
        self.f_max.setValue(0)
        for cb in (self.f_green, self.f_landscape, self.f_unknown):
            cb.setChecked(False)
        self._filter_loading = False
        self._filter_changed()

    def update_actions(self) -> None:
        """Which search buttons work right now, why not, and what to do about it."""
        if not self.pid:
            return
        statuses = self.state.ctx.media.provider_status()
        line, need_key = sources_summary(statuses)
        self.sources_line.setText(line)
        usable = any(st.usable for st in statuses)
        total = len(self.coverage)
        if self.is_busy:
            why = "wait until the current task has finished"
        elif not total:
            why = "there are no scenes yet; write the script first (Script & Scenes)"
        elif not usable:
            why = "no media source is switched on; open 'Media sources & keys…'"
        else:
            why = ""
        set_enabled_why(self.btn_find, not why and bool(self.scene_id), why or "select a scene on the left first")
        set_enabled_why(self.btn_find_all, not why, why)
        set_enabled_why(self.btn_credits, bool(total), "there are no scenes yet")
        if not total:
            self.hint.show_hint(
                "No scenes yet. Footage is searched scene by scene, so write or paste the script first.",
                [("Go to Script & Scenes", lambda: self.state.request_page.emit("script"))],
            )
        elif not usable:
            self.hint.show_hint("All media sources are switched off.", [("Media sources & keys…", self.open_sources)])
        elif need_key:
            names = " and ".join(need_key)
            self.hint.show_hint(
                f"{names} {'is' if len(need_key) == 1 else 'are'} not searched yet because the free API key is "
                "missing. Add it for much more footage (or switch the source off to hide this tip).",
                [("Add API key…", self.open_sources)],
            )
        else:
            self.hint.clear()

    def open_sources(self) -> None:
        dlg = MediaSourcesDialog(self.state, self)
        dlg.card._on_change = self.update_actions
        dlg.exec()
        self.update_actions()

    def _update_summary(self) -> None:
        total = len(self.coverage)
        covered = sum(1 for c in self.coverage if c.approved and c.fraction >= 1)
        attention = sum(1 for c in self.coverage if c.needs_attention)
        self.summary.setText(
            f"{total} scene(s) · {covered} fully covered · {attention} need attention"
            if total
            else "Write the script first (Script & Scenes) — media is searched per scene."
        )

    # ------------------------------------------------------------------ discovery

    def _ai(self):
        try:
            p = self.state.ctx.ai.default()
            return p if p.available else None
        except Exception:
            log.exception("AI provider unavailable")
            return None

    def find_for_scene(self) -> None:
        sid, pid = self.scene_id, self.pid
        if not sid:
            return
        ai = self._ai()
        media = self.state.ctx.media

        def done(rep: DiscoveryReport) -> None:
            self.filter.setCurrentIndex(0)
            self._refresh_after_change()
            self.result.setText(report_text(rep))

        self.run_task(
            "Searching media sources…", lambda: media.discover_for_scene(pid, sid, ai=ai), done, "Media search failed"
        )

    def find_all(self) -> None:
        pid = self.pid
        scene_ids = [c.scene_id for c in self.coverage]
        if not scene_ids:
            return
        ai = self._ai()
        media = self.state.ctx.media
        cancel = threading.Event()
        self._find_cancel = cancel
        bridge = self.bridge

        def work():
            reports, errors = [], []
            for i, sid in enumerate(scene_ids):
                if cancel.is_set():
                    break
                bridge.status.emit(f"Searching scene {i + 1} of {len(scene_ids)}…")
                try:
                    reports.append(media.discover_for_scene(pid, sid, ai=ai, cancel=cancel))
                except DownloadCancelled:
                    break
                except Exception as exc:
                    errors.append(f"Scene {i + 1}: {exc}")
            return reports, errors

        def done(result) -> None:
            self.btn_stop.hide()
            reports, errors = result
            self._refresh_after_change()
            added = sum(r.added for r in reports)
            attention = [r.stable_key.replace("scene_", "") for r in reports if r.needs_attention]
            text = f"Searched {len(reports)} scene(s): {added} suggestion(s) added."
            if attention:
                text += f" Scenes needing manual attention: {', '.join(attention)}."
            if cancel.is_set():
                text += " Stopped before all scenes were searched."
            if errors:
                text += "\n" + "\n".join(errors[:5])
            self.result.setText(text)

        self.btn_stop.show()
        self.run_task("Searching media for all scenes…", work, done, "Media search failed")

    def _stop_find(self) -> None:
        if self._find_cancel is not None:
            self._find_cancel.set()
            self.busy_label.setText("Stopping after the current scene…")

    # ------------------------------------------------------------------ review

    def approve(self) -> None:
        a, sid = self.detail.asset, self.scene_id
        if a is None or a.scene_id is None:
            return
        try:
            res = self.state.ctx.media.approve(self.pid, a.scene_id, a.id)
        except LicenseAcknowledgementRequired as exc:
            lic = exc.license
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("License conditions")
            box.setText(f"<b>{lic.name}</b> has conditions you must follow:")
            box.setInformativeText(lic.notes + "\n\nDo you confirm that your use will follow these conditions?")
            yes = box.addButton("I confirm — approve", QMessageBox.ButtonRole.AcceptRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.exec()
            if box.clickedButton() is not yes:
                return
            res = self.guarded(
                "Could not approve", lambda: self.state.ctx.media.approve(self.pid, a.scene_id, a.id, True)
            )
            if res is None:
                return
        except Exception as exc:
            show_error(self, "Could not approve", exc)
            return
        self._refresh_after_change(res.id)
        if sid and res.origin == "provider" and res.download_status != "done":
            self.start_download(res.id)

    def _decide(self, what: str) -> None:
        a = self.detail.asset
        if a is None or a.scene_id is None:
            return
        fn = self.state.ctx.media.reject if what == "reject" else self.state.ctx.media.reset_review
        res = self.guarded("Could not update the item", lambda: fn(self.pid, a.scene_id, a.id))
        if res is not None:
            self._refresh_after_change(res.id)

    def unlink(self) -> None:
        a = self.detail.asset
        if a is None or a.scene_id is None:
            return
        self.guarded("Could not remove", lambda: self.state.ctx.media.unassign(self.pid, a.scene_id, a.id))
        self._refresh_after_change()

    def _assign(self, asset_id: str, scene_id: str) -> None:
        res = self.guarded("Could not assign", lambda: self.state.ctx.media.assign(self.pid, asset_id, scene_id))
        if res is not None:
            cov = next((c for c in self.coverage if c.scene_id == scene_id), None)
            state = "approved" if res.link_approval == "approved" else "added for review"
            self.result.setText(f"“{_short(res.title, 50)}” {state} in scene {cov.order_index + 1 if cov else ''}.")
            self._refresh_after_change()

    # ------------------------------------------------------------------ downloads

    def _resume_pending(self) -> None:
        try:
            pending = self.state.ctx.media.pending_downloads(self.pid)
        except Exception:
            log.exception("pending downloads")
            return
        for aid in pending:
            self.start_download(aid)
        if pending:
            self.result.setText(f"Resuming {len(pending)} interrupted download(s)…")

    def start_download(self, asset_id: str) -> None:
        if asset_id in self._downloading or not self.pid:
            return
        pid = self.pid
        media = self.state.ctx.media
        bridge = self.bridge
        last = {"pct": -1}

        def progress(done: int, total: int | None) -> None:
            pct = int(done * 100 / total) if total else done // 2_000_000
            if pct != last["pct"]:
                last["pct"] = pct
                bridge.progress.emit(asset_id, done, total)

        def finished(_res) -> None:
            self._downloading.discard(asset_id)
            self._refresh_after_change(self.detail.asset.id if self.detail.asset else None)

        def failed(exc, _tb) -> None:
            self._downloading.discard(asset_id)
            self._refresh_after_change(self.detail.asset.id if self.detail.asset else None)
            if not isinstance(exc, DownloadCancelled):
                self.result.setText(f"Download failed: {exc}")

        self._downloading.add(asset_id)
        if self.detail.asset and self.detail.asset.id == asset_id:
            self.detail.show_asset(self.detail.asset, downloading=True)
        run_in_background(lambda: media.download(pid, asset_id, progress), finished, failed, owner=self)

    def _on_progress(self, asset_id: str, done, total) -> None:
        if self.detail.asset and self.detail.asset.id == asset_id:
            self.detail.set_progress(done, total)

    # ------------------------------------------------------------------ import / preview / credits

    def import_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Import media files",
            "",
            "Media (*.mp4 *.mov *.m4v *.mkv *.webm *.avi *.mts *.jpg *.jpeg *.png *.webp *.tif *.tiff "
            "*.mp3 *.wav *.m4a *.flac *.ogg);;All files (*)",
        )
        if not files:
            return
        dlg = ImportDialog(self, files, self.coverage, self.scene_id)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        pid, code, creator, sid = self.pid, dlg.license.currentData(), dlg.creator.text(), dlg.scene.currentData()
        media = self.state.ctx.media

        def done(assets) -> None:
            self._refresh_after_change(assets[0].id if assets else None)
            msg = f"Imported {len(assets)} of {len(files)} file(s)."
            if len(assets) < len(files):
                msg += " Some files were skipped (unsupported, unreadable or already in the project)."
            self.result.setText(msg)

        self.run_task(
            "Copying files…",
            lambda: media.import_local(pid, [Path(f) for f in files], code, sid, creator or None),
            done,
            "Import failed",
        )

    def play_preview(self) -> None:
        a = self.detail.asset
        if a is None:
            return
        pid = self.pid
        media = self.state.ctx.media

        def done(src) -> None:
            if not src:
                self.detail.dl_status.setText("No preview is available for this item.")
                return
            if self.detail.asset and self.detail.asset.id == a.id:
                self.detail.play(src)

        run_in_background(
            lambda: media.resolve_preview(pid, a.id),
            done,
            lambda exc, _tb: show_error(self, "Preview failed", exc),
            owner=self,
        )

    def show_credits(self) -> None:
        text = self.guarded("Could not build credits", lambda: self.state.ctx.media.credits(self.pid))
        if text is not None:
            CreditsDialog(self, text).exec()


def _style_scene_item(item: QListWidgetItem, c: SceneCoverage) -> None:
    pct = round(c.fraction * 100)
    line2 = f"{pct}% covered · {c.approved} approved · {c.candidates} to review"
    if c.needs_attention:
        line2 = "⚠ needs attention: no suitable media"
    item.setText(f"{c.order_index + 1:03d} · {c.title or '(untitled)'}\n{line2}")
    item.setData(Qt.ItemDataRole.UserRole, c.scene_id)
    item.setToolTip(
        f"Narration ≈ {fmt_s(c.est_duration_s)}, approved visuals ≈ {fmt_s(c.covered_s)} "
        "(each approved image counts as about 5 s)"
    )
    if c.needs_attention:
        item.setForeground(QColor(BAD))
    elif c.approved and c.fraction >= 1:
        item.setForeground(QColor(OK))
    else:
        item.setForeground(QColor("#E6E8EC"))


def _short(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"
