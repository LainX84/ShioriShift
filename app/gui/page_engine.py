from __future__ import annotations

from html import escape
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QRadioButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.gui.state import AppState
from app.i18n import t
from app.gui.widgets import Banner, Card, Page, button, label, run_task
from app.llm.base import GenParams, LLMTruncated
from app.llm.factory import create_client
from app.llm.remote import CLOUD_PRESETS
from app.models.hub import scan_local_models
from app.models.model_updates import UPDATE_AVAILABLE, ollama_model_update
from app.models.runtime import check_ollama_update
from app.engine.translation_models import PROMPT_FORMATS, translategemma_prompt
from app.settings import PROVIDERS

DESCRIPTIONS = {
    "builtin": "Consigliato. Esegue i modelli GGUF scaricati con llama.cpp, ottimizzato per GPU NVIDIA/AMD/Intel e per i modelli MoE.",
    "ollama": "Usa un'installazione di Ollama già presente (il contesto viene impostato automaticamente).",
    "lmstudio": "Usa il server di LM Studio. Imposta in LM Studio una lunghezza di contesto di almeno 8192 token.",
    "openai_compat": "Qualsiasi server compatibile OpenAI: llama-server avviato a mano, vLLM, KoboldCpp, Jan, text-generation-webui…",
    "cloud": "Servizi a pagamento: massima qualità, ma il testo del libro viene inviato al fornitore scelto.",
}


def _form() -> QFormLayout:
    f = QFormLayout()
    f.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
    f.setHorizontalSpacing(18)
    f.setVerticalSpacing(10)
    return f


class EnginePage(Page):
    def __init__(self, state: AppState) -> None:
        super().__init__(t("Motore di traduzione"), t("Scegli dove gira il modello: sul tuo PC con il motore integrato, con Ollama/LM Studio, oppure tramite API cloud."))
        self.state = state
        e = state.settings.engine

        # --- scelta provider
        choose = Card(t("Provider"))
        self.group = QButtonGroup(self)
        grid = QHBoxLayout()
        grid.setSpacing(10)
        self.radios: dict[str, QRadioButton] = {}
        for key, title in PROVIDERS.items():
            box = QFrame()
            box.setObjectName("SubCard")
            v = QVBoxLayout(box)
            v.setContentsMargins(12, 10, 12, 10)
            rb = QRadioButton(t(title).split(" (")[0])
            rb.setStyleSheet("font-weight: 650;")
            self.group.addButton(rb)
            self.radios[key] = rb
            v.addWidget(rb)
            v.addWidget(label(t(DESCRIPTIONS[key]), "faint", wrap=True))
            v.addStretch(1)
            grid.addWidget(box, 1)
            rb.toggled.connect(lambda on, k=key: on and self._provider_changed(k))
        choose.add_layout(grid)
        self.add(choose)

        # --- impostazioni per provider
        self.stack = QStackedWidget()
        self.pages: dict[str, int] = {}
        self.pages["builtin"] = self.stack.addWidget(self._builtin_page())
        self.pages["ollama"] = self.stack.addWidget(self._server_page("ollama"))
        self.pages["lmstudio"] = self.stack.addWidget(self._server_page("lmstudio"))
        self.pages["openai_compat"] = self.stack.addWidget(self._server_page("openai_compat"))
        self.pages["cloud"] = self.stack.addWidget(self._cloud_page())
        self.add(self.stack)

        # --- formato del prompt (tutti i provider)
        fmt = Card(t("Formato del prompt"), t("I modelli specifici per la traduzione (es. TranslateGemma) funzionano meglio con il loro "
                                              "formato: viene riconosciuto dal nome del modello."))
        row = QHBoxLayout()
        self.prompt_fmt = QComboBox()
        for key, title in PROMPT_FORMATS.items():
            self.prompt_fmt.addItem(t(title), key)
        self.prompt_fmt.setCurrentIndex(max(0, self.prompt_fmt.findData(state.settings.engine.prompt_format)))
        self.prompt_fmt.currentIndexChanged.connect(lambda *_: self._set("prompt_format", self.prompt_fmt.currentData()))
        row.addWidget(self.prompt_fmt)
        row.addStretch(1)
        fmt.add_layout(row)
        self.fmt_info = label("", "faint", wrap=True)
        fmt.add(self.fmt_info)
        self.add(fmt)
        state.settings_changed.connect(self._refresh_prompt_format)
        self._refresh_prompt_format()

        # --- test
        test = Card(t("Prova il motore"), t("Traduce una frase di esempio con le impostazioni correnti e misura la velocità."))
        row = QHBoxLayout()
        self.test_btn = button(t("Prova traduzione"), "primary", self.run_test)
        row.addWidget(self.test_btn)
        self.bench_btn = button(t("Misura velocità"), None, self.run_benchmark,
                                tooltip=t("Prompt fisso di circa 450 token: misura la lettura del prompt e la generazione e salva il risultato per questo modello."))
        row.addWidget(self.bench_btn)
        row.addWidget(button(t("Ferma motore"), None, self.stop_engine))
        row.addStretch(1)
        test.add_layout(row)
        self.test_out = QPlainTextEdit()
        self.test_out.setReadOnly(True)
        self.test_out.setFixedHeight(120)
        test.add(self.test_out)
        self.add(test)
        self.banner = Banner()
        self.add(self.banner)
        self.finish()

        self.radios.get(e.provider, self.radios["builtin"]).setChecked(True)
        self._provider_changed(e.provider)
        state.models_changed.connect(self.refresh_models)
        state.settings_changed.connect(self._sync_model_from_settings)

    # ---------------------------------------------------------------- pages
    def _builtin_page(self) -> QWidget:
        e = self.state.settings.engine
        card = Card(t("Motore integrato (llama.cpp)"), t("I valori «Auto» lasciano decidere a llama.cpp in base alla memoria libera: di solito è la scelta migliore."))
        form = _form()
        model_row = QHBoxLayout()
        self.model_combo = QComboBox()
        self.model_combo.setMinimumWidth(380)
        self.model_combo.currentIndexChanged.connect(self._model_selected)
        model_row.addWidget(self.model_combo, 1)
        model_row.addWidget(button(t("Gestisci modelli"), "ghost", lambda: self.state.navigate.emit("models")))
        form.addRow(t("Modello"), model_row)

        self.ctx = QComboBox()
        for n in (4096, 8192, 12288, 16384, 24576, 32768, 65536):
            self.ctx.addItem(f"{n // 1024}K token", n)
        self.ctx.setCurrentIndex(max(0, self.ctx.findData(e.context_size)))
        self.ctx.currentIndexChanged.connect(lambda: self._set("context_size", self.ctx.currentData()))
        form.addRow(t("Contesto"), self.ctx)

        self.ngl = self._auto_spin(e.gpu_layers, 0, 999, "gpu_layers")
        form.addRow(t("Layer su GPU"), self.ngl)
        self.moe = self._auto_spin(e.n_cpu_moe, 0, 999, "n_cpu_moe")
        self.moe.setToolTip(t("Numero di layer i cui esperti MoE restano nella RAM di sistema. Auto = calcolato da llama.cpp."))
        form.addRow(t("Esperti MoE su CPU"), self.moe)
        self.threads = self._auto_spin(e.threads or -1, 1, 128, "threads", auto_value=0)
        form.addRow(t("Thread CPU"), self.threads)
        self.fa = QCheckBox(t("Flash attention (meno memoria, più veloce)"))
        self.fa.setChecked(e.flash_attention)
        self.fa.toggled.connect(lambda v: self._set("flash_attention", v))
        form.addRow("", self.fa)
        self.kv = QComboBox()
        for key, text in (("q8_0", t("q8_0 – metà memoria, qualità invariata")), ("f16", t("f16 – massima precisione")), ("q4_0", t("q4_0 – minima memoria"))):
            self.kv.addItem(text, key)
        self.kv.setCurrentIndex(max(0, self.kv.findData(e.kv_cache_type)))
        self.kv.currentIndexChanged.connect(lambda: self._set("kv_cache_type", self.kv.currentData()))
        form.addRow(t("Cache KV"), self.kv)
        path_row = QHBoxLayout()
        self.server_path = QLineEdit(e.llama_server_path)
        self.server_path.setPlaceholderText(t("Automatico (scaricato dalla sezione Modelli)"))
        self.server_path.editingFinished.connect(lambda: self._set("llama_server_path", self.server_path.text().strip()))
        path_row.addWidget(self.server_path, 1)
        path_row.addWidget(button(t("Sfoglia…"), None, self._browse_server))
        form.addRow("llama-server", path_row)
        card.add_layout(form)
        self.refresh_models()
        return card

    def _auto_spin(self, value: int, lo: int, hi: int, field: str, auto_value: int = -1) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(lo - 1, hi)
        spin.setSpecialValueText(t("Auto"))
        spin.setValue(lo - 1 if value == auto_value or value < lo else value)
        spin.valueChanged.connect(lambda v: self._set(field, auto_value if v < lo else v))
        spin.setMaximumWidth(140)
        return spin

    def _server_page(self, kind: str) -> QWidget:
        e = self.state.settings.engine
        titles = {"ollama": t("Ollama"), "lmstudio": t("LM Studio"), "openai_compat": t("Server OpenAI-compatibile")}
        card = Card(titles[kind])
        form = _form()
        url = QLineEdit({"ollama": e.ollama_url, "lmstudio": e.lmstudio_url, "openai_compat": e.openai_url}[kind])
        url.editingFinished.connect(lambda: self._set({"ollama": "ollama_url", "lmstudio": "lmstudio_url", "openai_compat": "openai_url"}[kind], url.text().strip()))
        form.addRow(t("Indirizzo"), url)
        model_row = QHBoxLayout()
        combo = QComboBox()
        combo.setEditable(True)
        combo.setMinimumWidth(320)
        field = {"ollama": "ollama_model", "lmstudio": "lmstudio_model", "openai_compat": "openai_model"}[kind]
        combo.setCurrentText(getattr(e, field))
        combo.currentTextChanged.connect(lambda text: self._set(field, text.strip()))
        model_row.addWidget(combo, 1)
        model_row.addWidget(button(t("Elenca modelli"), None, lambda: self._list_models(combo)))
        form.addRow(t("Modello"), model_row)
        if kind == "openai_compat":
            key = QLineEdit(self.state.secrets.get("openai_compat"))
            key.setEchoMode(QLineEdit.EchoMode.Password)
            key.setPlaceholderText("facoltativa")
            key.editingFinished.connect(lambda: self._save_key("openai_compat", key.text().strip()))
            form.addRow(t("Chiave API"), key)
        ctx = QComboBox()
        for n in (4096, 8192, 16384, 32768, 65536):
            ctx.addItem(f"{n // 1024}K token", n)
        ctx.setCurrentIndex(max(0, ctx.findData(e.context_size)))
        ctx.currentIndexChanged.connect(lambda: self._set("context_size", ctx.currentData()))
        form.addRow(t("Contesto"), ctx)
        card.add_layout(form)
        if kind == "ollama":
            self._ollama_updates(card)
        if kind == "lmstudio":
            card.add(label(t("Suggerimento: in LM Studio carica il modello con «Context Length» ≥ 8192, altrimenti le richieste vengono rifiutate (errore 400)."), "faint", wrap=True))
        return card

    def _ollama_updates(self, card: Card) -> None:
        """Controlli di aggiornamento per Ollama: modello scelto e versione del programma (solo segnalazione)."""
        row = QHBoxLayout()
        self.ollama_model_btn = button(t("Verifica aggiornamento del modello"), None, self.check_ollama_model,
                                       tooltip=t("Confronta il modello scelto con il registro ufficiale di Ollama."))
        self.ollama_engine_btn = button(t("Verifica versione di Ollama"), None, self.check_ollama_engine,
                                        tooltip=t("Confronta la versione in esecuzione con l'ultima release su GitHub."))
        row.addWidget(self.ollama_model_btn)
        row.addWidget(self.ollama_engine_btn)
        row.addStretch(1)
        card.add_layout(row)
        self.ollama_info = label("", "muted", wrap=True, selectable=True)
        self.ollama_info.setOpenExternalLinks(True)
        self.ollama_info.setTextFormat(Qt.TextFormat.RichText)
        self.ollama_info.hide()
        card.add(self.ollama_info)

    def _show_ollama_info(self, html: str) -> None:
        self.ollama_info.setText(html)
        self.ollama_info.show()

    def check_ollama_model(self) -> None:
        e = self.state.settings.engine
        model = e.ollama_model.strip()
        if not model:
            self._show_ollama_info(escape(t("Scegli prima un modello Ollama.")))
            return
        self.ollama_model_btn.setEnabled(False)
        self._show_ollama_info(escape(t("Verifica in corso…")))

        def done(res: object) -> None:
            self.ollama_model_btn.setEnabled(True)
            text = escape(res.message)  # type: ignore[attr-defined]
            if res.status == UPDATE_AVAILABLE:  # type: ignore[attr-defined]
                text += "<br>" + escape(t("Per aggiornarlo esegui nel terminale:")) + f" <code>ollama pull {escape(model)}</code>"
            self._show_ollama_info(text)

        def fail(msg: str) -> None:
            self.ollama_model_btn.setEnabled(True)
            self._show_ollama_info(escape(t("Verifica non riuscita:") + f" {msg}"))

        run_task(lambda: ollama_model_update(e.ollama_url, model), on_done=done, on_error=fail)

    def check_ollama_engine(self) -> None:
        url = self.state.settings.engine.ollama_url
        self.ollama_engine_btn.setEnabled(False)
        self._show_ollama_info(escape(t("Verifica in corso…")))

        def done(res: object) -> None:
            self.ollama_engine_btn.setEnabled(True)
            if res.installed and not res.available:  # type: ignore[attr-defined]  # aggiornato: solo il segno
                self._show_ollama_info("✓ " + escape(t("Tutto aggiornato")))
                self.ollama_info.setToolTip(res.message)  # type: ignore[attr-defined]
                return
            self.ollama_info.setToolTip("")
            text = escape(res.message)  # type: ignore[attr-defined]
            if res.available and res.url:  # type: ignore[attr-defined]
                text += f' <a href="{escape(res.url)}">{escape(t("Pagina di download"))}</a>'  # type: ignore[attr-defined]
            self._show_ollama_info(text)

        def fail(msg: str) -> None:
            self.ollama_engine_btn.setEnabled(True)
            self._show_ollama_info(escape(t("Verifica non riuscita:") + f" {msg}"))

        run_task(lambda: check_ollama_update(url), on_done=done, on_error=fail)

    def _cloud_page(self) -> QWidget:
        e = self.state.settings.engine
        card = Card(t("API cloud"), t("Le chiavi sono salvate in config/secrets.json sul tuo computer."))
        form = _form()
        self.preset = QComboBox()
        for k, p in CLOUD_PRESETS.items():
            self.preset.addItem(p["label"], k)
        self.preset.setCurrentIndex(max(0, self.preset.findData(e.cloud_preset)))
        form.addRow(t("Servizio"), self.preset)
        self.cloud_key = QLineEdit()
        self.cloud_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.cloud_key.editingFinished.connect(lambda: self._save_key(self.preset.currentData(), self.cloud_key.text().strip()))
        form.addRow(t("Chiave API"), self.cloud_key)
        row = QHBoxLayout()
        self.cloud_model = QComboBox()
        self.cloud_model.setEditable(True)
        self.cloud_model.setMinimumWidth(320)
        self.cloud_model.setCurrentText(e.cloud_model)
        self.cloud_model.currentTextChanged.connect(lambda text: self._set("cloud_model", text.strip()))
        row.addWidget(self.cloud_model, 1)
        row.addWidget(button(t("Elenca modelli"), None, lambda: self._list_models(self.cloud_model)))
        form.addRow(t("Modello"), row)
        self.cloud_url = QLineEdit(e.cloud_url)
        self.cloud_url.editingFinished.connect(lambda: self._set("cloud_url", self.cloud_url.text().strip()))
        form.addRow(t("URL (opzionale)"), self.cloud_url)
        card.add_layout(form)
        self.preset.currentIndexChanged.connect(self._preset_changed)
        self._preset_changed()
        return card

    # --------------------------------------------------------------- events
    def _set(self, field: str, value: object) -> None:
        setattr(self.state.settings.engine, field, value)
        self.state.save_settings()

    def _provider_changed(self, key: str) -> None:
        self.stack.setCurrentIndex(self.pages.get(key, 0))
        if self.state.settings.engine.provider != key:
            self._set("provider", key)

    def _preset_changed(self) -> None:
        key = self.preset.currentData()
        p = CLOUD_PRESETS[key]
        if self.state.settings.engine.cloud_preset != key:
            self._set("cloud_preset", key)
        self.cloud_key.setText(self.state.secrets.get(key))
        self.cloud_url.setPlaceholderText(p["url"] or "https://…/v1")
        self.cloud_model.lineEdit().setPlaceholderText(p["hint"])

    def refresh_models(self) -> None:
        if not hasattr(self, "model_combo"):
            return
        current = self.state.settings.engine.model_path
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        models = scan_local_models(self.state.models_dir)
        paths = [str(m.path) for m in models]
        if current and current not in paths and Path(current).exists():
            self.model_combo.addItem(Path(current).name, current)
        for m in models:
            self.model_combo.addItem(m.name, str(m.path))
        if self.model_combo.count() == 0:
            self.model_combo.addItem(t("Nessun modello: scaricane uno da «Modelli»"), "")
        idx = self.model_combo.findData(current)
        self.model_combo.setCurrentIndex(max(0, idx))
        self.model_combo.blockSignals(False)

    def _sync_model_from_settings(self) -> None:
        if hasattr(self, "model_combo") and self.model_combo.currentData() != self.state.settings.engine.model_path:
            self.refresh_models()
        if self.radios[self.state.settings.engine.provider].isChecked() is False:
            self.radios[self.state.settings.engine.provider].setChecked(True)

    def _model_selected(self) -> None:
        path = self.model_combo.currentData()
        if path is not None and path != self.state.settings.engine.model_path:
            self._set("model_path", path)

    def _browse_server(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, t("Seleziona llama-server"), "", t("llama-server (llama-server*)"))
        if path:
            self.server_path.setText(path)
            self._set("llama_server_path", path)

    def _list_models(self, combo: QComboBox) -> None:
        def work() -> list[str]:
            return create_client(self.state.settings.engine, self.state.secrets).list_models()

        def done(models: object) -> None:
            text = combo.currentText()
            combo.clear()
            combo.addItems(models)  # type: ignore[arg-type]
            combo.setCurrentText(text if text else (models[0] if models else ""))  # type: ignore[index]
            self.banner.show_message(t("{n} modelli disponibili.", n=len(models)), "success")  # type: ignore[arg-type]

        run_task(work, on_done=done, on_error=lambda m: self.banner.show_message(m, "danger"))

    def _refresh_prompt_format(self) -> None:
        current = self.state.prompt_format()
        text = t("In uso: {name}", name=t(PROMPT_FORMATS[current]))
        if current == "translategemma":
            text += " — " + t("un segmento alla volta; glossario, contesto della storia, istruzioni personali e revisione non vengono usati.")
        self.fmt_info.setText(text)

    def _save_key(self, name: str, value: str) -> None:
        """Salva una chiave API; avvisa se secrets.json era illeggibile ed è stato messo da parte."""
        self.state.secrets.set(name, value)
        if self.state.secrets.warning:
            self.banner.show_message(self.state.secrets.warning, "warning")
            self.state.secrets.warning = ""

    def stop_engine(self) -> None:
        if self.state.translating:
            self.banner.show_message(t("Attendi la fine della traduzione: il motore è in uso."), "warning")
            return
        run_task(self.state.stop_engine)  # in un thread: un caricamento in corso non blocca l'interfaccia

    def run_benchmark(self) -> None:
        if self.state.translating:
            self.banner.show_message(t("Attendi la fine della traduzione per misurare la velocità."), "warning")
            return
        self.bench_btn.setEnabled(False)
        self.test_btn.setEnabled(False)
        self.test_out.setPlainText(t("Avvio del motore… (il primo caricamento di un modello grande può richiedere qualche minuto)"))

        def done(res: object) -> None:
            self.bench_btn.setEnabled(True)
            self.test_btn.setEnabled(True)
            how = t("tempi di llama-server") if res.method == "llama-server" else t("misurata sullo streaming")  # type: ignore[attr-defined]
            lines = [
                t("Modello: {name}", name=self.state.bench_key()),
                t("Generazione: {v} token/s", v=f"{res.gen_tps:.1f}"),  # type: ignore[attr-defined]
                t("Lettura del prompt: {v} token/s", v=f"{res.prompt_tps:.0f}") if res.prompt_tps else "",  # type: ignore[attr-defined]
                f"({how})",
            ]
            self.test_out.setPlainText("\n".join(x for x in lines if x))
            self.state.models_changed.emit()

        def fail(msg: str) -> None:
            self.bench_btn.setEnabled(True)
            self.test_btn.setEnabled(True)
            self.test_out.setPlainText(t("Errore:") + "\n" + msg)

        run_task(lambda: self.state.benchmark_current(), on_done=done, on_error=fail)

    def run_test(self) -> None:
        self.test_btn.setEnabled(False)
        self.test_out.setPlainText(t("Avvio del motore… (il primo caricamento di un modello grande può richiedere qualche minuto)"))
        sample = t("“I’ve always loved the word magic,” she said, smiling at the old wizard who had raised her.")
        tgt = self.state.settings.translation.target_language

        def work() -> tuple[str, float, int]:
            from app.engine.languages import find_language
            from app.engine.translator import estimate_tokens

            client = self.state.get_client()
            lang = find_language(tgt).english
            if self.state.prompt_format() == "translategemma":
                messages = [{"role": "user", "content": translategemma_prompt(find_language("en"), find_language(tgt), sample)}]
            else:
                messages = [
                    {"role": "system", "content": f"Translate the user's text into {lang}. Output only the translation."},
                    {"role": "user", "content": sample},
                ]
            start = time.monotonic()
            try:
                out = client.chat(messages, GenParams(temperature=0.2, max_tokens=200))
            except LLMTruncated as exc:  # prova breve: il limite di 200 token è voluto
                out = exc.partial
            return out, time.monotonic() - start, estimate_tokens(out)

        def done(res: object) -> None:
            out, secs, toks = res  # type: ignore[misc]
            self.test_btn.setEnabled(True)
            self.test_out.setPlainText(f"{sample}\n\n→ {out}\n\n{secs:.1f} s · ~{toks / max(secs, 0.01):.1f} token/s")

        def fail(msg: str) -> None:
            self.test_btn.setEnabled(True)
            self.test_out.setPlainText(t("Errore:") + "\n" + msg)

        run_task(work, on_done=done, on_error=fail)
