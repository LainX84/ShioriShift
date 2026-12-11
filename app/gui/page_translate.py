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
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.engine.languages import LANGUAGES, find_language
from app.engine.corrections import report_path_for
from app.engine.preview import PreviewResult
from app.engine.translator import JobResult, Progress, TranslationJob, default_output_path
from app.gui.end_action import ACTIVE_ACTIONS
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
from app.session import SessionState
from app.settings import QUALITY_PRESETS, collapsed_sections
from app.system_actions import END_ACTIONS, perform

log = logging.getLogger(__name__)


#: intervallo (secondi) con cui si riscrive la sessione su disco mentre si traduce (per il tempo attivo)
SESSION_SAVE_INTERVAL = 30.0


#: motivi di sospensione chiesta dall'utente (diversi da "limit": niente spegnimento del motore né azione finale)
USER_SUSPEND_REASONS = ("user", "close")


def _dur(seconds: float) -> str:
    return human_time(seconds) if seconds >= 1 else "0 s"


class TranslatePage(Page):
    progress_signal = Signal(object)
    job_signal = Signal(object)  # il job è creato nel thread di lavoro: lo si passa al thread della GUI

    def __init__(self, state: AppState) -> None:
        super().__init__(t("Traduci un libro"), t("Carica un EPUB, scegli le lingue e avvia: struttura, immagini e indice restano intatti."))
        self.state = state
        self.job: TranslationJob | None = None
        # evento di annullamento del lavoro in corso: esiste già durante il caricamento del modello
        self._cancel: threading.Event | None = None
        self._last_output: Path | None = None
        self._started_at = 0.0
        # sessione di lavoro: secondi attivi dei libri già finiti (o della sessione ripresa), richiesta di limite, ecc.
        self._session_base = 0.0
        self._pending_base = 0.0  # passato da resume_session() al start() che esegue subito dopo
        self._limit_requested = False
        self._current_out: Path | None = None
        self._last_session_save = 0.0
        self._resume_token = 0
        self._preview_busy = False
        self._reader = None  # ReaderDialog (una sola istanza)
        self._end_dialog = None
        self._end_tooltip_note = ""
        self._engine_unloading = False  # motore in spegnimento dopo la sospensione per limite: niente nuove partenze
        self._resume_btn = None  # pulsante «Riprendi» del banner della sessione
        self._user_suspend = ""  # "" | "user" | "close": sospensione richiesta dall'utente (diversa da quella del limite di tempo)
        self._preview_cleanup: Path | None = None  # anteprima da eliminare appena finisce quella in preparazione
        self._perform = perform  # sostituibile nei test: lì non si spegne mai il computer
        self._session_timer = QTimer(self)
        self._session_timer.setInterval(1000)
        self._session_timer.timeout.connect(self._tick)

        # --- sessione precedente da riprendere
        self.resume_banner = Banner()
        self.add(self.resume_banner)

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
        opts = self._section("options", t("Opzioni di traduzione"))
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
        qcard = self._section("queue", t("Coda di libri"), t("I libri in coda vengono tradotti uno dopo l'altro con le stesse opzioni; "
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

        # --- sessione di lavoro
        scard = self._section("session", t("Sessione di lavoro"), t("Il tempo conta solo il lavoro effettivo (le pause non contano) ed è sommato su tutti i libri "
                                                "della coda. Un lotto in corso non viene mai interrotto: i segmenti già tradotti restano in memoria."))
        limit_row = QHBoxLayout()
        limit_row.setSpacing(8)
        limit_row.addWidget(label(t("Durata massima"), "muted"))
        self.limit_hours = QSpinBox()
        self.limit_hours.setRange(0, 99)
        self.limit_minutes = QSpinBox()
        self.limit_minutes.setRange(0, 59)
        tip = t("Ore e minuti di lavoro effettivo prima di sospendere la sessione. 0 = nessun limite.")
        for box in (self.limit_hours, self.limit_minutes):
            box.setToolTip(tip)
        limit_row.addWidget(self.limit_hours)
        limit_row.addWidget(label(t("ore"), "muted"))
        limit_row.addWidget(self.limit_minutes)
        limit_row.addWidget(label(t("minuti"), "muted"))
        limit_row.addWidget(label(t("(0 = nessun limite)"), "faint"))
        limit_row.addStretch(1)
        scard.add_layout(limit_row)
        self.unload_box = QCheckBox(t("Al raggiungimento del limite libera la memoria (spegni il motore)"))
        self.unload_box.setToolTip(t("Scarica il modello da RAM e VRAM quando la sessione viene sospesa. "
                                     "Alla ripresa il motore si riavvia da solo."))
        scard.add(self.unload_box)
        self.session_status = label("", "muted", wrap=True)
        scard.add(self.session_status)
        end_row = QHBoxLayout()
        end_row.setSpacing(8)
        end_row.addWidget(label(t("Al termine"), "muted"))
        self.end_combo = QComboBox()
        for key, text in END_ACTIONS.items():
            self.end_combo.addItem(t(text), key)
        self._end_tooltip_base = t("Cosa fare quando l'ultimo libro è tradotto. Spegnimento e sospensione partono dopo un conto alla "
                                   "rovescia che puoi annullare. «Spegni» e «Sospendi» non restano mai memorizzati: tornano su «Nessuna» "
                                   "dopo essere stati eseguiti o annullati e quando riavvii il programma.")
        self.end_combo.setToolTip(self._end_tooltip_base)
        if state.end_action_reset:  # riportata su «Nessuna» all'avvio del programma (AppState)
            self._end_tooltip_note = t("All'avvio l'azione «{action}» è stata reimpostata su «Nessuna» per sicurezza: "
                                       "scegli di nuovo «Al termine» se serve.", action=t(END_ACTIONS[state.end_action_reset]))
            self.end_combo.setToolTip(self._end_tooltip_base + "\n" + self._end_tooltip_note)
        end_row.addWidget(self.end_combo)
        end_row.addStretch(1)
        scard.add_layout(end_row)
        self.end_on_limit = QCheckBox(t("Esegui anche quando si raggiunge il limite di tempo"))
        self.end_on_limit.setToolTip(t("Con il limite raggiunto la sessione è solo sospesa e si può riprendere: "
                                       "attiva questa opzione solo se vuoi spegnere o chiudere comunque "
                                       "(la scelta «Spegni/Sospendi» vale comunque una sola volta)."))
        scard.add(self.end_on_limit)
        self.add(scard)

        # --- azioni
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        self.start_btn = button(t("▶  Avvia traduzione"), "primary", self.start, size="lg")
        self.pause_btn = button(t("⏸  Pausa"), None, self.toggle_pause, size="lg",
                                tooltip=t("Si ferma al termine del lotto in corso; il tempo in pausa non conta per il limite della sessione."))
        self.stop_btn = button(t("■  Interrompi"), "danger", self.stop, size="lg",
                               tooltip=t("Interrompe la traduzione: il lavoro resta in memoria e la sessione salvata si può riprendere, "
                                         "anche dopo aver chiuso il programma."))
        actions.addWidget(self.start_btn)
        actions.addWidget(self.pause_btn)
        actions.addWidget(self.stop_btn)
        actions.addStretch(1)
        self.read_btn = button(t("Leggi la parte tradotta…"), "ghost", self.read_partial,
                               tooltip=t("Apre un lettore con il lavoro svolto finora (anche durante la traduzione): "
                                         "i paragrafi non ancora tradotti restano nella lingua originale."))
        actions.addWidget(self.read_btn)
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
        self.progress_card = self._section("progress", t("Avanzamento"))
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
        self.end_warning = label("", "h3", wrap=True)  # avviso ben visibile: il PC verrà spento/sospeso al termine
        self.end_warning.setStyleSheet("color: #f5a524;")
        self.end_warning.hide()
        self.progress_card.add(self.end_warning)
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
        self.job_signal.connect(self._on_job_created)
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
        state.engine_status.connect(self._on_engine_status)  # metodo del widget: eseguito nel thread della GUI
        self.limit_hours.valueChanged.connect(self._save_session_options)
        self.limit_minutes.valueChanged.connect(self._save_session_options)
        self.unload_box.toggled.connect(self._save_session_options)
        self.end_combo.currentIndexChanged.connect(self._save_session_options)
        self.end_on_limit.toggled.connect(self._save_session_options)
        self.load_options()
        self._set_running(False)
        self._update_read_btn()
        QTimer.singleShot(0, self._check_resumable_session)

    # ------------------------------------------------------------------ ui
    def _section(self, key: str, title: str, subtitle: str = "") -> Card:
        """Card contraibile della pagina; lo stato aperto/chiuso è ricordato in settings.collapsed_sections."""
        collapsed = key in collapsed_sections(self.state.settings)
        card = Card(title, subtitle, collapsible=True, collapsed=collapsed)
        card.collapsed_changed.connect(lambda value, k=key: self._remember_section(k, value))
        return card

    def _remember_section(self, key: str, collapsed: bool) -> None:
        st = self.state.settings
        keys = collapsed_sections(st)
        if collapsed:
            keys.add(key)
        else:
            keys.discard(key)
        st.collapsed_sections = ",".join(sorted(keys))
        self.state.settings_manager.save(st)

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
        self.load_session_options()
        self.refresh_engine()

    def load_session_options(self) -> None:
        st = self.state.settings
        minutes = max(0, int(st.session_limit_minutes))
        widgets = (self.limit_hours, self.limit_minutes, self.unload_box, self.end_combo, self.end_on_limit)
        for w in widgets:
            w.blockSignals(True)
        self.limit_hours.setValue(min(99, minutes // 60))
        self.limit_minutes.setValue(minutes % 60)
        self.unload_box.setChecked(st.unload_on_limit)
        self.end_combo.setCurrentIndex(max(0, self.end_combo.findData(st.end_action)))
        self.end_on_limit.setChecked(st.end_action_on_limit)
        for w in widgets:
            w.blockSignals(False)
        self.end_on_limit.setEnabled(self.end_combo.currentData() != "none")
        self._update_session_label()

    def _save_session_options(self, *_: object) -> None:
        st = self.state.settings
        st.session_limit_minutes = self.limit_hours.value() * 60 + self.limit_minutes.value()
        st.unload_on_limit = self.unload_box.isChecked()
        st.end_action = str(self.end_combo.currentData() or "none")
        st.end_action_on_limit = self.end_on_limit.isChecked()
        self.end_on_limit.setEnabled(st.end_action != "none")
        if st.end_action != "none":  # una nuova scelta dell'utente: la nota sull'azione già eseguita non vale più
            self.end_combo.setToolTip(self._end_tooltip_base)
        self.state.settings_manager.save(st)
        self._update_session_label()
        self._update_end_warning()

    def _update_end_warning(self) -> None:
        """Avviso ben visibile durante la traduzione: al termine il computer verrà spento/sospeso."""
        action = self.state.settings.end_action
        if self.state.translating and action in ("shutdown", "sleep"):
            text = (t("Al termine della traduzione il computer verrà spento (conto alla rovescia annullabile).") if action == "shutdown"
                    else t("Al termine della traduzione il computer verrà sospeso (conto alla rovescia annullabile)."))
            self.end_warning.setText("⚠  " + text)
            self.end_warning.show()
        else:
            self.end_warning.hide()

    def _limit_seconds(self) -> float:
        return max(0, int(self.state.settings.session_limit_minutes)) * 60.0

    def _on_engine_status(self, *_: object) -> None:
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
            import sqlite3

            try:
                n = self.state.memory.count_for_book(self.state.book_key)
            except sqlite3.ProgrammingError:  # memoria già chiusa: job terminato dopo la chiusura del programma
                return
            self.st_done.set(fmt_int(n))

    def choose_output(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, t("Salva EPUB tradotto"), self.output.text(), t("EPUB (*.epub)"))
        if path:
            self.output.setText(path if path.lower().endswith(".epub") else path + ".epub")

    # -------------------------------------------------------------- running
    def _set_running(self, running: bool) -> None:
        self.start_btn.setEnabled(not running and not self._engine_unloading)
        self.pause_btn.setEnabled(running)
        self.stop_btn.setEnabled(running)
        for w in (self.src, self.tgt, self.quality, self.review, self.use_context, self.translate_title, self.credit,
                  self.typography, self.spell_check, self.review_flagged, self.output):
            w.setEnabled(not running)
        if not running:
            self.review_flagged.setEnabled(self.spell_check.isChecked())
        self.state.translating = running
        if running:
            self._session_timer.start()
        else:
            self._session_timer.stop()
        self._update_session_label()
        self._update_end_warning()
        self._update_read_btn()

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
        self._persist_queue()

    def remove_from_queue(self) -> None:
        rows = sorted({i.row() for i in self.queue_list.selectedIndexes()}, reverse=True)
        for row in rows:
            del self.queue[row]
        self._refresh_queue()
        self._persist_queue()

    def clear_queue(self) -> None:
        self.queue.clear()
        self._refresh_queue()
        self._persist_queue()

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
        if self._queue_done:  # l'ultimo libro in coda non era apribile ma i precedenti sono completi
            self._all_done()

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
        if self._engine_unloading:
            return  # il motore si sta spegnendo dopo la sospensione: partire ora lo farebbe uccidere a metà
        if not from_queue:
            self._queue_active = bool(self.queue)
            self._queue_done = []
            self._queue_errors = []
            # un avvio manuale riparte da zero; solo resume_session() porta con sé il tempo già usato
            self._session_base, self._pending_base = self._pending_base, 0.0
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
        self.resume_banner.hide()
        self._resume_token += 1  # eventuali conteggi del banner ancora in corso non servono più
        self.progress_card.show()
        self.progress.setValue(0)
        self.prev_src.clear()
        self.prev_tgt.clear()
        self.p_status.setText(t("Preparazione…"))
        self.pause_btn.setText(t("⏸  Pausa"))
        self._limit_requested = False
        self._user_suspend = ""
        self._current_out = out
        self._set_running(True)
        self._started_at = time.monotonic()
        self._save_session("running")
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
            self.job_signal.emit(job)  # set_current_job nel thread della GUI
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
            self._save_session("running")
        else:
            self.job.pause_event.set()
            self.pause_btn.setText(t("▶  Riprendi"))
            self.p_status.setText(t("Pausa al termine del lotto in corso…"))
            self._save_session("paused")

    def _ask_stop_choice(self) -> str:
        """«Interrompi»: "batch" (ferma a fine lotto), "now" (ferma subito) o "cancel". Sostituibile nei test."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(t("Interrompi"))
        box.setText(t("Interrompere la traduzione?\nIl lavoro svolto resta in memoria e la sessione resta salvata: "
                      "potrai riprendere da dove ti sei fermato, anche dopo aver chiuso il programma."))
        box.setInformativeText(t("«Ferma a fine lotto» lascia finire il lotto in corso e non perde nulla; «Ferma subito» scarta il lotto in corso."))
        batch = box.addButton(t("Ferma a fine lotto"), QMessageBox.ButtonRole.AcceptRole)
        now = box.addButton(t("Ferma subito"), QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(t("Annulla"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(batch)
        box.setEscapeButton(cancel)
        box.exec()
        clicked = box.clickedButton()
        return "batch" if clicked is batch else "now" if clicked is now else "cancel"

    def stop(self) -> None:
        cancel = self.job.cancel_event if self.job else self._cancel
        if cancel is None:
            return
        choice = self._ask_stop_choice()
        if choice == "batch":
            self.request_stop_at_batch_end("user")
        elif choice == "now":
            cancel.set()
            self.p_status.setText(t("Interruzione in corso…"))

    def request_stop_at_batch_end(self, reason: str = "user") -> bool:
        """Chiede al job di fermarsi tra un lotto e l'altro (nessun lavoro perso); la sessione resta riprendibile.

        ``reason``: "user" (pulsante «Interrompi») o "close" (chiusura del programma). Ritorna False se non c'è ancora
        un job da sospendere (modello in caricamento): in quel caso si annulla e basta, non c'è lavoro da salvare."""
        job = self.job
        if job is None:
            if self._cancel is not None:
                self._cancel.set()
                self.p_status.setText(t("Interruzione in corso…"))
            return False
        if job.cancel_event.is_set():
            return False
        self._user_suspend = reason
        job.request_suspend()
        self.p_status.setText(t("Fermo a fine lotto: termino il lotto in corso…"))
        self._update_session_label()
        return True

    def cancel_stop_at_batch_end(self) -> None:
        """L'utente ci ripensa: la traduzione prosegue (se il job non si è già fermato)."""
        job = self.job
        self._user_suspend = ""
        if job is not None and not self._limit_requested:
            job.suspend_event.clear()
            self.p_status.setText(t("Ripresa…"))
        self._update_session_label()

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
        if self._user_suspend:
            status = t("Fermo a fine lotto: termino il lotto in corso…")
        elif self._limit_requested:
            status = t("Limite di tempo raggiunto: termino il lotto in corso…")
        else:
            status = p.status
        self.p_status.setText(f"{doc} — {status}" if status else doc)
        if p.preview_target:
            self.prev_src.setPlainText(p.preview_source)
            self.prev_tgt.setPlainText(p.preview_target)

    def _finished(self, result: object) -> None:
        assert isinstance(result, JobResult)
        job = self.job
        active = self._session_active()  # il job a fine corsa ha il tempo congelato
        stats = None
        if job is not None:
            try:
                stats = job.stats()
            except Exception:  # noqa: BLE001
                log.exception("Statistiche del job non disponibili")
        self.job = None
        self._cancel = None
        self._release_job()
        self._set_running(False)
        self._update_memory_stat()
        self.banner.clear_actions()
        if result.suspended:
            self._enter_suspension(active, stats)
            return
        if not result.completed and result.error:
            # fermata dal motore (chiave non valida, modello inesistente, server irraggiungibile...)
            self._failed(result.error, active=active)
            return
        if not result.completed:
            self._queue_active = False  # interrotta dall'utente: la coda si ferma, i libri restano in attesa
            self._limit_requested = False
            self._user_suspend = ""
            self._save_session("interrupted", "manual", active=active)
            self.banner.show_message(t("Traduzione interrotta. I segmenti già tradotti sono salvati: premi «Avvia» per riprendere "
                                       "(la sessione resta salvata e si potrà riprendere anche dopo aver chiuso il programma)."), "warning")
            return
        self.progress.setValue(1000)
        self._last_output = result.output_path
        self._discard_preview(result)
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
        self._session_base = active  # il tempo di questo libro conta anche per i successivi della coda
        if self._queue_active and self.state.book is not None:
            self._queue_done.append((self.state.book.path, result))
            if self.queue:
                limit = self._limit_seconds()
                if self._user_suspend:
                    # l'utente ha chiesto di fermarsi a fine lotto proprio sull'ultimo lotto: la coda non prosegue
                    self._suspend_before_next(active, self._user_suspend)
                    return
                if self._limit_requested or (limit > 0 and active >= limit):
                    # il limite è scattato sull'ultimo lotto del libro: la coda non prosegue
                    self._suspend_before_next(active)
                    return
                self._save_next_pending(active)
                QTimer.singleShot(800, self._next_in_queue)
            else:
                self._queue_finished()
                self._all_done()
        else:
            self._all_done()

    def _failed(self, message: str, active: float | None = None) -> None:
        if active is None:
            active = self._session_active()
        self.job = None
        self._cancel = None
        self._limit_requested = False
        self._user_suspend = ""
        self._release_job()
        self._set_running(False)
        self._update_memory_stat()
        self.banner.clear_actions()
        first_line = (message.strip().splitlines() or [""])[0][:200]
        self._save_session("interrupted", f"error: {first_line}", active=active)
        self.banner.show_message(t("Errore:") + f" {message}\n" + t("I segmenti già tradotti restano in memoria."), "danger")
        self.banner.actions.addWidget(button(t("Vedi log"), None, lambda: self.state.navigate.emit("log")))
        self.p_status.setText(t("Interrotto per errore"))
        if self._queue_active:  # errore del motore: inutile proseguire, i libri restano in coda
            self._queue_active = False
            if self.queue:
                self.banner.show_message(t("Errore:") + f" {message}\n" + t("La coda è stata fermata: {n} libri restano in attesa.", n=len(self.queue)), "danger")

    def _release_job(self) -> None:
        """Il job non c'è più: lo si comunica alla pagina Monitor (sempre dal thread della GUI)."""
        if self.state.current_job is not None:
            self.state.set_current_job(None)

    def _on_job_created(self, job: object) -> None:
        # il job nasce nel thread di lavoro; se nel frattempo è già finito non lo si pubblica
        if self.job is job:
            self.state.set_current_job(job)

    # ------------------------------------------------------------- sessione
    def _session_active(self) -> float:
        """Secondi di lavoro effettivo della sessione: libri già finiti (o sessione ripresa) più il job in corso."""
        job = self.job
        return self._session_base + (job.active_seconds if job is not None else 0.0)

    def _queue_paths(self) -> list[str]:
        return [str(p) for p in self.queue]

    def _save_session(self, state_name: str, reason: str = "", active: float | None = None) -> None:
        """Scrive la sessione su disco (mai eccezioni: è un aiuto, non deve fermare la traduzione)."""
        book = self.state.book
        if book is None:
            return
        try:
            out = self._current_out or Path(self.output.text().strip() or default_output_path(
                book.path, self.tgt.currentData(), self.state.output_folder))
            self.state.session_store.save(SessionState(
                book=str(book.path), output=str(out), queue=self._queue_paths(), state=state_name, reason=reason,
                active_seconds=self._session_active() if active is None else active,
                model_id=self.state.model_id(), target_language=str(self.tgt.currentData() or "")))
            self._last_session_save = time.monotonic()
        except Exception:  # noqa: BLE001
            log.exception("Sessione non salvata")

    def _save_next_pending(self, active: float) -> None:
        """Tra un libro e l'altro: la sessione punta al prossimo della coda (una chiusura qui riprende da lì)."""
        if not self.queue:
            return
        try:
            self.state.session_store.save(SessionState(
                book=str(self.queue[0]), output="", queue=[str(p) for p in self.queue[1:]], state="running",
                active_seconds=active, model_id=self.state.model_id(), target_language=str(self.tgt.currentData() or "")))
        except Exception:  # noqa: BLE001
            log.exception("Sessione non salvata")

    def _persist_queue(self) -> None:
        """La coda è cambiata: se c'è una sessione per il libro corrente, aggiorna anche quella."""
        try:
            if self.state.translating:
                paused = self.job is not None and self.job.pause_event.is_set()
                self._save_session("paused" if paused else "running")
                return
            sess = self.state.session_store.load()
            if sess is not None and self.state.book is not None and sess.book == str(self.state.book.path):
                sess.queue = self._queue_paths()
                self.state.session_store.save(sess)
        except Exception:  # noqa: BLE001
            log.exception("Coda non salvata nella sessione")

    def _all_done(self) -> None:
        """Ultimo libro completato: la sessione non serve più; poi l'azione finale scelta dall'utente."""
        self.state.session_store.clear()
        self._session_base = 0.0
        self._limit_requested = False
        closing = self._user_suspend == "close"
        self._user_suspend = ""
        self._update_session_label()
        if not closing:  # il programma si sta chiudendo per scelta dell'utente: nessuna azione finale
            self._start_end_action(t("Traduzione completata."))

    def _tick(self) -> None:
        """Ogni secondo: tempo residuo, controllo del limite, salvataggio periodico della sessione."""
        try:
            job = self.job
            limit = self._limit_seconds()
            used = self._session_active()
            if (job is not None and limit > 0 and used >= limit and not self._limit_requested and not self._user_suspend
                    and not job.cancel_event.is_set()):
                self._limit_requested = True
                job.request_suspend()  # il lotto in corso finisce; poi il job si ferma con JobResult.suspended
                self.p_status.setText(t("Limite di tempo raggiunto: termino il lotto in corso…"))
                log.info("Limite di tempo della sessione raggiunto (%.0f s): sospensione richiesta", used)
            elif job is not None and self._limit_requested and (limit <= 0 or used < limit) and not job.cancel_event.is_set():
                # il limite è stato tolto o alzato dopo la richiesta: si annulla la sospensione se il job è ancora in corso
                # (ma non quella chiesta dall'utente: quella resta)
                self._limit_requested = False
                if not self._user_suspend:
                    job.suspend_event.clear()
                    self.p_status.setText(t("Limite di tempo modificato: la traduzione prosegue."))
            self._update_session_label()
            if job is not None and time.monotonic() - self._last_session_save >= SESSION_SAVE_INTERVAL:
                self._save_session("paused" if job.pause_event.is_set() else "running")
        except Exception:  # noqa: BLE001 - un timer non deve mai propagare eccezioni
            log.exception("Controllo della sessione non riuscito")

    def _update_session_label(self) -> None:
        limit = self._limit_seconds()
        used = self._session_active()
        running = self.state.translating
        if self._user_suspend and running:
            text = t("Fermo a fine lotto: termino il lotto in corso…")
        elif self._limit_requested and running:
            text = t("Limite di tempo raggiunto: termino il lotto in corso…")
        elif limit <= 0:
            text = t("Nessun limite di tempo.")
            if running:
                text += " " + t("Lavoro effettivo finora: {used}.", used=_dur(used))
        elif running or used > 0:
            text = t("Tempo residuo della sessione: {remaining} (lavoro effettivo {used} su {limit}).",
                     remaining=_dur(max(0.0, limit - used)), used=_dur(used), limit=_dur(limit))
        else:
            text = t("La sessione si sospenderà dopo {limit} di lavoro effettivo.", limit=_dur(limit))
        self.session_status.setText(text)

    def _enter_suspension(self, active: float, stats: object | None) -> None:
        """Il job si è fermato per la richiesta di sospensione (limite di tempo o richiesta dell'utente): nessun lavoro perso."""
        book = self.state.book
        reason = self._user_suspend or "limit"
        self._queue_active = False  # la coda non prosegue: riprende con «Riprendi»
        self._limit_requested = False
        self._user_suspend = ""
        if book is None:
            self.state.session_store.clear()
            return
        sess = SessionState(
            book=str(book.path), output=str(self._current_out or ""), queue=self._queue_paths(), state="suspended", reason=reason,
            active_seconds=active, model_id=self.state.model_id(), target_language=str(self.tgt.currentData() or ""))
        self._finish_suspension(sess, getattr(stats, "done", None), getattr(stats, "total", None))

    def _suspend_before_next(self, active: float, reason: str = "limit") -> None:
        """Libro completato proprio al limite (o alla richiesta dell'utente) e altri libri in coda: ci si ferma prima del successivo."""
        self._queue_active = False
        self._limit_requested = False
        self._user_suspend = ""
        nxt = self.queue[0]
        sess = SessionState(
            book=str(nxt), output="", queue=[str(p) for p in self.queue[1:]], state="suspended", reason=reason,
            active_seconds=active, model_id=self.state.model_id(), target_language=str(self.tgt.currentData() or ""))
        self._finish_suspension(sess, 0, None)

    def _finish_suspension(self, sess: SessionState, done: int | None, total: int | None) -> None:
        try:
            self.state.session_store.save(sess)
        except Exception:  # noqa: BLE001
            log.exception("Sessione non salvata")
        if sess.reason in USER_SUSPEND_REASONS:
            # sospensione chiesta dall'utente: nessuno spegnimento del motore (oltre a quello normale alla chiusura)
            # e nessuna azione finale
            self.p_status.setText(t("Sessione sospesa a fine lotto. I segmenti tradotti sono salvati."))
            self._show_resume_banner(sess, done, total)
            self._update_session_label()
            return
        msg = t("Sessione sospesa: limite di tempo raggiunto. I segmenti tradotti sono salvati.")
        if self.state.settings.unload_on_limit:
            msg += " " + t("Spengo il motore per liberare la memoria…")
            # «Avvia» e «Riprendi» restano disattivati finché il motore non è spento: un job partito nel frattempo
            # si ritroverebbe il llama-server ucciso da questo spegnimento
            self._engine_unloading = True
            self.start_btn.setEnabled(False)
            run_task(lambda: self.state.stop_engine(timeout=30), on_done=self._engine_unloaded, on_error=self._engine_unload_failed)
        self.p_status.setText(msg)
        self._show_resume_banner(sess, done, total)
        self._update_session_label()
        if self.state.settings.end_action != "none" and self.state.settings.end_action_on_limit:
            self._start_end_action(t("Limite di tempo raggiunto: sessione sospesa."))

    def _end_unloading(self) -> None:
        self._engine_unloading = False
        self.start_btn.setEnabled(not self.state.translating)
        if self._resume_btn is not None:
            try:
                self._resume_btn.setEnabled(True)
            except RuntimeError:  # il banner è stato nascosto e il pulsante eliminato
                self._resume_btn = None

    def _engine_unloaded(self, stopped: object) -> None:
        self._end_unloading()
        if stopped:
            self.p_status.setText(t("Sessione sospesa: limite di tempo raggiunto. I segmenti tradotti sono salvati.") + " "
                                  + t("Motore spento per liberare la memoria."))
        else:
            log.warning("Motore occupato: non spento dopo il limite di tempo")

    def _engine_unload_failed(self, message: str) -> None:
        self._end_unloading()
        log.warning("Motore non spento dopo il limite: %s", message)

    # --------------------------------------------------- ripresa della sessione
    def _check_resumable_session(self) -> None:
        """All'apertura della pagina: propone di riprendere una sessione non completata."""
        try:
            if self.state.translating or self.job is not None:
                return
            sess = self.state.session_store.load()
            if sess is None or sess.state not in ("interrupted", "suspended") or not Path(sess.book).exists():
                self.resume_banner.hide()
                return
            self._show_resume_banner(sess)
        except Exception:  # noqa: BLE001
            log.exception("Controllo della sessione precedente non riuscito")

    def _resume_text(self, sess: SessionState, counts: tuple[int, int] | None) -> str:
        name = Path(sess.book).name
        if sess.state == "suspended" and sess.reason == "user":
            text = t("Sessione sospesa a fine lotto: {book}", book=name)
        elif sess.state == "suspended" and sess.reason == "close":
            text = t("Sessione sospesa alla chiusura del programma: {book}", book=name)
        elif sess.state == "suspended":
            text = t("Sessione sospesa per il limite di tempo: {book}", book=name)
        else:
            text = t("Sessione precedente non completata: {book}", book=name)
        if sess.queue:
            text += " " + t("(+{n} in coda)", n=len(sess.queue))
        if counts is not None:
            text += " · " + t("tradotti {done}/{total}", done=counts[0], total=counts[1])
        if sess.state == "suspended" and sess.active_seconds > 0:
            text += " · " + t("tempo usato: {time}", time=_dur(sess.active_seconds))
        if sess.state == "interrupted":
            if sess.reason.startswith("error:"):
                text += "\n" + t("Errore:") + sess.reason[len("error:"):]
            elif sess.reason == "manual":
                text += "\n" + t("Interrotta dall'utente.")
            else:
                text += "\n" + t("Il programma è stato chiuso o il computer spento durante la traduzione.")
        return text

    def _show_resume_banner(self, sess: SessionState, done: int | None = None, total: int | None = None) -> None:
        self.resume_banner.clear_actions()
        have = done is not None and total
        self.resume_banner.show_message(self._resume_text(sess, (int(done), int(total)) if have else None),
                                        "warning" if sess.state == "interrupted" else "info")
        self._resume_btn = button(t("Riprendi"), "primary", self.resume_session,
                                  tooltip=t("Riapre il libro, ripristina destinazione e coda e riparte da dove eri arrivato."))
        self._resume_btn.setEnabled(not self._engine_unloading)  # finché il motore si sta spegnendo non si riparte
        self.resume_banner.actions.addWidget(self._resume_btn)
        self.resume_banner.actions.addWidget(button(t("Scarta"), "ghost", self.discard_session,
                                                    tooltip=t("Dimentica la sessione. Le traduzioni già fatte restano in memoria.")))
        if have:
            return
        self._resume_token += 1
        token = self._resume_token

        def work() -> tuple[int, int]:
            from app.epub.book import EpubBook

            path = Path(sess.book)
            job = TranslationJob(EpubBook.open(path), None, self.state.settings.translation, self.state.memory,  # type: ignore[arg-type]
                                 sess.model_id or self.state.model_id(), 8192)
            total_segments = job.prepare()
            return min(total_segments, self.state.memory.count_for_book(path.stem)), total_segments

        def done_cb(result: object) -> None:
            if token != self._resume_token or not self.resume_banner.isVisibleTo(self):
                return
            counts = result  # type: ignore[assignment]
            self.resume_banner.text.setText(self._resume_text(sess, counts))  # type: ignore[arg-type]

        run_task(work, on_done=done_cb, on_error=lambda m: log.info("Conteggio della sessione non riuscito: %s", m))

    def discard_session(self) -> None:
        self.state.session_store.clear()
        self._resume_token += 1
        self.resume_banner.hide()
        self._session_base = 0.0
        self._update_session_label()

    def resume_session(self) -> None:
        """Riapre libro, destinazione e coda della sessione salvata e riavvia la traduzione."""
        if self.state.translating or self.job is not None or self._engine_unloading:
            return
        sess = self.state.session_store.load()
        if sess is None:
            self.resume_banner.hide()
            return
        book = Path(sess.book)
        if not book.exists():
            QMessageBox.warning(self, t("Sessione"), t("Il libro della sessione non esiste più:") + f"\n{book}")
            return
        diffs = []
        if sess.model_id and sess.model_id != self.state.model_id():
            diffs.append(t("• Modello: {old} → {new}", old=sess.model_id.split(":", 1)[-1], new=self.state.model_id().split(":", 1)[-1]))
        current_lang = str(self.tgt.currentData() or "")
        if sess.target_language and find_language(sess.target_language).code != current_lang:
            diffs.append(t("• Lingua di arrivo: {old} → {new}", old=t(find_language(sess.target_language).label),
                           new=t(find_language(current_lang).label)))
        if diffs:
            answer = QMessageBox.question(
                self, t("Riprendi la sessione"),
                t("Il modello o la lingua di arrivo sono diversi da quelli della sessione salvata:") + "\n" + "\n".join(diffs) + "\n\n"
                + t("I segmenti già tradotti con le impostazioni precedenti non verrebbero riutilizzati e sarebbero ritradotti. Continuare?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        try:
            self.state.open_book(book)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, t("EPUB non valido"), t("Impossibile aprire il file:") + f"\n{exc}")
            return
        queue = [Path(q) for q in sess.queue if Path(q).exists()]
        dropped = len(sess.queue) - len(queue)
        self.queue = queue
        self._refresh_queue()
        if sess.output:
            self.output.setText(sess.output)
        limit = self._limit_seconds()
        # dopo una sospensione per limite (o se il limite è già esaurito) si parte con un periodo di lavoro nuovo
        fresh = sess.state == "suspended" or (limit > 0 and sess.active_seconds >= limit)
        self._pending_base = 0.0 if fresh else sess.active_seconds
        self.resume_banner.hide()
        try:
            self.start()
        finally:
            self._pending_base = 0.0
        if dropped and self.state.translating:
            self.banner.show_message(t("{n} libri della coda non esistono più e sono stati saltati.", n=dropped), "warning")

    # ------------------------------------------------------- azione al termine
    def _start_end_action(self, reason: str) -> None:
        action = self.state.settings.end_action
        if action not in ACTIVE_ACTIONS or self._end_dialog is not None or self.state.translating:
            return
        from app.gui.end_action import EndActionDialog

        dlg = EndActionDialog(action, reason, parent=self.window())
        self._end_dialog = dlg
        dlg.accepted.connect(lambda: self._end_accepted(action))
        dlg.rejected.connect(self._end_cancelled)
        dlg.open()

    def _end_cancelled(self) -> None:
        dlg, self._end_dialog = self._end_dialog, None
        action = getattr(dlg, "action", "")
        if action in ("shutdown", "sleep"):
            # «Spegni/Sospendi» valgono una volta sola: annullando il conto alla rovescia la scelta torna su «Nessuna»
            self._set_end_action("none")
            self.end_combo.setToolTip(self._end_tooltip_base)
            try:
                self.state.settings_manager.save(self.state.settings)
            except Exception:  # noqa: BLE001
                log.exception("Impostazioni non salvate dopo l'annullamento dell'azione finale")
            self.banner.show_message(t("Azione finale annullata: «{action}» non verrà eseguita e la scelta «Al termine» è tornata su «Nessuna».",
                                       action=t(END_ACTIONS[action])), "info")
            return
        self.banner.show_message(t("Azione finale annullata."), "info")

    def _end_accepted(self, action: str) -> None:
        """Conto alla rovescia concluso: salva tutto, ferma il motore (in background) ed esegue l'azione."""
        self._end_dialog = None
        if self.state.translating:
            return  # sicurezza: nel frattempo è ripartito un lavoro
        busy = self.state.open_work()
        if busy and not self._confirm_end_with_open_work(action, busy):
            self._end_open_work_declined(action)
            return
        if action in ("shutdown", "sleep"):
            # prima di agire, perché lo spegnimento può uccidere il programma prima di poter salvare:
            # la prossima traduzione non deve spegnere il computer senza una nuova scelta dell'utente
            self._set_end_action("none")
            self._end_tooltip_note = t("L'ultima azione («{action}») è stata eseguita e reimpostata su «Nessuna» per sicurezza: "
                                       "la prossima traduzione non spegnerà né sospenderà il computer senza una nuova scelta.",
                                       action=t(END_ACTIONS[action]))
            self.end_combo.setToolTip(self._end_tooltip_base + "\n" + self._end_tooltip_note)
        try:
            self.state.settings_manager.save(self.state.settings)
        except Exception:  # noqa: BLE001
            log.exception("Impostazioni non salvate prima dell'azione finale")
        self.p_status.setText(t("Azione finale in corso: {action}…", action=t(END_ACTIONS[action])))
        perform_fn = self._perform

        def work() -> bool:
            self.state.stop_engine(timeout=15)  # libera VRAM/RAM; se è occupato si prosegue comunque
            return bool(perform_fn(action)) if action in ("shutdown", "sleep") else True

        run_task(work, on_done=lambda ok: self._end_done(action, bool(ok)), on_error=lambda m: self._end_done(action, False, m))

    def _confirm_end_with_open_work(self, action: str, busy: list[str]) -> bool:
        """C'è altro lavoro aperto (editor con modifiche non salvate, download, installazione): decide l'utente."""
        answer = QMessageBox.question(
            self, t("Azione al termine"),
            t("C'è altro lavoro aperto:") + "\n" + "\n".join(f"• {b}" for b in busy) + "\n\n"
            + t("Eseguire comunque «{action}»? Il lavoro aperto potrebbe andare perso.", action=t(END_ACTIONS[action])),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def _end_open_work_declined(self, action: str) -> None:
        """Azione non eseguita per via del lavoro aperto: Spegni/Sospendi non restano memorizzati (valgono una volta sola)."""
        if action in ("shutdown", "sleep"):
            self._set_end_action("none")
            self.end_combo.setToolTip(self._end_tooltip_base)
            try:
                self.state.settings_manager.save(self.state.settings)
            except Exception:  # noqa: BLE001
                log.exception("Impostazioni non salvate")
        self.banner.show_message(t("Azione finale non eseguita: c'è altro lavoro aperto (modifiche non salvate, download o installazione in corso). "
                                   "Completalo, poi esegui a mano «{action}».", action=t(END_ACTIONS[action])), "warning")

    def _set_end_action(self, action: str) -> None:
        self.state.settings.end_action = action
        self.end_combo.blockSignals(True)
        self.end_combo.setCurrentIndex(max(0, self.end_combo.findData(action)))
        self.end_combo.blockSignals(False)
        self.end_on_limit.setEnabled(action != "none")

    def _end_done(self, action: str, ok: bool, message: str = "") -> None:
        if action == "close":
            self.window().close()  # main_window non chiede conferme se state.translating è False
            return
        if ok:
            self.banner.show_message(t("Azione eseguita: {action}. La scelta «Al termine» è tornata su «Nessuna» per sicurezza.",
                                       action=t(END_ACTIONS[action])), "info")
            return
        self._set_end_action(action)  # non eseguita: la scelta dell'utente resta
        self.end_combo.setToolTip(self._end_tooltip_base)
        self.state.settings_manager.save(self.state.settings)
        QMessageBox.warning(self, t("Azione al termine"),
                            t("Impossibile eseguire «{action}»: il sistema non ha accettato il comando. Eseguila a mano.",
                              action=t(END_ACTIONS[action])) + (f"\n{message}" if message else ""))

    # ------------------------------------------------------- lettura parziale
    def _update_read_btn(self) -> None:
        self.read_btn.setEnabled(self.state.book is not None and not self._preview_busy)

    def read_partial(self) -> None:
        """Genera in background l'anteprima con il lavoro già in memoria e la mostra nel lettore."""
        book = self.state.book
        if book is None or self._preview_busy:
            return
        from app.engine.preview import build_partial_preview, preview_path_for

        job = self.job
        out = self._current_out if (job is not None or self.state.translating) and self._current_out else Path(
            self.output.text().strip() or default_output_path(book.path, self.tgt.currentData(), self.state.output_folder))
        target = preview_path_for(out)
        book_path = book.path
        title = book.metadata.title or book.path.stem
        if job is not None:  # stesse impostazioni del job in corso: chiavi della memoria identiche
            args = (job.settings, self.state.memory, job.model_id, job.glossary, job.story, job.book_key, job.prompt_format)
        else:
            args = (self.state.settings.translation, self.state.memory, self.state.model_id(), self.state.effective_glossary(),
                    self.state.story, self.state.book_key, self.state.prompt_format())
        self._preview_busy = True
        self._update_read_btn()
        self.read_btn.setText(t("Preparazione dell'anteprima…"))
        if self._reader is not None:
            self._reader.set_busy(True)

        def work() -> object:
            settings, memory, model_id, glossary, story, key, fmt = args
            return build_partial_preview(book_path, target, settings, memory, model_id, glossary=glossary, story=story,
                                         book_key=key, prompt_format=fmt)

        run_task(work, on_done=lambda r: self._preview_ready(r, title), on_error=self._preview_failed)

    def _discard_preview(self, result: JobResult) -> None:
        """Libro completato: l'anteprima «_anteprima.epub» non serve più. Il lettore, se la mostrava, passa al file finale."""
        from app.engine.preview import preview_path_for

        if result.output_path is None:
            return
        preview = preview_path_for(Path(result.output_path))
        if self._preview_busy:
            self._preview_cleanup = preview  # ne sta nascendo una: si elimina appena finisce
            return
        self._remove_preview(preview, Path(result.output_path), result.segments)

    def _remove_preview(self, preview: Path, final: Path, total: int = 0) -> None:
        reader = self._reader
        shown = getattr(getattr(reader, "_result", None), "path", None)
        if reader is not None and shown is not None and Path(shown) == preview:
            # il lettore sta mostrando l'anteprima: lo si porta sul libro finale prima di eliminarla
            try:
                title = (self.state.book.metadata.title if self.state.book is not None else "") or final.stem
                reader.set_preview(PreviewResult(final, total, total, []), title)
            except Exception:  # noqa: BLE001
                log.exception("Lettore non aggiornato sul file finale")
                reader.hide()
        try:
            preview.unlink(missing_ok=True)
        except OSError as exc:  # aperta altrove (Windows): resta lì, non è un errore della traduzione
            log.warning("Anteprima non eliminata (%s): %s", preview, exc)

    @staticmethod
    def _is_locked_error(message: str) -> bool:
        low = message.lower()
        return any(k in low for k in ("winerror 32", "winerror 5", "permission denied", "errno 13", "errno 16", "accesso negato",
                                      "used by another process", "altro processo", "being used", "permissionerror"))

    def _end_preview(self) -> None:
        self._preview_busy = False
        self.read_btn.setText(t("Leggi la parte tradotta…"))
        self._update_read_btn()

    def _preview_ready(self, result: object, title: str) -> None:
        from app.gui.reader_dialog import ReaderDialog

        self._end_preview()
        pending, self._preview_cleanup = self._preview_cleanup, None
        if pending is not None:
            # nel frattempo il libro è stato completato: l'anteprima appena nata non serve più
            final = self._last_output
            if final is not None:
                self._remove_preview(pending, Path(final))
            return
        try:
            if self._reader is None:
                self._reader = ReaderDialog(self.window())
                self._reader.refresh_requested.connect(self.read_partial)
            self._reader.set_preview(result, title)  # type: ignore[arg-type]
            self._reader.show()
            self._reader.raise_()
            self._reader.activateWindow()
        except Exception as exc:  # noqa: BLE001
            log.exception("Lettore non aperto")
            self.banner.show_message(t("Impossibile aprire il lettore:") + f" {exc}", "warning")

    def _preview_failed(self, message: str) -> None:
        self._end_preview()
        pending, self._preview_cleanup = self._preview_cleanup, None
        if pending is not None:
            return  # il libro è completo: l'anteprima non serve più
        if self._is_locked_error(message):
            message = t("il file dell'anteprima è bloccato, probabilmente aperto in un'altra applicazione (ad esempio un lettore EPUB). "
                        "Chiudi l'applicazione esterna e riprova.") + f"\n({message})"
        if self._reader is not None:
            self._reader.show_error(message)
        self.banner.clear_actions()
        self.banner.show_message(t("Impossibile preparare l'anteprima:") + f" {message}", "warning")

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
        if report_file is None and self._last_output and not report_path_for(self._last_output).exists():
            self.banner.clear_actions()
            self.banner.show_message(t("Nessuna segnalazione residua: tutte le correzioni sono state applicate."), "success")
            self.banner.actions.addWidget(button(t("Apri cartella"), None, self.open_folder))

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
        if not self._last_output:
            return
        from app.engine.review_export import review_paths
        report = self._last_output.with_name(self._last_output.stem + "_report.txt")
        review_html, _ = review_paths(self._last_output)
        if report.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(report)))
        elif review_html.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(review_html)))
        else:
            QMessageBox.warning(self, t("Report"), t("Report non trovato:") + f"\n{report}")
