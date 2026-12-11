"""1.2.0 — richieste dall'uso reale: sezioni contraibili in «Traduci», segno «tutto aggiornato» al posto dei
messaggi di versione, nuove fonti della temperatura CPU su Windows, conferma prima di perdere il contesto della storia."""

from __future__ import annotations

import time

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.gui import page_engine, page_models, page_monitor  # noqa: E402
from app.gui.state import AppState  # noqa: E402
from app.gui.widgets import Card, label  # noqa: E402
from app.models import monitor  # noqa: E402
from app.models.monitor import SystemSample  # noqa: E402
from app.models.runtime import EngineUpdate  # noqa: E402
from app.settings import SettingsManager, collapsed_sections  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def state(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("SHIORISHIFT_DATA", str(tmp_path))
    monkeypatch.setattr(page_models, "detect_hardware", lambda: (_ for _ in ()).throw(RuntimeError("niente hardware nei test")))
    st = AppState()
    st.auto_update_checked = True
    st.settings.engine.models_dir = str(tmp_path / "models")
    yield st
    st.memory.close()


def wait_for(cond, timeout: float = 5.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


# ------------------------------------------------------------ sezioni contraibili
def test_card_collapsible(qapp):
    card = Card("Titolo", "Sottotitolo", collapsible=True)
    body = card.add(label("contenuto"))
    seen: list[bool] = []
    card.collapsed_changed.connect(seen.append)
    assert not card.is_collapsed() and not body.isHidden()
    card.toggle()
    assert card.is_collapsed() and body.isVisibleTo(card) is False and seen == [True]
    card.toggle()
    assert not card.is_collapsed() and body.isVisibleTo(card) and seen == [True, False]
    card.set_collapsed(False)
    assert seen == [True, False]  # nessun segnale se lo stato non cambia
    plain = Card("Normale")
    plain.set_collapsed(True)
    assert plain.is_collapsed() is False  # una Card normale non si contrae


def test_translate_sections_collapse_and_are_remembered(state, qapp):
    from app.gui.page_translate import TranslatePage

    page = TranslatePage(state)
    sections = [c for c in page.findChildren(Card) if c.collapsible]
    assert len(sections) == 4  # opzioni, coda, sessione, avanzamento
    opts = next(c for c in page.findChildren(Card) if c.collapsible and c.isAncestorOf(page.src))
    opts.toggle()
    assert collapsed_sections(state.settings) == {"options"}
    assert "options" in SettingsManager().load().collapsed_sections  # salvato su disco
    page._session_timer.stop()
    again = TranslatePage(state)
    opts2 = next(c for c in again.findChildren(Card) if c.collapsible and c.isAncestorOf(again.src))
    assert opts2.is_collapsed()
    opts2.toggle()
    assert collapsed_sections(state.settings) == set()
    again._session_timer.stop()


# ------------------------------------------------------------ «tutto aggiornato»
def test_runtime_up_to_date_shows_only_a_mark(state, qapp, monkeypatch):
    monkeypatch.setattr(page_models, "installed_tag", lambda: "b100 (cuda)")
    page = page_models.ModelsPage(state)
    page.cache.llama = EngineUpdate("llama.cpp", "b100 (cuda)", "b100 (cuda)", False, "llama.cpp è aggiornato (b100 (cuda)).")
    page._show_engine_update()
    assert "Tutto aggiornato" in page.rt_update.text() and "llama.cpp" not in page.rt_update.text()
    assert page.rt_update.property("role") == "ok" and "b100" in page.rt_update.toolTip()
    page.cache.llama = EngineUpdate("llama.cpp", "b100 (cuda)", "b200 (cuda)", True, "È disponibile llama.cpp b200")
    page._show_engine_update()
    assert "b200" in page.rt_update.text() and page.rt_update.property("role") == "muted"


def test_manual_engine_check_up_to_date_banner(state, qapp, monkeypatch):
    page = page_models.ModelsPage(state)
    monkeypatch.setattr(page_models, "check_runtime_update",
                        lambda hw: EngineUpdate("llama.cpp", "b1 (cpu)", "b1 (cpu)", False, "llama.cpp è aggiornato (b1 (cpu))."))
    monkeypatch.setattr(page_models, "detect_hardware", lambda: object())
    assert page.check_engine(manual=True)
    assert wait_for(lambda: not page._engine_checking)
    assert "Tutto aggiornato" in page.banner.text.text() and "llama.cpp" not in page.banner.text.text()


def test_ollama_up_to_date_shows_only_a_mark(state, qapp, monkeypatch):
    page = page_engine.EnginePage(state)
    monkeypatch.setattr(page_engine, "check_ollama_update",
                        lambda url: EngineUpdate("ollama", "0.12.5", "0.12.5", False, "Ollama è aggiornato (0.12.5)."))
    page.check_ollama_engine()
    assert wait_for(lambda: page.ollama_engine_btn.isEnabled())
    assert "Tutto aggiornato" in page.ollama_info.text() and "0.12.5" in page.ollama_info.toolTip()


# ------------------------------------------------------------ temperatura CPU
def test_pick_wmi_temp_thermalzone_and_single_source():
    assert monitor.pick_wmi_temp("thermalzone|\\_TZ.CPUZ|48.05") == ("thermalzone", 48.05)
    # due fonti nell'output: vale solo la prima (priorità dello script)
    assert monitor.pick_wmi_temp("thermalzone|TZ0|40\nacpi|TZ1|90") == ("thermalzone", 40.0)


def test_pick_lhm_json():
    data = {"Text": "Sensor", "Children": [{"Text": "PC", "Children": [
        {"Text": "AMD Ryzen 7 5800X", "ImageURL": "images_icon/cpu.png", "Children": [
            {"Text": "Temperatures", "Children": [
                {"Text": "Core (Tctl/Tdie)", "Value": "61,3 °C", "Type": "Temperature", "SensorId": "/amdcpu/0/temperature/2"},
                {"Text": "CCD1 (Tdie)", "Value": "55,0 °C", "Type": "Temperature", "SensorId": "/amdcpu/0/temperature/3"},
            ]},
            {"Text": "Load", "Children": [{"Text": "CPU Total", "Value": "12,0 %", "Type": "Load"}]},
        ]},
        {"Text": "NVIDIA GeForce", "ImageURL": "images_icon/nvidia.png", "Children": [
            {"Text": "Temperatures", "Children": [{"Text": "GPU Core", "Value": "70,0 °C", "Type": "Temperature"}]},
        ]},
    ]}]}
    assert monitor.pick_lhm_json(data) == 61.3
    old = {"Text": "Sensor", "Children": [{"Text": "Intel Core i7", "ImageURL": "images_icon/cpu.png", "Children": [
        {"Text": "Temperatures", "Children": [{"Text": "CPU Core #1", "Value": "50.0 °C"}, {"Text": "CPU Core #2", "Value": "52.0 °C"}]},
    ]}]}
    assert monitor.pick_lhm_json(old) == 52.0  # versioni senza SensorId/Type: icona e nodo «Temperatures»
    assert monitor.pick_lhm_json({"Text": "Sensor", "Children": []}) is None
    assert monitor.pick_lhm_json("non json") is None


def _settle(probe) -> None:  # noqa: ANN001
    for _ in range(200):
        if not probe._busy:
            return
        time.sleep(0.01)


def test_windows_probe_prefers_lhm_web_and_retries_later(monkeypatch):
    calls: list[int] = []
    probe = monitor._WindowsTempProbe(lambda cmd, timeout: calls.append(1) or "", http_reader=lambda: 58.0)
    probe.value()
    _settle(probe)
    assert probe.value() == 58.0 and probe.source == "lhm-web" and calls == []  # niente PowerShell

    # nessuna fonte: si riprova dopo _WIN_TEMP_RETRY (es. LibreHardwareMonitor avviato più tardi)
    monkeypatch.setattr(monitor, "_WIN_TEMP_RETRY", 0.05)
    found = {"v": None}
    probe = monitor._WindowsTempProbe(lambda cmd, timeout: "", http_reader=lambda: found["v"])
    probe.value()
    _settle(probe)
    assert probe.value() is None and probe.source == ""
    found["v"] = 47.0
    time.sleep(0.1)
    probe.value()
    _settle(probe)
    assert probe.value() == 47.0


def test_monitor_shows_temperature_source(state, qapp, monkeypatch):
    from app.tests.test_gui_monitor import FakeMonitor

    page = page_monitor.MonitorPage(state, FakeMonitor())
    page.shutdown()
    page.apply_sample(SystemSample(cpu_percent=1, cpu_temp_c=45.0, cpu_temp_source="thermalzone"))
    assert page.s_tiles["cpu_temp"].value.text().startswith("45")
    assert "zona termica" in page.s_tiles["cpu_temp"].toolTip()
    page.apply_sample(SystemSample(cpu_percent=1, cpu_temp_c=None))
    assert page.s_tiles["cpu_temp"].toolTip() == ""


# ------------------------------------------------------------ contesto non salvato
def _context_window(state, tmp_path):  # noqa: ANN001
    from app.gui.main_window import MainWindow
    from app.tests.test_engine import make_epub

    win = MainWindow(state)
    state.open_book(make_epub(tmp_path / "libro.epub", paragraphs=5))
    win.go("context")
    return win, win.pages["context"]


def test_context_asks_before_leaving_tab(state, qapp, tmp_path, monkeypatch):
    win, ctx = _context_window(state, tmp_path)
    try:
        asked: list[int] = []
        answer = {"v": "cancel"}
        monkeypatch.setattr(ctx, "_ask_unsaved", lambda: asked.append(1) or answer["v"])
        win.go("translate")  # nessuna modifica: nessuna domanda
        assert asked == [] and win.current_page() == "translate"
        win.go("context")
        ctx.narrator.setText("Anis")
        assert ctx.is_dirty()
        win.go("glossary")  # Annulla: si resta sul contesto
        assert asked == [1] and win.current_page() == "context" and win.nav_buttons["context"].isChecked()
        answer["v"] = "save"
        win.go("glossary")
        assert win.current_page() == "glossary" and state.story is not None and state.story.narrator == "Anis"
        assert not ctx.is_dirty()
        win.go("context")
        ctx.narrator.setText("Euphyllia")
        answer["v"] = "discard"
        win.go("translate")
        assert win.current_page() == "translate" and ctx.narrator.text() == "Anis" and state.story.narrator == "Anis"
    finally:
        monkeypatch.setattr(ctx, "_ask_unsaved", lambda: "discard")
        win.close()


def test_context_analysis_result_counts_as_unsaved(state, qapp, tmp_path, monkeypatch):
    from app.engine.story_context import StoryContext

    win, ctx = _context_window(state, tmp_path)
    try:
        assert not ctx.is_dirty()
        state.story = StoryContext(title="x", summary="nuovo riassunto")  # come dopo «Analizza il libro»
        ctx.reload(keep_baseline=True)
        ctx._unsaved_result = True
        assert ctx.is_dirty()
    finally:
        monkeypatch.setattr(ctx, "_ask_unsaved", lambda: "discard")
        win.close()


def test_context_asks_on_close(state, qapp, tmp_path, monkeypatch):
    win, ctx = _context_window(state, tmp_path)
    ctx.style.setPlainText("tono leggero")
    monkeypatch.setattr(ctx, "_ask_unsaved", lambda: "cancel")
    win.close()
    assert ctx.is_dirty() and not win.pages["monitor"]._closed  # chiusura annullata
    monkeypatch.setattr(ctx, "_ask_unsaved", lambda: "save")
    win.close()
    assert win.pages["monitor"]._closed and state.story is not None and state.story.style_notes == "tono leggero"
