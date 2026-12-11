"""Pagina Monitor, aggiornamenti di modelli e motore nella GUI (offscreen, senza rete né modelli)."""

from __future__ import annotations

from pathlib import Path
import threading
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtGui import QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from app.engine.translator import JobStats  # noqa: E402
from app.gui import page_engine, page_models, page_monitor  # noqa: E402
from app.gui.state import AppState  # noqa: E402
from app.models.hub import HubError  # noqa: E402
from app.models.model_updates import NOT_FROM_HF, UNKNOWN, UP_TO_DATE, UPDATE_AVAILABLE, ModelUpdate  # noqa: E402
from app.models.monitor import GpuSample, ProcessSample, SystemSample  # noqa: E402
from app.models.runtime import EngineUpdate, RuntimeInstallError  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def state(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("SHIORISHIFT_DATA", str(tmp_path))
    monkeypatch.setattr(page_models, "detect_hardware", lambda: (_ for _ in ()).throw(RuntimeError("niente hardware nei test")))
    st = AppState()
    st.auto_update_checked = True  # niente controllo delle release dell'app
    st.settings.engine.models_dir = str(tmp_path / "models")
    return st


def wait_for(cond, timeout: float = 5.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


class FakeMonitor:
    def __init__(self, gate: threading.Event | None = None) -> None:
        self.calls = 0
        self.gate = gate

    def sample(self) -> SystemSample:
        self.calls += 1
        if self.gate is not None:
            self.gate.wait(5)
        return SystemSample(
            cpu_percent=42.0, cpu_temp_c=None, ram_used_mb=8192, ram_total_mb=32768,
            gpus=[GpuSample("GPU di prova", 70.0, 4096, 8192, 65.0, None)],
            process=ProcessSample(1234, 12.5, 2048), timestamp=time.time())


class FakeJob:
    context_size = 8192

    def __init__(self, **kw) -> None:
        self.book = SimpleNamespace(metadata=SimpleNamespace(title="Libro di prova"), path=Path("libro.epub"))
        self._stats = JobStats(done=30, total=120, words_done=900, recent_tokens_per_s=21.5, avg_tokens_per_s=19.0,
                               requests=10, failed_requests=1, retries=2, segments_per_min=6.0, eta_seconds=300,
                               active_seconds=125, doc_index=2, doc_count=9, current_doc="OEBPS/ch2.xhtml", **kw)

    def stats(self) -> JobStats:
        return self._stats


# ------------------------------------------------------------------ helper puri
def test_formatting_and_aggregation():
    assert page_monitor.fmt_num(None, "%") == "n/d"
    assert page_monitor.fmt_num(12.34, "°C", 1) == "12.3 °C"
    assert page_monitor.fmt_mem(None) == "n/d"
    assert page_monitor.percent_of(2, 8) == 25.0
    assert page_monitor.percent_of(None, 8) is None
    gpus = [GpuSample("a", 10, 1000, 4000, 50), GpuSample("b", 80, 3000, 4000, None)]
    assert page_monitor.aggregate_gpus(gpus) == (80, 50.0, 50)
    assert page_monitor.aggregate_gpus([GpuSample("x")]) == (None, None, None)


def test_sparkline_window_and_paint(qapp):
    sp = page_monitor.Sparkline("Prova", "%", max_value=100)
    sp.resize(200, 90)
    now = time.time()
    sp.add(5, now - 1000)  # oltre i 5 minuti: scartato al punto successivo
    sp.add(None, now - 10)  # dato non disponibile: nessun punto
    pix = QPixmap(sp.size())
    sp.render(pix)  # senza punti sufficienti
    sp.add(10, now - 20)
    sp.add(20, now)
    assert [v for _, v in sp.points()] == [10, 20]
    assert sp.last() == 20
    sp.render(pix)
    sp.clear()
    assert sp.last() is None


# ------------------------------------------------------------------ pagina Monitor
def test_monitor_samples_only_when_needed_and_never_overlaps(state, qapp):
    gate = threading.Event()
    fake = FakeMonitor(gate)
    page = page_monitor.MonitorPage(state, fake)
    page.tick()  # pagina non visibile e nessun job: nessun campionamento
    assert fake.calls == 0
    state.current_job = FakeJob()  # con una traduzione in corso si campiona anche a pagina nascosta
    page.tick()
    page.tick()  # il primo non è finito: niente sovrapposizione
    assert wait_for(lambda: fake.calls == 1)
    assert fake.calls == 1
    gate.set()
    assert wait_for(lambda: page.charts["cpu"].last() == 42.0)
    assert page.charts["tps"].last() == 21.5
    assert page.charts["gpu"].last() == 70.0 and page.charts["vram"].last() == 50.0
    assert page.charts["cpu_temp"].last() is None  # temperatura CPU non disponibile: nessun punto
    assert page.s_tiles["cpu_temp"].value.text() == "n/d"
    assert "PID 1234" in page.e_tiles["process"].value.text()
    page.tick()
    assert wait_for(lambda: fake.calls == 2)
    page.shutdown()
    page.tick()
    time.sleep(0.05)
    QApplication.processEvents()
    assert fake.calls == 2  # chiusa: non si campiona più


def test_monitor_job_panel(state, qapp):
    page = page_monitor.MonitorPage(state, FakeMonitor())
    page.shutdown()
    page.refresh_job()
    assert page.job_idle.isHidden() is False and page.job_grid.isHidden() is True
    assert "Nessuna traduzione" in page.job_idle.text()
    state.benchmarks.put_benchmark(state.bench_key(), 15.0, 300.0, 8192, "llama-server")
    page.refresh_job()
    assert "15.0" in page.job_idle.text()
    state.set_current_job(FakeJob())  # job_changed aggiorna il pannello
    assert page.job_grid.isHidden() is False
    assert page.job_title.text() == "Libro di prova"
    assert "30 / 120" in page.tiles["progress"].value.text()
    assert page.tiles["eta"].value.text() != "—"
    assert page.job_state.text() == "In esecuzione"
    state.current_job = FakeJob(paused=True)
    page.refresh_job()
    assert page.job_state.text() == "In pausa"
    state.current_job = FakeJob(suspended=True)
    page.refresh_job()
    assert page.job_state.text() == "Sospesa"
    state.set_current_job(None)
    assert page.job_grid.isHidden() is True


def test_monitor_windows_temperature_hint(state, qapp, monkeypatch):
    page = page_monitor.MonitorPage(state, FakeMonitor())
    page.shutdown()
    sample = SystemSample(cpu_percent=1, cpu_temp_c=None)
    monkeypatch.setattr(page_monitor, "is_windows", lambda: True)
    for _ in range(page_monitor.TEMP_HINT_AFTER - 1):  # la prima ricerca è ancora in corso: niente avviso
        page.apply_sample(sample)
    assert page.temp_hint.isHidden() is True
    page.apply_sample(sample)
    assert page.temp_hint.isHidden() is False
    assert page.gpu_box.count() == 1  # «GPU: n/d»
    monkeypatch.setattr(page_monitor, "is_windows", lambda: False)
    page.apply_sample(sample)
    assert page.temp_hint.isHidden() is True
    # una temperatura arriva: il conteggio riparte
    monkeypatch.setattr(page_monitor, "is_windows", lambda: True)
    page.apply_sample(SystemSample(cpu_percent=1, cpu_temp_c=50.0))
    page.apply_sample(sample)
    assert page.temp_hint.isHidden() is True


def test_monitor_hide_cpu_temperature(state, qapp, monkeypatch):
    from app.gui.page_settings import SettingsPage

    monkeypatch.setattr(page_monitor, "is_windows", lambda: True)
    mon = FakeMonitor()
    page = page_monitor.MonitorPage(state, mon)
    page.shutdown()
    settings_page = SettingsPage(state)
    for _ in range(page_monitor.TEMP_HINT_AFTER):
        page.apply_sample(SystemSample(cpu_percent=1, cpu_temp_c=None))
    assert not page.temp_hint.isHidden()
    page.hide_cpu_temp()  # pulsante «Non mostrare la temperatura della CPU»
    assert state.settings.show_cpu_temp is False and mon.cpu_temp_enabled is False
    assert page.temp_hint.isHidden() and page.s_tiles["cpu_temp"].isHidden() and page.charts["cpu_temp"].isHidden()
    assert not settings_page.cpu_temp.isChecked()  # Impostazioni allineate
    page.apply_sample(SystemSample(cpu_percent=1, cpu_temp_c=None))
    assert page.temp_hint.isHidden()
    # il grafico della temperatura GPU prende il posto lasciato libero
    idx = page.charts_grid.indexOf(page.charts["gpu_temp"])
    assert page.charts_grid.getItemPosition(idx)[:2] == (1, 1)
    settings_page.cpu_temp.setChecked(True)  # riattivata dalle Impostazioni
    assert state.settings.show_cpu_temp and mon.cpu_temp_enabled and not page.s_tiles["cpu_temp"].isHidden()
    from app.settings import SettingsManager

    assert SettingsManager().load().show_cpu_temp is True


def test_system_monitor_skips_cpu_temperature_when_disabled(monkeypatch):
    from app.models import monitor as mon_mod

    m = mon_mod.SystemMonitor()
    calls: list[int] = []
    monkeypatch.setattr(m, "_cpu_temp", lambda: calls.append(1) or 40.0)
    m.cpu_temp_enabled = False
    assert m.sample().cpu_temp_c is None and calls == []
    m.cpu_temp_enabled = True
    if m._psutil is not None:
        assert m.sample().cpu_temp_c == 40.0 and calls == [1]


# ------------------------------------------------------------ aggiornamenti dei modelli
def make_model(state, name="m.gguf", folder="owner__repo") -> Path:
    d = state.models_dir / folder
    d.mkdir(parents=True, exist_ok=True)
    f = d / name
    f.write_bytes(b"GGUF" * 10)
    return f


def fake_update(path: Path, status: str, size: int = 5 * 2**30) -> ModelUpdate:
    return ModelUpdate(path, "owner/repo", status, remote_size=size, message=f"msg {status}")


def test_models_check_updates_table_and_settings(state, qapp, monkeypatch):
    path = make_model(state)
    other = make_model(state, "x.gguf", "altro")
    page = page_models.ModelsPage(state)
    seen = []
    page.attention_changed.connect(seen.append)
    monkeypatch.setattr(page_models, "check_model_updates", lambda models, hub, d, verify=False, cancel=None: [
        fake_update(path, UPDATE_AVAILABLE), ModelUpdate(other, "", NOT_FROM_HF, message="non HF")])
    assert page.check_models() is True
    assert page.check_models() is False  # una verifica alla volta
    assert wait_for(lambda: page._check_cancel is None)
    assert state.settings.last_model_check > 0
    assert seen[-1] == 1
    rows = {page.local_table.item(r, 0).toolTip(): r for r in range(page.local_table.rowCount())}
    r = rows[str(path)]
    assert "disponibile" in page.local_table.item(r, 3).text()
    assert "msg" in page.local_table.item(r, 3).toolTip()
    assert page.local_table.item(rows[str(other)], 3).toolTip() == "non HF"
    assert page.update_banner.isHidden() is False
    assert page.cache.attention() == 1


def test_models_check_all_unknown_does_not_update_timestamp(state, qapp, monkeypatch):
    path = make_model(state)
    page = page_models.ModelsPage(state)
    monkeypatch.setattr(page_models, "check_model_updates",
                        lambda models, hub, d, verify=False, cancel=None: [fake_update(path, UNKNOWN)])
    page.check_models(silent=True)
    assert wait_for(lambda: page._check_cancel is None)
    assert state.settings.last_model_check == 0.0
    assert page.banner.isHidden()  # controllo silenzioso


def test_models_hash_check_reports_progress_and_can_be_cancelled(state, qapp, monkeypatch):
    make_model(state, "a.gguf", "o__a")
    make_model(state, "b.gguf", "o__b")
    page = page_models.ModelsPage(state)
    calls = []

    def fake(models, hub, d, verify=False, cancel=None):
        calls.append((len(models), verify))
        page.cancel_check()  # annullamento dopo il primo modello
        if cancel.is_set() and len(calls) > 1:
            raise HubError("Controllo annullato")
        return [fake_update(models[0].path, UP_TO_DATE)]

    monkeypatch.setattr(page_models, "check_model_updates", fake)
    page.check_models(verify_hash=True)
    assert wait_for(lambda: page._check_cancel is None)
    assert calls[0] == (1, True)  # un modello per volta, con verifica dell'impronta
    assert state.settings.last_model_check == 0.0  # annullata: nessun aggiornamento della data
    assert "annullata" in page.banner.text.text().lower()


def test_update_model_flow(state, qapp, monkeypatch):
    path = make_model(state)
    state.settings.engine.provider = "builtin"
    state.settings.engine.model_path = str(path)
    page = page_models.ModelsPage(state)
    page.cache.models = {str(path): fake_update(path, UPDATE_AVAILABLE)}
    page.refresh_local()
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.StandardButton.Yes)
    stopped = []
    monkeypatch.setattr(state, "stop_engine", lambda timeout=None: stopped.append(timeout) or True)
    ran = []

    def fake_update_model(upd, hub, models_dir, progress=None, cancel=None):
        ran.append(upd)
        progress(5, 10, "metà")
        return path

    monkeypatch.setattr(page_models, "update_model", fake_update_model)

    state.translating = True  # bloccato durante una traduzione
    page.update_local_model(path)
    assert not ran and not asked
    state.translating = False

    page.update_local_model(path)
    assert "GB" in asked[0]  # la conferma riporta la dimensione del download
    assert stopped == [0]  # modello in uso: il motore viene fermato prima
    assert wait_for(lambda: bool(ran) and page._cancel is None)
    assert page.cache.models[str(path)].status == UP_TO_DATE
    assert page.cache.attention() == 0


def test_update_model_declined_does_nothing(state, qapp, monkeypatch):
    path = make_model(state)
    page = page_models.ModelsPage(state)
    page.cache.models = {str(path): fake_update(path, UPDATE_AVAILABLE)}
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    monkeypatch.setattr(page_models, "update_model", lambda *a, **k: pytest.fail("non deve scaricare"))
    page.update_local_model(path)
    assert page._cancel is None


# ------------------------------------------------------------ aggiornamenti del motore
def test_engine_check_success_and_failure(state, qapp, monkeypatch):
    page = page_models.ModelsPage(state)
    seen = []
    page.attention_changed.connect(seen.append)
    up = EngineUpdate("llama.cpp", "b100 (cpu)", "b200 (cpu)", True, "nuova build", "https://example.org")
    monkeypatch.setattr(page_models, "check_runtime_update", lambda hw: up)
    monkeypatch.setattr(page_models, "detect_hardware", lambda: object())
    assert page.check_engine(manual=True)
    assert page.check_engine() is False
    assert wait_for(lambda: not page._engine_checking)
    assert state.settings.last_engine_check > 0 and seen[-1] == 1
    assert page.cache.llama is up

    state.settings.last_engine_check = 0.0

    def boom(hw):
        raise RuntimeInstallError("GitHub irraggiungibile")

    monkeypatch.setattr(page_models, "check_runtime_update", boom)
    page.check_engine()  # automatico: errore solo nel log
    assert wait_for(lambda: not page._engine_checking)
    assert state.settings.last_engine_check == 0.0
    assert page.banner.isHidden() or "GitHub" not in page.banner.text.text()


def test_engine_check_includes_ollama_only_when_active(state, qapp, monkeypatch):
    page = page_models.ModelsPage(state)
    monkeypatch.setattr(page_models, "detect_hardware", lambda: object())
    monkeypatch.setattr(page_models, "check_runtime_update", lambda hw: EngineUpdate("llama.cpp", "", "", False))
    calls = []
    monkeypatch.setattr(page_models, "check_ollama_update",
                        lambda url: calls.append(url) or EngineUpdate("ollama", "0.1", "0.2", True, "Ollama nuovo", "https://ollama.com/download"))
    page.check_engine()
    assert wait_for(lambda: not page._engine_checking)
    assert not calls
    state.settings.engine.provider = "ollama"
    page.check_engine()
    assert wait_for(lambda: not page._engine_checking)
    assert calls and page.cache.ollama.available
    assert "ollama.com" in page.update_banner.text.text()


def test_auto_check_respects_settings_and_due(state, qapp, monkeypatch):
    page = page_models.ModelsPage(state)
    ran = []
    monkeypatch.setattr(page, "check_models", lambda *a, **k: ran.append("m"))
    monkeypatch.setattr(page, "check_engine", lambda *a, **k: ran.append("e"))
    state.settings.check_model_updates = False
    state.settings.check_engine_updates = False
    page.auto_check_updates()
    assert ran == []
    state.settings.check_model_updates = True
    state.settings.check_engine_updates = True
    state.settings.last_model_check = time.time()  # appena fatto: non dovuto
    page.auto_check_updates()
    assert ran == ["e"]
    state.settings.last_engine_check = time.time()
    page.auto_check_updates()
    assert ran == ["e"]


# ------------------------------------------------------------ Ollama (pagina Motore)
def test_engine_page_ollama_checks(state, qapp, monkeypatch):
    page = page_engine.EnginePage(state)
    state.settings.engine.ollama_model = "llama3"
    monkeypatch.setattr(page_engine, "ollama_model_update",
                        lambda url, model: ModelUpdate(Path(model), f"ollama/{model}", UPDATE_AVAILABLE, message="Versione più recente"))
    page.check_ollama_model()
    assert wait_for(lambda: page.ollama_model_btn.isEnabled())
    assert "ollama pull llama3" in page.ollama_info.text()
    monkeypatch.setattr(page_engine, "check_ollama_update",
                        lambda url: EngineUpdate("ollama", "0.1", "0.2", True, "Ollama nuovo", "https://ollama.com/download"))
    page.check_ollama_engine()
    assert wait_for(lambda: page.ollama_engine_btn.isEnabled())
    assert "https://ollama.com/download" in page.ollama_info.text()
    state.settings.engine.ollama_model = ""
    page.check_ollama_model()
    assert "modello" in page.ollama_info.text().lower()


# ------------------------------------------------------------ impostazioni e finestra
def test_settings_checkboxes(state, qapp):
    from app.gui.page_settings import SettingsPage

    page = SettingsPage(state)
    assert page.model_updates.isChecked() and page.engine_updates.isChecked()
    page.model_updates.setChecked(False)
    page.engine_updates.setChecked(False)
    assert state.settings.check_model_updates is False and state.settings.check_engine_updates is False
    assert "Nessuna verifica" in page.model_check_label.text()
    state.settings.last_model_check = time.time()
    state.settings_changed.emit()
    assert "Ultima verifica" in page.model_check_label.text()


def test_main_window_navigation_badge_and_close(state, qapp):
    from app.gui.main_window import NAV, MainWindow

    assert [k for k, _, _ in NAV].index("monitor") == [k for k, _, _ in NAV].index("engine") + 1
    win = MainWindow(state)
    try:
        for key in win.pages:
            win.go(key)
            QApplication.processEvents()
            assert win.current_page() == key
        models = win.pages["models"]
        models.cache.models = {"x": fake_update(Path("x"), UPDATE_AVAILABLE)}
        models._emit_attention()
        assert "●" in win.nav_buttons["models"].text()
        models.cache.models = {}
        models._emit_attention()
        assert "●" not in win.nav_buttons["models"].text()
        win.go("monitor")
        win.pages["monitor"].tick()
    finally:
        win.close()
    assert win.pages["monitor"]._closed is True
    assert not win._auto_timer.isActive()


# ------------------------------------------------------------------ 1.2.0 fix
def test_monitor_document_is_one_based(state, qapp):
    page = page_monitor.MonitorPage(state, FakeMonitor())
    page.shutdown()
    state.set_current_job(FakeJob())  # doc_index=2 (da 0), doc_count=9
    assert page.tiles["doc"].value.text().startswith("3/9")
    state.current_job = SimpleNamespace(book=FakeJob().book, stats=lambda: JobStats(doc_index=0, doc_count=4, current_doc="a/b.xhtml"))
    page.refresh_job()
    assert page.tiles["doc"].value.text().startswith("1/4")
    state.current_job = SimpleNamespace(book=FakeJob().book, stats=lambda: JobStats(doc_index=9, doc_count=4, current_doc="a/b.xhtml"))
    page.refresh_job()
    assert page.tiles["doc"].value.text().startswith("4/4")  # mai oltre il totale
    state.set_current_job(None)


def test_models_download_flags_open_work(state, qapp):
    page = page_models.ModelsPage(state)
    assert state.open_work() == []
    page._begin_download("Download di prova")
    assert state.open_work() == ["Download di prova"]
    page._end_download("fatto")
    assert state.open_work() == []
    page._begin_download("Installazione")
    page._download_error("boom")
    assert state.open_work() == []


def _translating_window(state, tmp_path, monkeypatch, delay: float = 0.05):
    from app.gui.main_window import MainWindow
    from app.tests.test_engine import make_epub
    from app.tests.test_gui_translate import SlowClient

    state.settings.engine.provider = "ollama"
    state.settings.engine.ollama_model = "fake"
    state.settings.translation.review_pass = False
    state.settings.translation.spell_check = False
    client = SlowClient(delay)
    state.get_client = lambda status=None, cancel=None: client  # type: ignore[method-assign]
    state.stop_engine = lambda timeout=None: True  # type: ignore[method-assign]
    win = MainWindow(state)
    page = win.pages["translate"]
    book = make_epub(tmp_path / "libro.epub", paragraphs=150)
    state.open_book(book)
    page.output.setText(str(tmp_path / "out.epub"))
    page.start()
    assert wait_for(lambda: page.job is not None and page.job.stats().done > 0, 15)
    return win, page


def test_close_during_translation_suspends_at_batch_end(state, qapp, tmp_path, monkeypatch):
    win, page = _translating_window(state, tmp_path, monkeypatch)
    monkeypatch.setattr(win, "_ask_close_choice", lambda: "suspend")
    win.close()
    assert win.isVisible() is False or win._close_wait is not None  # offscreen: la finestra non è mai stata mostrata
    assert win._close_wait is not None and page.job is not None and page.job.suspend_event.is_set()
    assert page._user_suspend == "close"
    assert wait_for(lambda: not state.translating and win._close_wait is None, 20)
    sess = state.session_store.load()
    assert sess is not None and sess.state == "suspended" and sess.reason == "close"
    assert not (tmp_path / "out.epub").exists()
    assert page._end_dialog is None
    win._stop_monitor()


def test_close_choice_cancel_keeps_translating(state, qapp, tmp_path, monkeypatch):
    win, page = _translating_window(state, tmp_path, monkeypatch, 0.02)
    monkeypatch.setattr(win, "_ask_close_choice", lambda: "cancel")
    win.close()
    assert win._close_wait is None and not page.job.suspend_event.is_set() and not page.job.cancel_event.is_set()
    page.job.cancel_event.set()
    assert wait_for(lambda: not state.translating, 20)
    win._stop_monitor()


def test_close_now_cancels(state, qapp, tmp_path, monkeypatch):
    win, page = _translating_window(state, tmp_path, monkeypatch, 0.02)
    monkeypatch.setattr(win, "_ask_close_choice", lambda: "now")
    win.close()
    assert wait_for(lambda: not state.translating, 20)
    sess = state.session_store.load()
    assert sess is not None and sess.state == "interrupted"  # comportamento di sempre: il lotto in corso è perso


def test_close_wait_can_be_forced_or_aborted(state, qapp, tmp_path, monkeypatch):
    win, page = _translating_window(state, tmp_path, monkeypatch, 0.3)
    monkeypatch.setattr(win, "_ask_close_choice", lambda: "suspend")
    win.close()
    assert win._close_wait is not None
    win._close_wait_abort()  # ripensamento: la traduzione prosegue
    assert win._close_wait is None and not page.job.suspend_event.is_set() and page._user_suspend == ""
    win.close()
    assert win._close_wait is not None
    win._close_wait_now()  # insiste: chiude subito, annullando
    assert wait_for(lambda: not state.translating, 20)
    assert win._close_wait is None
    sess = state.session_store.load()
    assert sess is not None and sess.state in ("interrupted", "suspended")
