"""Pagina «Monitor»: andamento della traduzione, motore e risorse del sistema in tempo reale.

Il campionamento (``SystemMonitor.sample``) può impiegare qualche secondo: gira sempre in un thread
(``run_task``), mai due campioni sovrapposti, e solo se la pagina è visibile oppure c'è una traduzione in
corso (per tenere lo storico dei grafici). I dati del job arrivano da ``TranslationJob.stats()`` (sola lettura)."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
import logging
import sys
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QProgressBar, QSizePolicy, QVBoxLayout, QWidget

from app.gui.state import AppState
from app.gui.theme import PALETTES
from app.gui.widgets import Banner, Card, Page, StatTile, button, fmt_int, human_size, human_time, label, pill, run_task
from app.i18n import t
from app.models.monitor import GpuSample, SystemMonitor, SystemSample
from app.settings import PROVIDERS

log = logging.getLogger(__name__)

SAMPLE_INTERVAL_MS = 2000
HISTORY_SECONDS = 300.0  # finestra dei grafici (~5 minuti)
LHM_DOWNLOAD_URL = "https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases"
# campioni di fila senza temperatura prima di mostrare l'avviso: la prima ricerca (PowerShell) può durare ~8 s
TEMP_HINT_AFTER = 6


# ---------------------------------------------------------------- formattazione
def fmt_num(value: float | None, unit: str = "", decimals: int = 0) -> str:
    """Numero con unità; ``None`` → «n/d»."""
    if value is None:
        return t("n/d")
    text = f"{value:.{decimals}f}"
    return f"{text} {unit}".strip() if unit else text


def fmt_mem(mb: float | None) -> str:
    return t("n/d") if mb is None else human_size(mb * 1024 * 1024)


def fmt_mem_pair(used: float | None, total: float | None) -> str:
    if used is None and total is None:
        return t("n/d")
    return f"{fmt_mem(used)} / {fmt_mem(total)}"


def percent_of(used: float | None, total: float | None) -> float | None:
    if used is None or not total:
        return None
    return max(0.0, min(100.0, used / total * 100))


def is_windows() -> bool:
    return sys.platform == "win32"


TEMP_SOURCES = {
    "lhm-web": "LibreHardwareMonitor (server web)",
    "LibreHardwareMonitor": "LibreHardwareMonitor",
    "OpenHardwareMonitor": "OpenHardwareMonitor",
    "thermalzone": "zona termica di Windows (valore indicativo: su alcuni PC è la scheda madre, non la CPU)",
    "acpi": "zona termica ACPI (valore indicativo)",
    "sensors": "sensori del sistema",
}


def temp_source_text(source: str) -> str:
    """Tooltip della temperatura CPU: da dove arriva il valore."""
    name = TEMP_SOURCES.get(source)
    return t("Fonte: {source}", source=t(name)) if name else ""


def aggregate_gpus(gpus: list[GpuSample]) -> tuple[float | None, float | None, float | None]:
    """(utilizzo %, VRAM %, temperatura) per i grafici: massimo tra le GPU, VRAM sul totale."""
    utils = [g.util_percent for g in gpus if g.util_percent is not None]
    temps = [g.temp_c for g in gpus if g.temp_c is not None]
    used = [g.vram_used_mb for g in gpus if g.vram_used_mb is not None and g.vram_total_mb]
    total = [g.vram_total_mb for g in gpus if g.vram_used_mb is not None and g.vram_total_mb]
    vram = percent_of(sum(used), sum(total)) if used and total else None
    return (max(utils) if utils else None, vram, max(temps) if temps else None)


# ------------------------------------------------------------------- sparkline
class Sparkline(QWidget):
    """Piccolo grafico storico (ultimi ~5 minuti), disegnato con QPainter nei colori del tema."""

    def __init__(self, title: str, unit: str = "", color_key: str = "accent", max_value: float | None = None,
                 decimals: int = 0, theme_provider: Callable[[], str] | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = title
        self.unit = unit
        self.color_key = color_key
        self.max_value = max_value  # estremo superiore fisso (es. 100 per le percentuali); None = automatico
        self.decimals = decimals
        self._theme = theme_provider or (lambda: "dark")
        self._points: deque[tuple[float, float]] = deque()
        self.setMinimumHeight(86)
        self.setMinimumWidth(150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(92)

    def add(self, value: float | None, ts: float | None = None) -> None:
        """Aggiunge un punto (``None`` = dato non disponibile: nessun punto) e scarta i più vecchi di 5 minuti."""
        now = time.time() if ts is None else ts
        if value is not None:
            self._points.append((now, float(value)))
        while self._points and now - self._points[0][0] > HISTORY_SECONDS:
            self._points.popleft()
        self.update()

    def clear(self) -> None:
        self._points.clear()
        self.update()

    def points(self) -> list[tuple[float, float]]:
        return list(self._points)

    def last(self) -> float | None:
        return self._points[-1][1] if self._points else None

    def paintEvent(self, event) -> None:  # noqa: N802, ANN001
        pal = PALETTES.get(self._theme(), PALETTES["dark"])
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            p.setPen(QPen(QColor(pal["border"]), 1))
            p.setBrush(QColor(pal["surface"]))
            p.drawRoundedRect(rect, 10, 10)
            small = QFont(self.font())
            small.setPointSizeF(8.5)
            p.setFont(small)
            p.setPen(QColor(pal["faint"]))
            p.drawText(QRectF(10, 6, rect.width() - 20, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.title)
            last = self.last()
            big = QFont(self.font())
            big.setPointSizeF(10.5)
            big.setBold(True)
            p.setFont(big)
            p.setPen(QColor(pal["text"]))
            text = t("n/d") if last is None else f"{last:.{self.decimals}f}{(' ' + self.unit) if self.unit else ''}"
            p.drawText(QRectF(10, 6, rect.width() - 20, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)
            plot = QRectF(10, 28, rect.width() - 20, rect.height() - 38)
            p.setPen(QPen(QColor(pal["border"]), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(plot.left(), plot.bottom()), QPointF(plot.right(), plot.bottom()))
            if len(self._points) < 2:
                return
            top = self.max_value if self.max_value else max(1.0, max(v for _, v in self._points) * 1.15)
            now = self._points[-1][0]
            start = now - HISTORY_SECONDS

            def pos(ts: float, value: float) -> QPointF:
                x = plot.left() + (ts - start) / HISTORY_SECONDS * plot.width()
                y = plot.bottom() - max(0.0, min(value, top)) / top * plot.height()
                return QPointF(x, y)

            pts = [pos(ts, v) for ts, v in self._points]
            line = QPainterPath(pts[0])
            for pt in pts[1:]:
                line.lineTo(pt)
            area = QPainterPath(line)
            area.lineTo(QPointF(pts[-1].x(), plot.bottom()))
            area.lineTo(QPointF(pts[0].x(), plot.bottom()))
            area.closeSubpath()
            col = QColor(pal.get(self.color_key, pal["accent"]))
            fill = QColor(col)
            fill.setAlpha(50)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(fill)
            p.drawPath(area)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(col, 1.8))
            p.drawPath(line)
        finally:
            p.end()


# ------------------------------------------------------------------------ pagina
class MonitorPage(Page):
    def __init__(self, state: AppState, monitor: SystemMonitor | None = None) -> None:
        super().__init__(t("Monitor"), t("Andamento della traduzione, stato del motore e uso delle risorse del computer in tempo reale."))
        self.state = state
        self._monitor = monitor or SystemMonitor(state.engine_pid)
        self._busy = False  # un campionamento alla volta
        self._closed = False
        self._last_sample: SystemSample | None = None
        self._gpu_rows: list[tuple[QWidget, QWidget]] = []
        self._gpu_count: int | None = None  # None = righe GPU mai costruite
        self._no_temp = 0  # campioni consecutivi senza temperatura CPU (per l'avviso)

        # --- traduzione in corso
        self.job_card = Card(t("Traduzione"))
        self.job_state = pill("", "true")
        self.job_card.add_header_widget(self.job_state)
        self.job_title = label("", "h3", wrap=True)
        self.job_card.add(self.job_title)
        self.job_bar = QProgressBar()
        self.job_bar.setRange(0, 1000)
        self.job_card.add(self.job_bar)
        self.job_idle = label("", "muted", wrap=True)
        self.job_card.add(self.job_idle)
        grid = QGridLayout()
        grid.setHorizontalSpacing(26)
        grid.setVerticalSpacing(12)
        self.tiles: dict[str, StatTile] = {}
        names = [
            ("progress", t("Avanzamento")), ("doc", t("Documento")), ("recent", t("Velocità recente")),
            ("avg", t("Velocità media")), ("spm", t("Segmenti al minuto")), ("words", t("Parole tradotte")),
            ("requests", t("Richieste / fallite / ripetute")), ("active", t("Tempo di lavoro")), ("eta", t("Tempo rimanente")),
        ]
        for i, (key, caption) in enumerate(names):
            tile = StatTile(caption)
            self.tiles[key] = tile
            grid.addWidget(tile, i // 3, i % 3)
        self.job_grid = QWidget()
        self.job_grid.setLayout(grid)
        self.job_card.add(self.job_grid)
        self.add(self.job_card)

        # --- modello e motore
        self.engine_card = Card(t("Modello e motore"))
        eg = QGridLayout()
        eg.setHorizontalSpacing(26)
        eg.setVerticalSpacing(12)
        self.e_tiles: dict[str, StatTile] = {}
        for i, (key, caption) in enumerate([
            ("provider", t("Provider")), ("model", t("Modello")), ("context", t("Contesto")),
            ("state", t("Stato del motore")), ("process", t("Processo llama-server")),
        ]):
            tile = StatTile(caption)
            tile.value.setWordWrap(True)
            self.e_tiles[key] = tile
            eg.addWidget(tile, i // 3, i % 3)
        self.engine_card.add_layout(eg)
        self.add(self.engine_card)

        # --- sistema
        self.sys_card = Card(t("Sistema"))
        sg = QGridLayout()
        sg.setHorizontalSpacing(26)
        self.s_tiles = {"cpu": StatTile(t("CPU")), "cpu_temp": StatTile(t("Temperatura CPU")), "ram": StatTile(t("RAM"))}
        for i, tile in enumerate(self.s_tiles.values()):
            sg.addWidget(tile, 0, i)
        self.sys_card.add_layout(sg)
        self.sys_grid = sg
        # avviso quando Windows non dà la temperatura della CPU: come ottenerla, oppure nasconderla
        self.temp_hint = QWidget()
        hint_box = QVBoxLayout(self.temp_hint)
        hint_box.setContentsMargins(0, 4, 0, 0)
        hint_box.setSpacing(6)
        hint_box.addWidget(label(t(
            "Windows non fornisce la temperatura della CPU su questo PC. Per vederla: installa LibreHardwareMonitor, "
            "avvialo come amministratore (può restare ridotto nella barra) e attiva Options → Remote Web Server → Run "
            "(porta 8085). ShioriShift la rileva da solo in pochi secondi, senza riavvio."), "faint", wrap=True))
        hint_buttons = QHBoxLayout()
        hint_buttons.addWidget(button(t("Scarica LibreHardwareMonitor"), "ghost",
                                      lambda: QDesktopServices.openUrl(QUrl(LHM_DOWNLOAD_URL))))
        hint_buttons.addWidget(button(t("Non mostrare la temperatura della CPU"), "ghost", self.hide_cpu_temp,
                                      tooltip=t("Puoi riattivarla in Impostazioni → Aspetto.")))
        hint_buttons.addStretch(1)
        hint_box.addLayout(hint_buttons)
        self.temp_hint.hide()
        self.sys_card.add(self.temp_hint)
        self.gpu_box = QVBoxLayout()
        self.gpu_box.setSpacing(8)
        self.sys_card.add_layout(self.gpu_box)
        self.add(self.sys_card)

        # --- grafici
        self.charts_card = Card(t("Ultimi 5 minuti"), t("I grafici si aggiornano mentre questa pagina è aperta o c'è una traduzione in corso."))
        cg = QGridLayout()
        cg.setHorizontalSpacing(12)
        cg.setVerticalSpacing(12)
        theme = self._theme_name
        self.charts: dict[str, Sparkline] = {
            "tps": Sparkline(t("Generazione (tok/s)"), "tok/s", "accent", None, 1, theme),
            "cpu": Sparkline(t("CPU"), "%", "success", 100, 0, theme),
            "gpu": Sparkline(t("Utilizzo GPU"), "%", "success", 100, 0, theme),
            "vram": Sparkline(t("VRAM"), "%", "warning", 100, 0, theme),
            "cpu_temp": Sparkline(t("Temperatura CPU"), "°C", "danger", None, 0, theme),
            "gpu_temp": Sparkline(t("Temperatura GPU"), "°C", "danger", None, 0, theme),
        }
        self.charts_grid = cg
        grid_w = QWidget()
        grid_w.setLayout(cg)
        self.charts_card.add(grid_w)
        self.add(self.charts_card)
        self.banner = Banner()
        self.add(self.banner)
        self.finish()

        self.timer = QTimer(self)
        self.timer.setInterval(SAMPLE_INTERVAL_MS)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        state.job_changed.connect(self.refresh_job)
        state.theme_changed.connect(self._repaint_charts)
        state.engine_status.connect(lambda *_: self.refresh_engine())
        state.settings_changed.connect(self.refresh_engine)
        state.settings_changed.connect(self.apply_cpu_temp_setting)
        self.apply_cpu_temp_setting()
        self.refresh_job()
        self.refresh_engine()

    # ------------------------------------------------------- temperatura CPU
    def apply_cpu_temp_setting(self) -> None:
        """Mostra o nasconde riquadro, grafico e avviso della temperatura CPU secondo le impostazioni."""
        show = self.state.settings.show_cpu_temp
        self._monitor.cpu_temp_enabled = show
        self.s_tiles["cpu_temp"].setVisible(show)
        tiles = [w for k, w in self.s_tiles.items() if show or k != "cpu_temp"]
        for w in self.s_tiles.values():
            self.sys_grid.removeWidget(w)
        for i, w in enumerate(tiles):
            self.sys_grid.addWidget(w, 0, i)
        charts = [w for k, w in self.charts.items() if show or k != "cpu_temp"]
        self.charts["cpu_temp"].setVisible(show)
        for w in self.charts.values():
            self.charts_grid.removeWidget(w)
        for i, w in enumerate(charts):  # niente buchi nella griglia dei grafici
            self.charts_grid.addWidget(w, i // 3, i % 3)
        if not show:
            self._no_temp = 0
            self.temp_hint.hide()

    def hide_cpu_temp(self) -> None:
        self.state.settings.show_cpu_temp = False
        self.state.save_settings()  # settings_changed → apply_cpu_temp_setting (anche la pagina Impostazioni)

    # ------------------------------------------------------------ ciclo di vita
    def _theme_name(self) -> str:
        from app.main import resolve_theme

        try:
            return resolve_theme(self.state.settings.theme)
        except Exception:  # noqa: BLE001
            return "dark"

    def _repaint_charts(self) -> None:
        for chart in self.charts.values():
            chart.update()

    def shutdown(self) -> None:
        """Ferma il campionamento (chiusura della finestra o ricostruzione per il cambio lingua)."""
        self._closed = True
        self.timer.stop()

    def showEvent(self, event) -> None:  # noqa: N802, ANN001
        super().showEvent(event)
        self.refresh_job()
        self.refresh_engine()
        if not self._closed:
            QTimer.singleShot(0, self.tick)

    def _job(self):  # noqa: ANN202
        return self.state.current_job

    def should_sample(self) -> bool:
        return not self._closed and (self.isVisible() or self._job() is not None)

    def tick(self) -> None:
        """Un giro del timer: aggiorna il job (economico) e, se serve, lancia un campionamento in un thread."""
        if not self.should_sample():
            return
        try:
            if self.isVisible():
                self.refresh_job()
            if self._busy:
                return
            self._busy = True
            run_task(self._monitor.sample, on_done=self._sampled, on_error=self._sample_failed)
        except Exception:  # noqa: BLE001 - nessuna eccezione nei callback del timer
            self._busy = False
            log.exception("Monitor: aggiornamento non riuscito")

    def _sample_failed(self, message: str) -> None:
        self._busy = False
        log.warning("Monitor: campionamento non riuscito: %s", message)

    def _sampled(self, sample: object) -> None:
        self._busy = False
        if self._closed or not isinstance(sample, SystemSample):
            return
        try:
            self.apply_sample(sample)
        except Exception:  # noqa: BLE001
            log.exception("Monitor: visualizzazione del campione non riuscita")

    # --------------------------------------------------------------- aggiornamenti
    def apply_sample(self, s: SystemSample) -> None:
        """Mostra un campione e lo aggiunge allo storico."""
        self._last_sample = s
        ts = s.timestamp or time.time()
        self.s_tiles["cpu"].set(fmt_num(s.cpu_percent, "%"))
        self.s_tiles["cpu_temp"].set(fmt_num(s.cpu_temp_c, "°C"))
        self.s_tiles["cpu_temp"].setToolTip(temp_source_text(s.cpu_temp_source) if s.cpu_temp_c is not None else "")
        self.s_tiles["ram"].set(fmt_mem_pair(s.ram_used_mb, s.ram_total_mb))
        self._no_temp = self._no_temp + 1 if s.cpu_temp_c is None else 0
        self.temp_hint.setVisible(self.state.settings.show_cpu_temp and is_windows() and self._no_temp >= TEMP_HINT_AFTER)
        self._show_gpus(s.gpus)
        self._show_process(s)
        util, vram, gtemp = aggregate_gpus(s.gpus)
        self.charts["cpu"].add(s.cpu_percent, ts)
        self.charts["cpu_temp"].add(s.cpu_temp_c, ts)
        self.charts["gpu"].add(util, ts)
        self.charts["vram"].add(vram, ts)
        self.charts["gpu_temp"].add(gtemp, ts)
        job = self._job()
        tps = None
        if job is not None:
            try:
                st = job.stats()
                tps = st.recent_tokens_per_s if (st.recent_tokens_per_s > 0 and not st.paused) else None
            except Exception:  # noqa: BLE001
                tps = None
        self.charts["tps"].add(tps, ts)

    def _show_gpus(self, gpus: list[GpuSample]) -> None:
        # una riga (nome + valori) per GPU; si ricostruiscono solo se cambia il numero
        if self._gpu_count != len(gpus):
            self._gpu_count = len(gpus)
            while self.gpu_box.count():
                item = self.gpu_box.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            self._gpu_rows = []
            if not gpus:
                lbl = label(t("GPU: n/d (nessuna GPU rilevata o strumenti del produttore non disponibili)"), "muted", wrap=True)
                self.gpu_box.addWidget(lbl)
            for _ in gpus:
                name, values = label("", "h3"), label("", "muted", wrap=True)
                box = QWidget()
                v = QVBoxLayout(box)
                v.setContentsMargins(0, 0, 0, 0)
                v.setSpacing(1)
                v.addWidget(name)
                v.addWidget(values)
                self.gpu_box.addWidget(box)
                self._gpu_rows.append((name, values))
        for g, (name, values) in zip(gpus, self._gpu_rows, strict=False):
            name.setText(g.name or t("GPU"))  # type: ignore[attr-defined]
            values.setText(  # type: ignore[attr-defined]
                t("Utilizzo {u} · VRAM {v} · Temperatura {c} · Consumo {w}", u=fmt_num(g.util_percent, "%"),
                  v=fmt_mem_pair(g.vram_used_mb, g.vram_total_mb), c=fmt_num(g.temp_c, "°C"), w=fmt_num(g.power_w, "W")))

    def _show_process(self, s: SystemSample) -> None:
        p = s.process
        if p is None:
            self.e_tiles["process"].set(t("n/d"))
            self.e_tiles["process"].setToolTip(t("Nessun processo llama-server attivo (motore spento o provider esterno)."))
        else:
            self.e_tiles["process"].setToolTip("")
            self.e_tiles["process"].set(t("PID {pid} · CPU {cpu} · RAM {ram}", pid=p.pid, cpu=fmt_num(p.cpu_percent, "%"), ram=fmt_mem(p.rss_mb)))

    def refresh_engine(self) -> None:
        e = self.state.settings.engine
        try:
            self.e_tiles["provider"].set(t(PROVIDERS.get(e.provider, e.provider)).split(" (")[0])
            model = self.state.model_id().split(":", 1)[1]
            self.e_tiles["model"].set(model or t("nessun modello scelto"))
            job = self._job()
            ctx = getattr(job, "context_size", 0) or e.context_size
            self.e_tiles["context"].set(t("{n} token", n=fmt_int(ctx)) if ctx else t("n/d"))
            names = {"off": t("Motore spento"), "loading": t("Caricamento…"), "ready": t("Motore pronto"), "error": t("Errore motore")}
            self.e_tiles["state"].set(names.get(self.state.engine_state, self.state.engine_state))
        except Exception:  # noqa: BLE001
            log.debug("Monitor: stato del motore non leggibile", exc_info=True)

    def refresh_job(self) -> None:
        job = self._job()
        stats = None
        if job is not None:
            try:
                stats = job.stats()
            except Exception:  # noqa: BLE001 - il job può essere in chiusura
                log.debug("Monitor: statistiche del job non disponibili", exc_info=True)
        self.job_grid.setVisible(stats is not None)
        self.job_bar.setVisible(stats is not None)
        self.job_title.setVisible(stats is not None)
        self.job_idle.setVisible(stats is None)
        if stats is None:
            self.job_state.setText(t("Inattivo"))
            self.job_state.setProperty("pill", "true")
            self._restyle_pill()
            self.job_idle.setText(self._idle_text())
            return
        try:
            book = job.book.metadata.title or job.book.path.stem  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            book = ""
        self.job_title.setText(book or t("Traduzione in corso"))
        if stats.suspended:
            self.job_state.setText(t("Sospesa"))
            kind = "warning"
        elif stats.paused:
            self.job_state.setText(t("In pausa"))
            kind = "warning"
        else:
            self.job_state.setText(t("In esecuzione"))
            kind = "success"
        self.job_state.setProperty("pill", kind)
        self._restyle_pill()
        pct = (stats.done / stats.total) if stats.total else 0.0
        self.job_bar.setValue(int(1000 * pct))
        self.job_bar.setFormat(f"{pct * 100:.0f}%")
        tl = self.tiles
        tl["progress"].set(f"{fmt_int(stats.done)} / {fmt_int(stats.total)} ({pct * 100:.0f}%)")
        doc = stats.current_doc or ""
        tl["doc"].set((f"{min(stats.doc_index + 1, stats.doc_count)}/{stats.doc_count} · " if stats.doc_count else "") + (doc.split("/")[-1] or "—"))
        tl["doc"].setToolTip(doc)
        tl["recent"].set(fmt_num(stats.recent_tokens_per_s, "tok/s", 1) if stats.recent_tokens_per_s > 0 else "—")
        tl["avg"].set(fmt_num(stats.avg_tokens_per_s, "tok/s", 1) if stats.avg_tokens_per_s > 0 else "—")
        tl["spm"].set(f"{stats.segments_per_min:.1f}" if stats.segments_per_min > 0 else "—")
        tl["words"].set(fmt_int(stats.words_done))
        tl["requests"].set(f"{fmt_int(stats.requests)} / {fmt_int(stats.failed_requests)} / {fmt_int(stats.retries)}")
        tl["active"].set(human_time(stats.active_seconds))
        tl["eta"].set(human_time(stats.eta_seconds) if stats.eta_seconds > 0 else t("non ancora stimabile"))

    def _restyle_pill(self) -> None:
        from app.gui.widgets import restyle

        restyle(self.job_state)

    def _idle_text(self) -> str:
        text = t("Nessuna traduzione in corso.")
        try:
            res = self.state.benchmarks.get(self.state.bench_key())
        except Exception:  # noqa: BLE001
            res = None
        if res is not None and res.best_tps:
            parts = []
            if res.gen_tps:
                parts.append(t("generazione {v} tok/s", v=f"{res.gen_tps:.1f}"))
            if res.prompt_tps:
                parts.append(t("lettura del prompt {v} tok/s", v=f"{res.prompt_tps:.0f}"))
            if res.translation_tps:
                parts.append(t("ultima traduzione reale {v} tok/s", v=f"{res.translation_tps:.1f}"))
            text += "\n" + t("Ultime misure del modello in uso: {values}.", values=", ".join(parts))
        return text

