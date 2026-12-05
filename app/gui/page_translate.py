from __future__ import annotations

import logging
from pathlib import Path
import threading
import time

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QCheckBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from app.engine.languages import LANGUAGES, find_language
from app.engine.corrections import report_path_for
from app.engine.translator import JobResult, Progress, TranslationJob, default_output_path
from app.gui.state import AppState
from app.i18n import t
from app.gui.widgets import (
    Banner,
    Card,
    CoverLabel,
    DropZone,
    Page,
    SegmentedControl,
    StatTile,
    button,
    human_size,
    fmt_int,
    human_time,
    label,
    pill,
    run_task,
)
from app.settings import QUALITY_PRESETS

log = logging.getLogger(__name__)


class TranslatePage(Page):
    progress_signal = Signal(object)

    def __init__(self, state: AppState) -> None:
        super().__init__(t("Traduci un libro"), t("Carica un EPUB, scegli le lingue e avvia: struttura, immagini e indice restano intatti."))
        self.state = state
        self.job: TranslationJob | None = None
        # evento di annullamento del lavoro in corso: esiste già durante il caricamento del modello
        self._cancel: threading.Event | None = None
        self._last_output: Path | None = None
        self._started_at = 0.0

        # --- libro
        self.drop = DropZone()
        self.drop.clicked.connect(self.choose_file)
        self.drop.file_dropped.connect(self.load_book)
        self.add(self.drop)

        self.book_card = Card()
        row = QHBoxLayout()
        row.setSpacing(20)
        self.cover = CoverLabel()
        row.addWidget(self.cover, 0, Qt.AlignmentFlag.AlignTop)
        info = QVBoxLayout()
        info.setSpacing(6)
        self.title = label("", "h2", wrap=True)
        self.author = label("", "muted", wrap=True)
        self.tags_row = QHBoxLayout()
        self.tags_row.setSpacing(6)
        info.addWidget(self.title)
        info.addWidget(self.author)
        info.addLayout(self.tags_row)
        stats = QHBoxLayout()
        stats.setSpacing(28)
        self.st_docs = StatTile(t("Documenti"))
        self.st_words = StatTile(t("Parole"))
        self.st_segments = StatTile(t("Segmenti"))
        self.st_done = StatTile(t("Già in memoria"))
        for tile in (self.st_docs, self.st_words, self.st_segments, self.st_done):
            stats.addWidget(tile)
        stats.addStretch(1)
        info.addSpacing(6)
        info.addLayout(stats)
        info.addStretch(1)
        change = QHBoxLayout()
        change.addStretch(1)
        change.addWidget(button(t("Cambia libro"), "ghost", self.choose_file))
        info.addLayout(change)
        row.addLayout(info, 1)
        self.book_card.add_layout(row)
        self.add(self.book_card)
        self.book_card.hide()

        # --- opzioni
        opts = Card(t("Opzioni di traduzione"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(10)
        self.src = self._lang_combo()
        self.tgt = self._lang_combo()
        swap = button("⇄", "ghost", self.swap_languages, tooltip=t("Inverti lingue"))
        grid.addWidget(label(t("Da"), "muted"), 0, 0)
        grid.addWidget(self.src, 0, 1)
        grid.addWidget(swap, 0, 2)
        grid.addWidget(label(t("A"), "muted"), 0, 3)
        grid.addWidget(self.tgt, 0, 4)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(4, 1)
        self.quality = SegmentedControl({k: t(v) for k, v in QUALITY_PRESETS.items()})
        grid.addWidget(label(t("Qualità"), "muted"), 1, 0)
        grid.addWidget(self.quality, 1, 1, 1, 4)
        self.review = QCheckBox(t("Seconda passata di revisione (più lenta, corregge concordanze e scorrevolezza)"))
        self.use_context = QCheckBox(t("Usa contesto della storia e glossario"))
        grid.addWidget(self.review, 2, 1, 1, 4)
        grid.addWidget(self.use_context, 3, 1, 1, 4)
        self.translate_title = QCheckBox(t("Traduci anche il titolo del libro nei metadati"))
        self.translate_title.setToolTip(t("Il titolo mostrato dalle app di lettura (dc:title) e quello dell'indice. "
                                         "Lascialo disattivato per conservare il titolo originale."))
        grid.addWidget(self.translate_title, 4, 1, 1, 4)
        self.credit = QCheckBox(t("Aggiungi il credito della traduzione (ShioriShift by LainX84) nella pagina del copyright"))
        self.credit.setToolTip(t("Aggiunge una riga dopo quella del traduttore originale e il traduttore nei metadati. "
                                 "Il credito originale resta invariato."))
        grid.addWidget(self.credit, 5, 1, 1, 4)
        self.typography = QCheckBox(t("Uniforma virgolette, puntini di sospensione, apostrofi e trattini allo stile dell'originale"))
        grid.addWidget(self.typography, 6, 1, 1, 4)
        self.spell_check = QCheckBox(t("Controllo ortografico: segnala nel report le parole che non esistono"))
        self.spell_check.setToolTip(t("Cerca ogni parola della traduzione in un elenco di parole della lingua di arrivo. "
                                      "Nomi propri e termini ripetuti nel libro non vengono segnalati."))
        grid.addWidget(self.spell_check, 7, 1, 1, 4)
        self.review_flagged = QCheckBox(t("Revisione mirata: ricontrolla con il modello solo i paragrafi con parole sospette"))
        self.review_flagged.setToolTip(t("A fine libro invia al modello originale e traduzione dei soli paragrafi segnalati, "
                                         "indicando le parole sospette. Molto più veloce della seconda passata completa."))
        grid.addWidget(self.review_flagged, 8, 1, 1, 4)
        grid.addWidget(label(t("Salva come"), "muted"), 9, 0)
        out_row = QHBoxLayout()
        self.output = QLineEdit()
        self.output.setPlaceholderText(t("Percorso del file tradotto"))
        out_row.addWidget(self.output, 1)
        out_row.addWidget(button(t("Sfoglia…"), None, self.choose_output))
        grid.addLayout(out_row, 9, 1, 1, 4)
        opts.add_layout(grid)

        engine_row = QHBoxLayout()
        engine_row.addWidget(label(t("Motore:"), "muted"))
        self.engine_label = label("", "h3")
        engine_row.addWidget(self.engine_label, 1)
        engine_row.addWidget(button(t("Cambia motore"), "ghost", lambda: self.state.navigate.emit("engine")))
        opts.add_layout(engine_row)
        self.add(opts)

        # --- coda
        self.queue: list[Path] = []
        self._queue_active = False
        self._queue_done: list[tuple[Path, JobResult]] = []
        self._queue_errors: list[tuple[Path, str]] = []
        qcard = Card(t("Coda di libri"), t("I libri in coda vengono tradotti uno dopo l'altro con le stesse opzioni; "
                                          "ognuno usa il proprio contesto della storia e glossario."))
        self.queue_list = QListWidget()
        self.queue_list.setFixedHeight(110)
        self.queue_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        qcard.add(self.queue_list)
        qrow = QHBoxLayout()
        qrow.addWidget(button(t("Aggiungi libri…"), None, self.add_to_queue))
        qrow.addWidget(button(t("Rimuovi selezionati"), None, self.remove_from_queue))
        qrow.addWidget(button(t("Svuota coda"), "ghost", self.clear_queue))
        qrow.addStretch(1)
        self.queue_info = label("", "faint")
        qrow.addWidget(self.queue_info)
        qcard.add_layout(qrow)
        self.add(qcard)
        self._refresh_queue()

        # --- azioni
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        self.start_btn = button(t("▶  Avvia traduzione"), "primary", self.start, size="lg")
        self.pause_btn = button(t("⏸  Pausa"), None, self.toggle_pause, size="lg")
        self.stop_btn = button(t("■  Interrompi"), "danger", self.stop, size="lg")
        actions.addWidget(self.start_btn)
        actions.addWidget(self.pause_btn)
        actions.addWidget(self.stop_btn)
        actions.addStretch(1)
        actions.addWidget(button(t("Revisione affiancata…"), "ghost", self.choose_review,
                                 tooltip=t("Confronta un EPUB originale con la sua traduzione paragrafo per paragrafo, "
                                           "con i controlli automatici (pagina HTML e CSV).")))
        actions.addWidget(button(t("Correggi un libro tradotto…"), "ghost", self.choose_report,
                                 tooltip=t("Apri il report (…_report.json) di un libro già tradotto per correggerne i segmenti.")))
        wrap = QWidget()
        wrap.setLayout(actions)
        self.add(wrap)

        self.banner = Banner()
        self.add(self.banner)

        # --- avanzamento
        self.progress_card = Card(t("Avanzamento"))
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress_card.add(self.progress)
        pstats = QHBoxLayout()
        pstats.setSpacing(28)
        self.p_percent = StatTile(t("Completato"))
        self.p_segments = StatTile(t("Segmenti"))
        self.p_speed = StatTile(t("Velocità"))
        self.p_eta = StatTile(t("Tempo rimanente"))
        self.p_elapsed = StatTile(t("Trascorso"))
        for tile in (self.p_percent, self.p_segments, self.p_speed, self.p_eta, self.p_elapsed):
            pstats.addWidget(tile)
        pstats.addStretch(1)
        self.progress_card.add_layout(pstats)
        self.p_status = label("", "muted", wrap=True)
        self.progress_card.add(self.p_status)
        previews = QHBoxLayout()
        self.prev_src = self._preview_box()
        self.prev_tgt = self._preview_box()
        col1, col2 = QVBoxLayout(), QVBoxLayout()
        col1.addWidget(label(t("Originale"), "faint"))
        col1.addWidget(self.prev_src)
        col2.addWidget(label(t("Traduzione"), "faint"))
        col2.addWidget(self.prev_tgt)
        previews.addLayout(col1)
        previews.addLayout(col2)
        self.progress_card.add_layout(previews)
        self.add(self.progress_card)
        self.progress_card.hide()
        self.finish()

        self.progress_signal.connect(self._on_progress)
        self.quality.changed.connect(self._save_options)
        self.review.toggled.connect(self._save_options)
        self.use_context.toggled.connect(self._save_options)
        self.translate_title.toggled.connect(self._save_options)
        self.credit.toggled.connect(self._save_options)
        self.typography.toggled.connect(self._save_options)
        self.spell_check.toggled.connect(self._save_options)
        self.spell_check.toggled.connect(self.review_flagged.setEnabled)
        self.review_flagged.toggled.connect(self._save_options)
        self.src.currentIndexChanged.connect(self._save_options)
        self.tgt.currentIndexChanged.connect(self._on_target_changed)
        state.book_changed.connect(self.refresh_book)
        state.settings_changed.connect(self.refresh_engine)
        state.output_changed.connect(self._on_output_folder_changed)
        state.engine_status.connect(lambda *_: self.refresh_engine())
        self.load_options()
        self._set_running(False)

    # ------------------------------------------------------------------ ui
    def _lang_combo(self) -> QComboBox:
        combo = QComboBox()
        combo.setEditable(False)
        for lang in LANGUAGES:
            combo.addItem(t(lang.label), lang.code)
        combo.setMinimumWidth(180)
        return combo

    def _preview_box(self) -> QPlainTextEdit:
        box = QPlainTextEdit()
        box.setReadOnly(True)
        box.setFixedHeight(110)
        return box

    def load_options(self) -> None:
        ts = self.state.settings.translation
        for combo, code in ((self.src, ts.source_language), (self.tgt, ts.target_language)):
            idx = combo.findData(find_language(code).code)
            combo.blockSignals(True)
            combo.setCurrentIndex(max(0, idx))
            combo.blockSignals(False)
        self.quality.set_value(ts.quality)
        self.review.blockSignals(True)
        self.review.setChecked(ts.review_pass)
        self.review.blockSignals(False)
        self.use_context.blockSignals(True)
        self.use_context.setChecked(ts.use_story_context)
        self.use_context.blockSignals(False)
        self.translate_title.blockSignals(True)
        self.translate_title.setChecked(ts.translate_title)
        self.translate_title.blockSignals(False)
        for box, value in ((self.credit, ts.translator_credit), (self.typography, ts.normalize_typography),
                           (self.spell_check, ts.spell_check), (self.review_flagged, ts.review_flagged)):
            box.blockSignals(True)
            box.setChecked(value)
            box.blockSignals(False)
        self.review_flagged.setEnabled(ts.spell_check)
        self.refresh_engine()

    def _save_options(self, *_: object) -> None:
        ts = self.state.settings.translation
        ts.source_language = self.src.currentData()
        ts.target_language = self.tgt.currentData()
        ts.quality = self.quality.value()
        ts.review_pass = self.review.isChecked()
        ts.use_story_context = self.use_context.isChecked()
        ts.translate_title = self.translate_title.isChecked()
        ts.translator_credit = self.credit.isChecked()
        ts.normalize_typography = self.typography.isChecked()
        ts.spell_check = self.spell_check.isChecked()
        ts.review_flagged = self.review_flagged.isChecked()
        self.state.settings_manager.save(self.state.settings)
        self._update_memory_stat()

    def _on_output_folder_changed(self) -> None:
        if self.state.book and not self.job:
            self.output.setText(str(default_output_path(self.state.book.path, self.tgt.currentData(), self.state.output_folder)))

    def _on_target_changed(self, *_: object) -> None:
        self._save_options()
        if self.state.book and not self.job:
            self.output.setText(str(default_output_path(self.state.book.path, self.tgt.currentData(), self.state.output_folder)))

    def swap_languages(self) -> None:
        a, b = self.src.currentIndex(), self.tgt.currentIndex()
        self.src.setCurrentIndex(b)
        self.tgt.setCurrentIndex(a)

    def refresh_engine(self) -> None:
        self.engine_label.setText(self.state.engine_summary())

    # ---------------------------------------------------------------- book
    def choose_file(self) -> None:
        if self.job:
            return
        path, _ = QFileDialog.getOpenFileName(self, t("Apri EPUB"), self.state.settings.last_folder, t("EPUB (*.epub)"))
        if path:
            self.load_book(Path(path))

    def load_book(self, path: Path) -> None:
        if self.job:
            return
        from app.epub.book import DrmProtectedError

        try:
            self.state.open_book(path)
        except DrmProtectedError as exc:
            QMessageBox.warning(self, t("EPUB protetto da DRM"), str(exc))
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, t("EPUB non valido"), t("Impossibile aprire il file:") + f"\n{exc}")

    def refresh_book(self) -> None:
        book = self.state.book
        if book is None:
            self.book_card.hide()
            self.drop.show()
            return
        self.drop.hide()
        self.book_card.show()
        self.banner.hide()
        self.cover.set_image(book.cover_bytes())
        self.title.setText(book.metadata.title or book.path.stem)
        self.author.setText(book.metadata.author or t("Autore sconosciuto"))
        while self.tags_row.count():
            item = self.tags_row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        lang = book.metadata.language or "?"
        self.tags_row.addWidget(pill(t("Lingua: {lang}", lang=lang)))
        self.tags_row.addWidget(pill(human_size(book.path.stat().st_size)))
        self.tags_row.addWidget(pill(t("{n} immagini", n=book.image_count())))
        if self.state.story and not self.state.story.is_empty:
            self.tags_row.addWidget(pill(t("Contesto storia ✓"), "success"))
        self.tags_row.addStretch(1)
        # lingua sorgente dai metadati
        if book.metadata.language:
            idx = self.src.findData(find_language(book.metadata.language).code)
            if idx >= 0:
                self.src.setCurrentIndex(idx)
        self.output.setText(str(default_output_path(book.path, self.tgt.currentData(), self.state.output_folder)))
        docs = book.text_documents()
        self.st_docs.set(str(len(docs)))
        self.st_words.set("…")
        self.st_segments.set("…")
        self.st_done.set("…")
        self._count_task(book)

    def _count_task(self, book) -> None:  # noqa: ANN001
        def work() -> tuple[int, int]:
            job = TranslationJob(book, None, self.state.settings.translation, self.state.memory, self.state.model_id(), 8192)  # type: ignore[arg-type]
            n = job.prepare()
            return n, job.word_count()

        def done(result: object) -> None:
            n, words = result  # type: ignore[misc]
            if self.state.book is not book:
                return
            self.st_segments.set(fmt_int(n))
            self.st_words.set(fmt_int(words))
            self._update_memory_stat()

        run_task(work, on_done=done, on_error=lambda e: self.st_segments.set(t("errore")))

    def _update_memory_stat(self) -> None:
        if self.state.book:
            n = self.state.memory.count_for_book(self.state.book_key)
            self.st_done.set(fmt_int(n))

    def choose_output(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, t("Salva EPUB tradotto"), self.output.text(), t("EPUB (*.epub)"))
        if path:
            self.output.setText(path if path.lower().endswith(".epub") else path + ".epub")

    # -------------------------------------------------------------- running
    def _set_running(self, running: bool) -> None:
        self.start_btn.setEnabled(not running)
        self.pause_btn.setEnabled(running)
        self.stop_btn.setEnabled(running)
        for w in (self.src, self.tgt, self.quality, self.review, self.use_context, self.translate_title, self.credit,
                  self.typography, self.spell_check, self.review_flagged, self.output):
            w.setEnabled(not running)
        if not running:
            self.review_flagged.setEnabled(self.spell_check.isChecked())
        self.state.translating = running

    def _confirm_model(self) -> bool:
        """Motore integrato: conferma l'ultimo modello usato o porta alla sezione Modelli."""
        model = self.state.resolve_model_path()
        if model is None:
            self.banner.show_message(t("Scegli o scarica un modello nella sezione «Modelli» prima di iniziare."), "warning")
            self.state.navigate.emit("models")
            return False
        if self.state.engine_state == "ready":  # già caricato in questa sessione: nessuna domanda
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(t("Modello"))
        box.setText(t("Vuoi usare l'ultimo modello utilizzato ({name}) o caricarne un altro?", name=model.name))
        use_btn = box.addButton(t("Usa {name}", name=model.name), QMessageBox.ButtonRole.AcceptRole)
        other_btn = box.addButton(t("Scegli un altro modello"), QMessageBox.ButtonRole.ActionRole)
        box.addButton(t("Annulla"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(use_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is use_btn:
            return True
        if clicked is other_btn:
            self.banner.show_message(t("Premi «Usa» sul modello che preferisci, poi torna qui e avvia la traduzione."), "info")
            self.state.navigate.emit("models")
        return False

    # ---------------------------------------------------------------- coda
    def _refresh_queue(self) -> None:
        self.queue_list.clear()
        for path in self.queue:
            self.queue_list.addItem(path.name)
            self.queue_list.item(self.queue_list.count() - 1).setToolTip(str(path))
        n = len(self.queue)
        self.queue_info.setText(t("{n} libri in coda", n=n) if n else t("Coda vuota"))

    def add_to_queue(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, t("Aggiungi libri alla coda"), self.state.settings.last_folder, t("EPUB (*.epub)"))
        current = self.state.book.path.resolve() if self.state.book else None
        known = {p.resolve() for p in self.queue}
        for raw in paths:
            path = Path(raw)
            if path.resolve() not in known and path.resolve() != current:
                self.queue.append(path)
                known.add(path.resolve())
        self._refresh_queue()

    def remove_from_queue(self) -> None:
        rows = sorted({i.row() for i in self.queue_list.selectedIndexes()}, reverse=True)
        for row in rows:
            del self.queue[row]
        self._refresh_queue()

    def clear_queue(self) -> None:
        self.queue.clear()
        self._refresh_queue()

    def _next_in_queue(self) -> None:
        while self.queue:
            path = self.queue.pop(0)
            self._refresh_queue()
            try:
                self.state.open_book(path)
            except Exception as exc:  # noqa: BLE001 - un EPUB rovinato non ferma la coda
                log.warning("Libro in coda non apribile (%s): %s", path, exc)
                self._queue_errors.append((path, str(exc)))
                continue
            self.start(from_queue=True)
            return
        self._queue_finished()

    def _queue_finished(self) -> None:
        self._queue_active = False
        done, errors = self._queue_done, self._queue_errors
        if len(done) + len(errors) <= 1 and not errors:
            return  # un solo libro: basta il messaggio normale
        with_issues = sum(1 for _, r in done if r.issues)
        msg = t("Coda completata: {n} libri tradotti", n=len(done))
        if with_issues:
            msg += " · " + t("{n} con segmenti da controllare", n=with_issues)
        lines = [msg] + [f"• {p.name}" + (f" — {t('{n} da controllare', n=len(r.issues))}" if r.issues else "") for p, r in done]
        lines += [f"• {p.name} — {t('errore:')} {e}" for p, e in errors]
        self.banner.show_message("\n".join(lines), "warning" if with_issues or errors else "success")

    def start(self, from_queue: bool = False) -> None:
        if not from_queue:
            self._queue_active = bool(self.queue)
            self._queue_done = []
            self._queue_errors = []
        if self.state.book is None and self.queue:
            self._next_in_queue()
            return
        if self.state.book is None:
            self.choose_file()
            if self.state.book is None:
                return
        if self.src.currentData() == self.tgt.currentData():
            QMessageBox.warning(self, t("Lingue"), t("La lingua di origine e quella di destinazione coincidono."))
            return
        e = self.state.settings.engine
        if e.provider == "builtin" and not self._confirm_model():
            return
        out = Path(self.output.text().strip() or default_output_path(self.state.book.path, self.tgt.currentData(), self.state.output_folder))
        if out.resolve() == self.state.book.path.resolve():
            QMessageBox.warning(self, t("Destinazione"), t("Il file di destinazione non può essere l'originale."))
            return
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, t("Destinazione"), t("Impossibile creare la cartella di destinazione:") + f"\n{exc}")
            return
        self._save_options()
        self.banner.hide()
        self.progress_card.show()
        self.progress.setValue(0)
        self.prev_src.clear()
        self.prev_tgt.clear()
        self.p_status.setText(t("Preparazione…"))
        self.pause_btn.setText(t("⏸  Pausa"))
        self._set_running(True)
        self._started_at = time.monotonic()
        book_path = self.state.book.path
        settings = self.state.settings.translation
        cancel = threading.Event()  # creato prima del caricamento del modello: «Interrompi» funziona già lì
        self._cancel = cancel

        def work() -> JobResult:
            from app.epub.book import EpubBook
            from app.llm.base import LLMCancelled

            try:
                client = self.state.get_client(status=lambda m: self.progress_signal.emit(m), cancel=cancel)
            except LLMCancelled:
                return JobResult(None, False)
            ctx = client.context_size or self.state.settings.engine.context_size
            job = TranslationJob(
                EpubBook.open(book_path),
                client,
                settings,
                self.state.memory,
                self.state.model_id(),
                ctx,
                glossary=self.state.effective_glossary(),
                story=self.state.story,
                book_key=self.state.book_key,
                on_progress=self.progress_signal.emit,
                prompt_format=self.state.prompt_format(),
            )
            job.cancel_event = cancel
            self.job = job
            job.prepare()
            return job.run(out)

        run_task(work, on_done=self._finished, on_error=self._failed)

    def toggle_pause(self) -> None:
        if not self.job:
            return
        if self.job.pause_event.is_set():
            self.job.pause_event.clear()
            self.pause_btn.setText(t("⏸  Pausa"))
            self.p_status.setText(t("Ripresa…"))
        else:
            self.job.pause_event.set()
            self.pause_btn.setText(t("▶  Riprendi"))
            self.p_status.setText(t("Pausa al termine del lotto in corso…"))

    def stop(self) -> None:
        cancel = self.job.cancel_event if self.job else self._cancel
        if cancel is None:
            return
        if QMessageBox.question(self, t("Interrompi"), t("Interrompere la traduzione?\nIl lavoro svolto resta in memoria: "
                                "riavviando, il libro riprende da dove si era fermato.")) == QMessageBox.StandardButton.Yes:
            cancel.set()
            self.p_status.setText(t("Interruzione in corso…"))

    def _on_progress(self, p: object) -> None:
        if isinstance(p, str):
            self.p_status.setText(p)
            return
        assert isinstance(p, Progress)
        self.progress.setValue(int(p.percent * 10))
        self.p_percent.set(f"{p.percent:.1f}%")
        self.p_segments.set(f"{p.done}/{p.total}")
        self.p_speed.set(f"{p.tokens_per_s:.1f} tok/s" if p.tokens_per_s else "—")
        self.p_eta.set(human_time(p.eta_seconds))
        self.p_elapsed.set(human_time(time.monotonic() - self._started_at))
        doc = t("Documento {i}/{n} · {name}", i=p.doc_index + 1, n=p.doc_count, name=p.doc)
        self.p_status.setText(f"{doc} — {p.status}" if p.status else doc)
        if p.preview_target:
            self.prev_src.setPlainText(p.preview_source)
            self.prev_tgt.setPlainText(p.preview_target)

    def _finished(self, result: object) -> None:
        assert isinstance(result, JobResult)
        self.job = None
        self._cancel = None
        self._set_running(False)
        self._update_memory_stat()
        self.banner.clear_actions()
        if not result.completed and result.error:
            # fermata dal motore (chiave non valida, modello inesistente, server irraggiungibile...)
            self._failed(result.error)
            return
        if not result.completed:
            self._queue_active = False  # interrotta dall'utente: la coda si ferma, i libri restano in attesa
            self.banner.show_message(t("Traduzione interrotta. I segmenti già tradotti sono salvati: premi «Avvia» per riprendere."), "warning")
            return
        self.progress.setValue(1000)
        self._last_output = result.output_path
        if result.tokens_per_s:
            self.state.benchmarks.put_translation(self.state.bench_key(), result.tokens_per_s)
            self.state.models_changed.emit()
        msg = t("Traduzione completata in {time} · {n} segmenti", time=human_time(result.elapsed), n=result.segments)
        if result.from_memory:
            msg += " " + t("({n} dalla memoria)", n=result.from_memory)
        kind = "success"
        if result.issues:
            msg += "\n" + t("{n} segmenti da controllare: vedi il report accanto al file.", n=len(result.issues))
            kind = "warning"
        self.banner.show_message(msg, kind)
        self.banner.actions.addWidget(button(t("Apri cartella"), None, self.open_folder))
        if result.issues:
            if report_path_for(result.output_path).exists():
                self.banner.actions.addWidget(button(t("Correggi segmenti"), "primary", self.open_editor))
            self.banner.actions.addWidget(button(t("Apri report"), None, self.open_report))
        if self.state.book is not None:
            source = self.state.book.path
            self.banner.actions.addWidget(button(t("Revisione affiancata"), None,
                                                 lambda: self.export_review(source, result.output_path)))
        self.p_status.setText(t("Salvato in {path}", path=result.output_path))
        if self._queue_active and self.state.book is not None:
            self._queue_done.append((self.state.book.path, result))
            if self.queue:
                QTimer.singleShot(800, self._next_in_queue)
            else:
                self._queue_finished()

    def _failed(self, message: str) -> None:
        self.job = None
        self._cancel = None
        self._set_running(False)
        self._update_memory_stat()
        self.banner.clear_actions()
        self.banner.show_message(t("Errore:") + f" {message}\n" + t("I segmenti già tradotti restano in memoria."), "danger")
        self.banner.actions.addWidget(button(t("Vedi log"), None, lambda: self.state.navigate.emit("log")))
        self.p_status.setText(t("Interrotto per errore"))
        if self._queue_active:  # errore del motore: inutile proseguire, i libri restano in coda
            self._queue_active = False
            if self.queue:
                self.banner.show_message(t("Errore:") + f" {message}\n" + t("La coda è stata fermata: {n} libri restano in attesa.", n=len(self.queue)), "danger")

    def open_folder(self) -> None:
        if self._last_output:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._last_output.parent)))

    def open_editor(self, report_file: Path | None = None) -> None:
        from app.engine.corrections import Report
        from app.gui.editor import CorrectionEditor

        path = report_file or (report_path_for(self._last_output) if self._last_output else None)
        if path is None:
            return
        try:
            report = Report.load(path)
        except (OSError, ValueError, KeyError) as exc:
            QMessageBox.warning(self, t("Report"), t("Report non leggibile:") + f"\n{exc}")
            return
        if not report.items:
            QMessageBox.information(self, t("Report"), t("Nessun segmento da correggere in questo report."))
            return
        CorrectionEditor(self.state, report, self).exec()

    def choose_report(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, t("Apri report da correggere"), self.state.settings.last_folder,
                                              t("Report ShioriShift (*_report.json)"))
        if path:
            self.open_editor(Path(path))

    def choose_review(self) -> None:
        """Revisione affiancata di un libro già tradotto: originale (il libro aperto, se c'è) e traduzione."""
        folder = self.state.settings.last_folder
        original = self.state.book.path if self.state.book else None
        if original is None:
            path, _ = QFileDialog.getOpenFileName(self, t("Scegli l'EPUB originale"), folder, t("EPUB (*.epub)"))
            if not path:
                return
            original = Path(path)
        start = str(self._last_output) if self._last_output else str(original.parent)
        path, _ = QFileDialog.getOpenFileName(self, t("Scegli l'EPUB tradotto da confrontare con «{name}»", name=original.name),
                                              start, t("EPUB (*.epub)"))
        if path:
            self.export_review(original, Path(path))

    def export_review(self, original: Path, translated: Path) -> None:
        from app.engine.review_export import export_review

        same_book = self.state.book is not None and self.state.book.path == original
        glossary = self.state.effective_glossary() if same_book else None
        allowed: list[str] = []
        story = self.state.story if same_book else None
        if story is not None:
            allowed = [*story.terms.values(), *(n for c in story.characters for n in (c.name, *c.aliases))]
        ts = self.state.settings.translation

        def work() -> object:
            return export_review(original, translated, ts.source_language, ts.target_language, glossary, allowed)

        def done(result: object) -> None:
            self.banner.clear_actions()
            self.banner.show_message(t("Revisione affiancata pronta: {n} paragrafi da controllare su {total}.",
                                       n=result.flagged, total=len(result.rows)), "success")
            self.banner.actions.addWidget(button(t("Apri revisione"), "primary",
                                                 lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(result.html_path)))))
            self.banner.actions.addWidget(button(t("Apri CSV"), None,
                                                 lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(result.csv_path)))))
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(result.html_path)))

        def failed(message: str) -> None:
            self.banner.clear_actions()
            self.banner.show_message(t("Revisione affiancata non riuscita:") + f" {message}", "danger")

        self.banner.clear_actions()
        self.banner.show_message(t("Preparazione della revisione affiancata…"), "info")
        run_task(work, on_done=done, on_error=failed)

    def open_report(self) -> None:
        if self._last_output:
            report = self._last_output.with_name(self._last_output.stem + "_report.txt")
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(report)))
