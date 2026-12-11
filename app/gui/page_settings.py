from __future__ import annotations

from datetime import datetime
import logging

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QSpinBox,
)

from app import APP_NAME, AUTHOR, AUTHOR_URL, __version__
from app.gui.state import AppState
from app.i18n import t
from app.gui.widgets import Banner, Card, Page, SegmentedControl, button, label
from app.paths import logs_dir


def _form() -> QFormLayout:
    f = QFormLayout()
    f.setHorizontalSpacing(18)
    f.setVerticalSpacing(10)
    return f


class SettingsPage(Page):
    def __init__(self, state: AppState) -> None:
        super().__init__(t("Impostazioni"), t("Aspetto, parametri avanzati di traduzione, cartelle e manutenzione."))
        self.state = state
        s = state.settings
        ts = s.translation

        look = Card(t("Aspetto"))
        self.theme = SegmentedControl({"system": t("Sistema"), "light": t("Chiaro"), "dark": t("Scuro")})
        self.theme.set_value(s.theme)
        self.theme.changed.connect(self._theme)
        self.language = SegmentedControl({"system": t("Sistema"), "it": "Italiano", "en": "English"})
        self.language.set_value(s.ui_language)
        self.language.changed.connect(self._language)
        f = _form()
        f.addRow(t("Tema"), self.theme)
        f.addRow(t("Lingua"), self.language)
        self.cpu_temp = QCheckBox(t("Mostra la temperatura della CPU nel Monitor"))
        self.cpu_temp.setChecked(s.show_cpu_temp)
        self.cpu_temp.setToolTip(t("Su Windows serve LibreHardwareMonitor con il server web attivo. Disattivala se non ti serve: "
                                   "ShioriShift smette anche di cercarla."))
        self.cpu_temp.toggled.connect(self._cpu_temp_toggled)
        f.addRow("", self.cpu_temp)
        state.settings_changed.connect(self._sync_cpu_temp)
        look.add_layout(f)
        self.add(look)

        adv = Card(t("Traduzione avanzata"), t("I valori predefiniti vanno bene nella maggior parte dei casi."))
        f = _form()
        self.temp = self._dspin(ts.temperature, 0.0, 1.5, 0.05, "temperature")
        f.addRow(t("Temperatura"), self.temp)
        self.top_p = self._dspin(ts.top_p, 0.1, 1.0, 0.05, "top_p")
        f.addRow(t("Top-p"), self.top_p)
        self.rep = self._dspin(ts.repeat_penalty, 1.0, 1.5, 0.01, "repeat_penalty")
        f.addRow(t("Penalità ripetizione"), self.rep)
        self.batch = QSpinBox()
        self.batch.setRange(0, 6000)
        self.batch.setSingleStep(100)
        self.batch.setSpecialValueText(t("Automatica"))
        self.batch.setValue(ts.batch_tokens)
        self.batch.setMaximumWidth(160)
        self.batch.valueChanged.connect(lambda v: self._set_t("batch_tokens", v))
        self.batch.setToolTip(t("Token di testo per richiesta. Lotti piccoli = più precisione con modelli piccoli; lotti grandi = più velocità."))
        f.addRow(t("Dimensione lotto (token)"), self.batch)
        self.retries = QSpinBox()
        self.retries.setRange(1, 6)
        self.retries.setValue(ts.max_retries)
        self.retries.setMaximumWidth(160)
        self.retries.valueChanged.connect(lambda v: self._set_t("max_retries", v))
        f.addRow(t("Tentativi per segmento"), self.retries)
        self.toc = QCheckBox(t("Traduci anche l'indice (toc.ncx)"))
        self.toc.setChecked(ts.translate_toc)
        self.toc.toggled.connect(lambda v: self._set_t("translate_toc", v))
        f.addRow("", self.toc)
        self.instructions = QPlainTextEdit(ts.custom_instructions)
        self.instructions.setPlaceholderText(t("Istruzioni aggiuntive per il traduttore, es.: «Mantieni gli onorifici giapponesi (-san, -sama)». "
                                             "«Usa il passato remoto nella narrazione.»"))
        self.instructions.setFixedHeight(90)
        self.instructions.textChanged.connect(lambda: self._set_t("custom_instructions", self.instructions.toPlainText()))
        f.addRow(t("Istruzioni personali"), self.instructions)
        self.epubcheck = QCheckBox(t("Valida l'EPUB tradotto con epubcheck (se installato)"))
        self.epubcheck.setChecked(ts.epubcheck)
        self.epubcheck.setToolTip(t("Dopo la scrittura controlla l'EPUB con epubcheck del W3C. Nel report finiscono solo gli "
                                    "errori che l'originale non aveva. Serve Java per epubcheck.jar."))
        self.epubcheck.toggled.connect(lambda v: (self._set_t("epubcheck", v), self._sync_epubcheck()))
        f.addRow("", self.epubcheck)
        row = QHBoxLayout()
        self.epubcheck_path = QLineEdit(ts.epubcheck_path)
        self.epubcheck_path.setPlaceholderText(t("Automatico (EPUBCHECK, PATH, pacchetto Python epubcheck)"))
        self.epubcheck_path.editingFinished.connect(
            lambda: (self._set_t("epubcheck_path", self.epubcheck_path.text().strip()), self._sync_epubcheck()))
        row.addWidget(self.epubcheck_path, 1)
        row.addWidget(button(t("Sfoglia…"), None, self._browse_epubcheck))
        f.addRow(t("epubcheck"), row)
        self.epubcheck_status = label("", "faint", wrap=True)
        f.addRow("", self.epubcheck_status)
        self._sync_epubcheck()
        adv.add_layout(f)
        self.add(adv)

        paths = Card(t("Cartelle e download"))
        f = _form()
        row = QHBoxLayout()
        self.models_dir = QLineEdit(str(state.models_dir))
        self.models_dir.editingFinished.connect(self._models_dir)
        row.addWidget(self.models_dir, 1)
        row.addWidget(button(t("Sfoglia…"), None, self._browse_models))
        self.models_dir.setToolTip(t("Dove vengono scaricati e cercati i modelli GGUF. Predefinita: la cartella LLM del programma."))
        f.addRow(t("Cartella modelli"), row)
        self.output_mode = SegmentedControl({"beside": t("Accanto all'originale"), "folder": t("In una cartella a scelta")})
        self.output_mode.set_value(s.output_mode)
        self.output_mode.changed.connect(self._output_mode)
        f.addRow(t("File tradotti"), self.output_mode)
        row = QHBoxLayout()
        self.output_dir = QLineEdit(s.output_dir)
        self.output_dir.setPlaceholderText(t("Cartella in cui salvare gli EPUB tradotti"))
        self.output_dir.editingFinished.connect(lambda: self._set_output_dir(self.output_dir.text().strip()))
        row.addWidget(self.output_dir, 1)
        self.output_browse = button(t("Sfoglia…"), None, self._browse_output)
        row.addWidget(self.output_browse)
        f.addRow(t("Cartella file tradotti"), row)
        self._sync_output_widgets()
        self.hf_endpoint = QLineEdit(s.engine.hf_endpoint)
        self.hf_endpoint.setToolTip(t("Server Hugging Face o mirror compatibile (es. https://hf-mirror.com)"))
        self.hf_endpoint.editingFinished.connect(lambda: self._set_e("hf_endpoint", self.hf_endpoint.text().strip() or "https://huggingface.co"))
        f.addRow(t("Endpoint Hugging Face"), self.hf_endpoint)
        self.hf_token = QLineEdit(state.secrets.get("huggingface"))
        self.hf_token.setEchoMode(QLineEdit.EchoMode.Password)
        self.hf_token.setPlaceholderText(t("Solo per modelli con licenza da accettare (facoltativo)"))
        self.hf_token.editingFinished.connect(self._save_hf_token)
        f.addRow(t("Token Hugging Face"), self.hf_token)
        paths.add_layout(f)
        self.add(paths)

        maint = Card(t("Memoria di traduzione"), t("Ogni segmento tradotto viene salvato: un libro interrotto riprende senza perdere lavoro e le frasi ripetute non vengono ritradotte."))
        row = QHBoxLayout()
        row.addWidget(button(t("Svuota per il libro aperto"), None, self._clear_book))
        row.addWidget(button(t("Svuota tutta la memoria"), "danger", self._clear_all))
        row.addStretch(1)
        maint.add_layout(row)
        self.debug = QCheckBox(t("Log dettagliato (debug)"))
        self.debug.setChecked(s.debug)
        self.debug.toggled.connect(self._debug)
        maint.add(self.debug)
        self.add(maint)

        about = Card(t("Informazioni"))
        about.add(label(f"{APP_NAME} {__version__}", "h3"))
        about.add(label(t("Traduttore di EPUB con modelli di intelligenza artificiale locali e API esterne."), "muted", wrap=True))
        link = label(f'{t("Autore")}: <a href="{AUTHOR_URL}">{AUTHOR}</a> · <a href="{AUTHOR_URL}">GitHub</a>')
        link.setOpenExternalLinks(True)
        about.add(link)
        about.add(label(t("Motore di inferenza: llama.cpp (MIT) · Interfaccia: Qt / PySide6 (LGPL) · Modelli da Hugging Face, ognuno con la propria licenza."), "faint", wrap=True))
        about.add(label(t("Software libero con licenza GNU GPL v3.0. Usalo solo con libri che possiedi legalmente e senza DRM: "
                          "ShioriShift non rimuove né aggira alcuna protezione. Le traduzioni sono per uso personale; "
                          "i diritti sulle opere restano ai rispettivi autori, editori e titolari."), "faint", wrap=True))
        self.add(about)

        upd = Card(t("Aggiornamenti"), t("Controlla le nuove versioni pubblicate su GitHub. Viene inviata solo la richiesta, "
                                         "nessun dato personale; il download resta a te, dal browser."))
        self.auto_updates = QCheckBox(t("Controlla automaticamente all'avvio (al massimo una volta al giorno)"))
        self.auto_updates.setChecked(s.check_updates)
        self.auto_updates.toggled.connect(lambda v: self._set_app("check_updates", v))
        upd.add(self.auto_updates)
        self.prereleases = QCheckBox(t("Includi le versioni di anteprima (beta)"))
        self.prereleases.setChecked(s.include_prereleases)
        self.prereleases.toggled.connect(lambda v: self._set_app("include_prereleases", v))
        upd.add(self.prereleases)
        self.model_updates = QCheckBox(t("Controlla aggiornamenti dei modelli scaricati"))
        self.model_updates.setChecked(s.check_model_updates)
        self.model_updates.toggled.connect(lambda v: self._set_app("check_model_updates", v))
        upd.add(self.model_updates)
        self.model_check_label = label(self._model_check_text(), "faint")
        upd.add(self.model_check_label)
        self.engine_updates = QCheckBox(t("Controlla aggiornamenti del motore (llama.cpp / Ollama)"))
        self.engine_updates.setChecked(s.check_engine_updates)
        self.engine_updates.toggled.connect(lambda v: self._set_app("check_engine_updates", v))
        upd.add(self.engine_updates)
        self.engine_check_label = label(self._engine_check_text(), "faint")
        upd.add(self.engine_check_label)
        state.settings_changed.connect(self._refresh_check_labels)
        row = QHBoxLayout()
        self.check_button = button(t("Verifica aggiornamenti"), None, self._check_updates)
        row.addWidget(self.check_button)
        self.update_status = label(self._last_check_text(), "muted", wrap=True)
        row.addWidget(self.update_status, 1)
        upd.add_layout(row)
        self.add(upd)
        self._manual_check = False
        state.update_checked.connect(self._update_checked)

        self.banner = Banner()
        self.add(self.banner)
        self.finish()

    def _save_hf_token(self) -> None:
        self.state.secrets.set("huggingface", self.hf_token.text().strip())
        if self.state.secrets.warning:  # secrets.json era illeggibile ed è stato messo da parte
            self.banner.show_message(self.state.secrets.warning, "warning")
            self.state.secrets.warning = ""

    def _dspin(self, value: float, lo: float, hi: float, step: float, field: str) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setRange(lo, hi)
        sp.setSingleStep(step)
        sp.setDecimals(2)
        sp.setValue(value)
        sp.setMaximumWidth(140)
        sp.valueChanged.connect(lambda v: self._set_t(field, float(v)))
        return sp

    def _set_t(self, field: str, value: object) -> None:
        setattr(self.state.settings.translation, field, value)
        self.state.settings_manager.save(self.state.settings)

    def _set_e(self, field: str, value: object) -> None:
        setattr(self.state.settings.engine, field, value)
        self.state.save_settings()

    def _set_app(self, field: str, value: object) -> None:
        setattr(self.state.settings, field, value)
        self.state.settings_manager.save(self.state.settings)

    @staticmethod
    def _when_text(ts: float) -> str:
        if ts <= 0:
            return t("Nessuna verifica effettuata.")
        when = datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M")
        return t("Ultima verifica: {when}", when=when)

    def _last_check_text(self) -> str:
        return self._when_text(self.state.settings.last_update_check)

    def _model_check_text(self) -> str:
        return self._when_text(self.state.settings.last_model_check)

    def _engine_check_text(self) -> str:
        return self._when_text(self.state.settings.last_engine_check)

    def _refresh_check_labels(self) -> None:
        # i controlli automatici di modelli e motore aggiornano la data a verifica riuscita
        self.model_check_label.setText(self._model_check_text())
        self.engine_check_label.setText(self._engine_check_text())

    def _check_updates(self) -> None:
        if self.state.check_updates(manual=True):
            self._manual_check = True
        self.check_button.setEnabled(False)
        self.update_status.setText(t("Verifica in corso…"))

    def _update_checked(self, result, error: str) -> None:  # noqa: ANN001
        manual = self._manual_check
        self._manual_check = False
        self.check_button.setEnabled(True)
        if error:
            self.update_status.setText(t("Verifica non riuscita: {error}", error=error))
            return
        if result.latest is None:
            self.update_status.setText(t("Nessuna versione pubblicata su GitHub."))
        elif result.update_available:
            self.update_status.setText(t("Disponibile la versione {version}.", version=result.latest.version))
            if manual:
                from app.gui.update_dialog import UpdateDialog

                UpdateDialog(self.state, result.latest, self).exec()
        else:
            self.update_status.setText(t("Stai usando l'ultima versione ({version}).", version=result.current))

    def _theme(self, theme: str) -> None:
        self.state.settings.theme = theme
        self.state.settings_manager.save(self.state.settings)
        self.state.theme_changed.emit()

    def _language(self, code: str) -> None:
        if self.state.translating:
            self.language.set_value(self.state.settings.ui_language)
            self.banner.show_message(t("Attendi la fine della traduzione per cambiare lingua."), "warning")
            return
        self.state.settings.ui_language = code
        self.state.settings_manager.save(self.state.settings)
        self.state.language_changed.emit()

    def _models_dir(self) -> None:
        path = self.models_dir.text().strip()
        self._set_e("models_dir", path)
        self.state.models_changed.emit()

    def _cpu_temp_toggled(self, value: bool) -> None:
        if self.state.settings.show_cpu_temp != value:
            self.state.settings.show_cpu_temp = value
            self.state.save_settings()

    def _sync_cpu_temp(self) -> None:
        """Casella allineata se la temperatura è stata nascosta dalla pagina Monitor."""
        if self.cpu_temp.isChecked() != self.state.settings.show_cpu_temp:
            self.cpu_temp.blockSignals(True)
            self.cpu_temp.setChecked(self.state.settings.show_cpu_temp)
            self.cpu_temp.blockSignals(False)

    def _sync_epubcheck(self) -> None:
        """Stato di epubcheck sotto il campo: trovato (con il comando) o no."""
        from app.engine.epubcheck import find_epubcheck

        ts = self.state.settings.translation
        self.epubcheck_path.setEnabled(ts.epubcheck)
        if not ts.epubcheck:
            self.epubcheck_status.setText("")
            return
        cmd = find_epubcheck(ts.epubcheck_path)
        if cmd:
            self.epubcheck_status.setText(t("Trovato: {cmd}", cmd=" ".join(cmd)))
        elif ts.epubcheck_path:
            self.epubcheck_status.setText(t("Non trovato in questo percorso (per epubcheck.jar serve anche Java)."))
        else:
            self.epubcheck_status.setText(t("Non installato: la validazione viene saltata. Scarica epubcheck da "
                                            "github.com/w3c/epubcheck e indica qui epubcheck.jar."))

    def _browse_epubcheck(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, t("Scegli epubcheck"), "", t("epubcheck (*.jar *.exe *.bat *.cmd);;Tutti i file (*)"))
        if path:
            self.epubcheck_path.setText(path)
            self._set_t("epubcheck_path", path)
            self._sync_epubcheck()

    def _browse_models(self) -> None:
        path = QFileDialog.getExistingDirectory(self, t("Cartella modelli"), self.models_dir.text())
        if path:
            self.models_dir.setText(path)
            self._models_dir()

    def _sync_output_widgets(self) -> None:
        on = self.state.settings.output_mode == "folder"
        self.output_dir.setEnabled(on)
        self.output_browse.setEnabled(on)

    def _save_output(self) -> None:
        self.state.settings_manager.save(self.state.settings)
        self._sync_output_widgets()
        self.state.output_changed.emit()

    def _output_mode(self, mode: str) -> None:
        self.state.settings.output_mode = mode
        if mode == "folder" and not self.state.settings.output_dir:
            self._save_output()
            self._browse_output()
            if not self.state.settings.output_dir:  # nessuna cartella scelta: si resta accanto all'originale
                self.state.settings.output_mode = "beside"
                self.output_mode.set_value("beside")
        self._save_output()

    def _set_output_dir(self, path: str) -> None:
        self.state.settings.output_dir = path
        self._save_output()

    def _browse_output(self) -> None:
        start = self.output_dir.text() or self.state.settings.last_folder
        path = QFileDialog.getExistingDirectory(self, t("Cartella file tradotti"), start)
        if path:
            self.output_dir.setText(path)
            self._set_output_dir(path)

    def _clear_book(self) -> None:
        if self.state.book is None:
            self.banner.show_message(t("Nessun libro aperto."), "warning")
            return
        self.state.memory.clear_book(self.state.book_key)
        self.banner.show_message(t("Memoria del libro svuotata: la prossima traduzione ripartirà da zero."), "success")

    def _clear_all(self) -> None:
        if QMessageBox.question(self, t("Svuota memoria"), t("Eliminare tutte le traduzioni memorizzate?")) == QMessageBox.StandardButton.Yes:
            self.state.memory.clear()
            self.banner.show_message(t("Memoria di traduzione svuotata."), "success")

    def _debug(self, on: bool) -> None:
        self.state.settings.debug = on
        self.state.settings_manager.save(self.state.settings)
        logging.getLogger("app").setLevel(logging.DEBUG if on else logging.INFO)


class QtLogHandler(logging.Handler):
    def __init__(self, emit_fn) -> None:  # noqa: ANN001
        super().__init__()
        self.emit_fn = emit_fn
        self.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s  %(name)s  %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.emit_fn(self.format(record))
        except RuntimeError:
            pass


class LogPage(Page):
    line = Signal(str)

    def __init__(self, state: AppState) -> None:
        super().__init__(t("Log"), t("Messaggi dell'applicazione e del motore. Utili in caso di problemi."))
        card = Card()
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setMaximumBlockCount(5000)
        font = QFont("Cascadia Mono")
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPointSize(9)
        self.view.setFont(font)
        self.view.setMinimumHeight(520)
        card.add(self.view)
        row = QHBoxLayout()
        row.addWidget(button(t("Copia tutto"), None, lambda: QApplication.clipboard().setText(self.view.toPlainText())))
        row.addWidget(button(t("Pulisci"), None, self.view.clear))
        row.addStretch(1)
        row.addWidget(button(t("Apri cartella log"), "ghost", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(logs_dir())))))
        card.add_layout(row)
        self.add(card)
        self.finish()
        self.line.connect(self._append)
        self.handler = QtLogHandler(self.line.emit)
        self.handler.setLevel(logging.INFO)
        logging.getLogger().addHandler(self.handler)

    def _append(self, text: str) -> None:
        self.view.appendPlainText(text)
        self.view.moveCursor(QTextCursor.MoveOperation.End)
