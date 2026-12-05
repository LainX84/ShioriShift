from pathlib import Path
import zipfile

from app.engine.corrections import Report, apply_corrections, check_correction, original_segment, report_path_for, tag_hint
from app.engine.memory import TranslationMemory
from app.engine.translator import TranslationJob
from app.epub.book import EpubBook
from app.llm.base import LLMClient
from app.settings import TranslationSettings
from app.tests.test_engine import make_epub


class BrokenClient(LLMClient):
    """Non risponde mai bene: ogni segmento finisce nel report come «non tradotto»."""

    calls = 0

    def chat(self, messages, params, cancel=None, on_token=None) -> str:
        BrokenClient.calls += 1
        # risposta inutilizzabile (non un'eccezione: 5 errori identici di fila fermerebbero il libro)
        return ""


def _translate(tmp_path: Path, mem: TranslationMemory, paragraphs: int = 3):
    src = make_epub(tmp_path / "book.epub", paragraphs)
    settings = TranslationSettings(translate_title=True, max_retries=1)
    result = TranslationJob(EpubBook.open(src), BrokenClient(), settings, mem, "rotto", 8192).run(tmp_path / "out.epub")
    return src, result


def test_report_json_and_corrections(tmp_path: Path):
    mem = TranslationMemory(tmp_path / "tm.db")
    src, result = _translate(tmp_path, mem)
    report = Report.load(report_path_for(result.output_path))
    kinds = sorted({i.kind for i in report.items})
    assert kinds == ["segment", "title"]
    seg_items = [i for i in report.items if i.kind == "segment" and "Paragraph number 1 " in i.source]
    item = seg_items[0]
    seg = original_segment(report, item)
    assert seg is not None and tag_hint(seg) == "<t1>…</t1>"
    assert check_correction(item, "Paragrafo numero 1 parla di magia e mana.", seg) is not None  # tag mancante
    item.edited = "Il paragrafo numero 1 parla di <t1>magia</t1> e mana."
    title = next(i for i in report.items if i.kind == "title")
    title.edited = "Libro di prova"
    count_before = len(report.items)

    applied, problems = apply_corrections(report, mem)
    assert applied == 2 and not problems
    with zipfile.ZipFile(result.output_path) as z:
        html = z.read("OEBPS/Text/c1.xhtml").decode()
        assert "Il paragrafo numero 1 parla di <em>magia</em> e mana." in html
        assert "<dc:title>Libro di prova</dc:title>" in z.read("OEBPS/content.opf").decode()
    reloaded = Report.load(report_path_for(result.output_path))
    assert len(reloaded.items) == count_before - 2
    assert "Paragraph number 1 " not in report_path_for(result.output_path).with_suffix(".txt").read_text(encoding="utf-8")

    # nuova traduzione dello stesso libro, anche con un altro modello: le correzioni vengono riusate
    again = TranslationJob(EpubBook.open(src), BrokenClient(), TranslationSettings(translate_title=True, max_retries=1),
                           mem, "altro-modello", 8192).run(tmp_path / "out2.epub")
    with zipfile.ZipFile(again.output_path) as z:
        assert "Il paragrafo numero 1 parla di <em>magia</em>" in z.read("OEBPS/Text/c1.xhtml").decode()
        assert "<dc:title>Libro di prova</dc:title>" in z.read("OEBPS/content.opf").decode()
    assert all("Paragraph number 1 " not in i.source for i in again.issues)


def test_report_removed_when_all_fixed(tmp_path: Path):
    mem = TranslationMemory(tmp_path / "tm.db")
    _, result = _translate(tmp_path, mem, paragraphs=1)
    report = Report.load(report_path_for(result.output_path))
    for item in report.items:
        item.edited = item.source.replace("Paragraph", "Paragrafo") if item.kind == "segment" else "Titolo"
    apply_corrections(report, mem)
    assert not report_path_for(result.output_path).exists()
    assert not report_path_for(result.output_path).with_suffix(".txt").exists()
