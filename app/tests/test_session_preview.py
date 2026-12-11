"""Sospensione, statistiche, anteprima parziale e stato della sessione (nessuna rete, nessun modello)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import threading
import time
import zipfile

import pytest

from app.engine.glossary import Glossary, GlossaryTerm
from app.engine.memory import TranslationMemory
from app.engine.preview import build_partial_preview, preview_path_for
from app.engine.translator import JobResult, JobStats, JobSuspended, TranslationJob
from app.epub.book import EpubBook
from app.epub.segmenter import XhtmlDocument
from app.llm.base import LLMCancelled
from app.session import SessionState, SessionStore
from app.settings import TranslationSettings
from app.tests.fakes import SEG, FakeClient
from app.tests.test_engine import CHAPTER, make_epub
from app.tests.test_quality import _epub_with

PAGE = "OEBPS/Text/c1.xhtml"


class TypoClient(FakeClient):
    """Traduce con un refuso diverso per paragrafo; la revisione (richiesta con <src>) lo corregge."""

    FIXES = {"allanammo": "allontanammo", "rincorriromi": "rincorrermi"}

    def __init__(self) -> None:
        super().__init__()
        self.reviews: list[str] = []

    def chat(self, messages, params, cancel=None, on_token=None):
        self.calls += 1
        user = messages[-1]["content"]
        if "<src id=" in user:
            self.reviews.append(user)
            out = []
            for sid, text in SEG.findall(user):
                for bad, good in self.FIXES.items():
                    text = text.replace(bad, good)
                out.append(f'<seg id="{sid}">{text}</seg>')
            return "\n".join(out)
        out = []
        for sid, text in SEG.findall(user.split("Translate into", 1)[-1]):
            if "day" in text:
                out.append(f'<seg id="{sid}">Dopo quel giorno io e Allie ci rincorriromi.</seg>')
            elif "grew" in text:
                out.append(f'<seg id="{sid}">Dopo quell’episodio, io e Allie ci allanammo.</seg>')
            else:
                out.append(f'<seg id="{sid}">Uno</seg>')
        return "\n".join(out)


class RecClient(FakeClient):
    """Registra i prompt e permette di agganciare un'azione alla N-esima richiesta."""

    def __init__(self, hooks: dict[int, Callable[[], None]] | None = None, delay: float = 0.0) -> None:
        super().__init__()
        self.prompts: list[tuple[str, str]] = []
        self.hooks = hooks or {}
        self.delay = delay

    def chat(self, messages, params, cancel=None, on_token=None):
        self.prompts.append((messages[0]["content"], messages[-1]["content"]))
        hook = self.hooks.get(len(self.prompts))
        if hook:
            hook()
        if self.delay:
            time.sleep(self.delay)
        return super().chat(messages, params, cancel, on_token)


def _settings(**kw) -> TranslationSettings:  # noqa: ANN003
    kw.setdefault("translate_title", False)
    kw.setdefault("spell_check", False)
    kw.setdefault("translator_credit", False)
    return TranslationSettings(**kw)


def _job(src: Path, memory: TranslationMemory, client, glossary: Glossary | None = None, **kw) -> TranslationJob:  # noqa: ANN003
    return TranslationJob(EpubBook.open(src), client, _settings(**kw), memory, "fake", 8192, glossary=glossary)


def _page(path: Path) -> str:
    return zipfile.ZipFile(path).read(PAGE).decode()


def _dup_epub(tmp_path: Path, n: int = 60) -> Path:
    """Libro con paragrafi identici in lotti diversi (la memoria li riconosce come lo stesso testo)."""
    paras = [f"<p>Paragraph number {i} talks about <em>magic</em> and mana.</p>" for i in range(n)]
    paras[40] = paras[3]
    paras[55] = paras[3]
    src = make_epub(tmp_path / "dup.epub", 1)
    with zipfile.ZipFile(src) as z:
        files = {name: z.read(name) for name in z.namelist()}
    files[PAGE] = CHAPTER.format("\n".join(paras)).encode()
    with zipfile.ZipFile(src, "w") as z:
        z.writestr("mimetype", files.pop("mimetype"), compress_type=zipfile.ZIP_STORED)
        for name, data in files.items():
            z.writestr(name, data)
    return src


def _run_in_thread(job: TranslationJob, out: Path) -> tuple[threading.Thread, list[JobResult]]:
    box: list[JobResult] = []
    th = threading.Thread(target=lambda: box.append(job.run(out)), daemon=True)
    th.start()
    return th, box


# ------------------------------------------------------------- sospensione
def test_suspend_between_batches_then_resume_is_identical(tmp_path: Path):
    src = _dup_epub(tmp_path)
    # corsa continua di riferimento
    ref = RecClient()
    ref_job = _job(src, TranslationMemory(tmp_path / "ref.db"), ref)
    ref_out = ref_job.run(tmp_path / "ref.epub")
    assert ref_out.completed and not ref_out.suspended

    # sospesa durante il primo lotto: quel lotto finisce intero, poi si ferma
    memory = TranslationMemory(tmp_path / "tm.db")
    holder: list[TranslationJob] = []
    first = RecClient({1: lambda: holder[0].request_suspend()})
    job = _job(src, memory, first)
    holder.append(job)
    result = job.run(tmp_path / "out.epub")
    assert result.suspended and not result.completed and result.error == "" and result.output_path is None
    assert len(first.prompts) == 1
    assert memory.count_for_book(job.book_key) == 25  # il lotto in corso (25 segmenti) è tutto in memoria
    assert job.stats().suspended

    # ripresa: stesso libro, stessi prompt (contesto dei paragrafi precedenti compreso) della corsa continua
    second = RecClient()
    resumed = _job(src, memory, second)
    out = resumed.run(tmp_path / "out.epub")
    assert out.completed and out.from_memory >= 25
    assert first.prompts + second.prompts == ref.prompts
    assert _page(tmp_path / "out.epub") == _page(tmp_path / "ref.epub")


def test_suspend_requested_during_last_batch_completes(tmp_path: Path):
    src = make_epub(tmp_path / "b.epub", 10)  # un solo lotto
    holder: list[TranslationJob] = []
    job = _job(src, TranslationMemory(tmp_path / "tm.db"), RecClient({1: lambda: holder[0].request_suspend()}))
    holder.append(job)
    result = job.run(tmp_path / "out.epub")
    assert result.completed and not result.suspended and result.output_path


def test_suspend_while_paused_between_batches(tmp_path: Path):
    src = make_epub(tmp_path / "b.epub", 60)
    memory = TranslationMemory(tmp_path / "tm.db")
    holder: list[TranslationJob] = []
    job = _job(src, memory, RecClient({1: lambda: holder[0].pause_event.set()}))
    holder.append(job)
    th, box = _run_in_thread(job, tmp_path / "out.epub")
    deadline = time.monotonic() + 10
    while not job.stats().paused and time.monotonic() < deadline:
        time.sleep(0.02)
    assert job.stats().paused
    done_before = job._done
    job.request_suspend()
    th.join(10)
    assert box and box[0].suspended and not box[0].completed
    assert job._done == done_before  # nessun lotto iniziato durante la pausa
    assert memory.count_for_book(job.book_key) == done_before


def test_inner_wait_does_not_suspend_but_boundary_does(tmp_path: Path):
    job = _job(make_epub(tmp_path / "b.epub", 3), TranslationMemory(tmp_path / "tm.db"), RecClient())
    job.suspend_event.set()
    job._wait_if_paused()  # dentro un lotto: nessuna eccezione, il lotto prosegue
    job.pause_event.set()
    job._wait_if_paused()  # in pausa dentro un lotto: la sospensione fa cadere la pausa e il lotto finisce
    with pytest.raises(JobSuspended):
        job._wait_if_paused(boundary=True)
    assert issubclass(JobSuspended, LLMCancelled)
    job.cancel_event.set()
    with pytest.raises(LLMCancelled) as info:
        job._wait_if_paused(boundary=True)
    assert not isinstance(info.value, JobSuspended)  # l'annullamento ha la precedenza


def test_suspend_in_targeted_review_resumes_without_repeating_reviews(tmp_path: Path):
    body = "<p>After that, Allie and I grew distant.</p><p>After that day, Allie and I grew distant.</p>"
    src = _epub_with(tmp_path, body)

    def make(client, memory):  # noqa: ANN001, ANN202
        return TranslationJob(EpubBook.open(src), client, TranslationSettings(translator_credit=False), memory, "fake", 8192)

    ref_client = TypoClient()
    ref = make(ref_client, TranslationMemory(tmp_path / "ref.db")).run(tmp_path / "ref.epub")
    assert ref.completed and len(ref_client.reviews) == 2

    memory = TranslationMemory(tmp_path / "tm.db")
    client = TypoClient()
    holder: list[TranslationJob] = []
    original = client.chat

    def chat(messages, params, cancel=None, on_token=None):  # noqa: ANN001, ANN202
        text = original(messages, params, cancel, on_token)
        if client.reviews:  # durante la prima revisione mirata
            holder[0].request_suspend()
        return text

    client.chat = chat  # type: ignore[method-assign]
    job = make(client, memory)
    holder.append(job)
    result = job.run(tmp_path / "out.epub")
    assert result.suspended and len(client.reviews) == 1

    again = TypoClient()
    final = make(again, memory).run(tmp_path / "out.epub")
    assert final.completed
    assert len(again.reviews) == 1  # la revisione già fatta non si ripete
    assert _page(tmp_path / "out.epub") == _page(tmp_path / "ref.epub")
    assert "allanammo" not in _page(tmp_path / "out.epub")
    assert [i.message for i in final.issues] == [i.message for i in ref.issues]
    # una terza corsa a libro finito non richiede nulla al modello per la revisione
    third = TypoClient()
    make(third, memory).run(tmp_path / "third.epub")
    assert not third.reviews and _page(tmp_path / "third.epub") == _page(tmp_path / "ref.epub")


def test_markers_are_not_counted_as_translations(tmp_path: Path):
    src = _epub_with(tmp_path, "<p>After that, Allie and I grew distant.</p>")
    memory = TranslationMemory(tmp_path / "tm.db")
    job = TranslationJob(EpubBook.open(src), TypoClient(), TranslationSettings(translator_credit=False), memory, "fake", 8192)
    job.run(tmp_path / "out.epub")
    rows = memory._conn.execute("SELECT COUNT(*) FROM tm").fetchone()[0]
    assert rows > memory.count_for_book(job.book_key) == job.total_segments


def test_glossary_issue_is_rebuilt_for_cached_segments(tmp_path: Path):
    src = make_epub(tmp_path / "b.epub", 4)
    glossary = Glossary([GlossaryTerm("magic", "magia")])  # FakeClient non rispetta mai il glossario
    memory = TranslationMemory(tmp_path / "tm.db")
    first = _job(src, memory, RecClient(), glossary).run(tmp_path / "o1.epub")
    again_client = RecClient()
    second = _job(src, memory, again_client, glossary).run(tmp_path / "o2.epub")
    flagged = [i for i in first.issues if "glossario" in i.message]
    assert flagged and not again_client.prompts
    assert len([i for i in second.issues if "glossario" in i.message]) == len(flagged)


# --------------------------------------------------------------- statistiche
def test_active_seconds_exclude_pauses_and_stats(tmp_path: Path):
    src = make_epub(tmp_path / "b.epub", 60)
    holder: list[TranslationJob] = []
    job = _job(src, TranslationMemory(tmp_path / "tm.db"), RecClient({1: lambda: holder[0].pause_event.set()}, delay=0.05))
    holder.append(job)
    assert job.active_seconds == 0.0 and isinstance(job.stats(), JobStats)
    start = time.monotonic()
    th, box = _run_in_thread(job, tmp_path / "out.epub")
    while not job.stats().paused and time.monotonic() - start < 10:
        time.sleep(0.02)
    paused_at = job.active_seconds
    time.sleep(0.7)
    assert job.active_seconds - paused_at < 0.1  # ferma durante la pausa
    job.pause_event.clear()
    th.join(20)
    wall = time.monotonic() - start
    result = box[0]
    assert result.completed
    assert job.active_seconds < wall - 0.6
    frozen = job.active_seconds
    time.sleep(0.1)
    assert job.active_seconds == frozen  # a fine job non cresce più

    stats = job.stats()
    assert stats.done == stats.total == 61 and stats.cached == 0 and stats.translated_now == 61  # 60 paragrafi + <title>
    assert stats.words_done == job.word_count() > 0
    assert stats.requests == 3 and stats.failed_requests == 0 and stats.retries == 0
    assert stats.gen_tokens > 0 and stats.avg_tokens_per_s > 0 and stats.recent_tokens_per_s > 0
    assert stats.segments_per_min > 0 and stats.eta_seconds == 0.0  # finito: niente da stimare
    assert not stats.paused and not stats.suspended
    assert stats.doc_count == 1 and stats.current_doc == "c1.xhtml"


def test_stats_count_failed_requests_and_retries(tmp_path: Path):
    job = _job(make_epub(tmp_path / "b.epub", 12), TranslationMemory(tmp_path / "tm.db"), FakeClient(chaos=0.6, seed=3))
    result = job.run(tmp_path / "out.epub")
    stats = job.stats()
    assert result.completed and stats.retries > 0 and stats.requests > 3
    assert stats.done == stats.total


# ------------------------------------------------------------------ anteprima
def _texts(path: Path) -> list[str]:
    book = EpubBook.open(path)
    doc = XhtmlDocument("c1.xhtml", book.read("OEBPS/Text/c1.xhtml"))
    return [s.source for s in doc.segments]


def test_partial_preview_matches_memory_and_never_calls_model(tmp_path: Path):
    src = make_epub(tmp_path / "b.epub", 60)
    memory = TranslationMemory(tmp_path / "tm.db")
    holder: list[TranslationJob] = []
    client = RecClient({1: lambda: holder[0].request_suspend()})
    job = _job(src, memory, client)
    holder.append(job)
    assert job.run(tmp_path / "out.epub").suspended
    # correzione manuale su un paragrafo non ancora tradotto
    manual_src = _texts(src)[50]
    memory.put(TranslationMemory.manual_key(manual_src, "en", "it"), manual_src, "Corretto a mano", "manual", "en", "it", job.book_key)
    calls = client.calls

    out = preview_path_for(tmp_path / "Libro [IT].epub")
    assert out.name == "Libro [IT]_anteprima.epub"
    res = build_partial_preview(src, out, _settings(), memory, "fake")
    assert client.calls == calls  # nessuna chiamata al modello
    assert res.path == out and res.total == 61 and res.translated == job._done + 1
    assert [(d.href, d.translated, d.total) for d in res.docs] == [("OEBPS/Text/c1.xhtml", job._done + 1, 61)]
    preview = _texts(out)
    assert preview[0] == "it_One" and preview[1].startswith("it_Paragraph it_number 0 ")
    assert preview[job._done - 1].startswith("it_Paragraph")
    assert preview[job._done] == _texts(src)[job._done]  # il resto è l'originale
    assert preview[50] == "Corretto a mano"
    assert 'lang="it"' in _page(out) or 'lang="en"' not in _page(out).split("<body")[0]
    assert EpubBook.open(out).metadata.language == "it"

    # la traduzione finita contiene gli stessi testi per la parte già tradotta
    final = _job(src, memory, RecClient())
    assert final.run(tmp_path / "full.epub").completed
    assert _texts(tmp_path / "full.epub")[: job._done] == preview[: job._done]


def test_partial_preview_without_memory_is_original(tmp_path: Path):
    src = make_epub(tmp_path / "b.epub", 5)
    res = build_partial_preview(src, tmp_path / "p.epub", _settings(), TranslationMemory(tmp_path / "tm.db"), "fake")
    assert res.translated == 0 and res.total == 6
    assert _texts(tmp_path / "p.epub") == _texts(src)


def test_partial_preview_uses_glossary_signature_of_the_job(tmp_path: Path):
    src = make_epub(tmp_path / "b.epub", 6)
    glossary = Glossary([GlossaryTerm("mana", "mana")])
    memory = TranslationMemory(tmp_path / "tm.db")
    _job(src, memory, RecClient(), glossary).run(tmp_path / "o.epub")
    with_glossary = build_partial_preview(src, tmp_path / "p1.epub", _settings(), memory, "fake", glossary=glossary)
    other = build_partial_preview(src, tmp_path / "p2.epub", _settings(), memory, "fake", glossary=Glossary([GlossaryTerm("magic", "x")]))
    no_glossary = build_partial_preview(src, tmp_path / "p3.epub", _settings(), memory, "fake")
    assert with_glossary.translated == 7
    # chiavi diverse come nel job vero: resta solo il <title>, che non contiene termini del glossario
    assert other.translated == 1 and no_glossary.translated == 1
    assert build_partial_preview(src, tmp_path / "p4.epub", _settings(), memory, "altro-modello", glossary=glossary).translated == 0


def test_preview_while_job_is_translating(tmp_path: Path):
    src = make_epub(tmp_path / "b.epub", 80)
    memory = TranslationMemory(tmp_path / "tm.db")
    job = _job(src, memory, RecClient(delay=0.05), quality="fast")
    th, box = _run_in_thread(job, tmp_path / "out.epub")
    seen: list[int] = []
    while th.is_alive():
        seen.append(build_partial_preview(src, tmp_path / "p.epub", _settings(quality="fast"), memory, "fake").translated)
    th.join()
    assert box[0].completed and len(seen) >= 2
    assert seen == sorted(seen) and seen[-1] <= job.total_segments
    assert build_partial_preview(src, tmp_path / "p.epub", _settings(quality="fast"), memory, "fake").translated == job.total_segments


# --------------------------------------------------------------------- sessione
def test_session_roundtrip_and_interrupted(tmp_path: Path):
    store = SessionStore(tmp_path / "config" / "session.json")
    assert store.load() is None
    state = SessionState(book="a.epub", output="a [IT].epub", queue=["b.epub", "c.epub"], state="suspended", reason="limit",
                         active_seconds=123.5, model_id="m", target_language="it")
    assert store.save(state) and state.updated > 0
    assert store.load() == state
    assert [p.name for p in (tmp_path / "config").iterdir()] == ["session.json"]  # niente file temporanei
    for live in ("running", "paused"):
        state.state = live
        store.save(state)
        loaded = store.load()
        assert loaded is not None and loaded.state == "interrupted" and loaded.book == "a.epub"
    state.state = "done"
    store.save(state)
    assert store.load().state == "done"  # type: ignore[union-attr]
    store.clear()
    store.clear()
    assert store.load() is None


@pytest.mark.parametrize("content", [
    b"", b"{", b"not json", b"[]", b"null", b'{"book": ""}', b'{"book": 3, "state": "done"}',
    b'{"book": "a.epub", "state": "boh"}', b"\xff\xfe\x00garbage", b'{"book": "a.epub", "state": "done"',
])
def test_session_corrupted_file_is_none(tmp_path: Path, content: bytes):
    path = tmp_path / "session.json"
    path.write_bytes(content)
    assert SessionStore(path).load() is None


def test_session_tolerates_bad_fields(tmp_path: Path):
    path = tmp_path / "session.json"
    path.write_text('{"book": "a.epub", "state": "suspended", "queue": ["x", 3, null, ""], "active_seconds": "boh", '
                    '"updated": null, "output": 5}', encoding="utf-8")
    state = SessionStore(path).load()
    assert state is not None
    assert (state.queue, state.active_seconds, state.updated, state.output, state.state) == (["x"], 0.0, 0.0, "", "suspended")


def test_session_save_failure_is_not_an_error(tmp_path: Path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert SessionStore(blocker / "session.json").save(SessionState(book="a.epub")) is False


def test_session_default_path_uses_config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SHIORISHIFT_DATA", str(tmp_path))
    store = SessionStore()
    assert store.path == tmp_path / "config" / "session.json"
