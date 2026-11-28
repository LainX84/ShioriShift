from pathlib import Path
import zipfile

import pytest

from app.engine.glossary import Glossary, GlossaryTerm
from app.engine.memory import TranslationMemory
from app.engine.prompts import parse_segments
from app.engine.story_context import StoryContext
from app.engine.translator import TranslationJob
from app.epub.book import EpubBook
from app.settings import TranslationSettings, _migrate_v1
from app.tests.fakes import FakeClient

CHAPTER = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" lang="en"><head><title>One</title></head><body>
{}
</body></html>"""


def make_epub(path: Path, paragraphs: int = 60) -> Path:
    body = "\n".join(f"<p>Paragraph number {i} talks about <em>magic</em> and mana.</p>" for i in range(paragraphs))
    opf = """<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Test Book</dc:title><dc:language>en</dc:language></metadata>
<manifest><item id="c1" href="Text/c1.xhtml" media-type="application/xhtml+xml"/>
<item id="img" href="Images/cover.jpg" media-type="image/jpeg" properties="cover-image"/></manifest>
<spine><itemref idref="c1"/></spine></package>"""
    container = """<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>"""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", container)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/Text/c1.xhtml", CHAPTER.format(body))
        z.writestr("OEBPS/Images/cover.jpg", b"\xff\xd8fakejpeg")
    return path


def test_glossary_whole_words():
    g = Glossary([GlossaryTerm("mana", "mana"), GlossaryTerm("Magic Stone", "Pietra Magica"), GlossaryTerm("magic", "magia")])
    found = {t.source for t in g.find_in("He will manage the Magic Stones.")}
    assert found == {"Magic Stone"}
    assert {t.source for t in g.find_in("Mana and magic")} == {"mana", "magic"}


def test_parse_segments_tolerant():
    text = 'Sure!\n<seg id="1">Uno</seg>\n<seg id=2>Due\n<seg id="3">Tre</seg>'
    assert parse_segments(text, [1, 2, 3]) == {1: "Uno", 2: "Due", 3: "Tre"}
    assert parse_segments("Solo testo", [1]) == {1: "Solo testo"}


@pytest.mark.parametrize("tail", ["</", "</s", "</se", "</seg", "<", "</ seg>", "< /seg>"])
def test_parse_segments_partial_close(tail: str):
    # Gemma a volte chiude con "…</" invece di "…</seg>" (visto in Magirevo v01).
    text = f'<seg id="1">Ed è così che inizia la sua storia…{tail}\n<seg id="2">Due</seg>'
    assert parse_segments(text, [1, 2]) == {1: "Ed è così che inizia la sua storia…", 2: "Due"}
    assert parse_segments(f'<seg id="1">Fine…{tail}', [1]) == {1: "Fine…"}


def test_validate_rejects_tag_fragments(tmp_path: Path):
    from app.epub.segmenter import XhtmlDocument

    doc = XhtmlDocument("c.xhtml", CHAPTER.format("<p>This is how her tale begins…</p><p>If a &lt; b then go.</p>").encode())
    job = TranslationJob(EpubBook.open(make_epub(tmp_path / "b.epub")), FakeClient(), TranslationSettings(),
                         TranslationMemory(tmp_path / "tm.db"), "fake", 8192)
    body = [s for s in doc.segments if "tale" in s.source][0]
    assert job._validate(body, "Ed è così che inizia la sua storia…</") is not None
    assert job._validate(body, "Ed è così che inizia la sua storia…") is None
    lt = [s for s in doc.segments if "go" in s.source][0]
    assert job._validate(lt, "Se a < b allora vai.") is None  # "<" legittimo del sorgente


@pytest.mark.parametrize("chaos", [0.0, 0.5])
def test_translation_never_crashes(tmp_path: Path, chaos: float):
    src = make_epub(tmp_path / "book.epub")
    mem = TranslationMemory(tmp_path / "tm.db")
    job = TranslationJob(EpubBook.open(src), FakeClient(chaos=chaos), TranslationSettings(), mem, "fake", 8192)
    result = job.run(tmp_path / "out.epub")
    assert result.completed and result.output_path and result.output_path.exists()
    with zipfile.ZipFile(result.output_path) as z:
        assert z.namelist()[0] == "mimetype"
        html = z.read("OEBPS/Text/c1.xhtml").decode()
        assert "it_Paragraph" in html and 'lang="it"' in html
        assert z.read("OEBPS/Images/cover.jpg") == b"\xff\xd8fakejpeg"
        assert "<dc:language>it</dc:language>" in z.read("OEBPS/content.opf").decode()
    if chaos == 0.0:
        assert not result.issues


def test_resume_uses_memory(tmp_path: Path):
    src = make_epub(tmp_path / "book.epub")
    mem = TranslationMemory(tmp_path / "tm.db")
    client = FakeClient()
    TranslationJob(EpubBook.open(src), client, TranslationSettings(), mem, "fake", 8192).run(tmp_path / "a.epub")
    calls = client.calls
    result = TranslationJob(EpubBook.open(src), client, TranslationSettings(), mem, "fake", 8192).run(tmp_path / "b.epub")
    assert client.calls == calls
    assert result.from_memory == result.segments


def test_cancel_stops_cleanly(tmp_path: Path):
    src = make_epub(tmp_path / "book.epub", 200)
    job = TranslationJob(EpubBook.open(src), FakeClient(), TranslationSettings(quality="quality"), TranslationMemory(tmp_path / "tm.db"), "fake", 8192)
    job.cancel_event.set()
    result = job.run(tmp_path / "out.epub")
    assert not result.completed and result.output_path is None


def test_story_context_v1_compat():
    data = {
        "narrator": "Anisphia Wynn Palettia", "narrator_gender": "female", "point_of_view": "first_person",
        "characters": [{"name": "Anisphia Wynn Palettia", "gender": "female"}, {"name": "Algard Von Palettia", "gender": "male"},
                       {"name": "Anisphia Wynn Palettia", "gender": "female"}],
        "glossary": {"magic": "a long definition that is not a translation at all and should be dropped"},
    }
    ctx = StoryContext.from_dict(data)
    assert len(ctx.characters) == 2 and ctx.terms == {}
    block = ctx.render("Algard smiled at Anisphia.", "Italian")
    assert "feminine" in block and "Algard Von Palettia: male" in block
    assert "Palettia =>" not in block  # cognome ambiguo non usato come chiave


def test_settings_migration_v1():
    s = _migrate_v1({"source_language": "English", "target_language": "Italian",
                     "llm": {"provider": "lm_studio", "model_name": "qwen", "lmstudio_endpoint": "http://1.2.3.4:1234", "context_size": 4096}})
    assert s.engine.provider == "lmstudio" and s.engine.lmstudio_url == "http://1.2.3.4:1234/v1"
    assert s.engine.context_size == 8192 and s.translation.target_language == "it"


def test_translate_title_in_metadata(tmp_path: Path):
    src = make_epub(tmp_path / "book.epub")
    with zipfile.ZipFile(src, "a") as z:  # NCX con il titolo del libro
        z.writestr("OEBPS/toc.ncx", '<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
                   "<docTitle><text>Test Book</text></docTitle><navMap><navPoint id='n1'><navLabel><text>Chapter One</text>"
                   "</navLabel><content src='Text/c1.xhtml'/></navPoint></navMap></ncx>")
    data = zipfile.ZipFile(src).read("OEBPS/content.opf").decode().replace(
        "</manifest>", '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/></manifest>')
    rebuilt = tmp_path / "book2.epub"
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(rebuilt, "w") as b:
        for info in a.infolist():
            b.writestr(info, data if info.filename == "OEBPS/content.opf" else a.read(info.filename))
    mem = TranslationMemory(tmp_path / "tm.db")
    off = TranslationJob(EpubBook.open(rebuilt), FakeClient(), TranslationSettings(), mem, "fake", 8192).run(tmp_path / "a.epub")
    assert "<dc:title>Test Book</dc:title>" in zipfile.ZipFile(off.output_path).read("OEBPS/content.opf").decode()
    on = TranslationJob(EpubBook.open(rebuilt), FakeClient(), TranslationSettings(translate_title=True), mem, "fake", 8192).run(tmp_path / "b.epub")
    with zipfile.ZipFile(on.output_path) as z:
        assert "<dc:title>it_Test it_Book</dc:title>" in z.read("OEBPS/content.opf").decode()
        assert "<text>it_Test it_Book</text>" in z.read("OEBPS/toc.ncx").decode()
    assert not on.issues


def _with_files(src: Path, dest: Path, extra: dict[str, str]) -> Path:
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(dest, "w") as b:
        for info in a.infolist():
            b.writestr(info, a.read(info.filename))
        for name, data in extra.items():
            b.writestr(name, data)
    return dest


ENC = ('<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container" xmlns:enc="http://www.w3.org/2001/04/xmlenc#">'
       '<enc:EncryptedData><enc:EncryptionMethod Algorithm="{}"/></enc:EncryptedData></encryption>')


def test_drm_protected_epub_is_refused(tmp_path: Path):
    from app.epub.book import DrmProtectedError

    src = make_epub(tmp_path / "book.epub", 2)
    fonts = _with_files(src, tmp_path / "fonts.epub", {"META-INF/encryption.xml": ENC.format("http://www.idpf.org/2008/embedding")})
    assert EpubBook.open(fonts).spine  # offuscamento dei font: non è DRM
    adept = _with_files(src, tmp_path / "adept.epub", {"META-INF/encryption.xml": ENC.format("http://www.w3.org/2001/04/xmlenc#aes128-cbc"),
                                                       "META-INF/rights.xml": "<rights/>"})
    lcp = _with_files(src, tmp_path / "lcp.epub", {"META-INF/license.lcpl": "{}"})
    for book in (adept, lcp):
        with pytest.raises(DrmProtectedError):
            EpubBook.open(book)
