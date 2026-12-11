from __future__ import annotations

from dataclasses import dataclass, field
import logging
from pathlib import Path
import threading
import time

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.gui.state import AppState
from app.gui.theme import color
from app.i18n import t
from app.gui.widgets import Banner, Card, Page, StatTile, button, fmt_int, human_size, label, pill, restyle, run_task
from app.models.catalog import FitResult, find_catalog_model, recommend, speed_category
from app.models.benchmark import BenchResult
from app.models.hardware import detect_hardware
from app.models.hub import HuggingFaceHub, LocalModel, RemoteFile, import_model, scan_local_models
from app.models.model_updates import (
    NOT_FROM_HF,
    UNKNOWN,
    UP_TO_DATE,
    UPDATE_AVAILABLE,
    ModelUpdate,
    check_model_updates,
    update_model,
)
from app.models.runtime import (
    EngineUpdate,
    check_ollama_update,
    check_runtime_update,
    install_runtime,
    installed_server,
    installed_tag,
    update_due,
)

log = logging.getLogger(__name__)


@dataclass
class UpdateCache:
    """Ultimi esiti dei controlli di aggiornamento (condivisi tra pagina e finestra; vivono quanto lo stato)."""

    models: dict[str, ModelUpdate] = field(default_factory=dict)  # per percorso del primo file
    llama: EngineUpdate | None = None
    ollama: EngineUpdate | None = None

    def attention(self) -> int:
        """Quante cose richiedono attenzione (modelli con aggiornamento, motori con versione nuova)."""
        n = sum(1 for u in self.models.values() if u.status == UPDATE_AVAILABLE)
        return n + sum(1 for e in (self.llama, self.ollama) if e is not None and e.available)


def update_cache(state: AppState) -> UpdateCache:
    cache = getattr(state, "update_cache", None)
    if not isinstance(cache, UpdateCache):
        cache = UpdateCache()
        state.update_cache = cache  # type: ignore[attr-defined]
    return cache


def _theme_name(state: AppState) -> str:
    from app.main import resolve_theme

    try:
        return resolve_theme(state.settings.theme)
    except Exception:  # noqa: BLE001
        return "dark"


def models_check_succeeded(results: list[ModelUpdate]) -> bool:
    """Un controllo vale come riuscito se non c'era nulla da controllare o almeno un modello ha un esito
    (altrimenti — tutti «sconosciuto» — la rete era probabilmente assente: si riprova al prossimo avvio)."""
    return not results or any(u.status != UNKNOWN for u in results)


class ModelCard(QFrame):
    def __init__(self, fit: FitResult, downloaded: Path | None, on_download, on_use, in_use: bool = False,  # noqa: ANN001
                 measured: BenchResult | None = None) -> None:
        super().__init__()
        self.setObjectName("ModelCard")
        self.setProperty("recommended", fit.recommended)
        m = fit.model
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(label(m.name, "h3"))
        if fit.recommended:
            top.addWidget(pill(t("★ Consigliato per il tuo PC"), "accent"))
        for tag in m.tags:
            top.addWidget(pill(t(tag), "true"))
        top.addStretch(1)
        if downloaded:
            top.addWidget(pill(t("Scaricato"), "success"))
        lay.addLayout(top)
        lay.addWidget(label(t(m.notes), "muted", wrap=True))

        facts = QHBoxLayout()
        facts.setSpacing(26)
        mode_kind = {"gpu": "success", "moe_hybrid": "success", "partial": "warning", "cpu": "warning", "none": "danger"}[fit.mode]
        facts.addWidget(self._fact(t("Dimensione"), f"~{m.size_gb:.1f} GB"))
        params = f"{m.params_b:.0f}B" + (" · " + t("{n}B attivi", n=f"{m.active_b:.0f}") if m.is_moe else "")
        facts.addWidget(self._fact(t("Parametri"), params))
        facts.addWidget(self._fact(t("Qualità stimata"), "●" * round(m.quality / 2) + "○" * (5 - round(m.quality / 2))))
        if measured is not None and measured.best_tps:
            facts.addWidget(self._fact(t("Velocità misurata"), f"{speed_category(measured.best_tps)} ({measured.best_tps:.1f} tok/s)"))
        else:
            speed = f"{fit.speed_label} (~{fit.est_tokens_s:.0f} tok/s)" if fit.fits else "—"
            facts.addWidget(self._fact(t("Velocità stimata"), speed))
        mode_box = QVBoxLayout()
        mode_box.setSpacing(2)
        mode_box.addWidget(label(t("Esecuzione"), "statlabel"))
        mode_box.addWidget(pill(fit.mode_label, mode_kind))
        w = QWidget()
        w.setLayout(mode_box)
        facts.addWidget(w)
        facts.addStretch(1)
        if downloaded and in_use:
            facts.addWidget(pill(t("In uso"), "success"))
        elif downloaded:
            facts.addWidget(button(t("Usa questo modello"), "primary", lambda: on_use(downloaded)))
        else:
            dl = button(t("Scarica"), "primary" if fit.recommended else None, lambda: on_download(m))
            dl.setEnabled(fit.fits)
            facts.addWidget(dl)
        lay.addLayout(facts)

    @staticmethod
    def _fact(caption: str, value: str) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        v.addWidget(label(caption, "statlabel"))
        v.addWidget(label(value, "h3"))
        return w


class ModelsPage(Page):
    dl_progress = Signal(object)
    check_progress = Signal(object)
    attention_changed = Signal(int)  # elementi con aggiornamento disponibile (per il pallino nella barra laterale)

    def __init__(self, state: AppState) -> None:
        super().__init__(t("Modelli"), t("Modelli consigliati per il tuo hardware, scaricabili direttamente da Hugging Face ed eseguiti dal motore integrato."))
        self.state = state
        self._cancel: threading.Event | None = None
        self._local: list[LocalModel] = []
        self.cache = update_cache(state)
        self._check_cancel: threading.Event | None = None  # verifica dei modelli in corso
        self._engine_checking = False

        # --- download in corso
        self.dl_card = Card()
        row = QHBoxLayout()
        self.dl_label = label("", "h3", wrap=True)
        row.addWidget(self.dl_label, 1)
        row.addWidget(button(t("Annulla"), "danger", self.cancel_download))
        self.dl_card.add_layout(row)
        self.dl_bar = QProgressBar()
        self.dl_bar.setRange(0, 1000)
        self.dl_card.add(self.dl_bar)
        self.dl_detail = label("", "faint")
        self.dl_card.add(self.dl_detail)
        self.add(self.dl_card)
        self.dl_card.hide()
        self.banner = Banner()
        self.add(self.banner)
        self.update_banner = Banner()  # aggiornamenti disponibili (persistente, a differenza del messaggio sopra)
        self.add(self.update_banner)

        # --- hardware + runtime
        hw_row = QHBoxLayout()
        hw_row.setContentsMargins(0, 0, 0, 0)
        hw_row.setSpacing(16)
        self.hw_card = Card(t("Il tuo computer"), t("Usato per stimare quali modelli entrano in memoria e a che velocità."))
        self.hw_card.add_header_widget(button(t("Rileva di nuovo"), "ghost", self.detect))
        tiles = QGridLayout()
        tiles.setHorizontalSpacing(26)
        self.t_gpu = StatTile(t("GPU"))
        self.t_vram = StatTile(t("VRAM"))
        self.t_ram = StatTile(t("RAM"))
        self.t_cpu = StatTile(t("Core CPU"))
        tiles.addWidget(self.t_gpu, 0, 0, 1, 4)
        tiles.addWidget(self.t_vram, 1, 0)
        tiles.addWidget(self.t_ram, 1, 1)
        tiles.addWidget(self.t_cpu, 1, 2)
        self.t_gpu.value.setWordWrap(True)
        self.hw_card.add_layout(tiles)
        hw_row.addWidget(self.hw_card, 3)

        self.rt_card = Card(t("Motore llama.cpp"), t("Esegue i modelli GGUF senza Ollama o LM Studio."))
        self.rt_status = label("", "muted", wrap=True)
        self.rt_card.add(self.rt_status)
        self.rt_update = label("", "muted", wrap=True)
        self.rt_card.add(self.rt_update)
        rt_buttons = QHBoxLayout()
        self.rt_install = button(t("Installa llama.cpp"), "primary", self.install_runtime)
        rt_buttons.addWidget(self.rt_install)
        self.rt_check = button(t("Verifica aggiornamenti"), None, lambda: self.check_engine(manual=True),
                               tooltip=t("Controlla su GitHub se esiste una build di llama.cpp più recente."))
        rt_buttons.addWidget(self.rt_check)
        rt_buttons.addStretch(1)
        self.rt_card.add_layout(rt_buttons)
        hw_row.addWidget(self.rt_card, 2)
        w = QWidget()
        w.setLayout(hw_row)
        self.add(w)

        # --- consigliati
        self.add(label(t("Consigliati"), "h2"))
        self.add(label(t("Stime con contesto da 8K token. I modelli MoE (Mixture of Experts) attivano solo una parte dei parametri: "
                       "gli «esperti» stanno nella RAM di sistema e la GPU gestisce il resto, così un modello da 26-35B gira con 8 GB di VRAM."),
                       "muted", wrap=True))
        self.rec_box = QVBoxLayout()
        self.rec_box.setSpacing(10)
        self.rec_box.setContentsMargins(0, 0, 0, 0)
        rec = QWidget()
        rec.setLayout(self.rec_box)
        self.add(rec)

        # --- scaricati
        local = Card(t("Modelli sul computer"), "")
        self.check_btn = button(t("Verifica aggiornamenti"), None, lambda: self.check_models(),
                                tooltip=t("Confronta la dimensione dei file con quelli su Hugging Face (rapido)."))
        self.hash_btn = button(t("Verifica impronta (lenta)"), None, lambda: self.check_models(verify_hash=True),
                               tooltip=t("Calcola l'impronta SHA-256 dei file e la confronta con Hugging Face: legge tutti i file, può richiedere minuti."))
        self.check_cancel_btn = button(t("Annulla verifica"), "danger", self.cancel_check)
        self.check_cancel_btn.hide()
        local.add_header_widget(self.check_btn)
        local.add_header_widget(self.hash_btn)
        local.add_header_widget(self.check_cancel_btn)
        local.add_header_widget(button(t("Importa modello GGUF…"), None, self.add_local_file))
        local.add_header_widget(button(t("Apri cartella"), "ghost", self.open_models_dir))
        self.local_table = QTableWidget(0, 5)
        self.local_table.setHorizontalHeaderLabels([t("Modello"), t("Dimensione"), t("Velocità misurata"), t("Aggiornamento"), ""])
        self.local_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.local_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.local_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.local_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.local_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.local_table.verticalHeader().hide()
        self.local_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.local_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.local_table.setMinimumHeight(150)
        local.add(self.local_table)
        self.add(local)

        # --- ricerca HF
        search = Card(t("Cerca su Hugging Face"), t("Qualsiasi repository GGUF: scegli la quantizzazione (Q4_K_M è il miglior compromesso)."))
        srow = QHBoxLayout()
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText(t("es. gemma 4, qwen3.6, mistral small…"))
        self.search_box.returnPressed.connect(self.search)
        srow.addWidget(self.search_box, 1)
        srow.addWidget(button(t("Cerca"), None, self.search))
        search.add_layout(srow)
        pick = QHBoxLayout()
        self.repo_combo = QComboBox()
        self.repo_combo.setMinimumWidth(320)
        self.repo_combo.currentIndexChanged.connect(self.load_variants)
        self.variant_combo = QComboBox()
        self.variant_combo.setMinimumWidth(260)
        pick.addWidget(self.repo_combo, 2)
        pick.addWidget(self.variant_combo, 2)
        pick.addWidget(button(t("Scarica"), "primary", self.download_selected))
        search.add_layout(pick)
        self.add(search)
        self.finish()

        self._variants: dict[str, list[RemoteFile]] = {}
        self.dl_progress.connect(self._on_dl_progress)
        self.check_progress.connect(self._on_check_progress)
        state.hardware_changed.connect(self.refresh_recommendations)
        state.models_changed.connect(self.refresh_local)
        state.job_changed.connect(self._job_changed)
        self._refresh_update_banner()
        self.refresh_runtime()
        self.refresh_local()
        self.detect()

    # -------------------------------------------------------------- hardware
    def detect(self) -> None:
        self.t_gpu.set(t("Rilevamento…"))

        def done(hw: object) -> None:
            self.state.hardware = hw  # type: ignore[assignment]
            self.state.hardware_changed.emit()

        run_task(detect_hardware, on_done=done, on_error=lambda e: self.t_gpu.set(t("non rilevata")))

    def refresh_recommendations(self) -> None:
        hw = self.state.hardware
        if hw is None:
            return
        gpu = hw.best_gpu
        self.t_gpu.set(gpu.name if gpu else t("Nessuna GPU dedicata"))
        self.t_vram.set(f"{hw.vram_mb / 1024:.1f} GB" if gpu else "—")
        self.t_ram.set(f"{hw.ram_mb / 1024:.0f} GB")
        self.t_cpu.set(str(hw.cpu_cores))
        while self.rec_box.count():
            item = self.rec_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        local_names = {m.path.name.lower(): m.path for m in self._local}
        ctx = max(8192, self.state.settings.engine.context_size)
        shown = 0
        for fit in recommend(hw, ctx):
            downloaded = self._find_downloaded(fit, local_names)
            if not fit.fits and not downloaded:
                continue
            measured = self.state.benchmarks.get(downloaded.name) if downloaded else None
            self.rec_box.addWidget(ModelCard(fit, downloaded, self.download_catalog, self.use_model,
                                             in_use=bool(downloaded) and str(downloaded) == self.state.settings.engine.model_path,
                                             measured=measured))
            shown += 1
        if not shown:
            empty = Banner()
            empty.show_message(t("Con la memoria disponibile nessun modello del catalogo gira in modo accettabile. "
                               "Puoi usare un modello più piccolo cercandolo qui sotto, collegarti a un altro PC con Ollama/LM Studio "
                               "oppure usare un'API cloud (sezione Motore)."), "warning")
            self.rec_box.addWidget(empty)
        self.refresh_runtime()

    def _find_downloaded(self, fit: FitResult, local_names: dict[str, Path]) -> Path | None:
        folders = [repo.replace("/", "__").lower() for repo in fit.model.repos]
        for path in local_names.values():
            if any(f in str(path.parent).lower() for f in folders):
                return path
            known = find_catalog_model(path.name)
            if known is not None and known.key == fit.model.key:
                return path
        return None

    # --------------------------------------------------------------- runtime
    def refresh_runtime(self) -> None:
        exe = installed_server(self.state.settings.engine.llama_server_path)
        if exe:
            tag = installed_tag() or t("personalizzato")
            self.rt_status.setText(t("Installato: {tag}", tag=tag) + f"\n{exe}")
            self.rt_install.setText(t("Aggiorna llama.cpp"))
        else:
            backend = self.state.hardware.backend.upper() if self.state.hardware else "auto"
            self.rt_status.setText(t("Non installato. Verrà scaricata la build ufficiale per il tuo hardware ({backend}), circa 100-500 MB.", backend=backend))
            self.rt_install.setText(t("Installa llama.cpp"))
        self._show_engine_update()

    def _show_engine_update(self) -> None:
        up = self.cache.llama
        if up is None or not installed_tag():
            self.rt_update.setText("")
            self.rt_update.setToolTip("")
            self.rt_update.hide()
        elif up.available:
            self._set_update_role("muted")
            self.rt_update.setText(t("Ultima disponibile: {latest}", latest=up.latest or "—") + "\n" + up.message)
            self.rt_update.setToolTip("")
            self.rt_update.show()
        else:  # niente da fare: solo un segno discreto, il dettaglio resta nel tooltip
            self._set_update_role("ok")
            self.rt_update.setText("✓ " + t("Tutto aggiornato"))
            self.rt_update.setToolTip(up.message)
            self.rt_update.show()
        busy = self.state.translating
        self.rt_install.setEnabled(not busy)
        self.rt_install.setToolTip(t("Attendi la fine della traduzione: il motore è in uso.") if busy else "")
        self.rt_check.setEnabled(not self._engine_checking)

    def _set_update_role(self, role: str) -> None:
        if self.rt_update.property("role") != role:
            self.rt_update.setProperty("role", role)
            restyle(self.rt_update)

    def install_runtime(self) -> None:
        if self._cancel is not None:
            return
        if self.state.hardware is None:
            QMessageBox.information(self, t("Attendi"), t("Rilevamento hardware in corso, riprova tra un istante."))
            return
        if not self._engine_free():
            return
        self._begin_download(t("Download di llama.cpp"))
        cancel = self._cancel

        def work(report) -> Path:  # noqa: ANN001
            return install_runtime(self.state.hardware, progress=lambda d, t, m: report((d, t, m)), cancel=cancel)

        run_task(work, on_progress=self.dl_progress.emit, on_done=lambda p: self._end_download(t("llama.cpp pronto: {path}", path=p)),
                 on_error=self._download_error)

    # ----------------------------------------------------------------- local
    def refresh_local(self) -> None:
        self._local = scan_local_models(self.state.models_dir)
        extra = Path(self.state.settings.engine.model_path) if self.state.settings.engine.model_path else None
        if extra and extra.exists() and all(m.path != extra for m in self._local):
            self._local.append(LocalModel(extra, extra.name, extra.stat().st_size, 1))
        self.local_table.setRowCount(len(self._local))
        current = self.state.settings.engine.model_path
        for row, m in enumerate(self._local):
            known = find_catalog_model(m.path.name)
            shown = m.name + (f"  —  {known.name}" if known else "")
            name = QTableWidgetItem(("● " if str(m.path) == current else "") + shown)
            name.setToolTip(str(m.path))
            self.local_table.setItem(row, 0, name)
            self.local_table.setItem(row, 1, QTableWidgetItem(human_size(m.size)))
            self.local_table.setItem(row, 2, self._speed_item(self.state.benchmarks.get(m.path.name)))
            upd = self.cache.models.get(str(m.path))
            self.local_table.setItem(row, 3, self._update_item(upd))
            cell = QWidget()
            h = QHBoxLayout(cell)
            h.setContentsMargins(4, 2, 4, 2)
            if str(m.path) == current:
                h.addWidget(pill(t("In uso"), "success"))
            else:
                h.addWidget(button(t("Usa"), None, lambda p=m.path: self.use_model(p)))
            if upd is not None and upd.status == UPDATE_AVAILABLE:
                up_btn = button(t("Aggiorna"), "primary", lambda p=m.path: self.update_local_model(p),
                                tooltip=t("Scarica la versione più recente da Hugging Face; il file attuale resta usabile fino alla fine."))
                up_btn.setEnabled(not self.state.translating)
                if self.state.translating:
                    up_btn.setToolTip(t("Attendi la fine della traduzione: il motore è in uso."))
                h.addWidget(up_btn)
            h.addWidget(button(t("Misura velocità"), None, lambda p=m.path: self.benchmark_model(p),
                               tooltip=t("Carica il modello e misura quanti token al secondo genera sul tuo PC (circa un minuto).")))
            h.addWidget(button(t("Elimina"), "ghost", lambda p=m.path: self.delete_model(p)))
            self.local_table.setCellWidget(row, 4, cell)
        self.local_table.resizeRowsToContents()
        if self.state.hardware:
            self.refresh_recommendations()

    def _update_item(self, upd: ModelUpdate | None) -> QTableWidgetItem:
        theme = _theme_name(self.state)
        if upd is None:
            item = QTableWidgetItem("—")
            item.setToolTip(t("Non ancora verificato: premi «Verifica aggiornamenti»."))
            return item
        text, key = {
            UP_TO_DATE: (t("✓ Aggiornato"), "success"),
            UPDATE_AVAILABLE: (t("⬆ Aggiornamento disponibile"), "warning"),
            UNKNOWN: (t("? Sconosciuto"), "faint"),
            NOT_FROM_HF: (t("Non da Hugging Face"), "faint"),
        }.get(upd.status, ("—", "faint"))
        item = QTableWidgetItem(text)
        item.setForeground(QBrush(QColor(color(theme, key))))
        tip = upd.message
        if upd.status == UPDATE_AVAILABLE and upd.remote_size:
            tip += "\n" + t("Dimensione del download: {size}", size=human_size(upd.remote_size))
        item.setToolTip(tip)
        return item

    @staticmethod
    def _speed_item(res: BenchResult | None) -> QTableWidgetItem:
        if res is None or not res.best_tps:
            item = QTableWidgetItem("—")
            item.setToolTip(t("Non ancora misurata: premi «Misura velocità» o traduci un libro con questo modello."))
            return item
        item = QTableWidgetItem(f"{res.best_tps:.1f} tok/s")
        tip = []
        if res.gen_tps:
            tip.append(t("Benchmark: generazione {g} tok/s · lettura del prompt {p} tok/s · {when}",
                         g=f"{res.gen_tps:.1f}", p=f"{res.prompt_tps:.0f}", when=time.strftime("%d/%m/%Y %H:%M", time.localtime(res.measured_at))))
        if res.translation_tps:
            tip.append(t("Ultima traduzione reale: {v} tok/s · {when}", v=f"{res.translation_tps:.1f}",
                         when=time.strftime("%d/%m/%Y %H:%M", time.localtime(res.translated_at))))
        item.setToolTip("\n".join(tip))
        return item

    def benchmark_model(self, path: Path) -> None:
        if self.state.translating:
            self.banner.show_message(t("Attendi la fine della traduzione per misurare la velocità."), "warning")
            return
        self.banner.show_message(t("Misura di {name} in corso: caricamento del modello…", name=path.name), "info")

        def done(res: object) -> None:
            assert isinstance(res, BenchResult)
            self.banner.show_message(t("{name}: {g} token/s in generazione, {p} token/s nella lettura del prompt.",
                                       name=path.name, g=f"{res.gen_tps:.1f}", p=f"{res.prompt_tps:.0f}"), "success")
            self.refresh_local()

        run_task(lambda: self.state.benchmark_model(path), on_done=done,
                 on_error=lambda m: self.banner.show_message(t("Misura non riuscita:") + f" {m}", "danger"))

    def use_model(self, path: Path) -> None:
        self.state.settings.engine.model_path = str(path)
        self.state.settings.engine.provider = "builtin"
        self.state.save_settings()
        self.refresh_local()
        self.banner.show_message(t("Modello selezionato: {name}. Verrà caricato all'avvio della traduzione.", name=path.name), "success")

    def _engine_free(self) -> bool:
        """Ferma il motore senza bloccare l'interfaccia; rifiuta durante una traduzione o un caricamento."""
        if self.state.translating:
            self.banner.show_message(t("Attendi la fine della traduzione: il motore è in uso."), "warning")
            return False
        if not self.state.stop_engine(timeout=0):
            self.banner.show_message(t("Il motore è occupato (caricamento o misura in corso): riprova tra poco."), "warning")
            return False
        return True

    def delete_model(self, path: Path) -> None:
        if self.state.translating:
            self.banner.show_message(t("Attendi la fine della traduzione: il motore è in uso."), "warning")
            return
        if QMessageBox.question(self, t("Elimina modello"), t("Eliminare definitivamente {name} dal disco?", name=path.name)) != QMessageBox.StandardButton.Yes:
            return
        if str(path) == self.state.settings.engine.model_path:
            if not self._engine_free():
                return
            self.state.settings.engine.model_path = ""
            self.state.save_settings()
        import re

        stem = re.sub(r"-\d{5}-of-\d{5}\.gguf$", "", path.name)
        for f in path.parent.glob(f"{stem}*.gguf"):
            f.unlink(missing_ok=True)
        if path.exists():
            path.unlink()
        self.state.models_changed.emit()

    def add_local_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, t("Scegli un modello GGUF"), str(Path.home()), t("GGUF (*.gguf)"))
        if not path:
            return
        src = Path(path)
        known = find_catalog_model(src.name)
        info = t("Modello riconosciuto: {name}", name=known.name) if known else t("Modello non presente nel catalogo: verrà usato con le impostazioni automatiche.")
        box = QMessageBox(self)
        box.setWindowTitle(t("Importa modello"))
        box.setText(f"{src.name}\n\n{info}\n\n" + t("Vuoi copiare il file nella cartella LLM del programma?"))
        copy_btn = box.addButton(t("Copia in LLM"), QMessageBox.ButtonRole.AcceptRole)
        move_btn = box.addButton(t("Sposta in LLM"), QMessageBox.ButtonRole.AcceptRole)
        here_btn = box.addButton(t("Usa dalla posizione attuale"), QMessageBox.ButtonRole.ActionRole)
        box.addButton(t("Annulla"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is here_btn:
            self.use_model(src)
            return
        if clicked not in (copy_btn, move_btn):
            return
        dest_dir = self.state.models_dir / "imported"
        move = clicked is move_btn
        self._begin_download(t("Importazione di {name}", name=src.name))

        def work(report) -> Path:  # noqa: ANN001
            return import_model(src, dest_dir, move=move, progress=lambda d, tot: report((d, tot, src.name)))

        def done(p: object) -> None:
            self._end_download(t("Modello importato: {name}", name=Path(str(p)).name))
            self.state.models_changed.emit()
            self.use_model(Path(str(p)))

        run_task(work, on_progress=self.dl_progress.emit, on_done=done, on_error=self._download_error)

    def open_models_dir(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.state.models_dir)))

    # ----------------------------------------------------- aggiornamenti dei modelli
    def _job_changed(self) -> None:
        self.refresh_local()  # abilita/disabilita «Aggiorna» e il pulsante del motore
        self._show_engine_update()

    def _emit_attention(self) -> None:
        self._refresh_update_banner()
        self.attention_changed.emit(self.cache.attention())

    def _refresh_update_banner(self) -> None:
        lines = []
        names = [Path(p).name for p, u in self.cache.models.items() if u.status == UPDATE_AVAILABLE]
        if names:
            lines.append(t("Aggiornamenti disponibili per {n} modelli: {names}.", n=len(names), names=", ".join(names)))
        for up in (self.cache.llama, self.cache.ollama):
            if up is not None and up.available:
                lines.append(up.message + (f" {up.url}" if up.kind == "ollama" and up.url else ""))
        if lines:
            self.update_banner.show_message("\n".join(lines), "info")
        else:
            self.update_banner.hide()

    def check_models(self, verify_hash: bool = False, silent: bool = False) -> bool:
        """Controlla gli aggiornamenti dei modelli locali in un thread. ``verify_hash``: lento, un modello per volta
        con avanzamento e annullamento. ``silent``: controllo automatico, errori solo nel log. Ritorna False se non parte."""
        if self._check_cancel is not None:
            return False
        models = list(self._local)
        if not models:
            if not silent:
                self.banner.show_message(t("Nessun modello da verificare."), "info")
            return False
        cancel = self._check_cancel = threading.Event()
        self._set_checking(True)
        hub = self._hub()
        models_dir = self.state.models_dir
        if not silent:
            self.banner.show_message(t("Verifica degli aggiornamenti in corso…"), "info")

        def work(report) -> list[ModelUpdate]:  # noqa: ANN001 - report solo per l'impronta
            if not verify_hash:
                return check_model_updates(models, hub, models_dir, False, cancel)
            results: list[ModelUpdate] = []
            for i, m in enumerate(models):  # un modello per volta: avanzamento e annullamento tra l'uno e l'altro
                report((i, len(models), m.name))
                results += check_model_updates([m], hub, models_dir, True, cancel)
            return results

        run_task(work, on_progress=self.check_progress.emit,
                 on_done=lambda r: self._models_checked(r, silent), on_error=lambda m: self._models_check_failed(m, silent))
        return True

    def _set_checking(self, on: bool) -> None:
        self.check_btn.setEnabled(not on)
        self.hash_btn.setEnabled(not on)
        self.check_cancel_btn.setVisible(on)
        if not on:
            self._check_cancel = None

    def cancel_check(self) -> None:
        if self._check_cancel is not None:
            self._check_cancel.set()
            self.banner.show_message(t("Annullamento della verifica…"), "info")

    def _on_check_progress(self, data: object) -> None:
        i, total, name = data  # type: ignore[misc]
        self.banner.show_message(t("Calcolo dell'impronta {i}/{n}: {name}… (può richiedere minuti)", i=i + 1, n=total, name=name), "info")

    def _models_checked(self, results: object, silent: bool) -> None:
        self._set_checking(False)
        found = [u for u in results if isinstance(u, ModelUpdate)]  # type: ignore[union-attr]
        self.cache.models = {str(u.path): u for u in found}
        if models_check_succeeded(found):
            self.state.settings.last_model_check = time.time()
            self.state.save_settings()
        self.refresh_local()
        self._emit_attention()
        if silent:
            return
        n = sum(1 for u in found if u.status == UPDATE_AVAILABLE)
        if n:
            self.banner.show_message(t("Aggiornamenti disponibili per {n} modelli.", n=n), "warning")
        elif found and all(u.status == UNKNOWN for u in found):
            self.banner.show_message(t("Verifica non riuscita: controlla la connessione a Hugging Face. Dettagli nel tooltip della tabella."), "warning")
        else:
            self.banner.show_message(t("Nessun aggiornamento disponibile per i modelli verificati."), "success")

    def _models_check_failed(self, message: str, silent: bool) -> None:
        cancelled = self._check_cancel is not None and self._check_cancel.is_set()
        self._set_checking(False)
        if silent:
            log.info("Controllo automatico dei modelli non riuscito: %s", message)
        elif cancelled:
            self.banner.show_message(t("Verifica annullata."), "info")
        else:
            self.banner.show_message(t("Verifica non riuscita:") + f" {message}", "danger")

    def update_local_model(self, path: Path) -> None:
        """Riscarica un modello con aggiornamento disponibile (conferma con la dimensione; ferma il motore se in uso)."""
        upd = self.cache.models.get(str(path))
        if upd is None or upd.status != UPDATE_AVAILABLE:
            return
        if self.state.translating:
            self.banner.show_message(t("Attendi la fine della traduzione: il motore è in uso."), "warning")
            return
        if self._cancel is not None:
            QMessageBox.information(self, t("Download"), t("C'è già un download in corso."))
            return
        if self._check_cancel is not None:
            self.banner.show_message(t("Attendi la fine della verifica degli aggiornamenti."), "warning")
            return
        e = self.state.settings.engine
        in_use = e.provider == "builtin" and str(path) == e.model_path
        text = t("Scaricare la nuova versione di {name}?\nDownload di circa {size}. Il file attuale resta utilizzabile fino al termine.",
                 name=path.name, size=human_size(upd.remote_size) if upd.remote_size else "?")
        if in_use:
            text += "\n" + t("È il modello in uso: il motore verrà fermato.")
        if QMessageBox.question(self, t("Aggiorna modello"), text) != QMessageBox.StandardButton.Yes:
            return
        if in_use and not self._engine_free():
            return
        self._begin_download(t("Aggiornamento di {name}", name=path.name))
        cancel = self._cancel
        hub = self._hub()
        models_dir = self.state.models_dir

        def work(report) -> Path:  # noqa: ANN001
            return update_model(upd, hub, models_dir, progress=lambda d, tot, m: report((d, tot, m)), cancel=cancel)

        run_task(work, on_progress=self.dl_progress.emit, on_done=lambda p: self._model_updated(path, upd),
                 on_error=self._download_error)

    def _model_updated(self, path: Path, upd: ModelUpdate) -> None:
        upd.status = UP_TO_DATE
        upd.message = t("Il modello è aggiornato.")
        self._end_download(t("Modello aggiornato: {name}", name=path.name))
        self.state.models_changed.emit()
        self._emit_attention()

    # ------------------------------------------------- aggiornamenti del motore
    def check_engine(self, manual: bool = False) -> bool:
        """Controlla llama.cpp (e Ollama se è il provider attivo) in un thread. Automatico: errori solo nel log."""
        if self._engine_checking:
            return False
        self._engine_checking = True
        self.rt_check.setEnabled(False)
        use_ollama = self.state.settings.engine.provider == "ollama"
        ollama_url = self.state.settings.engine.ollama_url
        known_hw = self.state.hardware
        if manual:
            self.banner.show_message(t("Verifica degli aggiornamenti del motore in corso…"), "info")

        def work() -> tuple[EngineUpdate | None, EngineUpdate | None, list[str]]:
            errors: list[str] = []
            llama = ollama = None
            try:
                llama = check_runtime_update(known_hw or detect_hardware())
            except Exception as exc:  # noqa: BLE001 - rete assente, limiti GitHub...
                errors.append(f"llama.cpp: {exc}")
            if use_ollama:
                try:
                    ollama = check_ollama_update(ollama_url)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"Ollama: {exc}")
            return llama, ollama, errors

        run_task(work, on_done=lambda r: self._engine_checked(r, manual), on_error=lambda m: self._engine_checked(
            (None, None, [m]), manual))
        return True

    def _engine_checked(self, result: object, manual: bool) -> None:
        self._engine_checking = False
        llama, ollama, errors = result  # type: ignore[misc]
        if llama is not None:
            self.cache.llama = llama
        if ollama is not None:
            self.cache.ollama = ollama
        if not errors:
            self.state.settings.last_engine_check = time.time()
            self.state.save_settings()
        else:
            log.info("Controllo degli aggiornamenti del motore non riuscito: %s", "; ".join(errors))
        self._show_engine_update()
        self._emit_attention()
        if not manual:
            return
        if errors:
            self.banner.show_message(t("Verifica non riuscita:") + " " + "; ".join(errors), "warning")
            return
        news = [u.message for u in (llama, ollama) if u is not None and u.available and u.message]
        if news:
            self.banner.show_message("\n".join(news), "warning")
        else:  # tutto aggiornato: nessun elenco di versioni, solo la conferma
            self.banner.show_message("✓ " + t("Tutto aggiornato"), "success")

    # -------------------------------------------------------- controllo automatico
    def auto_check_updates(self) -> None:
        """Controlli silenziosi dopo l'avvio (se attivi e dovuti): nessun download né installazione."""
        s = self.state.settings
        try:
            if s.check_model_updates and update_due(s.last_model_check):
                self.check_models(silent=True)
            if s.check_engine_updates and update_due(s.last_engine_check):
                self.check_engine(manual=False)
        except Exception:  # noqa: BLE001 - mai eccezioni da un timer
            log.exception("Controllo automatico degli aggiornamenti non riuscito")

    # -------------------------------------------------------------- download
    def _hub(self) -> HuggingFaceHub:
        return HuggingFaceHub(self.state.settings.engine.hf_endpoint, self.state.secrets.get("huggingface"))

    def download_catalog(self, model) -> None:  # noqa: ANN001
        if self._cancel is not None:
            QMessageBox.information(self, t("Download"), t("C'è già un download in corso."))
            return
        self._begin_download(t("Download di {name}", name=model.name))
        cancel = self._cancel
        hub = self._hub()
        dest = self.state.models_dir

        def work(report) -> Path:  # noqa: ANN001
            last_error = None
            for repo in model.repos:
                try:
                    report((0, 1, t("Ricerca dei file in {repo}…", repo=repo)))
                    key, files = hub.pick_variant(repo, model.quant_patterns)
                    report((0, 1, f"{key.split('/')[-1]} · {human_size(sum(f.size for f in files))}"))
                    return hub.download(repo, files, dest, progress=lambda d, t, m: report((d, t, m)), cancel=cancel)
                except Exception as exc:  # prova il repository successivo
                    if cancel.is_set():
                        raise
                    last_error = exc
                    log.warning("Repository %s non disponibile: %s", repo, exc)
            raise RuntimeError(t("Download non riuscito: {err}", err=last_error))

        run_task(work, on_progress=self.dl_progress.emit, on_done=self._downloaded, on_error=self._download_error)

    def search(self) -> None:
        q = self.search_box.text().strip()
        if not q:
            return
        self.repo_combo.clear()
        self.repo_combo.addItem(t("Ricerca…"))

        def done(results: object) -> None:
            self.repo_combo.blockSignals(True)
            self.repo_combo.clear()
            for r in results:  # type: ignore[union-attr]
                self.repo_combo.addItem(f"{r.repo}  ·  ↓{fmt_int(r.downloads)}", r.repo)
            self.repo_combo.blockSignals(False)
            if self.repo_combo.count():
                self.load_variants()
            else:
                self.repo_combo.addItem(t("Nessun risultato"))

        run_task(self._hub().search, q, on_done=done, on_error=lambda e: self._search_error(e))

    def _search_error(self, msg: str) -> None:
        self.repo_combo.clear()
        self.banner.show_message(msg, "danger")

    def load_variants(self, *_: object) -> None:
        repo = self.repo_combo.currentData()
        if not repo:
            return
        self.variant_combo.clear()
        self.variant_combo.addItem(t("Caricamento…"))
        hub = self._hub()

        def done(files: object) -> None:
            groups = hub.group_variants(files)  # type: ignore[arg-type]
            self._variants = groups
            self.variant_combo.clear()
            for key in sorted(groups, key=lambda k: sum(f.size for f in groups[k])):
                size = sum(f.size for f in groups[key])
                self.variant_combo.addItem(f"{key.split('/')[-1]}  ·  {human_size(size)}", key)
            idx = next((i for i in range(self.variant_combo.count()) if "q4_k_m" in str(self.variant_combo.itemData(i)).lower()), 0)
            self.variant_combo.setCurrentIndex(idx)

        run_task(hub.list_gguf, repo, on_done=done, on_error=lambda e: self._search_error(e))

    def download_selected(self) -> None:
        repo, key = self.repo_combo.currentData(), self.variant_combo.currentData()
        if not repo or not key or key not in self._variants:
            return
        if self._cancel is not None:
            QMessageBox.information(self, t("Download"), t("C'è già un download in corso."))
            return
        files = self._variants[key]
        self._begin_download(t("Download di {name}", name=key.split('/')[-1]))
        cancel = self._cancel
        hub = self._hub()
        dest = self.state.models_dir

        def work(report) -> Path:  # noqa: ANN001
            return hub.download(repo, files, dest, progress=lambda d, t, m: report((d, t, m)), cancel=cancel)

        run_task(work, on_progress=self.dl_progress.emit, on_done=self._downloaded, on_error=self._download_error)

    def _begin_download(self, title: str) -> None:
        self._cancel = threading.Event()
        self.state.set_open_work("models-download", title)  # l'azione al termine di una traduzione non deve interromperlo
        self.banner.hide()
        self.dl_label.setText(title)
        self.dl_bar.setValue(0)
        self.dl_detail.setText("")
        self.dl_card.show()

    def _on_dl_progress(self, data: object) -> None:
        done, total, msg = data  # type: ignore[misc]
        self.dl_bar.setValue(int(1000 * done / total) if total else 0)
        self.dl_detail.setText(f"{human_size(done)} / {human_size(total)} · {msg}" if total > 1 else msg)

    def _downloaded(self, path: object) -> None:
        self._end_download(t("Modello scaricato: {name}", name=Path(str(path)).name))
        self.state.models_changed.emit()
        if not self.state.settings.engine.model_path:
            self.use_model(Path(str(path)))

    def _end_download(self, message: str) -> None:
        self._cancel = None
        self.state.set_open_work("models-download", None)
        self.dl_card.hide()
        self.banner.show_message(message, "success")
        self.refresh_runtime()

    def _download_error(self, message: str) -> None:
        self._cancel = None
        self.state.set_open_work("models-download", None)
        self.dl_card.hide()
        self.banner.show_message(message + "\n" + t("I download interrotti riprendono da dove si erano fermati."), "danger")
        self.refresh_runtime()

    def cancel_download(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
            self.dl_label.setText(t("Annullamento…"))
