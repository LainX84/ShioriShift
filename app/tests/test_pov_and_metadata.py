"""Narratore di capitolo (cambi di punto di vista), glossario con maiuscole esatte, descrizione nei metadati,
regola dei tempi narrativi in italiano."""

from pathlib import Path
import zipfile

from lxml import etree
import pytest

from app.engine.glossary import Glossary, GlossaryTerm
from app.engine.memory import TranslationMemory
from app.engine.prompts import LANGUAGE_NOTES, REVIEW_NOTES
from app.engine.story_context import Character, StoryContext, pov_label, role_gender
from app.engine.translator import TranslationJob
from app.epub.book import EpubBook
from app.settings import TranslationSettings
from app.tests.fakes import FakeClient

CONTAINER = """<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>"""
PAGE = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" lang="en"><head><title>c</title></head><body>
{}
</body></html>"""


def _epub(path: Path, chapters: list[list[str]], description: str = "") -> Path:
    items = "".join(f'<item id="c{i}" href="Text/c{i}.xhtml" media-type="application/xhtml+xml"/>' for i in range(len(chapters)))
    spine = "".join(f'<itemref idref="c{i}"/>' for i in range(len(chapters)))
    desc = f"<dc:description>{description}</dc:description>" if description else ""
    opf = f"""<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Book</dc:title><dc:language>en</dc:language>{desc}</metadata>
<manifest>{items}</manifest><spine>{spine}</spine></package>"""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", CONTAINER)
        z.writestr("OEBPS/content.opf", opf)
        for i, paras in enumerate(chapters):
            z.writestr(f"OEBPS/Text/c{i}.xhtml", PAGE.format("\n".join(f"<p>{p}</p>" for p in paras)))
    return path


class RecordingClient(FakeClient):
    """FakeClient che ricorda (prompt di sistema, messaggio utente) di ogni richiesta."""

    def __init__(self) -> None:
        super().__init__()
        self.requests: list[tuple[str, str]] = []

    def chat(self, messages, params, cancel=None, on_token=None):
        self.requests.append((messages[0]["content"], messages[-1]["content"]))
        return super().chat(messages, params, cancel, on_token)


def _story() -> StoryContext:
    return StoryContext(
        narrator="Eiji Aono", narrator_gender="male", point_of_view="first_person",
        characters=[Character("Eiji Aono", "male"), Character("Miyuki Amada", "female"), Character("Ai Ichijo", "female"),
                    Character("Tachibana", "female"), Character("Seiji Kondo", "male"), Character("Aida", "male")],
    )


# ------------------------------------------------------------------ pov_label
@pytest.mark.parametrize("text, name", [
    ("—Miyuki’s Perspective—", "Miyuki"),
    ("— Miyuki's POV —", "Miyuki"),
    ("School Rooftop (Miyuki’s Perspective)", "Miyuki"),
    ("—A certain location in Tokyo (Secretary-General Ugaki’s Perspective)—", "Secretary-General Ugaki"),
    ("—Tachibana, Club President’s Perspective—", "Tachibana, Club President"),
    ("Side: Kondo", "Kondo"),
    ("Kondo side", "Kondo"),
    ("＜美雪視点＞", "美雪"),
    ("〜美雪side〜", "美雪"),
])
def test_pov_label_headers(text: str, name: str):
    assert pov_label(text) == name


@pytest.mark.parametrize("text", [
    "It was Miyuki's perspective.",  # frase, non intestazione
    "I looked from her side",
    "Seen from the other side",
    "Episode 250 Miyuki'S Reality & Welcome Home",
    "※",
    "He shook his head, disheveling his hair, and looked at it from Kondo's perspective without saying a word",
])
def test_pov_label_ignores_prose(text: str):
    assert pov_label(text) is None


def test_resolve_pov():
    story = _story()
    miyuki = story.resolve_pov("Miyuki")
    assert miyuki is not None and (miyuki.name, miyuki.gender) == ("Miyuki Amada", "female")
    assert story.resolve_pov("Eiji") is None  # narratore principale
    assert story.resolve_pov("Eiji Aono") is None
    tachibana = story.resolve_pov("Tachibana, Club President")
    assert tachibana is not None and tachibana.gender == "female"
    # un parente del personaggio nominato: vale il ruolo, non il personaggio
    assert story.resolve_pov("Aida Mother").gender == "female"
    assert story.resolve_pov("Kondo’s Father").gender == "male"
    # nome proprio breve, prefissi e alias di ruolo
    assert story.resolve_pov("Ai").name == "Ai Ichijo"
    assert story.resolve_pov("A few days ago, Ai").name == "Ai Ichijo"
    story.characters[3].aliases.append("Club President")
    assert story.resolve_pov("From the Club President").name == "Tachibana"
    unknown = story.resolve_pov("Club Member A")
    assert unknown is not None and unknown.gender == "unknown"
    assert role_gender("Prime Minister") == "unknown"


def test_render_pov_replaces_main_narrator():
    story = _story()
    main = story.render("I sighed.", "Italian")
    assert "masculine" in main
    block = story.render("I sighed.", "Italian", pov=story.resolve_pov("Miyuki"))
    assert "feminine" in block and "masculine" not in block and "not by the main narrator Eiji Aono" in block
    unknown = story.render("I sighed.", "Italian", pov=story.resolve_pov("Club Member A"))
    assert "do not assume the main narrator's gender" in unknown and "masculine" not in unknown


# ------------------------------------------------------------- job with POV
def _job(tmp_path: Path, chapters: list[list[str]], client: FakeClient, story: StoryContext | None = None,
         **settings) -> TranslationJob:
    book = EpubBook.open(_epub(tmp_path / "b.epub", chapters))
    ts = TranslationSettings(spell_check=False, **settings)
    return TranslationJob(book, client, ts, TranslationMemory(tmp_path / "tm.db"), "fake", 8192,
                          story=story or _story())


def test_pov_reaches_the_prompt_and_splits_batches(tmp_path: Path):
    chapters = [
        ["Chapter 1", "I am Eiji and I waited at the station for a long time."],
        ["Chapter 2", "—Miyuki’s Perspective—", "I stayed in my room all day, trembling.", "Ritsu called me twice.",
         "—Kondo’s Perspective—", "I was back in the detention cell."],
    ]
    client = RecordingClient()
    job = _job(tmp_path, chapters, client)
    result = job.run(tmp_path / "out.epub")
    assert result.completed
    by_text = {}
    for system, user in client.requests:
        for para in ("I am Eiji", "I stayed in my room", "Ritsu called me", "detention cell"):
            if para in user:
                by_text[para] = system
    assert "masculine" in by_text["I am Eiji"] and "feminine" not in by_text["I am Eiji"]
    assert "Miyuki Amada" in by_text["I stayed in my room"] and "feminine" in by_text["I stayed in my room"]
    assert "feminine" in by_text["Ritsu called me"]
    assert "Seiji Kondo" in by_text["detention cell"] and "masculine" in by_text["detention cell"]
    # nessuna richiesta mescola Miyuki e Kondo (i paragrafi precedenti come contesto sì: sono già tradotti)
    asked = [u.split("Translate into", 1)[-1] for _, u in client.requests]
    assert not any("trembling" in u and "detention" in u for u in asked)


def test_pov_resets_at_each_chapter_and_changes_memory_key(tmp_path: Path):
    same = "I stayed in my room all day, trembling."
    chapters = [["—Miyuki’s Perspective—", same], ["Chapter 3", same]]
    job = _job(tmp_path, chapters, RecordingClient())
    job.prepare()
    seg_pov = job.docs[0].document.segments[1]
    seg_main = job.docs[1].document.segments[1]
    assert job._pov[id(seg_pov)].name == "Miyuki Amada"
    assert id(seg_main) not in job._pov
    # stesso testo, narratori diversi: due voci diverse nella memoria
    assert job._tm_key(seg_pov) != job._tm_key(seg_main)


def test_unknown_pov_gender_is_reported(tmp_path: Path):
    chapters = [["—Club Member A’s Perspective—", "I arrived at the place specified by the Club President."]]
    job = _job(tmp_path, chapters, RecordingClient())
    job.prepare()
    assert any("Club Member A" in i.message for i in job.issues)


def test_pov_without_story_context(tmp_path: Path):
    chapters = [["—Aida Mother’s Perspective—", "I was so worried about my son that I could not sleep."]]
    client = RecordingClient()
    job = _job(tmp_path, chapters, client, use_story_context=False)
    assert job.run(tmp_path / "out.epub").completed
    system = next(s for s, u in client.requests if "worried" in u)
    assert "feminine" in system


def test_editor_retranslation_gets_the_narrator(tmp_path: Path):
    from app.epub.segmenter import XhtmlDocument

    chapters = [["—Miyuki’s Perspective—", "I stayed in my room all day, trembling."]]
    client = RecordingClient()
    job = _job(tmp_path, chapters, client)
    # l'editor legge il segmento per conto suo, senza prepare()
    book = job.book
    href = book.text_documents()[0].href
    seg = XhtmlDocument(href, book.read(href)).segments[1]
    text, problem = job.translate_one(seg)
    assert text and problem is None
    assert "feminine" in client.requests[-1][0]


# --------------------------------------------------------------- glossary
def test_glossary_match_case():
    g = Glossary([GlossaryTerm("Senior", "Senpai", match_case=True)])
    assert [x.source for x in g.find_in("Thank you, Senior. For walking me home.")] == ["Senior"]
    assert g.find_in("I went with my senior to the club.") == []
    assert g.find_in("a third-year senior") == []
    assert [x.source for x in g.find_in("Senior's house")] == ["Senior"]
    assert g.missing_in("Thank you, Senior.", "Grazie, Senpai.") == []
    assert [x.source for x in g.missing_in("Thank you, Senior.", "Grazie, anziano.")] == ["Senior"]
    # «Senior» con maiuscole esatte e «senior» normale convivono
    both = Glossary([GlossaryTerm("Senior", "Senpai", match_case=True), GlossaryTerm("senior", "studente più grande")])
    assert len(both.terms) == 2
    assert [x.target for x in both.find_in("Thank you, Senior.")] == ["Senpai"]


def test_glossary_match_case_roundtrip(tmp_path: Path):
    path = tmp_path / "g.json"
    Glossary([GlossaryTerm("Senior", "Senpai", match_case=True), GlossaryTerm("mana", "mana")]).save(path)
    loaded = {x.source: x.match_case for x in Glossary.load(path).terms}
    assert loaded == {"Senior": True, "mana": False}


def test_glossary_signature_unchanged_without_match_case():
    # i termini esistenti mantengono la stessa firma: la memoria di traduzione non viene invalidata
    import hashlib

    g = Glossary([GlossaryTerm("Mana Blade", "Lama di Mana")])
    expected = hashlib.sha1("mana blade=Lama di Mana".encode()).hexdigest()[:10]
    assert g.signature("The Mana Blade shone.") == expected


# ------------------------------------------------------------ description
def _opf_description(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("OEBPS/content.opf"))
    el = root.find(".//{http://purl.org/dc/elements/1.1/}description")
    return el.text or ""


def test_description_is_translated(tmp_path: Path):
    desc = "&lt;p&gt;Aono Eiji, an ordinary student &amp;amp; friend.&lt;/p&gt;&lt;p&gt;Life reversal begins.&lt;/p&gt;"
    src = _epub(tmp_path / "d.epub", [["Some text to translate here."]], description=desc)
    book = EpubBook.open(src)
    assert book.metadata.description.startswith("<p>Aono Eiji")
    job = TranslationJob(book, FakeClient(), TranslationSettings(spell_check=False),
                         TranslationMemory(tmp_path / "tm.db"), "fake", 8192)
    result = job.run(tmp_path / "out.epub")
    assert result.completed
    out = _opf_description(tmp_path / "out.epub")
    assert out == "<p>it_Aono it_Eiji, it_an it_ordinary it_student &amp; it_friend.</p><p>it_Life it_reversal it_begins.</p>"


def test_plain_description_and_same_language(tmp_path: Path):
    src = _epub(tmp_path / "d.epub", [["Some text to translate here."]], description="A plain blurb.")
    job = TranslationJob(EpubBook.open(src), FakeClient(), TranslationSettings(spell_check=False),
                         TranslationMemory(tmp_path / "tm.db"), "fake", 8192)
    assert job.run(tmp_path / "out.epub").completed
    assert _opf_description(tmp_path / "out.epub") == "it_A it_plain it_blurb."
    # stessa lingua: nessuna richiesta per la descrizione
    job2 = TranslationJob(EpubBook.open(src), FakeClient(), TranslationSettings(spell_check=False, target_language="en"),
                          TranslationMemory(tmp_path / "tm2.db"), "fake", 8192)
    assert job2._translate_description() is None


# ---------------------------------------------------------------- prompts
def test_italian_narrative_tense_rule():
    assert "passato remoto" in LANGUAGE_NOTES["Italian"]
    assert "never switch to the passato prossimo" in LANGUAGE_NOTES["Italian"]
    assert "sono rimasta" in REVIEW_NOTES["Italian"] and "un idolo" in REVIEW_NOTES["Italian"]


# ------------------------------------------------------------- glossary page
def test_glossary_page_match_case_column(tmp_path: Path, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from app.gui.page_glossary import GlossaryPage
    from app.gui.state import AppState

    QApplication.instance() or QApplication([])
    monkeypatch.setenv("SHIORISHIFT_DATA", str(tmp_path / "data"))
    state = AppState()
    state.save_global_glossary([GlossaryTerm("Senior", "Senpai", match_case=True), GlossaryTerm("mana", "mana")])
    page = GlossaryPage(state)
    rows = {page.table.item(r, 0).text(): page.table.item(r, 3).checkState() for r in range(page.table.rowCount())}
    assert rows == {"mana": Qt.CheckState.Unchecked, "Senior": Qt.CheckState.Checked}
    # togliere la spunta salva il termine senza maiuscole esatte
    row = next(r for r in range(page.table.rowCount()) if page.table.item(r, 0).text() == "Senior")
    page.table.item(row, 3).setCheckState(Qt.CheckState.Unchecked)
    assert {t.source: t.match_case for t in state.global_glossary.terms} == {"mana": False, "Senior": False}
    page.add_row()
    assert page.table.item(page.table.rowCount() - 1, 3).checkState() == Qt.CheckState.Unchecked
