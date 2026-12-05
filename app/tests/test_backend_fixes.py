"""Test delle correzioni del backend LLM (troncamento, retry, errori fatali, llama-server, download,
budget di contesto, validazione, impostazioni). Niente rete né modelli reali: server HTTP locali finti."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import zipfile

from lxml import etree
import pytest

from app.engine.memory import TranslationMemory
from app.engine.translator import TranslationJob, estimate_tokens, split_sentences
from app.epub.book import EpubBook
from app.epub.segmenter import Segment
import app.llm.base as base
from app.llm.base import (
    GenParams,
    LLMAuthError,
    LLMCancelled,
    LLMClient,
    LLMConnectionError,
    LLMError,
    LLMTruncated,
    parse_retry_after,
)
from app.llm.remote import AnthropicClient, OllamaClient, OpenAICompatClient
from app.settings import SecretStore, SettingsManager, TranslationSettings
from app.tests.fakes import SEG, FakeClient, fake_translate
from app.tests.test_engine import make_epub

MSG = [{"role": "user", "content": "x"}]


# ------------------------------------------------------------------ helpers
def serve(handler_fn):  # noqa: ANN001, ANN201
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *a) -> None:  # noqa: ANN002
            pass

        def do_GET(self) -> None:  # noqa: N802
            handler_fn(self)

        def do_POST(self) -> None:  # noqa: N802
            n = int(self.headers.get("Content-Length") or 0)
            self.body = json.loads(self.rfile.read(n) or b"{}")
            handler_fn(self)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def sse(req, chunks, finish=None, done=True) -> None:  # noqa: ANN001
    req.send_response(200)
    req.send_header("Content-Type", "text/event-stream")
    req.end_headers()
    for i, c in enumerate(chunks):
        fr = finish if i == len(chunks) - 1 else None
        data = {"choices": [{"delta": {"content": c}, "finish_reason": fr}]}
        req.wfile.write(("data: " + json.dumps(data, ensure_ascii=False) + "\n\n").encode())
    if done:
        req.wfile.write(b"data: [DONE]\n\n")


@pytest.fixture
def no_wait(monkeypatch):  # noqa: ANN001, ANN201
    """Registra le attese del retry senza aspettarle."""
    waits: list[float] = []

    def fake_wait(seconds, cancel):  # noqa: ANN001
        waits.append(seconds)
        if cancel is not None and cancel.is_set():
            raise LLMCancelled("Annullato")

    monkeypatch.setattr(base, "interruptible_wait", fake_wait)
    return waits


def _job(tmp_path: Path, client: LLMClient, paragraphs: int = 6, ctx: int = 8192, **settings) -> TranslationJob:  # noqa: ANN003
    settings.setdefault("translate_title", False)
    settings.setdefault("spell_check", False)
    tmp_path.mkdir(parents=True, exist_ok=True)
    src = make_epub(tmp_path / "b.epub", paragraphs)
    job = TranslationJob(EpubBook.open(src), client, TranslationSettings(**settings), TranslationMemory(tmp_path / "tm.db"), "m", ctx)
    job.CONNECTION_PAUSE = 0.0
    return job


def _rows(job: TranslationJob) -> list[tuple[str, str]]:
    return job.memory._conn.execute("SELECT source, target FROM tm").fetchall()


# ------------------------------------------------------------ 1. troncamento
def test_openai_truncation_raises_with_partial():
    srv, port = serve(lambda r: sse(r, ["Ciao ", "mon"], finish="length"))
    client = OpenAICompatClient(f"http://127.0.0.1:{port}/v1", "m")
    with pytest.raises(LLMTruncated) as info:
        client.chat(MSG, GenParams())
    assert info.value.partial == "Ciao mon"
    assert client.last_finish_reason == "length"
    srv.shutdown()


def test_stream_closed_without_done_is_connection_error(no_wait):  # noqa: ANN001
    srv, port = serve(lambda r: sse(r, ["Ciao ", "mon"], finish=None, done=False))
    with pytest.raises(LLMConnectionError):
        OpenAICompatClient(f"http://127.0.0.1:{port}/v1", "m").chat(MSG, GenParams())
    srv.shutdown()


def test_ollama_and_anthropic_truncation():
    def ollama(req):  # noqa: ANN001
        req.send_response(200)
        req.send_header("Content-Type", "application/x-ndjson")
        req.end_headers()
        req.wfile.write(b'{"message":{"content":"abc"},"done":false}\n{"message":{"content":""},"done":true,"done_reason":"length"}\n')

    def anthropic(req):  # noqa: ANN001
        req.send_response(200)
        req.send_header("Content-Type", "text/event-stream")
        req.end_headers()
        for ev in ({"type": "content_block_delta", "delta": {"type": "text_delta", "text": "abc"}},
                   {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}}, {"type": "message_stop"}):
            req.wfile.write(f"event: x\ndata: {json.dumps(ev)}\n\n".encode())

    s1, p1 = serve(ollama)
    s2, p2 = serve(anthropic)
    with pytest.raises(LLMTruncated) as a:
        OllamaClient(f"http://127.0.0.1:{p1}", "m", 4096).chat(MSG, GenParams())
    with pytest.raises(LLMTruncated) as b:
        AnthropicClient("k", "m", f"http://127.0.0.1:{p2}").chat(MSG, GenParams())
    assert a.value.partial == b.value.partial == "abc"
    s1.shutdown()
    s2.shutdown()


class TruncatingClient(FakeClient):
    """Con più di un segmento taglia la risposta a metà dell'ultimo (come max_tokens)."""

    def chat(self, messages, params, cancel=None, on_token=None):  # noqa: ANN001
        self.calls += 1
        user = messages[-1]["content"].split("Translate into", 1)[-1]
        segs = SEG.findall(user)
        out = "\n".join(f'<seg id="{i}">{fake_translate(t)}</seg>' for i, t in segs)
        if len(segs) > 1:
            raise LLMTruncated("troncata", out[:-22])
        return out


def test_truncated_segment_never_stored(tmp_path: Path):
    job = _job(tmp_path, TruncatingClient(), paragraphs=8)
    res = job.run(tmp_path / "o.epub")
    assert res.completed
    rows = [(s, t) for s, t in _rows(job) if "Paragraph" in s]
    assert len(rows) == 8
    assert all(t.rstrip().endswith("it_mana.") for _, t in rows), rows


# --------------------------------------------------------- 2. paragrafi lunghi
def test_sentence_split_cjk_without_spaces():
    assert len(split_sentences("彼女は静かに笑った。" * 5)) == 5
    assert split_sentences("「はい。」と言った。") == ["「はい。」", "と言った。"]
    assert split_sentences('He said "Hi." Then left.') == ['He said "Hi."', "Then left."]


class FailOnSentence(FakeClient):
    def chat(self, messages, params, cancel=None, on_token=None):  # noqa: ANN001
        if "number 3 " in messages[-1]["content"]:
            raise LLMError("risposta malformata")
        return super().chat(messages, params, cancel, on_token)


def test_oversized_fallback_reported_and_not_stored(tmp_path: Path):
    job = _job(tmp_path, FailOnSentence(), paragraphs=1, ctx=2048, max_retries=1)
    job.prepare()
    doc = job.docs[0]
    text = " ".join(f"Sentence number {i} is about the princess and her magic studies at the academy." for i in range(60))
    seg = Segment(seg_id="big", doc=doc.href, source=text, element=etree.Element("p"), mode="inner")
    job._translate_oversized(doc, seg)
    assert job.memory.get(job._tm_key(seg)) is None
    assert any("non tradotte" in i.message for i in job.issues)


# ----------------------------------------------------------- 3. non tradotto
def _seg(text: str) -> Segment:
    return Segment(seg_id="s", doc="d", source=text, element=etree.Element("p"))


def test_untranslated_detection(tmp_path: Path):
    ja = _job(tmp_path, FakeClient(), source_language="ja")
    jseg = _seg("彼女は静かに笑って、窓の外の雨を見つめていた。")
    assert ja._validate(jseg, jseg.source) == "testo non tradotto"
    assert ja._validate(jseg, "Lei sorrise in silenzio, guardando la pioggia oltre la finestra.") is None

    en = TranslationJob(ja.book, FakeClient(), TranslationSettings(), ja.memory, "m", 8192)
    src = "Anisphia looked at Euphyllia and smiled, because the magic stone was finally working."
    assert en._validate(_seg(src), "Ecco la traduzione: " + src) == "testo non tradotto"
    assert en._validate(_seg(src), src) == "testo non tradotto"
    # traduzioni vere con molti nomi propri: accettate
    assert en._validate(_seg(src), "Anisphia guardò Euphyllia e sorrise, perché la pietra magica finalmente funzionava.") is None
    names = "Anisphia, Euphyllia, Ilia, Lainie, Tilty and Algard waited in the Royal Academy courtyard."
    assert en._validate(_seg(names), "Anisphia, Euphyllia, Ilia, Lainie, Tilty e Algard aspettavano nel cortile "
                                     "dell'Accademia Reale.") is None
    assert en._validate(_seg("Anisphia Euphyllia Ilia Lainie Tilty Algard"), "Anisphia Euphyllia Ilia Lainie Tilty Algard") is None


def test_invented_tags_in_untagged_segment(tmp_path: Path):
    job = _job(tmp_path, FakeClient())
    assert job._validate(_seg("Hello there, how are you today my friend?"), "Ciao, come stai oggi <x1/> amico mio?") == "tag inventati"


# -------------------------------------------------------- 4. errori fatali
def test_auth_error_stops_job(tmp_path: Path):
    def h(req):  # noqa: ANN001
        req.send_response(401)
        req.send_header("Content-Type", "application/json")
        req.end_headers()
        req.wfile.write(b'{"error":{"message":"bad key"}}')

    srv, port = serve(h)
    client = OpenAICompatClient(f"http://127.0.0.1:{port}/v1", "m", api_key="x")
    with pytest.raises(LLMAuthError):
        client.chat(MSG, GenParams())
    job = _job(tmp_path, client)
    res = job.run(tmp_path / "o.epub")
    assert not res.completed and "bad key" in res.error
    assert not (tmp_path / "o.epub").exists()
    srv.shutdown()


class SameError(LLMClient):
    calls = 0

    def chat(self, messages, params, cancel=None, on_token=None):  # noqa: ANN001
        SameError.calls += 1
        raise LLMError("HTTP 400 – modello rotto")


def test_circuit_breaker_same_error(tmp_path: Path):
    res = _job(tmp_path, SameError(), paragraphs=30).run(tmp_path / "o.epub")
    assert not res.completed and res.error
    from app.engine.translator import SAME_ERROR_TOTAL_LIMIT
    assert SameError.calls <= SAME_ERROR_TOTAL_LIMIT
    assert not (tmp_path / "o.epub").exists()


class OneBadParagraph(FakeClient):
    """Un filtro dei contenuti rifiuta sempre lo stesso paragrafo; il resto va bene."""

    def chat(self, messages, params, cancel=None, on_token=None):  # noqa: ANN001
        if "number 7 " in messages[-1]["content"]:
            raise LLMError("HTTP 400 – Content Exists Risk")
        return super().chat(messages, params, cancel, on_token)


def test_single_bad_paragraph_does_not_stop_book(tmp_path: Path):
    """Revisione QA: la cascata divisione → segmento singolo → tentativi su UN paragrafo non deve fermare il libro."""
    s = TranslationSettings()
    s.max_retries = 6
    job = TranslationJob(EpubBook.open(make_epub(tmp_path / "b.epub", 60)), OneBadParagraph(), s,
                         TranslationMemory(tmp_path / "tm.db"), "fake", 8192)
    res = job.run(tmp_path / "o.epub")
    assert res.completed and res.output_path and res.output_path.exists()
    assert any("number 7 " in i.source for i in res.issues)


# ----------------------------------------------- 5/6/16/17. llama-server integrato
FAKE_SERVER = """import os, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
port = int(sys.argv[sys.argv.index("--port") + 1])
print("load_model: fake", flush=True)
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        self.send_response(503); self.end_headers()
HTTPServer(("127.0.0.1", port), H).serve_forever()
"""


@pytest.mark.skipif(sys.platform == "win32", reason="script con shebang")
def test_builtin_timeout_and_cancel_kill_process(tmp_path: Path, monkeypatch):  # noqa: ANN001
    import app.llm.builtin as b

    exe = tmp_path / "llama-server"
    exe.write_text(f"#!{sys.executable}\n" + FAKE_SERVER)
    exe.chmod(0o755)
    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    monkeypatch.setattr(b, "logs_dir", lambda: tmp_path)

    client = b.BuiltinLlamaClient(str(model), server_path=str(exe))
    cancel = threading.Event()
    threading.Timer(1.0, cancel.set).start()
    with pytest.raises(LLMCancelled):
        client.start(cancel=cancel)
    assert client._proc is None and client not in b._LIVE

    # timeout: orologio accelerato
    ticks = iter(range(0, 10**6, 100))
    monkeypatch.setattr(b.time, "monotonic", lambda: float(next(ticks)))
    client = b.BuiltinLlamaClient(str(model), server_path=str(exe))
    with pytest.raises(LLMError, match="Timeout"):
        client.start()
    assert client._proc is None


def test_builtin_fixed_port_busy(tmp_path: Path, monkeypatch):  # noqa: ANN001
    import app.llm.builtin as b

    srv, port = serve(lambda r: (r.send_response(200), r.end_headers()))
    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    monkeypatch.setattr(b, "installed_server", lambda p="": tmp_path / "llama-server")
    with pytest.raises(LLMError, match=str(port)):
        b.BuiltinLlamaClient(str(model), port=port).start()
    srv.shutdown()


def test_minimal_command_drops_kv_cache_flags():
    from app.llm.builtin import BuiltinLlamaClient

    cmd = ["srv", "-m", "x", "--no-webui", "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0", "-c", "8192"]
    assert BuiltinLlamaClient.minimal_command(cmd) == ["srv", "-m", "x", "-c", "8192"]


# ------------------------------------------------------------------ 7. retry
def test_retry_after_honoured_and_no_wait_after_last(no_wait):  # noqa: ANN001
    calls = {"n": 0}

    def h(req):  # noqa: ANN001
        calls["n"] += 1
        req.send_response(429)
        req.send_header("Retry-After", "30")
        req.end_headers()

    srv, port = serve(h)
    with pytest.raises(LLMConnectionError):
        OpenAICompatClient(f"http://127.0.0.1:{port}/v1", "m").chat(MSG, GenParams())
    assert calls["n"] == 3 and len(no_wait) == 2 and all(30 <= w <= 31 for w in no_wait)
    srv.shutdown()


def test_parse_retry_after_http_date():
    assert parse_retry_after("12") == 12.0
    assert parse_retry_after("Wed, 21 Oct 2026 07:28:30 GMT", now=1792567680.0) == pytest.approx(30.0)
    assert parse_retry_after("garbage") is None


def test_retry_wait_is_interruptible():
    def h(req):  # noqa: ANN001
        req.send_response(503)
        req.send_header("Retry-After", "60")
        req.end_headers()

    srv, port = serve(h)
    cancel = threading.Event()
    threading.Timer(0.3, cancel.set).start()
    start = time.monotonic()
    with pytest.raises(LLMCancelled):
        OpenAICompatClient(f"http://127.0.0.1:{port}/v1", "m").chat(MSG, GenParams(), cancel=cancel)
    assert time.monotonic() - start < 5
    srv.shutdown()


def test_retry_does_not_repeat_tokens(no_wait):  # noqa: ANN001
    state = {"n": 0}

    def h(req):  # noqa: ANN001
        state["n"] += 1
        sse(req, ["AAAA", "BBBB"] if state["n"] > 1 else ["AAAA"], finish="stop" if state["n"] > 1 else None,
            done=state["n"] > 1)

    srv, port = serve(h)
    toks: list[str] = []
    out = OpenAICompatClient(f"http://127.0.0.1:{port}/v1", "m").chat(MSG, GenParams(), on_token=toks.append)
    assert out == "AAAABBBB" and toks == ["AAAA", "BBBB"]
    srv.shutdown()


class FlakyServer(FakeClient):
    """Server giù per le prime N chiamate (dopo i retry del client)."""

    def __init__(self, down: int) -> None:
        super().__init__()
        self.down = down

    def chat(self, messages, params, cancel=None, on_token=None):  # noqa: ANN001
        if self.down > 0:
            self.down -= 1
            raise LLMConnectionError("server giù")
        return super().chat(messages, params, cancel, on_token)


def test_job_survives_temporary_outage_and_stops_on_persistent(tmp_path: Path):
    res = _job(tmp_path / "a", FlakyServer(1)).run(tmp_path / "a.epub")
    assert res.completed
    job = _job(tmp_path / "b", FlakyServer(100))
    res = job.run(tmp_path / "b.epub")
    assert not res.completed and "non risponde" in res.error
    # ripresa: con il server tornato, il libro si completa
    again = TranslationJob(EpubBook.open(tmp_path / "b" / "b.epub"), FakeClient(), job.settings, job.memory, "m", 8192)
    assert again.run(tmp_path / "b.epub").completed


# ----------------------------------------------------- 8/9. risposte strane
def test_non_json_200_is_connection_error(no_wait):  # noqa: ANN001
    def h(req):  # noqa: ANN001
        req.send_response(200)
        req.send_header("Content-Type", "text/html")
        req.end_headers()
        req.wfile.write(b"<html>Bad gateway</html>")

    srv, port = serve(h)
    with pytest.raises(LLMConnectionError):
        OpenAICompatClient(f"http://127.0.0.1:{port}/v1", "m").chat(MSG, GenParams())
    srv.shutdown()


def test_unicode_line_separators_in_stream():
    pieces = ["Primo ", "con separatore ", "e NEL\x85qui ", "fine ."]
    srv, port = serve(lambda r: sse(r, pieces, finish="stop"))
    assert OpenAICompatClient(f"http://127.0.0.1:{port}/v1", "m").chat(MSG, GenParams()) == "".join(pieces)

    def ollama(req):  # noqa: ANN001
        req.send_response(200)
        req.end_headers()
        for p in pieces:
            req.wfile.write((json.dumps({"message": {"content": p}, "done": False}, ensure_ascii=False) + "\n").encode())
        req.wfile.write(b'{"message":{"content":""},"done":true,"done_reason":"stop"}\n')

    s2, p2 = serve(ollama)
    assert OllamaClient(f"http://127.0.0.1:{p2}", "m", 4096).chat(MSG, GenParams()) == "".join(pieces)
    srv.shutdown()
    s2.shutdown()


# -------------------------------------------------------- 10. stato della GUI
def test_stop_engine_does_not_block_when_busy(tmp_path: Path, monkeypatch):  # noqa: ANN001
    monkeypatch.setenv("SHIORISHIFT_DATA", str(tmp_path))
    from app.gui.state import AppState

    state = AppState()
    try:
        with state._engine_lock:
            start = time.monotonic()
            assert state.stop_engine(timeout=0) is False
            assert time.monotonic() - start < 1
        assert state.stop_engine(timeout=0) is True
    finally:
        state.memory.close()


# -------------------------------------------------------------------- 11. hub
def test_hub_part_longer_than_remote_and_sha256(tmp_path: Path):
    from app.models.hub import HubError, HuggingFaceHub, RemoteFile

    data = b"x" * 1000

    def h(req):  # noqa: ANN001
        rng = req.headers.get("Range")
        start = int(rng.split("=")[1].split("-")[0]) if rng else 0
        if start >= len(data):
            req.send_response(416)
            req.send_header("Content-Range", f"bytes */{len(data)}")
            req.end_headers()
            return
        req.send_response(206 if rng else 200)
        req.send_header("Content-Length", str(len(data) - start))
        req.end_headers()
        req.wfile.write(data[start:])

    srv, port = serve(h)
    hub = HuggingFaceHub(f"http://127.0.0.1:{port}")
    target = tmp_path / "org__repo"
    target.mkdir()
    (target / "m.gguf.part").write_bytes(b"y" * 1500)
    good = hashlib.sha256(data).hexdigest()
    out = hub.download("org/repo", [RemoteFile("m.gguf", len(data), good)], tmp_path)
    assert out.read_bytes() == data
    with pytest.raises(HubError, match="SHA-256"):
        hub.download("org/repo", [RemoteFile("n.gguf", len(data), "0" * 64)], tmp_path)
    assert not (target / "n.gguf.part").exists()
    srv.shutdown()


# -------------------------------------------------------- 12. budget di contesto
class Spy(FakeClient):
    def __init__(self) -> None:
        super().__init__()
        self.log: list[tuple[int, int]] = []

    def chat(self, messages, params, cancel=None, on_token=None):  # noqa: ANN001
        self.log.append((sum(estimate_tokens(m["content"]) for m in messages), params.max_tokens))
        return super().chat(messages, params, cancel, on_token)


def test_requests_never_exceed_context(tmp_path: Path):
    spy = Spy()
    job = _job(tmp_path, spy, paragraphs=40, ctx=4096, review_pass=True,
               custom_instructions="Keep honorifics like -sama and -dono. " * 160)
    assert job.run(tmp_path / "o.epub").completed
    assert spy.log and all(p + m <= 4096 for p, m in spy.log), max(p + m for p, m in spy.log)


# ------------------------------------------------- 13. ripiego «best» con controlli
class TagLossShort(FakeClient):
    def chat(self, messages, params, cancel=None, on_token=None):  # noqa: ANN001
        user = messages[-1]["content"].split("Translate into", 1)[-1]
        return "\n".join(f'<seg id="{i}">it_Paragraph</seg>' for i, _ in SEG.findall(user))


def test_best_fallback_rechecks_text(tmp_path: Path):
    job = _job(tmp_path, TagLossShort(), paragraphs=1, max_retries=2)
    job.run(tmp_path / "o.epub")
    assert not any("formattazione corretta" in i.message for i in job.issues)
    assert any("non tradotto" in i.message for i in job.issues)


# ---------------------------------------------------------- 14. impostazioni
def test_secrets_corrupt_set_aside(tmp_path: Path):
    path = tmp_path / "secrets.json"
    path.write_text("{ non json", encoding="utf-8")
    store = SecretStore(path)
    store.set("openai", "k1")
    assert json.loads(path.read_text(encoding="utf-8")) == {"openai": "k1"}
    assert (tmp_path / "secrets.json.bak").read_text(encoding="utf-8") == "{ non json"
    assert store.warning
    if os.name == "posix":
        assert (path.stat().st_mode & 0o777) == 0o600


def test_settings_atomic_and_v1_migration(tmp_path: Path, monkeypatch):  # noqa: ANN001
    path = tmp_path / "config" / "settings.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"llm": {"provider": "ollama", "context_size": "molto"}}), encoding="utf-8")
    manager = SettingsManager(path)
    settings = manager.load()  # niente crash su int("molto")
    assert settings.engine.context_size == 8192

    def boom(*a, **k):  # noqa: ANN002, ANN003
        raise OSError("disco pieno")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        manager.save(settings)
    assert json.loads(path.read_text(encoding="utf-8"))["engine"]["provider"] == "ollama"  # file precedente intatto
    assert not list(path.parent.glob("*.tmp"))


# ------------------------------------------------------------- 15. runtime
def test_runtime_verify_and_bad_archive(tmp_path: Path):
    from app.models.runtime import RuntimeInstallError, extract_archive, verify_download

    f = tmp_path / "a.zip"
    f.write_bytes(b"not a zip")
    with pytest.raises(RuntimeInstallError):
        verify_download(f, 100)
    f.write_bytes(b"not a zip")
    with pytest.raises(RuntimeInstallError):
        verify_download(f, 9, "0" * 64)
    f.write_bytes(b"not a zip")
    verify_download(f, 9, hashlib.sha256(b"not a zip").hexdigest())
    with pytest.raises(RuntimeInstallError):
        extract_archive(f, tmp_path / "out")
    good = tmp_path / "b.zip"
    with zipfile.ZipFile(good, "w") as z:
        z.writestr("bin/llama-server", "x")
    extract_archive(good, tmp_path / "out")
    assert (tmp_path / "out" / "bin" / "llama-server").exists()


# ------------------------------------------------------------ 17/18/21. varie
def test_review_connection_error_reported(tmp_path: Path):
    class ReviewDown(FakeClient):
        def chat(self, messages, params, cancel=None, on_token=None):  # noqa: ANN001
            if "senior editor" in messages[0]["content"]:
                raise LLMConnectionError("giù")
            return super().chat(messages, params, cancel, on_token)

    job = _job(tmp_path, ReviewDown(), review_pass=True)
    assert job.run(tmp_path / "o.epub").completed
    assert any("revisione non eseguita" in i.message for i in job.issues)


def test_find_catalog_model_prefers_longest_name(monkeypatch):  # noqa: ANN001
    from types import SimpleNamespace

    import app.models.catalog as catalog

    # il vecchio confronto (len(stem) > len(repo completo del migliore)) teneva il nome corto trovato prima
    long = SimpleNamespace(key="long", repos=["o/qwen3-14b-instruct-GGUF"])
    short = SimpleNamespace(key="short", repos=["averyveryverylongowner/qwen3-14b-GGUF"])
    monkeypatch.setattr(catalog, "CATALOG", [short, long])
    assert catalog.find_catalog_model("Qwen3-14B-Instruct-Q4_K_M.gguf") is long


def test_llm_factory_does_not_import_engine():
    code = "import sys, app.llm.factory; print([m for m in sys.modules if m.startswith('app.engine')])"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(Path(__file__).parents[2]))
    assert out.stdout.strip() == "[]", out.stdout + out.stderr


def test_estimate_tokens_counts_cjk_punctuation_and_fullwidth():
    assert estimate_tokens("「」、。ＡＢＣ") >= 7


def test_punctuation_only_answer_rejected(tmp_path):
    """Una frase brevissima ridotta alla sola virgoletta non va accettata (visto con i libri di prova)."""
    from app.engine.memory import TranslationMemory
    from app.engine.translator import TranslationJob
    from app.epub.book import EpubBook
    from app.epub.segmenter import XhtmlDocument
    from app.settings import TranslationSettings
    from app.tests.fakes import FakeClient
    from app.tests.test_engine import make_epub

    job = TranslationJob(EpubBook.open(make_epub(tmp_path / "b.epub")), FakeClient(), TranslationSettings(),
                         TranslationMemory(tmp_path / "tm.db"), "fake", 8192)
    doc = XhtmlDocument("c.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>“Oh…?”</p></body></html>'.encode())
    seg = doc.segments[0]
    assert job._validate(seg, "“") is not None
    assert job._validate(seg, "“Oh…?”") is None
