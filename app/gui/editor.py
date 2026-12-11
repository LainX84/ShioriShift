"""Editor affiancato: originale e traduzione dei segmenti elencati nel report, modificabili."""

from __future__ import annotations

from dataclasses import replace
import logging

from lxml import etree
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from app.engine.corrections import Report, ReportItem, apply_corrections, check_correction, original_segment, tag_hint
from app.epub.book import EpubBook
from app.epub.segmenter import Segment, strip_tags
from app.gui.state import AppState
from app.gui.widgets import Banner, button, label, run_task
from app.i18n import t

log = logging.getLogger(__name__)


class CorrectionEditor(QDialog):
    def __init__(self, state: AppState, report: Report, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.state = state
        self.report = report
        self._book: EpubBook | None = None
        self._segments: dict[int, Segment | None] = {}
        self._current: ReportItem | None = None
        self._busy = False
        self._work_key = f"editor-{id(self)}"
        self.finished.connect(lambda _=0: self.state.set_open_work(self._work_key, None))
        self.setWindowTitle(t("Correggi i segmenti — {name}", name=report.output_path.name))
        self.resize(1180, 720)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)
        self.header = label("", "h3", wrap=True)
        root.addWidget(self.header)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.items = QListWidget()
        self.items.setMinimumWidth(280)
        self.items.currentRowChanged.connect(self._select)
        split.addWidget(self.items)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(8, 0, 0, 0)
        rv.setSpacing(8)
        self.reason = label("", "muted", wrap=True)
        rv.addWidget(self.reason)
        texts = QSplitter(Qt.Orientation.Horizontal)
        left_box, right_box = QWidget(), QWidget()
        lv, tv = QVBoxLayout(left_box), QVBoxLayout(right_box)
        lv.setContentsMargins(0, 0, 4, 0)
        tv.setContentsMargins(4, 0, 0, 0)
        lv.addWidget(label(t("Originale"), "faint"))
        self.source = QPlainTextEdit()
        self.source.setReadOnly(True)
        lv.addWidget(self.source)
        tv.addWidget(label(t("Traduzione (modificabile)"), "faint"))
        self.target = QPlainTextEdit()
        self.target.textChanged.connect(self._edited)
        tv.addWidget(self.target)
        texts.addWidget(left_box)
        texts.addWidget(right_box)
        rv.addWidget(texts, 1)
        self.hint = label("", "faint", wrap=True)
        rv.addWidget(self.hint)
        self.check = label("", "muted", wrap=True)
        rv.addWidget(self.check)
        tools = QHBoxLayout()
        self.retranslate_btn = button(t("Ritraduci con il motore"), None, self._retranslate,
                                      tooltip=t("Chiede di nuovo la traduzione di questo segmento al motore in uso."))
        tools.addWidget(self.retranslate_btn)
        tools.addWidget(button(t("Lascia l'originale"), None, self._keep_original,
                               tooltip=t("Segna il testo originale come corretto (nomi, titoli, righe di copyright…).")))
        tools.addWidget(button(t("Annulla modifica"), "ghost", self._revert))
        tools.addStretch(1)
        rv.addLayout(tools)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        split.setSizes([320, 860])
        root.addWidget(split, 1)

        self.banner = Banner()
        root.addWidget(self.banner)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(button(t("Chiudi"), "ghost", self.close))
        self.save_btn = button("", "primary", self.save)
        bottom.addWidget(self.save_btn)
        root.addLayout(bottom)

        self._fill()

    # ----------------------------------------------------------------- list
    def _fill(self) -> None:
        self.items.blockSignals(True)
        self.items.clear()
        for item in self.report.items:
            row = QListWidgetItem(self._row_text(item))
            row.setToolTip(strip_tags(item.source)[:300])
            self.items.addItem(row)
        self.items.blockSignals(False)
        self.header.setText(t("{n} segmenti da controllare in {name}", n=len(self.report.items), name=self.report.output_path.name))
        self._update_save()
        if self.report.items:
            self.items.setCurrentRow(0)
        else:
            self._current = None
            for w in (self.source, self.target):
                w.blockSignals(True)
                w.setPlainText("")
                w.blockSignals(False)
            self.reason.setText(t("Nessun segmento da correggere."))

    def _row_text(self, item: ReportItem) -> str:
        where = t("Titolo del libro") if item.kind == "title" else item.doc.rsplit("/", 1)[-1]
        mark = "✎ " if item.edited is not None else ""
        return f"{mark}{where} · {strip_tags(item.source)[:60]}"

    def _update_save(self) -> None:
        n = sum(1 for i in self.report.items if i.edited is not None)
        self.save_btn.setText(t("Salva nell'EPUB ({n})", n=n))
        self.save_btn.setEnabled(n > 0 and not self._busy)
        # le correzioni non salvate sono lavoro aperto: l'azione al termine di una traduzione non deve ignorarle
        self.state.set_open_work(self._work_key, t("Editor delle correzioni con {n} modifiche non salvate", n=n) if n else None)

    def _segment(self, item: ReportItem) -> Segment | None:
        key = id(item)
        if key not in self._segments:
            try:
                if self._book is None:
                    self._book = EpubBook.open(self.report.source_path)
                self._segments[key] = original_segment(self.report, item, self._book)
            except Exception as exc:  # noqa: BLE001 - originale spostato o illeggibile
                log.warning("Segmento originale non disponibile: %s", exc)
                self._segments[key] = None
        return self._segments[key]

    def _select(self, row: int) -> None:
        if not 0 <= row < len(self.report.items):
            return
        item = self.report.items[row]
        self._current = item
        seg = self._segment(item)
        self.reason.setText(t("Problema: {msg}", msg=item.message))
        self.source.setPlainText(item.source)
        self.target.blockSignals(True)
        self.target.setPlainText(item.text)
        self.target.blockSignals(False)
        hint = tag_hint(seg)
        self.hint.setText(t("Tag da conservare, intorno al testo corrispondente: {tags}", tags=hint) if hint else "")
        self.retranslate_btn.setEnabled(not self._busy)
        self._validate()

    # ---------------------------------------------------------------- edits
    def _edited(self) -> None:
        item = self._current
        if item is None:
            return
        text = self.target.toPlainText()
        item.edited = None if text == item.target else text
        self.items.item(self.items.currentRow()).setText(self._row_text(item))
        self._update_save()
        self._validate()

    def _validate(self) -> None:
        item = self._current
        if item is None:
            return
        problem = check_correction(item, item.text, self._segment(item))
        if item.edited is None:
            self.check.setText("")
        elif problem:
            self.check.setText("⚠ " + problem + " — " + t("verrà sistemato automaticamente al salvataggio."))
        else:
            self.check.setText("✓ " + t("Correzione valida."))

    def _keep_original(self) -> None:
        if self._current is None:
            return
        self.target.setPlainText(self._current.source)
        if self._current.edited is None:  # il testo nel libro era già l'originale: lo si conferma comunque
            self._current.edited = self._current.source
            self.items.item(self.items.currentRow()).setText(self._row_text(self._current))
            self._update_save()
            self._validate()

    def _revert(self) -> None:
        if self._current is not None:
            self.target.setPlainText(self._current.target)

    def _retranslate(self) -> None:
        item = self._current
        if item is None:
            return
        if self.state.translating:
            self.banner.show_message(t("Attendi la fine della traduzione in corso."), "warning")
            return
        seg = self._segment(item)
        if item.kind == "segment" and seg is None:
            self.banner.show_message(t("Libro originale non trovato: {path}", path=self.report.source), "danger")
            return
        self._busy = True
        self.retranslate_btn.setEnabled(False)
        self._update_save()
        self.banner.show_message(t("Traduzione del segmento…"), "info")
        report, state = self.report, self.state

        def work() -> tuple[str | None, str | None]:
            from app.engine.translator import TranslationJob

            client = state.get_client()
            settings = replace(state.settings.translation, source_language=report.src_lang, target_language=report.tgt_lang)
            book = EpubBook.open(report.source_path)
            same_book = state.book is not None and state.book.path.resolve() == report.source_path.resolve()
            job = TranslationJob(book, client, settings, state.memory, state.model_id(),
                                 client.context_size or state.settings.engine.context_size,
                                 glossary=state.effective_glossary() if same_book else None,
                                 story=state.story if same_book else None, prompt_format=state.prompt_format())
            target = seg if seg is not None else Segment("opf#title", item.doc, item.source, element=etree.Element("title"), mode="text")
            return job.translate_one(target)

        def done(res: object) -> None:
            self._busy = False
            text, problem = res  # type: ignore[misc]
            if item is self._current and text:
                self.target.setPlainText(text)
            if text:
                self.banner.show_message(t("Nuova traduzione inserita: controllala e salva."), "success")
            else:
                self.banner.show_message(t("Il motore non ha dato una traduzione valida: {reason}", reason=problem), "warning")
            self.retranslate_btn.setEnabled(True)
            self._update_save()

        def fail(msg: str) -> None:
            self._busy = False
            self.retranslate_btn.setEnabled(True)
            self._update_save()
            self.banner.show_message(t("Errore:") + f" {msg}", "danger")

        run_task(work, on_done=done, on_error=fail)

    # ----------------------------------------------------------------- save
    def save(self) -> None:
        pending = [i for i in self.report.items if i.edited is not None]
        if not pending:
            return
        if not self.report.output_path.exists() or not self.report.source_path.exists():
            self.banner.show_message(t("Servono sia l'EPUB originale sia quello tradotto: {a} · {b}",
                                       a=self.report.source, b=self.report.output), "danger")
            return
        self._busy = True
        self._update_save()
        self.banner.show_message(t("Scrittura dell'EPUB…"), "info")
        report, memory = self.report, self.state.memory

        def done(res: object) -> None:
            self._busy = False
            applied, problems = res  # type: ignore[misc]
            self._segments.clear()
            self._book = None
            self._fill()
            msg = t("{n} correzioni salvate in {name}.", n=applied, name=report.output_path.name)
            if problems:
                self.banner.show_message(msg + "\n" + "\n".join(problems), "warning")
            else:
                self.banner.show_message(msg, "success")

        def fail(msg: str) -> None:
            self._busy = False
            self._update_save()
            self.banner.show_message(t("Errore:") + f" {msg}", "danger")

        run_task(lambda: apply_corrections(report, memory), on_done=done, on_error=fail)

    def closeEvent(self, event) -> None:  # noqa: ANN001, N802
        if self._busy:
            event.ignore()
            return
        pending = sum(1 for i in self.report.items if i.edited is not None)
        if pending and QMessageBox.question(
            self, t("Correzioni non salvate"),
            t("Ci sono {n} correzioni non salvate. Chiudere senza salvarle?", n=pending),
        ) != QMessageBox.StandardButton.Yes:
            event.ignore()
            return
        event.accept()
