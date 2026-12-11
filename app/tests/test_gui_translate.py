"""Pagina Traduci: sessione persistente, limite di tempo, lettura parziale, azione finale (offscreen, senza modelli né rete)."""

from __future__ import annotations

from pathlib import Path
import threading
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QMainWindow, QMessageBox  # noqa: E402

from app.engine.preview import DocPreview, PreviewResult  # noqa: E402
from app.engine.translator import JobResult  # noqa: E402
from app.gui import page_translate  # noqa: E402
from app.gui.end_action import EndActionDialog, countdown_for  # noqa: E402
from app.gui.page_translate import TranslatePage  # noqa: E402
from app.gui.reader_dialog import ReaderDialog, match_docs, norm_href  # noqa: E402
from app.gui.state import AppState  # noqa: E402
from app.session import SessionState  # noqa: E402
from app.tests.fakes import FakeClient  # noqa: E402
from app.tests.test_engine import make_epub  # noqa: E402
from app.tests.test_reader import make_epub as make_multi_epub  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def wait_for(cond, timeout: float = 15.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


class SlowClient(FakeClient):
    """Contesto minimo (molti lotti) e una pausa a richiesta: serve a fermare il job a metà."""

    context_size = 2048

    def __init__(self, delay: float = 0.05, hook=None) -> None:  # noqa: ANN001
        super().__init__()
        self.delay = delay
        self.hook = hook

    def chat(self, messages, params, cancel=None, on_token=None):  # noqa: ANN001
        time.sleep(self.delay)
        if self.hook is not None:
            self.hook(self.calls)
        return super().chat(messages, params, cancel, on_token)


@pytest.fixture()
def env(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("SHIORISHIFT_DATA", str(tmp_path / "data"))
    state = AppState()
    state.auto_update_checked = True
    state.settings.engine.provider = "ollama"  # niente conferma del modello integrato
    state.settings.engine.ollama_model = "fake"
    state.settings.translation.review_pass = False
    state.settings.translation.spell_check = False
    win = QMainWindow()
    page = TranslatePage(state)
    win.setCentralWidget(page)
    clients: list[object] = []

    def use(client) -> None:  # noqa: ANN001
        clients.append(client)
        state.get_client = lambda status=None, cancel=None: client  # type: ignore[method-assign]

    use(SlowClient(0.0))
    stopped: list[float | None] = []
    state.stop_engine = lambda timeout=None: stopped.append(timeout) or True  # type: ignore[method-assign]
    book = make_epub(tmp_path / "libro.epub", paragraphs=150)
    yield SimpleNamespace(state=state, page=page, win=win, book=book, use=use, stopped=stopped, tmp=tmp_path)
    page._session_timer.stop()
    wait_for(lambda: not state.translating, 5)
    state.memory.close()


def open_and_start(env, out: Path | None = None) -> None:
    env.state.open_book(env.book)
    env.page.output.setText(str(out or env.tmp / "out.epub"))
    env.page.start()


def finished(env) -> bool:
    return not env.state.translating and env.page.job is None


# ------------------------------------------------------------------ sessione
def test_session_saved_then_cleared_on_completion(env):
    import json

    seen: list[str] = []
    env.use(SlowClient(0.05, hook=lambda n: seen.append(json.loads(env.state.session_store.path.read_text("utf-8"))["state"])))
    open_and_start(env)
    assert wait_for(lambda: finished(env))
    assert seen and set(seen) == {"running"}  # sul disco, durante il lavoro, c'è «running» (load() lo restituisce come interrotto)
    assert env.state.session_store.load() is None
    assert (env.tmp / "out.epub").exists()
    assert env.state.current_job is None


def test_job_published_to_state_and_released(env):
    env.use(SlowClient(0.05))
    open_and_start(env)
    assert wait_for(lambda: env.state.current_job is not None)
    assert env.state.current_job is env.page.job
    assert wait_for(lambda: finished(env))
    assert env.state.current_job is None


def test_manual_stop_saves_interrupted_session_and_queue(env):
    other = make_epub(env.tmp / "altro.epub", paragraphs=3)
    env.page.queue = [other]
    env.use(SlowClient(0.1))
    open_and_start(env)
    assert wait_for(lambda: env.page.job is not None and env.page.job.stats().done > 0)
    env.page.job.cancel_event.set()
    assert wait_for(lambda: finished(env))
    sess = env.state.session_store.load()
    assert sess is not None and sess.state == "interrupted"
    assert sess.reason == "manual"
    assert sess.queue == [str(other)]
    assert sess.output == str(env.tmp / "out.epub")


def test_error_saves_interrupted_with_reason(env):
    env.page._failed("server irraggiungibile\nsecondo rigo")
    env.state.open_book(env.book)
    env.page._failed("server irraggiungibile\nsecondo rigo")
    sess = env.state.session_store.load()
    assert sess is not None and sess.state == "interrupted" and sess.reason == "error: server irraggiungibile"
    env.page._failed("")  # messaggio vuoto: nessuna eccezione


def test_resume_banner_on_open_and_discard(env):
    env.state.session_store.save(SessionState(book=str(env.book), output=str(env.tmp / "o.epub"), queue=["/x/a.epub", "/x/b.epub"],
                                              state="running", active_seconds=50))
    page = TranslatePage(env.state)  # una nuova pagina = riapertura del programma
    assert wait_for(lambda: not page.resume_banner.isHidden())
    text = page.resume_banner.text.text()
    assert "libro.epub" in text and "+2 in coda" in text
    assert wait_for(lambda: "tradotti 0/" in page.resume_banner.text.text())
    page.discard_session()
    assert page.resume_banner.isHidden() and env.state.session_store.load() is None


def test_no_banner_without_session_or_book(env):
    page = TranslatePage(env.state)
    QApplication.processEvents()
    assert page.resume_banner.isHidden()
    env.state.session_store.save(SessionState(book=str(env.tmp / "sparito.epub"), state="interrupted"))
    page = TranslatePage(env.state)
    QApplication.processEvents()
    assert page.resume_banner.isHidden()


def test_resume_restores_book_queue_output_and_time(env, monkeypatch):
    other = make_epub(env.tmp / "altro.epub", paragraphs=3)
    env.state.settings.session_limit_minutes = 60
    env.state.session_store.save(SessionState(
        book=str(env.book), output=str(env.tmp / "dest.epub"), queue=[str(other), str(env.tmp / "mancante.epub")],
        state="interrupted", reason="manual", active_seconds=120.0, model_id=env.state.model_id(),
        target_language=env.page.tgt.currentData()))
    started: list[float] = []
    monkeypatch.setattr(env.page, "start", lambda: started.append(env.page._pending_base))
    env.page.resume_session()
    assert started == [120.0]  # il tempo già usato passa al start(); poi si azzera
    assert env.page._pending_base == 0.0
    assert env.state.book is not None and env.state.book.path == env.book
    assert env.page.output.text() == str(env.tmp / "dest.epub")
    assert env.page.queue == [other]  # il libro sparito è saltato


def test_resume_after_suspension_starts_a_fresh_period(env, monkeypatch):
    env.state.settings.session_limit_minutes = 1
    env.state.session_store.save(SessionState(book=str(env.book), state="suspended", reason="limit", active_seconds=61.0))
    seen: list[float] = []
    monkeypatch.setattr(env.page, "start", lambda: seen.append(env.page._pending_base))
    env.page.resume_session()
    assert seen == [0.0]


def test_resume_asks_confirmation_when_model_or_language_differ(env, monkeypatch):
    env.state.session_store.save(SessionState(book=str(env.book), state="interrupted", model_id="ollama:altro-modello",
                                              target_language="fr"))
    asked: list[str] = []
    answers = [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]

    def fake_question(parent, title, text, *args, **kwargs):  # noqa: ANN001, ANN202
        asked.append(text)
        return answers.pop(0)

    monkeypatch.setattr(QMessageBox, "question", staticmethod(fake_question))
    started: list[int] = []
    monkeypatch.setattr(env.page, "start", lambda: started.append(1))
    env.page.resume_session()
    assert started == [] and "altro-modello" in asked[0] and "ritradotti" in asked[0]
    env.page.resume_session()
    assert started == [1]


# ------------------------------------------------------------- limite di tempo
def test_limit_option_widgets_persist(env):
    page, st = env.page, env.state.settings
    page.limit_hours.setValue(2)
    page.limit_minutes.setValue(30)
    page.unload_box.setChecked(False)
    page.end_combo.setCurrentIndex(page.end_combo.findData("sleep"))
    page.end_on_limit.setChecked(True)
    assert (st.session_limit_minutes, st.unload_on_limit, st.end_action, st.end_action_on_limit) == (150, False, "sleep", True)
    saved = env.state.settings_manager.load()
    assert saved.session_limit_minutes == 150 and saved.end_action == "sleep"
    page.load_session_options()
    assert page.limit_hours.value() == 2 and page.limit_minutes.value() == 30
    page.end_combo.setCurrentIndex(page.end_combo.findData("none"))
    assert not page.end_on_limit.isEnabled()


def test_tick_requests_suspend_once_and_counts_previous_books(env):
    page = env.page
    env.state.settings.session_limit_minutes = 1
    calls: list[int] = []
    job = SimpleNamespace(active_seconds=10.0, request_suspend=lambda: calls.append(1), cancel_event=threading.Event(),
                          pause_event=threading.Event(), suspend_event=threading.Event())
    page.job = job
    page._session_base = 45.0  # libri precedenti della stessa coda
    page._tick()
    assert calls == [] and "Tempo residuo" in page.session_status.text()
    job.active_seconds = 15.0  # 45 + 15 = 60 s: limite raggiunto
    page._tick()
    page._tick()
    assert calls == [1] and page._limit_requested
    page.job = None


def test_tick_without_limit_never_suspends(env):
    env.state.settings.session_limit_minutes = 0
    calls: list[int] = []
    env.page.job = SimpleNamespace(active_seconds=10**6, request_suspend=lambda: calls.append(1), cancel_event=threading.Event(),
                                   pause_event=threading.Event(), suspend_event=threading.Event())
    env.page._tick()
    assert calls == [] and "Nessun limite" in env.page.session_status.text()
    env.page.job = None


def test_limit_suspends_between_batches_and_resume_finishes(env):
    env.state.settings.session_limit_minutes = 1
    env.state.settings.unload_on_limit = True
    env.page._limit_seconds = lambda: 0.3  # type: ignore[method-assign]
    other = make_epub(env.tmp / "altro.epub", paragraphs=3)
    env.page.queue = [other]
    client = SlowClient(0.15)
    env.use(client)
    open_and_start(env)
    assert wait_for(lambda: finished(env), 30)
    sess = env.state.session_store.load()
    assert sess is not None and sess.state == "suspended" and sess.reason == "limit"
    assert sess.queue == [str(other)] and sess.active_seconds >= 0.3
    assert not (env.tmp / "out.epub").exists()  # sospeso: nessun file finale, la coda non prosegue
    assert not env.page.resume_banner.isHidden() and "limite di tempo" in env.page.resume_banner.text.text()
    assert wait_for(lambda: env.stopped)  # motore spento in background, con timeout (la GUI non si blocca)
    assert env.stopped[0] is not None
    assert env.state.current_job is None and not env.state.translating
    calls_before = client.calls
    # ripresa: periodo nuovo (limite alto), il lavoro già in memoria non si rifà
    env.page._limit_seconds = lambda: 0.0  # type: ignore[method-assign]
    env.page.resume_session()
    assert wait_for(lambda: env.page.job is not None or finished(env))
    assert wait_for(lambda: finished(env) and (env.tmp / "out.epub").exists(), 30)
    assert client.calls > calls_before
    assert env.page.queue == [other] or env.page.queue == []


def test_job_completing_despite_limit_request_does_not_start_next_book(env, monkeypatch):
    page = env.page
    other = make_epub(env.tmp / "altro.epub", paragraphs=3)
    env.state.open_book(env.book)
    page.queue = [other]
    page._queue_active = True
    page._limit_requested = True
    page._current_out = env.tmp / "out.epub"
    started: list[int] = []
    monkeypatch.setattr(page, "_next_in_queue", lambda: started.append(1))
    page.state.translating = True
    page._finished(JobResult(env.tmp / "out.epub", True, [], 10, 0, 1.0))
    QApplication.processEvents()
    time.sleep(0.9)
    QApplication.processEvents()
    assert started == []
    sess = env.state.session_store.load()
    assert sess is not None and sess.state == "suspended" and sess.book == str(other) and sess.queue == []
    assert not page._queue_active


def test_new_manual_start_resets_the_session_time(env, monkeypatch):
    env.page._session_base = 999.0
    env.page._pending_base = 0.0
    env.state.open_book(env.book)
    env.page.output.setText(str(env.tmp / "out.epub"))
    env.use(SlowClient(0.0))
    env.page.start()
    assert env.page._session_base == 0.0
    assert wait_for(lambda: finished(env))


# ------------------------------------------------------------ azione al termine
def test_end_dialog_countdown_and_cancel(qapp):
    assert countdown_for("close") == 10 and countdown_for("shutdown") == 60 and countdown_for("sleep") == 60
    dlg = EndActionDialog("shutdown")
    assert dlg.remaining == 60
    for _ in range(59):
        dlg.tick()
    assert dlg.result() == 0 and "1 s" in dlg.message.text()
    dlg.tick()
    assert dlg.result() == 1
    dlg2 = EndActionDialog("close")
    dlg2.cancel_btn.click()
    assert dlg2.result() == 0


def run_end_action(env, action: str, perform_ok: bool = True):
    performed: list[str] = []
    env.page._perform = lambda a: performed.append(a) or perform_ok
    env.state.settings.end_action = action
    env.page.load_session_options()
    return performed


def test_end_action_runs_after_last_book_then_resets_shutdown(env):
    performed = run_end_action(env, "shutdown")
    open_and_start(env)
    assert wait_for(lambda: env.page._end_dialog is not None)
    assert performed == []  # prima il conto alla rovescia
    env.page._end_dialog.accept()
    assert wait_for(lambda: performed == ["shutdown"])
    assert env.stopped  # motore fermato prima dell'azione
    assert env.state.settings.end_action == "none"
    assert env.state.settings_manager.load().end_action == "none"  # salvato
    assert env.page.end_combo.currentData() == "none"
    assert "reimpostata" in env.page.end_combo.toolTip()


def test_end_action_cancel_does_nothing(env):
    performed = run_end_action(env, "sleep")
    open_and_start(env)
    assert wait_for(lambda: env.page._end_dialog is not None)
    env.page._end_dialog.reject()
    QApplication.processEvents()
    # annullato: non si esegue nulla e «Spegni/Sospendi» non restano memorizzati
    assert performed == [] and env.state.settings.end_action == "none"
    assert env.state.settings_manager.load().end_action == "none"
    assert env.page.end_combo.currentData() == "none"
    assert not env.page.banner.isHidden() and "annullata" in env.page.banner.text.text()


def test_end_action_failure_restores_choice_and_warns(env, monkeypatch):
    warned: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: warned.append(a[2])))
    performed = run_end_action(env, "sleep", perform_ok=False)
    open_and_start(env)
    assert wait_for(lambda: env.page._end_dialog is not None)
    env.page._end_dialog.accept()
    assert wait_for(lambda: warned)
    assert performed == ["sleep"] and env.state.settings.end_action == "sleep"


def test_end_action_close_closes_the_window(env):
    closed: list[int] = []
    env.win.close = lambda: closed.append(1)  # type: ignore[method-assign]
    performed = run_end_action(env, "close")
    open_and_start(env)
    assert wait_for(lambda: env.page._end_dialog is not None)
    env.page._end_dialog.accept()
    assert wait_for(lambda: closed == [1])
    assert performed == [] and env.state.settings.end_action == "close"


def test_end_action_not_run_after_manual_stop_or_error(env):
    performed = run_end_action(env, "shutdown")
    env.use(SlowClient(0.1))
    open_and_start(env)
    assert wait_for(lambda: env.page.job is not None and env.page.job.stats().done > 0)
    env.page.job.cancel_event.set()
    assert wait_for(lambda: finished(env))
    env.state.open_book(env.book)
    env.page._failed("boom")
    QApplication.processEvents()
    assert env.page._end_dialog is None and performed == []


def test_end_action_on_limit_only_when_requested(env):
    run_end_action(env, "shutdown")
    env.state.open_book(env.book)
    sess = SessionState(book=str(env.book), state="suspended")
    env.state.settings.end_action_on_limit = False
    env.page._finish_suspension(sess, 5, 10)
    assert env.page._end_dialog is None
    env.state.settings.end_action_on_limit = True
    env.page._finish_suspension(sess, 5, 10)
    assert env.page._end_dialog is not None
    env.page._end_dialog.reject()


# ------------------------------------------------------------- lettura parziale
def test_reader_matches_hrefs_and_shows_counts(qapp, tmp_path):
    epub = make_multi_epub(tmp_path / "p.epub", {"a.xhtml": "<html xmlns='http://www.w3.org/1999/xhtml'><body><h1>Uno</h1><p>ciao</p></body></html>",
                                                  "b.xhtml": "<html xmlns='http://www.w3.org/1999/xhtml'><body><h1>Due</h1><p>hello</p></body></html>"},
                           ["a.xhtml", "b.xhtml"])
    from app.epub.reader import EpubReader

    chapters = EpubReader(epub).chapters()
    # href «sporchi» (percent-encoding, ./, frammenti) e uno solo per nome del file
    docs = [DocPreview("OEBPS/./a.xhtml#x", 3, 3), DocPreview("altra/cartella/b.xhtml", 0, 5)]
    counts = match_docs(chapters, docs)
    assert counts[chapters[0].href] == (3, 3) and counts[chapters[1].href] == (0, 5)
    assert norm_href("OEBPS/Text%20x/../a.xhtml#f") == "OEBPS/a.xhtml"
    dlg = ReaderDialog()
    dlg.set_preview(PreviewResult(epub, 3, 8, [DocPreview(chapters[0].href, 3, 3), DocPreview(chapters[1].href, 0, 5)]), "Libro")
    assert dlg.chapters.count() == 2
    assert dlg.chapters.item(0).text().endswith("3/3") and dlg.chapters.item(1).text().endswith("0/5")
    assert wait_for(lambda: "ciao" in dlg.view.toPlainText())
    assert "originale" in dlg.notice.text()
    dlg.step(1)
    assert wait_for(lambda: "hello" in dlg.view.toPlainText())
    assert "non ancora tradotto" in dlg.chapter_info.text()
    # aggiornamento: resta sul capitolo corrente
    dlg.set_preview(PreviewResult(epub, 4, 8, [DocPreview(chapters[0].href, 3, 3), DocPreview(chapters[1].href, 1, 5)]), "Libro")
    assert dlg.current_href() == chapters[1].href
    assert not dlg.next_btn.isEnabled() and dlg.prev_btn.isEnabled()
    size = dlg.view.font().pointSize()
    dlg.zoom(2)
    assert dlg.view.font().pointSize() == size + 2
    dlg.zoom(-50)
    assert dlg.view.font().pointSize() == 8 and not dlg.smaller_btn.isEnabled()


def test_reader_unreadable_preview_does_not_raise(qapp, tmp_path):
    bad = tmp_path / "x.epub"
    bad.write_bytes(b"non e' un epub")
    dlg = ReaderDialog()
    dlg.set_preview(PreviewResult(bad, 0, 0, []))
    assert "Impossibile" in dlg.view.toPlainText()


def test_read_partial_during_translation_single_instance(env):
    env.use(SlowClient(0.1))
    assert not env.page.read_btn.isEnabled()
    open_and_start(env)
    assert env.page.read_btn.isEnabled()  # attivo anche durante la traduzione
    assert wait_for(lambda: env.page.job is not None and env.page.job.stats().done > 0)
    env.page.read_partial()
    assert env.page._preview_busy
    env.page.read_partial()  # mai due in parallelo: ignorata
    assert wait_for(lambda: env.page._reader is not None and not env.page._preview_busy)
    reader = env.page._reader
    assert reader.isVisible() and reader.chapters.count() == 1
    assert (env.tmp / "out_anteprima.epub").exists()
    assert wait_for(lambda: "it_" in reader.view.toPlainText() or "Paragraph" in reader.view.toPlainText())
    reader.refresh_btn.click()  # «Aggiorna»: stessa istanza
    assert wait_for(lambda: not env.page._preview_busy and env.page._reader is reader)
    reader.close()
    env.page.job.cancel_event.set()
    assert wait_for(lambda: finished(env))


def test_read_partial_after_stop_uses_memory(env):
    env.use(SlowClient(0.05))
    open_and_start(env)
    assert wait_for(lambda: env.page.job is not None and env.page.job.stats().done > 0)
    env.page.job.cancel_event.set()
    assert wait_for(lambda: finished(env))
    env.page.read_partial()
    assert wait_for(lambda: env.page._reader is not None and not env.page._preview_busy)
    assert env.page._reader._result.translated > 0
    assert wait_for(lambda: "it_" in env.page._reader.view.toPlainText())
    env.page._reader.close()


def test_read_partial_failure_reports_in_banner(env, monkeypatch):
    import app.engine.preview as preview

    def boom(*a, **k):  # noqa: ANN002, ANN003
        raise OSError("file in uso")

    monkeypatch.setattr(preview, "build_partial_preview", boom)
    env.state.open_book(env.book)
    env.page.read_partial()
    assert wait_for(lambda: not env.page._preview_busy)
    assert "file in uso" in env.page.banner.text.text()
    assert env.page.read_btn.isEnabled()


def test_page_module_has_no_import_time_translation():
    assert page_translate.SESSION_SAVE_INTERVAL > 0


def test_pause_is_saved_in_the_session(env):
    import json

    env.use(SlowClient(0.1))
    open_and_start(env)
    assert wait_for(lambda: env.page.job is not None and env.page.job.stats().done > 0)
    env.page.toggle_pause()
    assert json.loads(env.state.session_store.path.read_text("utf-8"))["state"] == "paused"
    env.page.toggle_pause()
    assert json.loads(env.state.session_store.path.read_text("utf-8"))["state"] == "running"
    env.page.job.cancel_event.set()
    assert wait_for(lambda: finished(env))


def test_queue_of_two_books_completes_and_clears_session(env):
    other = make_epub(env.tmp / "altro.epub", paragraphs=3)
    env.page.queue = [other]
    env.use(SlowClient(0.0))
    open_and_start(env)
    assert wait_for(lambda: (env.tmp / "altro_it.epub").exists() or any(env.tmp.glob("altro*.epub")) and finished(env), 30)
    assert wait_for(lambda: finished(env) and not env.page.queue, 30)
    assert env.state.session_store.load() is None


# ------------------------------------------------ 1.2.0 fix: spegnimento mai persistente
def test_shutdown_and_sleep_reset_at_startup_but_close_survives(qapp, tmp_path, monkeypatch):
    from app.settings import SettingsManager

    monkeypatch.setenv("SHIORISHIFT_DATA", str(tmp_path / "data"))
    for action, expected in (("shutdown", "none"), ("sleep", "none"), ("close", "close"), ("none", "none")):
        mgr = SettingsManager()
        st = mgr.load()
        st.end_action = action
        mgr.save(st)
        state = AppState()
        assert state.settings.end_action == expected
        assert SettingsManager().load().end_action == expected  # anche su disco
        assert state.end_action_reset == (action if expected == "none" and action != "none" else "")
        state.memory.close()
    mgr = SettingsManager()
    st = mgr.load()
    st.end_action = "shutdown"
    mgr.save(st)
    state = AppState()
    page = TranslatePage(state)
    assert page.end_combo.currentData() == "none" and "reimpostata" in page.end_combo.toolTip()
    state.memory.close()


def test_end_warning_visible_while_translating_with_shutdown(env):
    run_end_action(env, "shutdown")
    env.use(SlowClient(0.05))
    assert env.page.end_warning.isHidden()
    open_and_start(env)
    assert not env.page.end_warning.isHidden() and "spento" in env.page.end_warning.text()
    env.page.end_combo.setCurrentIndex(env.page.end_combo.findData("sleep"))  # cambio durante il lavoro
    assert "sospeso" in env.page.end_warning.text()
    env.page.end_combo.setCurrentIndex(env.page.end_combo.findData("none"))
    assert env.page.end_warning.isHidden()
    env.page.end_combo.setCurrentIndex(env.page.end_combo.findData("shutdown"))
    assert not env.page.end_warning.isHidden()
    assert wait_for(lambda: env.page._end_dialog is not None)
    assert env.page.end_warning.isHidden()  # finita: resta solo il conto alla rovescia
    env.page._end_dialog.reject()


def test_end_warning_hidden_for_other_actions(env):
    run_end_action(env, "close")
    env.use(SlowClient(0.05))
    open_and_start(env)
    assert env.page.end_warning.isHidden()
    assert wait_for(lambda: env.page.job is not None and env.page.job.stats().done > 0)
    env.page.job.cancel_event.set()
    assert wait_for(lambda: finished(env))


# ------------------------------------------------ 1.2.0 fix: spegnimento del motore dopo il limite
def test_unloading_after_limit_blocks_start_and_resume_until_done(env):
    env.state.settings.unload_on_limit = True
    gate = threading.Event()
    stopped: list[int] = []
    env.state.stop_engine = lambda timeout=None: (gate.wait(10), stopped.append(1), True)[2]  # type: ignore[method-assign]
    env.state.open_book(env.book)
    sess = SessionState(book=str(env.book), state="suspended", reason="limit")
    env.page._finish_suspension(sess, 5, 10)
    assert env.page._engine_unloading
    assert not env.page.start_btn.isEnabled()
    resume = env.page._resume_btn
    assert resume is not None and not resume.isEnabled()
    env.page.start()  # anche per chiamata diretta: niente job mentre il motore si spegne
    env.page.resume_session()
    assert env.page.job is None and not env.state.translating and env.page._cancel is None
    gate.set()
    assert wait_for(lambda: not env.page._engine_unloading)
    assert stopped == [1] and env.page.start_btn.isEnabled() and env.page._resume_btn.isEnabled()  # il banner può essere stato ricreato


def test_unloading_failure_reenables_start(env):
    env.state.settings.unload_on_limit = True

    def boom(timeout=None):  # noqa: ANN001, ANN202
        raise RuntimeError("niente")

    env.state.stop_engine = boom  # type: ignore[method-assign]
    env.state.open_book(env.book)
    env.page._finish_suspension(SessionState(book=str(env.book), state="suspended", reason="limit"), 1, 2)
    assert wait_for(lambda: not env.page._engine_unloading)
    assert env.page.start_btn.isEnabled()


# ------------------------------------------------ 1.2.0 fix: anteprima
def test_preview_deleted_on_success_and_reader_moves_to_final(env):
    from app.engine.preview import preview_path_for

    out = env.tmp / "out.epub"
    env.state.open_book(env.book)
    prev = preview_path_for(out)
    prev.write_bytes(env.book.read_bytes())
    env.page._reader = ReaderDialog()
    env.page._reader.set_preview(PreviewResult(prev, 1, 2, []), "x")
    open_and_start(env, out)
    assert wait_for(lambda: finished(env))
    assert out.exists() and not prev.exists()
    assert env.page._reader._result.path == out  # il lettore non punta più al file eliminato


def test_preview_kept_when_job_not_completed(env):
    from app.engine.preview import preview_path_for

    out = env.tmp / "out.epub"
    prev = preview_path_for(out)
    prev.write_bytes(b"x")
    env.use(SlowClient(0.1))
    open_and_start(env, out)
    assert wait_for(lambda: env.page.job is not None and env.page.job.stats().done > 0)
    env.page.job.cancel_event.set()
    assert wait_for(lambda: finished(env))
    assert prev.exists()


def test_preview_built_while_finishing_is_discarded_after(env, monkeypatch):
    from app.engine.preview import preview_path_for

    out = env.tmp / "out.epub"
    prev = preview_path_for(out)
    prev.write_bytes(b"x")
    env.state.open_book(env.book)
    env.page._preview_busy = True
    env.page._finished(JobResult(out, True, [], 10, 0, 1.0))
    assert prev.exists() and env.page._preview_cleanup == prev  # in costruzione: si elimina quando finisce
    env.page._preview_ready(PreviewResult(prev, 10, 10, []), "t")
    assert not prev.exists() and env.page._reader is None and env.page._preview_cleanup is None


def test_preview_locked_file_gives_clear_message(env):
    env.page._preview_failed("[WinError 32] Il file è utilizzato da un altro processo: 'x_anteprima.epub'")
    text = env.page.banner.text.text()
    assert "altra applicazione" in text and "Chiudi" in text
    env.page._preview_failed("errore qualsiasi")
    assert "altra applicazione" not in env.page.banner.text.text()


# ------------------------------------------------ 1.2.0 fix: ferma a fine lotto
def test_stop_choice_dialog_routes(env, monkeypatch):
    env.use(SlowClient(0.05))
    open_and_start(env)
    assert wait_for(lambda: env.page.job is not None and env.page.job.stats().done > 0)
    job = env.page.job
    monkeypatch.setattr(env.page, "_ask_stop_choice", lambda: "cancel")
    env.page.stop()
    assert not job.suspend_event.is_set() and not job.cancel_event.is_set()
    monkeypatch.setattr(env.page, "_ask_stop_choice", lambda: "batch")
    env.page.stop()
    assert job.suspend_event.is_set() and not job.cancel_event.is_set() and env.page._user_suspend == "user"
    assert "fine lotto" in env.page.p_status.text() or "fine lotto" in env.page.session_status.text()
    assert wait_for(lambda: finished(env))
    sess = env.state.session_store.load()
    assert sess is not None and sess.state == "suspended" and sess.reason == "user"
    assert not (env.tmp / "out.epub").exists()


def test_stop_at_batch_end_is_not_a_limit_suspension(env):
    """Motivo diverso, nessuna azione finale e nessuno spegnimento del motore."""
    run_end_action(env, "close")
    env.state.settings.end_action_on_limit = True
    env.state.settings.unload_on_limit = True
    closed: list[int] = []
    env.win.close = lambda: closed.append(1)  # type: ignore[method-assign]
    other = make_epub(env.tmp / "altro.epub", paragraphs=3)
    env.page.queue = [other]
    env.use(SlowClient(0.05))
    open_and_start(env)
    assert wait_for(lambda: env.page.job is not None and env.page.job.stats().done > 0)
    assert env.page.request_stop_at_batch_end("user")
    assert wait_for(lambda: finished(env))
    QApplication.processEvents()
    sess = env.state.session_store.load()
    assert sess is not None and sess.state == "suspended" and sess.reason == "user"
    assert sess.queue == [str(other)]
    assert env.page._end_dialog is None and closed == []
    assert env.stopped == [] and not env.page._engine_unloading and env.page.start_btn.isEnabled()
    assert "a fine lotto" in env.page.resume_banner.text.text() and "limite" not in env.page.resume_banner.text.text()
    assert not env.page._queue_active
    # «Riprendi» completa il libro
    env.use(SlowClient(0.0))
    env.page.resume_session()
    assert wait_for(lambda: finished(env) and (env.tmp / "out.epub").exists(), 30)


def test_stop_at_batch_end_survives_limit_changes_and_can_be_cancelled(env):
    env.state.settings.session_limit_minutes = 1
    env.page._limit_seconds = lambda: 0.0  # type: ignore[method-assign]
    env.use(SlowClient(0.05))
    open_and_start(env)
    assert wait_for(lambda: env.page.job is not None and env.page.job.stats().done > 0)
    job = env.page.job
    env.page._limit_requested = True
    assert env.page.request_stop_at_batch_end("user")
    env.page._tick()  # limite tolto: annulla solo la richiesta del limite, non quella dell'utente
    assert job.suspend_event.is_set() and env.page._user_suspend == "user" and not env.page._limit_requested
    env.page.cancel_stop_at_batch_end()
    assert not job.suspend_event.is_set() and env.page._user_suspend == ""
    assert wait_for(lambda: finished(env), 30)
    assert (env.tmp / "out.epub").exists()


def test_stop_without_job_just_cancels(env):
    env.page._cancel = threading.Event()
    assert env.page.request_stop_at_batch_end("close") is False
    assert env.page._cancel.is_set() and env.page._user_suspend == ""
    env.page._cancel = None


def test_close_suspend_last_batch_completion_skips_end_action(env):
    run_end_action(env, "close")
    env.state.open_book(env.book)
    env.page._current_out = env.tmp / "out.epub"
    env.page._user_suspend = "close"
    env.page.state.translating = True
    env.page._finished(JobResult(env.tmp / "out.epub", True, [], 10, 0, 1.0))
    QApplication.processEvents()
    assert env.page._end_dialog is None and env.page._user_suspend == ""


# ------------------------------------------------ 1.2.0 fix: altro lavoro aperto
def test_end_action_asks_when_other_work_is_open(env, monkeypatch):
    answers: list[str] = []

    def question(parent, title, text, *a, **k):  # noqa: ANN001, ANN202
        answers.append(text)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    performed = run_end_action(env, "shutdown")
    env.state.set_open_work("models-download", "Download di prova")
    open_and_start(env)
    assert wait_for(lambda: env.page._end_dialog is not None)
    env.page._end_dialog.accept()
    assert wait_for(lambda: answers)
    assert "Download di prova" in answers[0]
    QApplication.processEvents()
    assert performed == [] and not env.stopped  # niente azione, motore intatto
    assert env.state.settings.end_action == "none"  # nemmeno memorizzata
    assert "altro lavoro aperto" in env.page.banner.text.text()


def test_end_action_runs_if_user_confirms_with_open_work(env, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    performed = run_end_action(env, "sleep")
    env.state.set_open_work("editor-1", "Editor con modifiche")
    open_and_start(env)
    assert wait_for(lambda: env.page._end_dialog is not None)
    env.page._end_dialog.accept()
    assert wait_for(lambda: performed == ["sleep"])


def test_open_work_registry_and_editor_flag(env):
    from app.engine.corrections import Report, ReportItem
    from app.gui.editor import CorrectionEditor

    st = env.state
    assert st.open_work() == []
    st.set_open_work("a", "uno")
    st.set_open_work("b", "due")
    st.set_open_work("a", None)
    assert st.open_work() == ["due"]
    st.set_open_work("b", None)
    item = ReportItem("OEBPS/Text/c1.xhtml", "segment", 0, "Paragraph", "Paragrafo", "msg")
    report = Report(env.tmp / "r.json", str(env.book), str(env.book), "en", "it", items=[item])
    ed = CorrectionEditor(st, report)
    assert st.open_work() == []
    item.edited = "Paragrafo corretto"
    ed._update_save()
    assert len(st.open_work()) == 1 and "1" in st.open_work()[0]
    item.edited = None
    ed._update_save()
    assert st.open_work() == []
    item.edited = "x"
    ed._update_save()
    ed.reject()  # chiuso: il lavoro non è più aperto
    assert st.open_work() == []
