"""Research page: sources (Wikipedia, web pages, manual), fact review, verification and consistency checks."""

from __future__ import annotations

from datetime import datetime

from pydantic import ValidationError as PydValidationError
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from documentary_studio.projects.schemas import SUPPORTED_LANGUAGES
from documentary_studio.research.service import (
    SOURCE_TYPES,
    ItemCreate,
    ItemDTO,
    ItemUpdate,
    SourceCreate,
    SourceDTO,
)
from documentary_studio.ui.pages.base import ProjectPage
from documentary_studio.ui.theme import BAD, MUTED, OK, WARN
from documentary_studio.ui.widgets.common import muted, primary_button, set_enabled_why, show_error
from documentary_studio.ui.widgets.errors import format_validation_error
from documentary_studio.ui.workers import run_in_background

VERIFICATION_LABELS = {
    "verified": ("Verified", OK),
    "single_source": ("Single source", MUTED),
    "uncertain": ("Uncertain", WARN),
    "contradicted": ("Contradicted", BAD),
}
KINDS = ["fact", "date", "figure", "quote", "claim"]


def _ro_item(text: str) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return it


# ------------------------------------------------------------------------------------------- dialogs


class WikipediaDialog(QDialog):
    def __init__(self, page: ResearchPage, default_lang: str) -> None:
        super().__init__(page)
        self.page = page
        self.setWindowTitle("Search Wikipedia")
        self.resize(640, 480)
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("e.g. Artemis program")
        self.lang = QComboBox()
        for code, name in SUPPORTED_LANGUAGES.items():
            self.lang.addItem(name, code)
        self.lang.setCurrentIndex(max(0, self.lang.findData(default_lang)))
        self.btn_search = primary_button("Search")
        row.addWidget(self.query, 1)
        row.addWidget(self.lang)
        row.addWidget(self.btn_search)
        lay.addLayout(row)
        self.results = QListWidget()
        lay.addWidget(self.results, 1)
        self.info = muted("Tick articles to add them as sources. Their text is stored in the project for fact review.")
        lay.addWidget(self.info)
        buttons = QDialogButtonBox()
        self.btn_add = buttons.addButton("Add selected", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        self.btn_add.clicked.connect(self.accept)
        lay.addWidget(buttons)
        self.btn_search.clicked.connect(self.search)
        self.query.returnPressed.connect(self.search)

    def search(self) -> None:
        q, lang = self.query.text().strip(), self.lang.currentData()
        if not q:
            return
        self.btn_search.setEnabled(False)
        self.info.setText("Searching…")

        def done(results):
            self.btn_search.setEnabled(True)
            self.results.clear()
            for r in results:
                item = QListWidgetItem(f"{r.title}\n    {r.snippet[:150]}")
                item.setData(Qt.ItemDataRole.UserRole, r.title)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Unchecked)
                self.results.addItem(item)
            self.info.setText(f"{len(results)} result(s)." if results else "No results.")

        def fail(exc, _tb):
            from documentary_studio.research.http import is_wikipedia_refusal

            self.btn_search.setEnabled(True)
            self.info.setText("")
            if is_wikipedia_refusal(exc) and self.page.ask_contact():
                self.search()
                return
            show_error(self, "Wikipedia search failed", exc)

        research = self.page.state.ctx.research
        run_in_background(lambda: research.search_wikipedia(q, lang), done, fail, owner=self)

    def selected_titles(self) -> list[str]:
        return [
            self.results.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.results.count())
            if self.results.item(i).checkState() == Qt.CheckState.Checked
        ]


class SourceDialog(QDialog):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add source manually")
        self.resize(620, 560)
        self.data: SourceCreate | None = None
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://… (or a reference such as a book's ISBN URL)")
        self.title = QLineEdit()
        self.publisher = QLineEdit()
        self.author = QLineEdit()
        self.date = QLineEdit()
        self.date.setPlaceholderText("YYYY-MM-DD (optional)")
        self.stype = QComboBox()
        self.stype.addItem("Detect from address", None)
        for t in SOURCE_TYPES:
            self.stype.addItem(t.capitalize(), t)
        self.notes = QLineEdit()
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText(
            "Optional: paste the relevant text from the source so facts can be extracted and checked against it."
        )
        for label, w in (
            ("Address *", self.url),
            ("Title", self.title),
            ("Publisher", self.publisher),
            ("Author", self.author),
            ("Published", self.date),
            ("Type", self.stype),
            ("Notes", self.notes),
        ):
            form.addRow(label, w)
        lay.addLayout(form)
        lay.addWidget(QLabel("Source text"))
        lay.addWidget(self.text, 1)
        self.error = QLabel()
        self.error.setStyleSheet(f"color:{BAD};")
        lay.addWidget(self.error)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _ok(self) -> None:
        published = None
        if self.date.text().strip():
            try:
                published = datetime.fromisoformat(self.date.text().strip())
            except ValueError:
                self.error.setText("Published date must be YYYY-MM-DD.")
                return
        try:
            self.data = SourceCreate(
                url=self.url.text().strip(),
                title=self.title.text().strip(),
                publisher=self.publisher.text().strip() or None,
                author=self.author.text().strip() or None,
                published_at=published,
                source_type=self.stype.currentData(),
                notes=self.notes.text().strip(),
                text=self.text.toPlainText(),
            )
        except PydValidationError:
            self.error.setText("Please enter the source address.")
            return
        self.accept()


class FactDialog(QDialog):
    def __init__(
        self, parent: QWidget, sources: list[SourceDTO], item: ItemDTO | None = None, default_source: str | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit fact" if item else "Add fact")
        self.resize(620, 440)
        self.item = item
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.source = QComboBox()
        for s in sources:
            self.source.addItem(s.title[:90], s.id)
        sel = item.source_id if item else default_source
        if sel:
            self.source.setCurrentIndex(max(0, self.source.findData(sel)))
        self.source.setEnabled(item is None)
        self.kind = QComboBox()
        self.kind.addItems(KINDS)
        self.text = QPlainTextEdit()
        self.excerpt = QPlainTextEdit()
        self.excerpt.setPlaceholderText("Supporting passage copied from the source (recommended)")
        self.excerpt.setFixedHeight(70)
        self.date = QLineEdit()
        self.date.setPlaceholderText("e.g. 2022-11-16 or 1969")
        self.verification = QComboBox()
        for key, (label, _c) in VERIFICATION_LABELS.items():
            self.verification.addItem(label, key)
        if item:
            self.kind.setCurrentText(item.kind)
            self.text.setPlainText(item.text)
            self.excerpt.setPlainText(item.excerpt or "")
            self.excerpt.setReadOnly(True)
            self.date.setText(item.event_date or "")
            self.verification.setCurrentIndex(max(0, self.verification.findData(item.verification)))
        else:
            self.verification.setCurrentIndex(self.verification.findData("single_source"))
        form.addRow("Source", self.source)
        form.addRow("Kind", self.kind)
        form.addRow("Statement *", self.text)
        form.addRow("Excerpt", self.excerpt)
        form.addRow("Event date", self.date)
        form.addRow("Verification", self.verification)
        lay.addLayout(form)
        self.error = QLabel()
        self.error.setStyleSheet(f"color:{BAD};")
        lay.addWidget(self.error)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _ok(self) -> None:
        if self.source.currentData() is None:
            self.error.setText("Add a source first — every fact must cite one.")
            return
        if len(self.text.toPlainText().strip()) < 3:
            self.error.setText("Enter the statement.")
            return
        self.accept()

    def create_data(self) -> ItemCreate:
        return ItemCreate(
            source_id=self.source.currentData(),
            kind=self.kind.currentText(),
            text=self.text.toPlainText().strip(),
            excerpt=self.excerpt.toPlainText().strip() or None,
            event_date=self.date.text().strip() or None,
            verification=self.verification.currentData(),
        )

    def update_data(self) -> ItemUpdate:
        return ItemUpdate(
            kind=self.kind.currentText(),
            text=self.text.toPlainText().strip(),
            event_date=self.date.text().strip() or None,
            verification=self.verification.currentData(),
        )


# ------------------------------------------------------------------------------------------- page


class ResearchPage(ProjectPage):
    title_text = "Research"

    def __init__(self, state) -> None:
        super().__init__(state)
        self.sources: list[SourceDTO] = []
        self.items: list[ItemDTO] = []
        lay = QVBoxLayout(self.content)
        lay.setContentsMargins(0, 0, 0, 0)

        from documentary_studio.ui.pages.research_assistant import ResearchAssistant

        self.assistant = ResearchAssistant(self)
        lay.addWidget(self.assistant)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Or by hand:"))
        self.btn_wiki = QPushButton("Search Wikipedia…")
        self.btn_url = QPushButton("Import web page…")
        self.btn_manual = QPushButton("Add source manually…")
        self.btn_del_source = QPushButton("Delete source")
        self.ai_label = muted("", wrap=False)
        for b in (self.btn_wiki, self.btn_url, self.btn_manual, self.btn_del_source):
            bar.addWidget(b)
        bar.addStretch(1)
        bar.addWidget(self.ai_label)
        lay.addLayout(bar)

        vsplit = QSplitter(Qt.Orientation.Vertical)
        hsplit = QSplitter(Qt.Orientation.Horizontal)
        self.src_table = QTableWidget(0, 4)
        self.src_table.setHorizontalHeaderLabels(["Source", "Type", "Facts", "Published"])
        self._table_defaults(self.src_table, stretch_col=0)
        self.src_table.itemSelectionChanged.connect(self._source_selected)
        hsplit.addWidget(self.src_table)

        detail = QWidget()
        dl = QVBoxLayout(detail)
        dl.setContentsMargins(8, 0, 0, 0)
        self.src_title = QLabel()
        self.src_title.setWordWrap(True)
        self.src_title.setOpenExternalLinks(True)
        self.src_title.setStyleSheet("font-weight:600;")
        self.src_meta = muted("")
        self.src_text = QPlainTextEdit()
        self.src_text.setReadOnly(True)
        self.src_text.setPlaceholderText("No stored text for this source.")
        db = QHBoxLayout()
        self.btn_extract = primary_button("Find facts")
        self.btn_add_fact = QPushButton("Add fact…")
        self.btn_add_text = QPushButton("Paste text…")
        db.addWidget(self.btn_extract)
        db.addWidget(self.btn_add_fact)
        db.addWidget(self.btn_add_text)
        db.addStretch(1)
        dl.addWidget(self.src_title)
        dl.addWidget(self.src_meta)
        dl.addWidget(self.src_text, 1)
        dl.addLayout(db)
        hsplit.addWidget(detail)
        hsplit.setSizes([420, 520])
        vsplit.addWidget(hsplit)

        facts = QWidget()
        fl = QVBoxLayout(facts)
        fl.setContentsMargins(0, 6, 0, 0)
        fb = QHBoxLayout()
        fb.addWidget(QLabel("Facts"))
        self.filter = QComboBox()
        self.filter.addItems(["All facts", "Needs review", "Approved", "Contradicted", "Selected source only"])
        fb.addWidget(self.filter)
        fb.addStretch(1)
        self.btn_approve = primary_button("Approve")
        self.btn_unapprove = QPushButton("Unapprove")
        self.btn_edit_fact = QPushButton("Edit…")
        self.btn_del_fact = QPushButton("Delete")
        self.btn_consistency = QPushButton("Check consistency")
        for b in (self.btn_approve, self.btn_unapprove, self.btn_edit_fact, self.btn_del_fact, self.btn_consistency):
            fb.addWidget(b)
        fl.addLayout(fb)
        self.fact_table = QTableWidget(0, 5)
        self.fact_table.setHorizontalHeaderLabels(["Approved", "Statement", "Date", "Verification", "Source"])
        self._table_defaults(self.fact_table, stretch_col=1, multi=True)
        self.fact_table.doubleClicked.connect(lambda _i: self.edit_fact())
        self.fact_table.itemSelectionChanged.connect(self._fact_selected)
        fl.addWidget(self.fact_table, 1)
        self.excerpt_label = muted("")
        fl.addWidget(self.excerpt_label)
        vsplit.addWidget(facts)
        vsplit.setSizes([330, 380])
        lay.addWidget(vsplit, 1)

        self.register_busy(
            self.btn_wiki,
            self.btn_url,
            self.btn_manual,
            self.btn_del_source,
            self.btn_extract,
            self.btn_consistency,
            self.btn_add_text,
        )
        self.btn_wiki.clicked.connect(self.search_wikipedia)
        self.btn_url.clicked.connect(self.import_url)
        self.btn_manual.clicked.connect(self.add_manual)
        self.btn_del_source.clicked.connect(self.delete_source)
        self.btn_extract.clicked.connect(self.extract_facts)
        self.btn_add_fact.clicked.connect(self.add_fact)
        self.btn_add_text.clicked.connect(self.paste_text)
        self.btn_approve.clicked.connect(lambda: self.set_approved(True))
        self.btn_unapprove.clicked.connect(lambda: self.set_approved(False))
        self.btn_edit_fact.clicked.connect(self.edit_fact)
        self.btn_del_fact.clicked.connect(self.delete_facts)
        self.btn_consistency.clicked.connect(self.check_consistency)
        self.filter.currentIndexChanged.connect(self._fill_facts)
        self._source_selected()

    @staticmethod
    def _table_defaults(t: QTableWidget, stretch_col: int, multi: bool = False) -> None:
        t.verticalHeader().setVisible(False)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
            if multi
            else QAbstractItemView.SelectionMode.SingleSelection
        )
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        h = t.horizontalHeader()
        for c in range(t.columnCount()):
            h.setSectionResizeMode(
                c, QHeaderView.ResizeMode.Stretch if c == stretch_col else QHeaderView.ResizeMode.ResizeToContents
            )
        t.setWordWrap(False)

    # ---------------------------------------------------------------- data

    def reload(self, keep_source: str | None = None) -> None:
        if not self.pid:
            return
        ctx = self.state.ctx
        provider = ctx.ai.default()
        self.ai_label.setText(
            f"AI: {provider.display_name}" + (f" · {getattr(provider, 'model', '')}" if provider.available else "")
        )
        sel = keep_source or self.current_source_id()
        self.sources = ctx.research.list_sources(self.pid)
        self.items = ctx.research.list_items(self.pid)
        self.src_table.blockSignals(True)
        self.src_table.setRowCount(len(self.sources))
        for r, s in enumerate(self.sources):
            self.src_table.setItem(r, 0, _ro_item(s.title))
            self.src_table.setItem(r, 1, _ro_item(s.source_type))
            self.src_table.setItem(r, 2, _ro_item(str(s.item_count)))
            self.src_table.setItem(r, 3, _ro_item(f"{s.published_at:%Y-%m-%d}" if s.published_at else "—"))
            if s.id == sel:
                self.src_table.selectRow(r)
        self.src_table.blockSignals(False)
        self._source_selected()
        self._fill_facts()
        approved = sum(i.approved for i in self.items)
        contradicted = sum(i.verification == "contradicted" for i in self.items)
        self.summary.setText(
            f"{len(self.sources)} sources · {len(self.items)} facts · {approved} approved · "
            f"{contradicted} contradicted. Only approved facts are used to write the script."
        )
        self.assistant.reload()

    def update_actions(self) -> None:
        self.assistant.update_actions()

    def ask_contact(self) -> bool:
        """Wikipedia refused us: ask once for a contact address (Wikimedia's rule for apps), save it, retry."""
        from PySide6.QtWidgets import QLineEdit

        text, ok = QInputDialog.getText(
            self,
            "Wikipedia asks who is calling",
            "Wikipedia needs no API key, but it only answers apps that give a contact address.\n"
            "Enter your e-mail address. It is saved in Settings → Web research contact and sent only to\n"
            "Wikipedia and to websites you import pages from, never anywhere else.",
            QLineEdit.EchoMode.Normal,
            self.state.ctx.settings.settings.http_contact or "",
        )
        text = text.strip()
        if not ok or ("@" not in text and not text.startswith("http")):
            return False
        self.state.ctx.settings.update(http_contact=text)
        return True

    def run_web_task(self, text: str, fn, on_done, error_title: str, retry) -> None:
        """Like run_task, but a Wikipedia refusal asks for the contact address and retries once."""
        from documentary_studio.research.http import is_wikipedia_refusal

        self.set_busy(text)

        def done(result):
            self.set_busy(None)
            on_done(result)

        def fail(exc, _tb):
            self.set_busy(None)
            if is_wikipedia_refusal(exc) and not getattr(self, "_asked_contact", False):
                self._asked_contact = True
                if self.ask_contact():
                    retry()
                    return
            show_error(self, error_title, exc)

        run_in_background(fn, done, fail, owner=self)

    def current_source_id(self) -> str | None:
        rows = self.src_table.selectionModel().selectedRows()
        return self.sources[rows[0].row()].id if rows and rows[0].row() < len(self.sources) else None

    def current_source(self) -> SourceDTO | None:
        sid = self.current_source_id()
        return next((s for s in self.sources if s.id == sid), None)

    def _source_selected(self) -> None:
        src = self.current_source()
        for b in (self.btn_del_source, self.btn_extract, self.btn_add_text):
            set_enabled_why(b, src is not None, "select a source in the list first")
        if src is None:
            self.src_title.setText("Select a source")
            self.src_meta.setText("")
            self.src_text.setPlainText("")
            return
        self.src_title.setText(f'<a href="{src.url}" style="color:#E8A33D">{src.title}</a>')
        meta = [src.source_type.capitalize(), f"reliability {src.reliability}/5"]
        if src.publisher:
            meta.append(src.publisher)
        if src.author:
            meta.append(src.author)
        if src.published_at:
            meta.append(
                ("revised " if src.source_type == "encyclopedia" else "published ") + f"{src.published_at:%Y-%m-%d}"
            )
        if src.accessed_at:
            meta.append(f"accessed {src.accessed_at:%Y-%m-%d}")
        self.src_meta.setText(" · ".join(meta) + (f"\n{src.notes}" if src.notes else ""))
        self.src_text.setPlainText(self.state.ctx.research.get_source_text(self.pid, src.id) if self.pid else "")
        self.btn_extract.setText("Find facts (AI)" if self.state.ctx.ai.default().available else "Find facts")
        if self.filter.currentIndex() == 4:
            self._fill_facts()

    def visible_items(self) -> list[ItemDTO]:
        f = self.filter.currentIndex()
        sid = self.current_source_id()
        return [
            i
            for i in self.items
            if (
                f == 0
                or (f == 1 and not i.approved)
                or (f == 2 and i.approved)
                or (f == 3 and i.verification == "contradicted")
                or (f == 4 and i.source_id == sid)
            )
        ]

    def _fill_facts(self) -> None:
        rows = self.visible_items()
        self._shown_items = rows
        self.fact_table.setRowCount(len(rows))
        for r, it in enumerate(rows):
            self.fact_table.setItem(r, 0, _ro_item("✓" if it.approved else ""))
            text = _ro_item(it.text)
            text.setToolTip(it.text)
            self.fact_table.setItem(r, 1, text)
            self.fact_table.setItem(r, 2, _ro_item(it.event_date or ""))
            label, color = VERIFICATION_LABELS.get(it.verification, (it.verification, MUTED))
            v = _ro_item(label)
            v.setForeground(QColor(color))
            self.fact_table.setItem(r, 3, v)
            self.fact_table.setItem(r, 4, _ro_item(it.source_title[:40]))
        self._fact_selected()

    def selected_items(self) -> list[ItemDTO]:
        shown = getattr(self, "_shown_items", [])
        return [shown[i.row()] for i in self.fact_table.selectionModel().selectedRows() if i.row() < len(shown)]

    def _fact_selected(self) -> None:
        sel = self.selected_items()
        for b in (self.btn_approve, self.btn_unapprove, self.btn_del_fact):
            set_enabled_why(b, bool(sel), "select one or more facts in the table first")
        set_enabled_why(self.btn_edit_fact, len(sel) == 1, "select exactly one fact to edit")
        if len(sel) == 1 and sel[0].excerpt:
            self.excerpt_label.setText(f"Excerpt: “{sel[0].excerpt[:400]}”")
        else:
            self.excerpt_label.setText("")

    # ---------------------------------------------------------------- actions

    def _after_change(self, keep_source: str | None = None) -> None:
        self.reload(keep_source)
        self.state.notify_changed()

    def search_wikipedia(self) -> None:
        lang = self.state.ctx.projects.get_details(self.pid).language
        dlg = WikipediaDialog(self, lang)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        titles, wlang, pid = dlg.selected_titles(), dlg.lang.currentData(), self.pid
        if not titles:
            return
        research = self.state.ctx.research

        def work():
            added, errors = [], []
            for t in titles:
                try:
                    added.append(research.add_wikipedia_article(pid, t, wlang))
                except Exception as exc:
                    errors.append(f"{t}: {exc}")
            return added, errors

        def done(res):
            added, errors = res
            self._after_change(added[-1].id if added else None)
            if errors:
                QMessageBox.warning(self, "Some articles were not added", "\n".join(errors))

        self.run_task("Adding Wikipedia articles…", work, done)

    def import_url(self) -> None:
        url, ok = QInputDialog.getText(self, "Import web page", "Web page address (https://…):")
        if not ok or not url.strip():
            return
        pid = self.pid
        self.run_task(
            "Importing page…",
            lambda: self.state.ctx.research.import_url(pid, url),
            lambda src: self._after_change(src.id),
            "Cannot import page",
        )

    def add_manual(self) -> None:
        dlg = SourceDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted or dlg.data is None:
            return
        src = self.guarded("Cannot add source", lambda: self.state.ctx.research.add_source(self.pid, dlg.data))
        if src:
            self._after_change(src.id)

    def paste_text(self) -> None:
        src = self.current_source()
        if src is None:
            return
        if src.has_text:
            QMessageBox.information(self, "Source text", "This source already has stored text.")
            return
        text, ok = QInputDialog.getMultiLineText(self, "Source text", "Paste the relevant text from this source:")
        if not ok or not text.strip():
            return
        self.guarded("Cannot save text", lambda: self.state.ctx.research.set_source_text(self.pid, src.id, text))
        self._after_change(src.id)

    def delete_source(self) -> None:
        src = self.current_source()
        if src is None:
            return
        msg = f"Delete the source “{src.title}”?"
        if src.item_count:
            msg += f"\n\n{src.item_count} fact(s) cite this source and will be deleted too."
        if QMessageBox.question(self, "Delete source", msg) != QMessageBox.StandardButton.Yes:
            return
        self.guarded(
            "Cannot delete source", lambda: self.state.ctx.research.delete_source(self.pid, src.id, delete_items=True)
        )
        self._after_change()

    def extract_facts(self) -> None:
        src = self.current_source()
        if src is None:
            return
        provider = self.state.ctx.ai.default()
        use_ai = provider.available
        if (
            use_ai
            and provider.is_paid
            and (
                QMessageBox.question(
                    self,
                    "Find facts with AI",
                    f"This sends the stored text of “{src.title}” to {provider.display_name} to extract facts. "
                    "This uses paid API tokens.\n\nContinue?",
                )
                != QMessageBox.StandardButton.Yes
            )
        ):
            return
        pid, research = self.pid, self.state.ctx.research

        def done(res):
            self._after_change(src.id)
            note = (
                "Rule-based extraction (sentences with dates or numbers) was used because no AI provider is configured."
                if res.method == "heuristic"
                else ""
            )
            extra = (
                f"\n{res.discarded_unverifiable} AI suggestion(s) were discarded because their excerpt was not "
                "found in the source text."
                if res.discarded_unverifiable
                else ""
            )
            QMessageBox.information(
                self,
                "Facts found",
                f"{res.added} new fact(s) added for review ({res.duplicates} duplicate(s) skipped).{extra}\n{note}",
            )

        self.run_task(
            "Finding facts…",
            lambda: research.extract_facts(pid, src.id, provider if use_ai else None),
            done,
            "Fact extraction failed",
        )

    def add_fact(self) -> None:
        if not self.sources:
            QMessageBox.information(self, "Add fact", "Add a source first — every fact must cite a source.")
            return
        dlg = FactDialog(self, self.sources, default_source=self.current_source_id())
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.guarded("Cannot add fact", lambda: self.state.ctx.research.add_item(self.pid, dlg.create_data()))
            self._after_change(self.current_source_id())

    def edit_fact(self) -> None:
        sel = self.selected_items()
        if len(sel) != 1:
            return
        dlg = FactDialog(self, self.sources, item=sel[0])
        if dlg.exec() == QDialog.DialogCode.Accepted:
            try:
                upd = dlg.update_data()
            except PydValidationError as err:
                show_error(self, "Invalid fact", format_validation_error(err))
                return
            self.guarded("Cannot save fact", lambda: self.state.ctx.research.update_item(self.pid, sel[0].id, upd))
            self._after_change(self.current_source_id())

    def set_approved(self, approved: bool) -> None:
        ids = [i.id for i in self.selected_items()]
        contradicted = [i for i in self.selected_items() if i.verification == "contradicted"]
        if (
            approved
            and contradicted
            and QMessageBox.question(
                self,
                "Approve contradicted facts?",
                f"{len(contradicted)} selected fact(s) are marked as contradicted by another fact. Approve anyway?",
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        self.guarded("Cannot update facts", lambda: self.state.ctx.research.set_approved(self.pid, ids, approved))
        self._after_change(self.current_source_id())

    def delete_facts(self) -> None:
        ids = [i.id for i in self.selected_items()]
        if (
            ids
            and QMessageBox.question(self, "Delete facts", f"Delete {len(ids)} fact(s)?")
            == QMessageBox.StandardButton.Yes
        ):
            self.guarded("Cannot delete facts", lambda: self.state.ctx.research.delete_items(self.pid, ids))
            self._after_change(self.current_source_id())

    def check_consistency(self) -> None:
        research, pid = self.state.ctx.research, self.pid
        report = self.guarded("Consistency check failed", lambda: research.analyze_consistency(pid))
        if report is None:
            return
        if not report.findings:
            QMessageBox.information(self, "Consistency", "No contradictions or corroborations were detected.")
            return
        by_id = {i.id: i for i in self.items}
        lines = []
        for f in report.findings[:30]:
            a, b = by_id.get(f.item_a), by_id.get(f.item_b)
            if a and b:
                tag = "⚠ Contradiction" if f.kind == "contradiction" else "✓ Corroborated"
                lines.append(f"{tag}: {f.reason}\n  • {a.text[:120]}\n  • {b.text[:120]}")
        more = f"\n…and {len(report.findings) - 30} more." if len(report.findings) > 30 else ""
        answer = QMessageBox.question(
            self,
            "Consistency check",
            f"{report.contradictions} possible contradiction(s), {report.corroborations} corroboration(s):\n\n"
            + "\n\n".join(lines)
            + more
            + "\n\nMark these facts accordingly (contradicted / verified)?",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.guarded("Cannot update facts", lambda: research.apply_consistency(pid, report))
            self._after_change(self.current_source_id())
