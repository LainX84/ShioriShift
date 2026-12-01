"""Controlli di qualità aggiunti dopo la revisione di Magirevo v01 (EN → IT)."""

from pathlib import Path
import re
import zipfile

from app.engine.glossary import Glossary, GlossaryTerm
from app.engine.memory import TranslationMemory
from app.engine.translator import TranslationJob
from app.engine.typography import TypographyStyle, detect_style, normalize
from app.engine.web_context import infobox_field
from app.epub.book import EpubBook
from app.gui.state import _VOL_RE, slug, volume_number
from app.settings import TranslationSettings
from app.tests.fakes import SEG, FakeClient, fake_translate
from app.tests.test_engine import make_epub

CURLY = TypographyStyle(double_quotes="curly", ellipsis="…", apostrophe="’", spaced_dash=False)


# ------------------------------------------------------------------ tipografia
def test_detect_style_from_source():
    texts = ["“Hello,” she said… It’s fine—really."] * 6
    assert detect_style(texts) == CURLY
    assert detect_style(["no quotes here"]) == TypographyStyle()


def test_normalize_quotes_ellipsis_apostrophes_dashes():
    assert normalize('"...Vostra Altezza. Perché?"', CURLY) == "“…Vostra Altezza. Perché?”"
    assert normalize("«Che c'è?» chiese.", CURLY) == "“Che c’è?” chiese."
    assert normalize("È così dedita — e ingenua.", CURLY) == "È così dedita—e ingenua."
    assert normalize("Più veloce, verso di lei—", CURLY) == "Più veloce, verso di lei—"


def test_normalize_adds_missing_closing_quote():
    src = "I waved. “It’s fine! Here goes!”"
    assert normalize("Feci un cenno. “Va tutto bene! Ci sono!", CURLY, src) == "Feci un cenno. “Va tutto bene! Ci sono!”"
    # tag finali: la virgoletta va prima
    assert normalize("“Va bene!<t1></t1>", CURLY, "“Fine!<t1></t1>”") == "“Va bene!”<t1></t1>"
    # l'originale non chiude: non si inventa nulla
    assert normalize("“Continua…", CURLY, "“And then…") == "“Continua…"


# ------------------------------------------------------------------- glossario
GLOSSARY = Glossary([
    GlossaryTerm("Mana Blade", "Lama di Mana"),
    GlossaryTerm("Royal Aristocratic Academy", "Accademia Reale"),
    GlossaryTerm("Witch's Broom", "Scopa da Strega"),
    GlossaryTerm("Lady", "Lady"),
])


def test_glossary_apostrophes_and_missing_terms():
    src = "Lady Euphyllia took her Witch’s Broom and two Mana Blades to the Royal Aristocratic Academy."
    assert {g.source for g in GLOSSARY.find_in(src)} == {"Lady", "Witch's Broom", "Mana Blade", "Royal Aristocratic Academy"}
    good = "Lady Euphyllia prese la sua Scopa da Strega e due Lame di Mana all'Accademia Reale."
    assert GLOSSARY.missing_in(src, good) == []
    bad = "La signora Euphyllia prese la Scopa da Strega e due Mana Blade all'Accademia Aristocratica."
    assert {g.source for g in GLOSSARY.missing_in(src, bad)} == {"Lady", "Mana Blade", "Royal Aristocratic Academy"}


def test_glossary_signature_changes_with_terms():
    text = "She drew her Mana Blade."
    before = GLOSSARY.signature(text)
    after = Glossary([GlossaryTerm("Mana Blade", "Spada di Mana")]).signature(text)
    assert before and after and before != after
    assert GLOSSARY.signature("Nothing relevant here.") == ""


class GlossaryAwareClient(FakeClient):
    """Usa «Mana Blade» com'è, finché il prompt non chiede esplicitamente il termine del glossario."""

    def chat(self, messages, params, cancel=None, on_token=None):
        self.calls += 1
        system, user = messages[0]["content"], messages[-1]["content"]
        segs = SEG.findall(user.split("Translate into", 1)[-1]) if "Translate into" in user else SEG.findall(user)
        insist = "Use these glossary translations exactly" in system
        out = []
        for sid, text in segs:
            translated = fake_translate(text).replace("it_Mana it_Blade", "Lama di Mana" if insist else "MANABLADE")
            out.append(f'<seg id="{sid}">{translated}</seg>')
        return "\n".join(out)


def _epub_with(tmp_path: Path, body: str, name: str = "g.epub") -> Path:
    path = make_epub(tmp_path / name, paragraphs=1)
    with zipfile.ZipFile(path) as z:
        files = {n: z.read(n) for n in z.namelist()}
    files["OEBPS/Text/c1.xhtml"] = (
        '<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml" lang="en">'
        f"<head><title>One</title></head><body>{body}</body></html>"
    ).encode()
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", files.pop("mimetype"), compress_type=zipfile.ZIP_STORED)
        for n, data in files.items():
            z.writestr(n, data)
    return path


def test_glossary_retry_enforces_terms(tmp_path: Path):
    src = _epub_with(tmp_path, "<p>She raised her Mana Blade against the dragon in the sky.</p>")
    mem = TranslationMemory(tmp_path / "tm.db")
    glossary = Glossary([GlossaryTerm("Mana Blade", "Lama di Mana")])
    job = TranslationJob(EpubBook.open(src), GlossaryAwareClient(), TranslationSettings(), mem, "fake", 8192,
                         glossary=glossary)
    result = job.run(tmp_path / "out.epub")
    text = zipfile.ZipFile(result.output_path).read("OEBPS/Text/c1.xhtml").decode()
    assert "Lama di Mana" in text and "MANABLADE" not in text
    assert not [i for i in result.issues if "glossario" in i.message]


def test_cached_translation_redone_when_glossary_changes(tmp_path: Path):
    src = _epub_with(tmp_path, "<p>She raised her Mana Blade against the dragon in the sky.</p><p>Plain line without terms here.</p>")
    mem = TranslationMemory(tmp_path / "tm.db")
    first = TranslationJob(EpubBook.open(src), GlossaryAwareClient(), TranslationSettings(), mem, "fake", 8192)
    first.run(tmp_path / "a.epub")
    client = GlossaryAwareClient()
    second = TranslationJob(EpubBook.open(src), client, TranslationSettings(), mem, "fake", 8192,
                            glossary=Glossary([GlossaryTerm("Mana Blade", "Lama di Mana")]))
    result = second.run(tmp_path / "b.epub")
    assert result.from_memory == 2  # titolo e riga senza termini restano in memoria, l'altra viene ritradotta
    assert "Lama di Mana" in zipfile.ZipFile(result.output_path).read("OEBPS/Text/c1.xhtml").decode()


# --------------------------------------------------------------------- credito
def test_translator_credit_after_original_credit(tmp_path: Path):
    src = _epub_with(tmp_path, "<p class='c'>Piero Karasu</p><p class='c'>Translation by Haydn Trowell</p><p>Cover art by X</p>")
    mem = TranslationMemory(tmp_path / "tm.db")
    job = TranslationJob(EpubBook.open(src), FakeClient(), TranslationSettings(), mem, "fake", 8192)
    out = job.run(tmp_path / "c.epub").output_path
    with zipfile.ZipFile(out) as z:
        page = z.read("OEBPS/Text/c1.xhtml").decode()
        opf = z.read("OEBPS/content.opf").decode()
        assert z.infolist()[0].filename == "mimetype"
    paras = re.findall(r"<p[^>]*>(.*?)</p>", page)
    credit = "Traduzione in italiano a cura di ShioriShift by LainX84 mediante AI"
    assert paras.index(credit) == paras.index("it_Translation it_by it_Haydn it_Trowell") + 1
    assert 'class="c"' in re.search(rf"<p[^>]*>{credit}", page).group(0)
    assert "ShioriShift by LainX84 (AI)" in opf and "marc:relators" in opf

    off = TranslationJob(EpubBook.open(src), FakeClient(), TranslationSettings(translator_credit=False), mem, "fake", 8192)
    page = zipfile.ZipFile(off.run(tmp_path / "d.epub").output_path).read("OEBPS/Text/c1.xhtml").decode()
    assert "ShioriShift" not in page


# ------------------------------------------------------------- varie correzioni
def test_infobox_empty_field_does_not_take_next_line():
    wiki = "{{Infobox\n| name = Lilana\n| alias =\n| race           = Vampire\n}}"
    assert infobox_field(wiki, "alias") == ""
    assert infobox_field(wiki, "race") == "Vampire"


def test_volume_in_file_names():
    assert slug(_VOL_RE.sub("", "Magirevo_v01_Eng")) == "magirevo"
    assert slug(_VOL_RE.sub("", "Magirevo v01")) == "magirevo"
    assert slug(_VOL_RE.sub("", "Overlord Volume 12")) == "overlord"
    assert slug(_VOL_RE.sub("", "Devil")) == "devil"
    assert volume_number("The Magical Revolution …, Vol. 9") == 9
    assert volume_number("Evolve") is None
