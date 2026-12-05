from __future__ import annotations

import logging
from pathlib import Path
import threading
import time

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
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
from app.i18n import t
from app.gui.widgets import Banner, Card, Page, StatTile, button, fmt_int, human_size, label, pill, run_task
from app.models.catalog import FitResult, find_catalog_model, recommend, speed_category
from app.models.benchmark import BenchResult
from app.models.hardware import detect_hardware
from app.models.hub import HuggingFaceHub, LocalModel, RemoteFile, import_model, scan_local_models
from app.models.runtime import install_runtime, installed_server, installed_tag

log = logging.getLogger(__name__)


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

    def __init__(self, state: AppState) -> None:
        super().__init__(t("Modelli"), t("Modelli consigliati per il tuo hardware, scaricabili direttamente da Hugging Face ed eseguiti dal motore integrato."))
        self.state = state
        self._cancel: threading.Event | None = None
        self._local: list[LocalModel] = []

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
        rt_buttons = QHBoxLayout()
        self.rt_install = button(t("Installa llama.cpp"), "primary", self.install_runtime)
        rt_buttons.addWidget(self.rt_install)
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
        local.add_header_widget(button(t("Importa modello GGUF…"), None, self.add_local_file))
        local.add_header_widget(button(t("Apri cartella"), "ghost", self.open_models_dir))
        self.local_table = QTableWidget(0, 4)
        self.local_table.setHorizontalHeaderLabels([t("Modello"), t("Dimensione"), t("Velocità misurata"), ""])
        self.local_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.local_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.local_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.local_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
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
        state.hardware_changed.connect(self.refresh_recommendations)
        state.models_changed.connect(self.refresh_local)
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
            cell = QWidget()
            h = QHBoxLayout(cell)
            h.setContentsMargins(4, 2, 4, 2)
            if str(m.path) == current:
                h.addWidget(pill(t("In uso"), "success"))
            else:
                h.addWidget(button(t("Usa"), None, lambda p=m.path: self.use_model(p)))
            h.addWidget(button(t("Misura velocità"), None, lambda p=m.path: self.benchmark_model(p),
                               tooltip=t("Carica il modello e misura quanti token al secondo genera sul tuo PC (circa un minuto).")))
            h.addWidget(button(t("Elimina"), "ghost", lambda p=m.path: self.delete_model(p)))
            self.local_table.setCellWidget(row, 3, cell)
        self.local_table.resizeRowsToContents()
        if self.state.hardware:
            self.refresh_recommendations()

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
        self.dl_card.hide()
        self.banner.show_message(message, "success")
        self.refresh_runtime()

    def _download_error(self, message: str) -> None:
        self._cancel = None
        self.dl_card.hide()
        self.banner.show_message(message + "\n" + t("I download interrotti riprendono da dove si erano fermati."), "danger")
        self.refresh_runtime()

    def cancel_download(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
            self.dl_label.setText(t("Annullamento…"))
