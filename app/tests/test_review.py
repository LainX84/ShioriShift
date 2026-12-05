"""Controlli aggiunti dopo la revisione di Magirevo v02 (EN → IT): ortografia, revisione mirata,
glossario più severo, apostrofi a fine parola, titoli nobiliari e revisione affiancata."""

from pathlib import Path
import zipfile

from app.engine.glossary import Glossary, GlossaryTerm
from app.engine.memory import TranslationMemory
from app.engine.prompts import review_system_prompt, system_prompt
from app.engine.review_export import export_review, pair_segments, run_checks
from app.engine.spelling import SpellChecker, frequent_words
from app.engine.translator import TranslationJob
from app.engine.typography import TypographyStyle, normalize
from app.epub.book import EpubBook
from app.settings import TranslationSettings
from app.tests.fakes import SEG, FakeClient
from app.tests.test_quality import _epub_with

CURLY = TypographyStyle(double_quotes="curly", ellipsis="…", apostrophe="’", spaced_dash=False)


# ---------------------------------------------------------------- ortografia
def test_spelling_flags_invented_words_only():
    sc = SpellChecker.for_language("it")
    assert sc is not None
    text = "Dopo quell’episodio, io e Allie ci allanammo. Non rincorriromi così!"
    assert sc.suspicious(text, "After that, Allie and I grew distant.") == ["allanammo", "rincorriromi"]
    # coniugazioni rare, enclitici, plurali in -che e passati remoti forti sono parole vere
    ok = "Ci allontanammo per rinchiuderla; le creature vampiriche socchiusero gli occhi e Presupposi tutto."
    assert sc.suspicious(ok) == []


def test_spelling_skips_names_source_words_and_interjections():
    sc = SpellChecker.for_language("it")
    assert sc.suspicious("Parlai con Tiltyx e la magicite brillò. Aaaaahhh!", "Tiltyx and the magicite") == []
    assert sc.suspicious("Ho visto Navrex ieri.") == []  # maiuscola a metà frase: nome proprio
    assert sc.suspicious("Studiologia magica.", extra=["studiologia"]) == []


def test_frequent_words_are_intentional_terms():
    assert "magicologia" in frequent_words(["La magicologia."] * 3)
    assert "magicologia" not in frequent_words(["La magicologia."] * 2)


# ------------------------------------------------------- revisione mirata
class TypoClient(FakeClient):
    """Traduce con un refuso; la revisione (richiesta con <src>) lo corregge."""

    def __init__(self) -> None:
        super().__init__()
        self.reviews: list[str] = []

    def chat(self, messages, params, cancel=None, on_token=None):
        self.calls += 1
        user = messages[-1]["content"]
        if "<src id=" in user:
            self.reviews.append(user)
            return "\n".join(f'<seg id="{sid}">{text.replace("allanammo", "allontanammo")}</seg>'
                             for sid, text in SEG.findall(user))
        return "\n".join(f'<seg id="{sid}">Dopo quell’episodio, io e Allie ci allanammo.</seg>'
                         for sid, _ in SEG.findall(user.split("Translate into", 1)[-1]))


def _job(tmp_path: Path, client, **settings) -> TranslationJob:
    src = _epub_with(tmp_path, "<p>After that, Allie and I grew distant.</p>")
    mem = TranslationMemory(tmp_path / "tm.db")
    ts = TranslationSettings(translator_credit=False, **settings)
    return TranslationJob(EpubBook.open(src), client, ts, mem, "fake", 8192)


def test_targeted_review_fixes_invented_word(tmp_path: Path):
    client = TypoClient()
    result = _job(tmp_path, client).run(tmp_path / "out.epub")
    page = zipfile.ZipFile(result.output_path).read("OEBPS/Text/c1.xhtml").decode()
    assert "ci allontanammo" in page and "allanammo" not in page
    assert client.reviews and all("allanammo" in r for r in client.reviews)
    assert not [i for i in result.issues if "inesistenti" in i.message]


def test_spelling_issue_reported_without_targeted_review(tmp_path: Path):
    client = TypoClient()
    result = _job(tmp_path, client, review_flagged=False).run(tmp_path / "out.epub")
    assert not client.reviews
    issue = next(i for i in result.issues if "inesistenti" in i.message)
    assert "allanammo" in issue.message and issue.kind == "segment" and issue.index == 0


def test_spell_check_off(tmp_path: Path):
    result = _job(tmp_path, TypoClient(), spell_check=False).run(tmp_path / "out.epub")
    assert not [i for i in result.issues if "inesistenti" in i.message]


# ------------------------------------------------------------------ glossario
def test_glossary_words_must_be_adjacent():
    g = Glossary([GlossaryTerm("Royal Aristocratic Academy", "Accademia Reale"),
                  GlossaryTerm("Mana Blade", "Lama di Mana"), GlossaryTerm("Witch's Broom", "Scopa da Strega")])
    src = "the Royal Aristocratic Academy"
    assert [t.source for t in g.missing_in(src, "all’Accademia Aristocratica Reale di Palettia")] == ["Royal Aristocratic Academy"]
    assert not g.missing_in(src, "all’Accademia Reale di Palettia")
    assert not g.missing_in("two Mana Blades", "due Lame di Mana")
    assert not g.missing_in("my Witch’s Broom", "la mia Scopa della Strega")


# ------------------------------------------------------------------ tipografia
def test_apostrophe_at_end_of_word():
    assert normalize("Aspetta ancora un po', Lady Anis. L'avevo detto.", CURLY) == "Aspetta ancora un po’, Lady Anis. L’avevo detto."
    # virgolette singole dritte: non si toccano gli apostrofi finali per non confonderli
    assert normalize("Disse 'ciao' e un po' di più.", CURLY) == "Disse 'ciao' e un po' di più."


# --------------------------------------------------------------------- prompt
def test_italian_prompt_titles_rules():
    sys = system_prompt("English", "Italian", "quality", "", [], "")
    assert "Lord Lang" in sys and "mio signore" in sys and "signorina" in sys and "Duca" in sys


def test_review_prompt_has_checklist_and_glossary():
    sys = review_system_prompt("English", "Italian", "", [GlossaryTerm("Mana Blade", "Lama di Mana")], "Usa il lei.")
    assert "rancore" in sys and "Mana Blade → Lama di Mana" in sys and "Usa il lei." in sys


# ---------------------------------------------------------- revisione affiancata
def _translated(tmp_path: Path, body_it: str, name: str) -> Path:
    path = _epub_with(tmp_path, body_it, name)
    with zipfile.ZipFile(path) as z:
        files = {n: z.read(n) for n in z.namelist()}
    files["OEBPS/content.opf"] = files["OEBPS/content.opf"].replace(b"<dc:language>en", b"<dc:language>it")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", files.pop("mimetype"), compress_type=zipfile.ZIP_STORED)
        for n, data in files.items():
            z.writestr(n, data)
    return path


def test_review_export_checks_and_files(tmp_path: Path):
    src = _epub_with(tmp_path, (
        "<p>“I don’t hold a grudge against her,” Euphie said.</p>"
        "<p>“You were asking after Miss Cyan, weren’t you?” Euphie asked.</p>"
        "<p>I knelt there stunned, unable to comprehend why she had said that in 1999.</p>"
        "<p>The Royal Aristocratic Academy was closed.</p>"
        "<p>It’s fine, isn’t it? Don’t worry, I’m here and you’re safe, that’s all.</p>"
    ), "en.epub")
    tgt = _translated(tmp_path, (
        "<p>Translation by ShioriShift</p>"  # riga aggiunta (credito): non deve spostare l'allineamento
        "<p>“Non le serbo rancore,” disse Euphie.</p>"
        "<p>“Chiedevi di Miss Cyan, vero?” chiese Euphie.</p>"
        "<p>Rimasi in ginocchio, stordita, incapace di capire perché l'avesse detto nel 1998.</p>"
        "<p>L’Accademia Aristocratica Reale era chiusa.</p>"
        "<p>Va bene, no? Non preoccuparti, ci sono io e sei al sicuro, tutto qui.</p>"
    ), "it.epub")
    glossary = Glossary([GlossaryTerm("Royal Aristocratic Academy", "Accademia Reale")])
    result = export_review(src, tgt, "en", "it", glossary)
    rows = {r.source[:12]: dict(r.flags) for r in result.rows if r.source}
    assert rows["“I don’t hol"] == {}
    assert "titles" in rows["“You were as"]
    assert {"numbers", "straight"} <= set(rows["I knelt ther"])
    assert "glossary" in rows["The Royal Ar"]
    credit = next(r for r in result.rows if not r.source)
    assert credit.flags == []
    page = result.html_path.read_text(encoding="utf-8")
    assert result.html_path.name == "it_revisione.html" and "Miss Cyan" in page and "<mark>Miss</mark>" in page
    assert result.csv_path.read_text(encoding="utf-8-sig").startswith("Documento,Paragrafo,Originale,Traduzione,Controlli")


def test_review_spelling_and_untranslated(tmp_path: Path):
    src = _epub_with(tmp_path, "<p>After that, Allie and I grew distant from each other.</p><p>This line was never translated at all.</p>", "a.epub")
    tgt = _translated(tmp_path, "<p>Dopo quell’episodio, io e Allie ci allanammo l’uno dall’altra.</p><p>This line was never translated at all.</p>", "b.epub")
    rows = pair_segments(EpubBook.open(src), EpubBook.open(tgt))
    run_checks(rows, "en", "it")
    flags = {r.source[:5]: dict(r.flags) for r in rows}
    assert flags["After"].get("spelling") == "allanammo"
    assert "untranslated" in flags["This "]
