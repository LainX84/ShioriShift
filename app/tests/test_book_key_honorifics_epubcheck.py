"""Chiave per libro con impronta, politica sugli onorifici, validazione epubcheck, elenchi di parole."""

from pathlib import Path
import json
import sys
import zipfile

import pytest

from app.engine import epubcheck
from app.engine.epubcheck import CheckMessage, command_for, find_epubcheck, validate_translation
from app.engine.memory import TranslationMemory
from app.engine.prompts import HONORIFIC_POLICY, language_notes, system_prompt
from app.engine.spelling import SpellChecker, available, list_code
from app.engine.story_context import StoryContext
from app.engine.translator import TranslationJob
from app.epub.book import EpubBook
from app.settings import TranslationSettings
from app.tests.fakes import FakeClient

CONTAINER = """<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>"""
PAGE = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" lang="en"><head><title>c</title></head><body>{}</body></html>"""


def _epub(path: Path, title: str, paragraphs: list[str], identifier: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    ident = f'<dc:identifier id="uid">{identifier}</dc:identifier>' if identifier else ""
    opf = f"""<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{title}</dc:title><dc:language>en</dc:language>{ident}</metadata>
<manifest><item id="c0" href="Text/c0.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c0"/></spine></package>"""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", CONTAINER)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/Text/c0.xhtml", PAGE.format("".join(f"<p>{p}</p>" for p in paragraphs)))
    return path


# ------------------------------------------------------------------ book key
def test_book_key_tells_volumes_apart(tmp_path: Path):
    a = EpubBook.open(_epub(tmp_path / "a" / "Series - Author.epub", "Series Vol. 1", ["One."]))
    b = EpubBook.open(_epub(tmp_path / "b" / "Series - Author.epub", "Series Vol. 2", ["Two."]))
    assert a.path.stem == b.path.stem and a.book_key != b.book_key
    assert a.book_key.startswith("Series - Author_")
    # stesso libro in un'altra cartella: stessa chiave
    moved = EpubBook.open(_epub(tmp_path / "c" / "Series - Author.epub", "Series Vol. 1", ["One."]))
    assert moved.book_key == a.book_key


def test_book_key_uses_unique_identifier(tmp_path: Path):
    a = EpubBook.open(_epub(tmp_path / "a" / "x.epub", "Same title", ["1"], identifier="urn:uuid:1111"))
    b = EpubBook.open(_epub(tmp_path / "b" / "x.epub", "Same title", ["1"], identifier="urn:uuid:2222"))
    assert a.metadata.identifier == "urn:uuid:1111"
    assert a.book_key != b.book_key


def test_job_uses_book_key_in_memory(tmp_path: Path):
    book = EpubBook.open(_epub(tmp_path / "x.epub", "Book", ["Some words to translate here."]))
    mem = TranslationMemory(tmp_path / "tm.db")
    job = TranslationJob(book, FakeClient(), TranslationSettings(spell_check=False), mem, "fake", 8192)
    assert job.book_key == book.book_key
    assert job.run(tmp_path / "out.epub").completed
    assert mem.count_for_book(book.book_key) == job.total_segments >= 1


@pytest.fixture()
def state(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    monkeypatch.setenv("SHIORISHIFT_DATA", str(tmp_path / "data"))
    from app.gui.state import AppState

    return AppState()


def test_legacy_files_go_to_the_right_volume(tmp_path: Path, state):
    from app.paths import context_dir

    stem = "Series - Author"
    folder = context_dir()
    folder.mkdir(parents=True, exist_ok=True)
    StoryContext(title="Series Vol. 1", narrator="Hero").save(folder / f"{stem}_story_context.json")
    (folder / f"{stem}_glossary.json").write_text(json.dumps([{"source": "Mana", "target": "Mana"}]), encoding="utf-8")
    state.memory.put("k1", "src", "tgt", "m", "en", "it", stem)

    # il volume 2 con lo stesso nome di file non prende i file del volume 1
    vol2 = state.open_book(_epub(tmp_path / "v2" / f"{stem}.epub", "Series Vol. 2", ["Two."]))
    assert (folder / f"{stem}_story_context.json").exists()
    assert not state.book_glossary.terms
    assert state.memory.count_for_book(vol2.book_key) == 0

    vol1 = state.open_book(_epub(tmp_path / "v1" / f"{stem}.epub", "Series Vol. 1", ["One."]))
    assert not (folder / f"{stem}_story_context.json").exists()
    assert (folder / f"{vol1.book_key}_story_context.json").exists()
    assert [t.source for t in state.book_glossary.terms] == ["Mana"]
    assert state.story is not None and state.story.narrator == "Hero"
    assert state.memory.count_for_book(vol1.book_key) == 1 and state.memory.count_for_book(stem) == 0


# --------------------------------------------------------------- honorifics
def test_honorific_policy_in_prompt():
    keep = language_notes("English", "Italian", "Thanks, Kondo-senpai.")
    assert HONORIFIC_POLICY in keep
    adapt = language_notes("English", "Italian", "Thanks, Kondo-senpai.", honorifics="adapt")
    assert HONORIFIC_POLICY not in adapt and any("adapt them to Italian" in n for n in adapt)
    # niente onorifici nel testo: nessuna regola
    assert not any("honorific" in n.lower() for n in language_notes("English", "Italian", "Thanks.", honorifics="adapt"))
    prompt = system_prompt("Japanese", "Italian", "balanced", "", [], "", honorifics="adapt")
    assert "adapt them to Italian" in prompt


def test_honorific_policy_story_roundtrip_and_memory_key(tmp_path: Path):
    path = tmp_path / "ctx.json"
    StoryContext(honorifics="adapt").save(path)
    assert StoryContext.load(path).honorifics == "adapt"
    assert StoryContext.from_dict({"honorifics": "nonsense"}).honorifics == "keep"
    book = EpubBook.open(_epub(tmp_path / "h.epub", "Book", ["Thanks, Kondo-senpai, for everything.", "A normal line of text."]))
    mem = TranslationMemory(tmp_path / "tm.db")
    keys = {}
    for policy in ("keep", "adapt"):
        job = TranslationJob(book, FakeClient(), TranslationSettings(spell_check=False, use_story_context=False), mem,
                             "fake", 8192, story=StoryContext(honorifics=policy))
        job.prepare()
        segs = job.docs[0].document.segments
        keys[policy] = [job._tm_key(s) for s in segs]
    # segmento 0: il <title> del documento
    assert keys["keep"][1] != keys["adapt"][1]  # con onorifico: chiave diversa
    assert keys["keep"][2] == keys["adapt"][2]  # senza: la memoria resta valida


def test_context_page_honorific_combo(state, tmp_path: Path):
    from app.gui.page_context import ContextPage

    state.open_book(_epub(tmp_path / "p.epub", "Book", ["Line."]))
    page = ContextPage(state)
    assert page.honorifics.currentData() == "keep"
    page.honorifics.setCurrentIndex(page.honorifics.findData("adapt"))
    assert page.is_dirty()
    page.save()
    assert state.story.honorifics == "adapt"
    page.reload()
    assert page.honorifics.currentData() == "adapt" and not page.is_dirty()


# ----------------------------------------------------------------- epubcheck
FAKE = r'''
import json, sys, zipfile
args = sys.argv[1:]
epub, out = args[0], args[args.index("--json") + 1]
if "crash" in epub:
    sys.exit(2)
with zipfile.ZipFile(epub) as z:
    opf = z.read("OEBPS/content.opf").decode()
msgs = [{"ID": "RSC-005", "severity": "ERROR", "message": "Old problem", "locations": [{"path": "OEBPS/Text/c0.xhtml", "line": 3}]}]
if "<dc:language>it</dc:language>" in opf:  # EPUB tradotto: un errore in più e un avviso
    msgs.append({"ID": "OPF-007", "severity": "ERROR", "message": "New problem", "locations": [{"path": "OEBPS/content.opf", "line": 2}]})
    msgs.append({"ID": "HTM-999", "severity": "WARNING", "message": "Just a warning", "locations": []})
json.dump({"checker": {"checkerVersion": "5.9.9"}, "messages": msgs}, open(out, "w"))
'''


@pytest.fixture()
def fake_epubcheck(tmp_path: Path) -> Path:
    script = tmp_path / "fake_epubcheck.py"
    script.write_text(FAKE, encoding="utf-8")
    return script


def test_validate_reports_only_new_errors(tmp_path: Path, fake_epubcheck: Path):
    src = _epub(tmp_path / "o.epub", "Book", ["Some words to translate here."])
    job = TranslationJob(EpubBook.open(src), FakeClient(), TranslationSettings(spell_check=False), TranslationMemory(tmp_path / "tm.db"),
                         "fake", 8192)
    assert job.run(tmp_path / "out.epub").completed
    cmd = command_for(fake_epubcheck)
    result = validate_translation(cmd, tmp_path / "out.epub", src)
    assert [m.id for m in result.new_errors] == ["OPF-007"]
    assert result.original_errors == 1 and result.total_errors == 2 and result.version == "5.9.9"


def test_job_runs_epubcheck_when_configured(tmp_path: Path, fake_epubcheck: Path):
    src = _epub(tmp_path / "o.epub", "Book", ["Some words to translate here."])
    settings = TranslationSettings(spell_check=False, epubcheck_path=str(fake_epubcheck))
    job = TranslationJob(EpubBook.open(src), FakeClient(), settings, TranslationMemory(tmp_path / "tm.db"), "fake", 8192)
    assert job.run(tmp_path / "out.epub").completed
    msgs = [i.message for i in job.issues]
    assert any("OPF-007" in m and "New problem" in m for m in msgs)
    assert not any("RSC-005" in m or "HTM-999" in m for m in msgs)
    assert "OPF-007" in (tmp_path / "out_report.txt").read_text(encoding="utf-8")


def test_job_without_epubcheck_or_disabled(tmp_path: Path, fake_epubcheck: Path):
    src = _epub(tmp_path / "o.epub", "Book", ["Some words to translate here."])
    for settings in (TranslationSettings(spell_check=False),  # non installato
                     TranslationSettings(spell_check=False, epubcheck=False, epubcheck_path=str(fake_epubcheck))):
        job = TranslationJob(EpubBook.open(src), FakeClient(), settings, TranslationMemory(tmp_path / "tm.db"), "fake", 8192)
        assert job.run(tmp_path / "out.epub").completed
        assert not any("epubcheck" in i.message for i in job.issues)


def test_epubcheck_failure_is_reported(tmp_path: Path, fake_epubcheck: Path):
    src = _epub(tmp_path / "o.epub", "Book", ["Some words to translate here."])
    settings = TranslationSettings(spell_check=False, epubcheck_path=str(fake_epubcheck))
    job = TranslationJob(EpubBook.open(src), FakeClient(), settings, TranslationMemory(tmp_path / "tm.db"), "fake", 8192)
    assert job.run(tmp_path / "crash.epub").completed  # il libro viene comunque scritto
    assert any("epubcheck non riuscito" in i.message or "epubcheck failed" in i.message for i in job.issues)


def test_command_for(tmp_path: Path, monkeypatch):
    jar = tmp_path / "epubcheck.jar"
    jar.write_bytes(b"PK")
    monkeypatch.setattr(epubcheck, "_java", lambda: None)
    assert command_for(jar) is None  # niente Java
    monkeypatch.setattr(epubcheck, "_java", lambda: "/usr/bin/java")
    assert command_for(jar) == ["/usr/bin/java", "-jar", str(jar)]
    assert command_for(tmp_path) == ["/usr/bin/java", "-jar", str(jar)]  # cartella con epubcheck.jar
    assert command_for(tmp_path / "missing.jar") is None
    script = tmp_path / "check.py"
    script.write_text("", encoding="utf-8")
    assert command_for(script) == [sys.executable, str(script)]


@pytest.mark.real_epubcheck_lookup
def test_find_epubcheck_env(tmp_path: Path, monkeypatch, fake_epubcheck: Path):
    monkeypatch.setenv("EPUBCHECK", str(fake_epubcheck))
    assert find_epubcheck() == [sys.executable, str(fake_epubcheck)]
    assert find_epubcheck(str(tmp_path / "nope.jar"))[-1] == str(fake_epubcheck)  # percorso sbagliato: si passa oltre


def test_check_message_signature():
    a = CheckMessage("RSC-005", "ERROR", "msg", "a.xhtml", 3)
    b = CheckMessage("RSC-005", "ERROR", "msg", "a.xhtml", 9)
    assert a.signature == b.signature and a.is_error
    assert not CheckMessage("X", "WARNING", "m").is_error


# ---------------------------------------------------------------- word lists
@pytest.mark.parametrize("code", ["it", "en", "fr", "es", "pt", "de", "nl", "pt-BR"])
def test_word_lists_shipped(code: str):
    assert available(code)
    assert SpellChecker.for_language(code) is not None


def test_list_code_aliases():
    assert list_code("pt-BR") == "pt" and list_code("no") == "nb" and list_code("it") == "it"


@pytest.mark.parametrize("code, words, good, bad", [
    ("en", {"walk", "happy", "stop", "pretty", "write", "quick", "teach", "run"},
     ["walked", "unhappy", "stopped", "prettiest", "rewrite", "quickly"], ["teached", "runned", "walkked", "quickkly"]),
    ("fr", {"parler", "finir", "vendre", "cheval", "rapide", "prendre"},
     ["parlèrent", "finissaient", "vendraient", "chevaux", "rapidement"], ["prendu", "parlerrent"]),
    ("es", {"caminar", "comer", "diciendo", "rápido", "casa", "poner"},
     ["caminábamos", "diciéndole", "rápidamente", "casitas", "cómelo"], ["ponido", "caminabamoss"]),
    ("pt", {"caminhar", "animal", "coração", "fazer", "bonito"},
     ["caminhávamos", "animais", "corações", "bonitinha"], ["fazido"]),
    ("de", {"arbeit", "zimmer", "haus", "tür", "schlüssel", "machen", "gewöhnlich"},
     ["arbeitszimmer", "haustürschlüssel", "ungewöhnlicher", "machten"], ["machtenn"]),
    ("nl", {"mogelijk", "fiets", "stalling", "werken", "huis"},
     ["onmogelijk", "fietsenstalling", "werkten"], ["werktenn"]),
])
def test_light_morphology(code: str, words: set[str], good: list[str], bad: list[str]):
    sc = SpellChecker(code, frozenset(words))
    assert [w for w in good if not sc.known(w)] == []
    assert [w for w in bad if sc.known(w)] == []


def test_english_list_flags_invented_forms():
    sc = SpellChecker.for_language("en")
    assert sc.suspicious("He teached me and he walked away quickly.") == ["teached"]


def test_settings_page_epubcheck(state, fake_epubcheck: Path):
    from app.gui.page_settings import SettingsPage

    page = SettingsPage(state)
    assert page.epubcheck.isChecked()
    assert "github.com/w3c/epubcheck" in page.epubcheck_status.text()  # non installato (ricerca disattivata nei test)
    page.epubcheck_path.setText(str(fake_epubcheck))
    page.epubcheck_path.editingFinished.emit()
    assert state.settings.translation.epubcheck_path == str(fake_epubcheck)
    assert str(fake_epubcheck) in page.epubcheck_status.text()
    page.epubcheck.setChecked(False)
    assert state.settings.translation.epubcheck is False and not page.epubcheck_path.isEnabled()


def test_has_honorifics_japanese():
    from app.engine.prompts import has_honorifics, uses_honorifics

    assert uses_honorifics("Japanese", "今日は晴れ。")  # le regole del prompt valgono sempre per il giapponese
    assert not has_honorifics("Japanese", "今日は晴れ。")  # ma la chiave della memoria cambia solo con un onorifico
    assert has_honorifics("Japanese", "田中さん、おはよう。") and has_honorifics("Japanese", "近藤先輩！")
    assert has_honorifics("English", "Thanks, Kondo-senpai.") and not has_honorifics("English", "Thanks.")


def test_bat_wrapper_gets_safe_arguments(tmp_path: Path, monkeypatch):
    captured: list[list[str]] = []

    def fake_run(args, timeout, cancel):
        captured.append(list(args))
        out = Path(args[args.index("--json") + 1])
        out.write_text(json.dumps({"messages": []}), encoding="utf-8")
        return 0, ""

    monkeypatch.setattr(epubcheck, "_run", fake_run)
    src = _epub(tmp_path / "Spice & Wolf.epub", "Book", ["One."])
    bat = tmp_path / "epubcheck.bat"
    bat.write_text("", encoding="utf-8")
    result = epubcheck.run_epubcheck([str(bat)], src)
    assert result.messages == []
    passed = captured[0][1]
    assert "&" not in passed and passed.endswith(".epub") and not Path(passed).exists()  # copia temporanea, poi tolta
    # un eseguibile normale riceve il percorso vero
    epubcheck.run_epubcheck([sys.executable], src)
    assert captured[1][1] == str(src)
    # script in una cartella con caratteri pericolosi: rifiutato invece di eseguirlo
    weird = tmp_path / "a&b"
    weird.mkdir()
    bad = weird / "epubcheck.cmd"
    bad.write_text("", encoding="utf-8")
    with pytest.raises(epubcheck.EpubcheckError):
        epubcheck.run_epubcheck([str(bad)], src)
    assert len(captured) == 2


@pytest.mark.parametrize("arg, ok", [
    (r"C:\Users\RUNNER~1\AppData\Local\Temp\shiorishift_epubcheck_x.epub", True),  # nome breve di Windows
    (r"C:\Program Files (x86)\epubcheck\epubcheck.bat", True),
    (r"C:\Users\magri\Visual Studio Code\ShioriShift\x.epub", True),
    ("Spice & Wolf.epub", False), ("a|b", False), ("50%off", False), ("a^b", False), ('a"b', False),
    ("a,b", False), ("a;b", False), ("a=b", False), ("a!b", False), ("a<b", False),
])
def test_safe_script_arguments(arg: str, ok: bool):
    assert bool(epubcheck._SAFE_ARG.match(arg)) is ok


def test_epubcheck_can_be_cancelled(tmp_path: Path):
    import threading
    import time

    slow = tmp_path / "slow_epubcheck.py"
    slow.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    cancel = threading.Event()
    threading.Timer(0.3, cancel.set).start()
    start = time.monotonic()
    with pytest.raises(epubcheck.EpubcheckCancelled):
        epubcheck.run_epubcheck(command_for(slow), tmp_path / "x.epub", cancel=cancel)
    assert time.monotonic() - start < 10
    with pytest.raises(epubcheck.EpubcheckError, match="entro"):
        epubcheck.run_epubcheck(command_for(slow), tmp_path / "x.epub", timeout=0.6)
