"""Correzioni della revisione QA 1.2.0: parole frequenti dell'ortografia, aggiornamento atomico dei modelli
divisi in parti, nomi di file remoti non validi."""

from __future__ import annotations

import hashlib
from pathlib import Path
import threading
import zipfile

import pytest

from app.engine.memory import TranslationMemory
from app.engine.translator import TranslationJob
from app.epub.book import EpubBook
from app.models import model_updates
from app.models.hub import HubError, HuggingFaceHub, RemoteFile
from app.models.model_updates import ModelUpdate, load_registry, repo_from_folder, update_model, valid_repo
from app.settings import TranslationSettings
from app.tests.fakes import SEG, FakeClient
from app.tests.test_monitor_updates import serve
from app.tests.test_quality import _epub_with

PAGE = "OEBPS/Text/c1.xhtml"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ------------------------------------------------- 1. parole frequenti
class TermClient(FakeClient):
    """Due bozze del modello con «magicologia»; la revisione mirata la «correggerebbe» in «magia»."""

    def __init__(self) -> None:
        super().__init__()
        self.reviews: list[str] = []

    def chat(self, messages, params, cancel=None, on_token=None):
        self.calls += 1
        user = messages[-1]["content"]
        if "<src id=" in user:
            self.reviews.append(user)
            return "\n".join(f'<seg id="{sid}">{text.replace("magicologia", "magia")}</seg>'
                             for sid, text in SEG.findall(user))
        out = []
        for sid, text in SEG.findall(user.split("Translate into", 1)[-1]):
            out.append(f'<seg id="{sid}">La magicologia del mondo {len(text)}.</seg>')
        return "\n".join(out)


def test_frequent_words_count_manual_corrections(tmp_path: Path):
    body = "<p>The first world magic.</p><p>The second old magic study.</p><p>The third hand edited line.</p>"
    src = _epub_with(tmp_path, body)
    memory = TranslationMemory(tmp_path / "tm.db")
    manual_src = "The third hand edited line."
    client = TermClient()
    job = TranslationJob(EpubBook.open(src), client, TranslationSettings(translator_credit=False), memory, "fake", 8192)
    # la correzione manuale è legata al libro: si salva dopo aver creato il job
    memory.put(TranslationMemory.manual_key(manual_src, "en", "it"), manual_src, "Studio della magicologia.",
               "manual", "en", "it", job.book_key)
    result = job.run(tmp_path / "out.epub")
    page = zipfile.ZipFile(result.output_path).read(PAGE).decode()
    # 2 bozze del modello + 1 correzione manuale = 3 occorrenze: termine voluto
    assert not [i for i in result.issues if "inesistenti" in i.message]
    assert not client.reviews
    assert page.split("<body>")[1].count("magicologia") == 3 and "magia " not in page


# ------------------------------------------- 2. aggiornamento atomico
def _two_parts(tmp_path: Path):
    old1, old2 = b"old-one" * 40, b"old-two" * 40
    new1, new2 = b"new-one" * 50, b"new-two" * 50
    folder = tmp_path / "org__repo"
    folder.mkdir()
    (folder / "m-00001-of-00002.gguf").write_bytes(old1)
    (folder / "m-00002-of-00002.gguf").write_bytes(old2)
    files = [RemoteFile("m-00001-of-00002.gguf", len(new1), sha(new1)),
             RemoteFile("m-00002-of-00002.gguf", len(new2), sha(new2))]
    return folder, (old1, old2), (new1, new2), files


def _serve(content: dict[str, bytes], seen: list[str], fail: set[str]):  # noqa: ANN202
    def handler(req):  # noqa: ANN001
        name = req.path.split("?")[0].rsplit("/", 1)[-1]
        seen.append(name)
        if name in fail:
            req.send_response(500)
            req.end_headers()
            return
        data = content[name]
        req.send_response(200)
        req.send_header("Content-Length", str(len(data)))
        req.end_headers()
        req.wfile.write(data)

    return serve(handler)


def test_update_multipart_failure_on_second_part_keeps_old_model(tmp_path: Path):
    folder, (old1, old2), (new1, new2), files = _two_parts(tmp_path)
    seen: list[str] = []
    fail = {"m-00002-of-00002.gguf"}
    srv, port = _serve({files[0].path: new1, files[1].path: new2}, seen, fail)
    hub = HuggingFaceHub(f"http://127.0.0.1:{port}")
    with pytest.raises(HubError):
        hub.download("org/repo", files, tmp_path, overwrite=True)
    assert (folder / files[0].path).read_bytes() == old1 and (folder / files[1].path).read_bytes() == old2
    # la prima parte è pronta come .part verificato: il nuovo tentativo non la riscarica
    fail.clear()
    seen.clear()
    hub.download("org/repo", files, tmp_path, overwrite=True)
    srv.shutdown()
    assert seen == [files[1].path]
    assert (folder / files[0].path).read_bytes() == new1 and (folder / files[1].path).read_bytes() == new2
    assert not list(folder.glob("*.part*"))


def test_update_multipart_cancel_keeps_old_model(tmp_path: Path):
    folder, (old1, old2), (new1, new2), files = _two_parts(tmp_path)
    cancel = threading.Event()
    seen: list[str] = []
    srv, port = _serve({files[0].path: new1, files[1].path: new2}, seen, set())
    hub = HuggingFaceHub(f"http://127.0.0.1:{port}")

    # annulla non appena inizia la seconda parte
    real_download = hub._download_file

    def spy(repo, f, dest, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
        if f.path == files[1].path:
            cancel.set()
        return real_download(repo, f, dest, *a, **k)

    hub._download_file = spy  # type: ignore[method-assign]
    with pytest.raises(HubError, match="annullato"):
        hub.download("org/repo", files, tmp_path, overwrite=True, cancel=cancel)
    srv.shutdown()
    assert (folder / files[0].path).read_bytes() == old1 and (folder / files[1].path).read_bytes() == old2


def test_update_multipart_replace_failure_midway_resumes_without_download(tmp_path: Path, monkeypatch):  # noqa: ANN001
    folder, (old1, old2), (new1, new2), files = _two_parts(tmp_path)
    seen: list[str] = []
    srv, port = _serve({files[0].path: new1, files[1].path: new2}, seen, set())
    hub = HuggingFaceHub(f"http://127.0.0.1:{port}")
    real_replace = Path.replace

    def locked(self, target):  # noqa: ANN001, ANN202
        if self.name == files[1].path + ".part":
            raise PermissionError("file in uso")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", locked)
    with pytest.raises(HubError, match="in uso"):
        hub.download("org/repo", files, tmp_path, overwrite=True)
    assert (folder / files[0].path).read_bytes() == new1  # già sostituita
    assert (folder / files[1].path).read_bytes() == old2
    assert (folder / (files[1].path + ".part")).read_bytes() == new2  # completo e verificato
    assert sorted(seen) == sorted(f.path for f in files)
    monkeypatch.setattr(Path, "replace", real_replace)
    seen.clear()
    hub.download("org/repo", files, tmp_path, overwrite=True)
    srv.shutdown()
    assert seen == []  # nulla da riscaricare
    assert (folder / files[1].path).read_bytes() == new2 and not list(folder.glob("*.part*"))
    reg = load_registry(tmp_path)
    assert reg["org__repo/" + files[1].path]["sha256"] == sha(new2)


def test_update_model_uses_atomic_path(tmp_path: Path):
    folder, (old1, old2), (new1, new2), files = _two_parts(tmp_path)
    seen: list[str] = []
    srv, port = _serve({files[0].path: new1, files[1].path: new2}, seen, {files[1].path})
    hub = HuggingFaceHub(f"http://127.0.0.1:{port}")
    upd = ModelUpdate(folder / files[0].path, "org/repo", model_updates.UPDATE_AVAILABLE, remote_files=files,
                      local_size=len(old1) + len(old2))
    with pytest.raises(HubError):
        update_model(upd, hub, tmp_path)
    srv.shutdown()
    assert (folder / files[0].path).read_bytes() == old1 and (folder / files[1].path).read_bytes() == old2


# ------------------------------------------------ 3. nomi non validi
@pytest.mark.parametrize("bad", ["a\\b.gguf", "../x.gguf", "sub/../x.gguf", "C:x.gguf", "x.gguf:stream", "dir/", ""])
def test_download_rejects_bad_remote_names(tmp_path: Path, bad: str):
    hub = HuggingFaceHub("http://127.0.0.1:9")
    with pytest.raises(HubError, match="non valido"):
        hub.download("org/repo", [RemoteFile(bad, 3, "")], tmp_path)
    with pytest.raises(HubError, match="non valido"):
        hub.download("org/repo", [RemoteFile(bad, 3, "")], tmp_path, overwrite=True)
    assert not list(tmp_path.rglob("*.part"))


def test_update_model_rejects_bad_names_before_touching_disk(tmp_path: Path):
    folder = tmp_path / "org__repo"
    folder.mkdir()
    (folder / "m.gguf").write_bytes(b"old")
    upd = ModelUpdate(folder / "m.gguf", "org/repo", model_updates.UPDATE_AVAILABLE,
                      remote_files=[RemoteFile("../evil.gguf", 3, "")])
    with pytest.raises(HubError, match="non valido"):
        update_model(upd, HuggingFaceHub("http://127.0.0.1:9"), tmp_path)
    assert (folder / "m.gguf").read_bytes() == b"old" and not (tmp_path / "evil.gguf").exists()


def test_list_gguf_skips_bad_names(monkeypatch):  # noqa: ANN001
    hub = HuggingFaceHub("http://127.0.0.1:9")

    class R:
        status_code = 200

        def raise_for_status(self) -> None: ...

        def json(self):  # noqa: ANN202
            return [{"type": "file", "path": p, "size": 1} for p in ("ok.gguf", "..\\x.gguf", "a/../b.gguf", "c:d.gguf")]

    monkeypatch.setattr(hub._session, "get", lambda *a, **k: R())
    assert [f.path for f in hub.list_gguf("org/repo")] == ["ok.gguf"]


def test_repo_names_validated(tmp_path: Path):
    assert valid_repo("unsloth/gemma-3-GGUF") and valid_repo("a/b.c_d")
    for bad in ("", "a", "a/b/c", "../x", "a/..", "a\\b/c", "a:b/c", "a/b c"):
        assert not valid_repo(bad)
    models = tmp_path / "models"
    (models / "a..__b").mkdir(parents=True)
    assert repo_from_folder(models / "a..__b" / "m.gguf", models) == "a../b"  # punti ordinari: nome valido
    (models / "..__b").mkdir()
    assert repo_from_folder(models / "..__b" / "m.gguf", models) == ""
    # solo il nome conta (su Windows una cartella con «:» non si può nemmeno creare)
    assert repo_from_folder(models / "a__b:c" / "m.gguf", models) == ""
