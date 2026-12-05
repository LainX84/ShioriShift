"""Correzioni dalla revisione del formato EPUB: codifiche, ruby, XHTML malformato, zip, OPF, credito,
segnaposto letterali, entità nel testo del modello, esportazione della revisione."""

from __future__ import annotations

import csv
from datetime import UTC, datetime
import io
from pathlib import Path
import struct
import zipfile

from lxml import etree
import pytest

from app.engine.corrections import Report, ReportItem, apply_corrections
from app.engine.credits import has_credit, is_credit_text
from app.engine.review_export import ReviewRow, render_html, write_csv
from app.epub.book import EpubBook, _add_opf_contributor, _set_opf_language
from app.epub.segmenter import XhtmlDocument, detect_encoding, strip_tags

XHTML = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
    "<head><title>T</title></head><body>{}</body></html>"
)
CONTAINER = (
    b'<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    b'<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
    b"</container>"
)


def doc(body: str, name: str = "a.xhtml") -> XhtmlDocument:
    return XhtmlDocument(name, XHTML.format(body).encode("utf-8"))


def body_of(d: XhtmlDocument) -> str:
    out = d.serialize().decode("utf-8")
    return out[out.index("<body") : out.index("</body>") + 7]


def opf(version: str = "2.0", chapters: tuple[str, ...] = ("ch1.xhtml",), metadata_extra: str = "") -> bytes:
    items = "".join(f'<item id="c{i}" href="{h}" media-type="application/xhtml+xml"/>' for i, h in enumerate(chapters))
    refs = "".join(f'<itemref idref="c{i}"/>' for i in range(len(chapters)))
    return (
        f'<?xml version="1.0" encoding="utf-8"?>\n<package xmlns="http://www.idpf.org/2007/opf" version="{version}" '
        f'unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Book</dc:title>'
        f'<dc:language>en</dc:language><dc:identifier id="id">x</dc:identifier>{metadata_extra}</metadata>'
        f'<manifest>{items}<item id="img" href="i.jpg" media-type="image/jpeg"/></manifest>'
        f"<spine>{refs}</spine></package>"
    ).encode()


def make_zip(path: Path, entries: list[tuple[str, bytes, int]]) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, data, ct in entries:
            info = zipfile.ZipInfo(name)
            info.compress_type = ct
            z.writestr(info, data)
    return path


CHAPTER = XHTML.format("<p>Hello there, reader.</p>").encode()


def basic_entries(chapters: tuple[str, ...] = ("ch1.xhtml",), version: str = "2.0") -> list[tuple[str, bytes, int]]:
    return [
        ("mimetype", b"application/epub+zip", zipfile.ZIP_STORED),
        ("META-INF/container.xml", CONTAINER, zipfile.ZIP_DEFLATED),
        ("OEBPS/content.opf", opf(version, chapters), zipfile.ZIP_DEFLATED),
        *[(f"OEBPS/{c}", CHAPTER, zipfile.ZIP_DEFLATED) for c in chapters],
        ("OEBPS/i.jpg", b"\xff\xd8" + b"jpegdata" * 50, zipfile.ZIP_STORED),
    ]


# ------------------------------------------------------------------ 1. codifiche
def _doc_in(encoding: str, text: str, decl: str | None = None) -> bytes:
    decl = encoding if decl is None else decl
    return (
        f'<?xml version="1.0" encoding="{decl}"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>t</title>'
        f"</head><body><p>{text}</p></body></html>"
    ).encode(encoding)


@pytest.mark.parametrize(
    ("encoding", "text"),
    [("shift_jis", "日本語の本文です。"), ("iso-8859-1", "Città perché"), ("utf-16", "Hello world ò")],
)
def test_non_utf8_documents_are_decoded_and_written_as_utf8(encoding: str, text: str):
    d = XhtmlDocument("x.xhtml", _doc_in(encoding, text, "UTF-16" if encoding == "utf-16" else None))
    assert d.segments[-1].source == text
    out = d.serialize()
    assert out.startswith(b"<?xml version='1.0' encoding='utf-8'?>")
    assert text in out.decode("utf-8")
    # rileggendo l'uscita si ottiene lo stesso testo (dichiarazione coerente con i byte)
    assert XhtmlDocument("x.xhtml", out).segments[-1].source == text


def test_meta_charset_detected_and_rewritten():
    raw = (
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><meta http-equiv="Content-Type" '
        'content="text/html; charset=windows-1252"/><title>t</title></head><body><p>“Caffè”</p></body></html>'
    ).encode("cp1252")
    assert detect_encoding(raw) == "cp1252"
    d = XhtmlDocument("m.xhtml", raw)
    assert d.segments[-1].source == "“Caffè”"
    out = d.serialize().decode("utf-8")
    assert "charset=utf-8" in out and "windows-1252" not in out


def test_utf8_bytes_win_over_stale_meta_charset():
    """Revisione QA: testo UTF-8 valido con un <meta charset=iso-8859-1> rimasto dal modello non va rovinato."""
    raw = (
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><meta http-equiv="Content-Type" '
        'content="text/html; charset=iso-8859-1"/><title>t</title></head><body><p>Perché è così</p></body></html>'
    ).encode("utf-8")
    assert detect_encoding(raw) == "utf-8"
    d = XhtmlDocument("m.xhtml", raw)
    assert d.segments[-1].source == "Perché è così"
    assert "Ã" not in d.serialize().decode("utf-8")


def test_utf8_document_roundtrip_unchanged():
    raw = XHTML.format("<p>Già&nbsp;fatto <em>così</em>.</p>").encode()
    d = XhtmlDocument("u.xhtml", raw)
    assert d.encoding == "utf-8" and d.warnings == []
    assert XhtmlDocument("u.xhtml", d.serialize()).serialize() == d.serialize()


# ------------------------------------------------------------------ 2. ruby
RUBY = (
    "<p>彼は<ruby>漢字<rt>かんじ</rt></ruby>を書いた。</p>"
    "<h1><ruby>魔法<rt>まほう</rt></ruby></h1>"
    "<p><ruby><rb>東京</rb><rp>(</rp><rt>とうきょう</rt><rp>)</rp></ruby>へ行く。</p>"
)


def test_ruby_base_goes_to_model_readings_do_not():
    d = doc(RUBY)
    sources = [s.source for s in d.segments][1:]
    assert sources == ["彼は漢字を書いた。", "魔法", "東京へ行く。"]  # anche il titolo fatto solo di ruby
    assert all(not s.refs for s in d.segments)  # nessun segnaposto per il ruby


def test_ruby_replaced_by_translation_and_untouched_without_apply():
    d = doc(RUBY)
    before = d.serialize()
    assert b"<rt>" in before and d.serialize() == before  # senza apply resta identico
    for s, tr in zip(d.segments[1:], ["Scrisse i kanji.", "Magia", "Va a Tokyo."], strict=True):
        assert d.apply(s, tr) == []
    out = body_of(d)
    assert "<ruby" not in out and "<rt" not in out and "<rp" not in out
    assert "<p>Scrisse i kanji.</p><h1>Magia</h1><p>Va a Tokyo.</p>" in out


def test_ruby_inside_formatting_counts_as_text():
    d = doc("<p><em><ruby>剣<rt>けん</rt></ruby></em>を抜いた。</p>")
    assert d.segments[1].source == "<t1>剣</t1>を抜いた。"


# ------------------------------------------------------------------ 3. XHTML malformato
@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("<p>AT&T vende Tom & Jerry.</p><p>Dopo.</p>", "AT&T vende Tom & Jerry."),
        ("<p>se a < b allora ok.</p><p>Dopo.</p>", "se a < b allora ok."),
        ("<p>riga1<br>riga2<img src='a.jpg' alt=''></p><p>Dopo.</p>", "riga1<x1/>riga2<x2/>"),
    ],
)
def test_malformed_markup_repaired_without_text_loss(body: str, expected: str):
    d = doc(body)
    assert [s.source for s in d.segments][1:] == [expected, "Dopo."]
    assert d.warnings  # la riparazione è segnalata
    etree.fromstring(d.serialize())  # uscita ben formata


def test_unclosed_paragraph_uses_recover_and_warns():
    d = doc("<p>uno<p>due</p>")
    assert d.warnings and any("tollerante" in w for w in d.warnings)
    plain = " ".join(s.plain for s in d.segments)
    assert "uno" in plain and "due" in plain


def test_well_formed_document_has_no_warnings():
    assert doc("<p>Fine &amp; basta.</p>").warnings == []


# ------------------------------------------------------------------ 4. nomi zip non UTF-8 e spine
def _clear_utf8_flag(data: bytes) -> bytes:
    buf = bytearray(data)
    for sig, off in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        i = 0
        while (i := buf.find(sig, i)) != -1:
            flags = struct.unpack_from("<H", buf, i + off)[0]
            struct.pack_into("<H", buf, i + off, flags & ~0x800)
            i += 4
    return bytes(buf)


def test_non_utf8_flagged_names_and_missing_spine(tmp_path: Path):
    name = "第1章.xhtml"
    buf = io.BytesIO()
    entries = basic_entries((name, "missing.xhtml"))
    entries = [e for e in entries if e[0] != "OEBPS/missing.xhtml"]
    with zipfile.ZipFile(buf, "w") as z:
        for n, data, ct in entries:
            info = zipfile.ZipInfo(n)
            info.compress_type = ct
            z.writestr(info, data)
    src = tmp_path / "nonutf.epub"
    src.write_bytes(_clear_utf8_flag(buf.getvalue()))
    book = EpubBook.open(src)
    assert [i.href for i in book.text_documents()] == [f"OEBPS/{name}"]
    assert book.read(f"OEBPS/{name}") == CHAPTER
    assert book.missing_spine == ["OEBPS/missing.xhtml"]
    out = tmp_path / "out.epub"
    book.save(out, {f"OEBPS/{name}": b"<x/>"})
    with zipfile.ZipFile(out) as z:
        info = z.getinfo(f"OEBPS/{name}")
        assert info.flag_bits & 0x800 and z.read(info) == b"<x/>"


# ------------------------------------------------------------------ 12-14. scrittura zip
def test_save_skips_duplicates_keeps_compression_and_bytes(tmp_path: Path):
    entries = basic_entries()
    entries.insert(3, ("OEBPS/ch1.xhtml", b"OLD", zipfile.ZIP_DEFLATED))
    src = tmp_path / "dup.epub"
    with pytest.warns(UserWarning):
        make_zip(src, entries)
    out = tmp_path / "out.epub"
    EpubBook.open(src).save(out, {})
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert len(names) == len(set(names))
        assert z.read("OEBPS/ch1.xhtml") == CHAPTER  # la voce che zipfile legge (l'ultima)
        assert z.getinfo("OEBPS/i.jpg").compress_type == zipfile.ZIP_STORED
        assert z.read("OEBPS/i.jpg") == entries[-1][1]
        assert z.infolist()[0].filename == "mimetype" and z.infolist()[0].compress_type == zipfile.ZIP_STORED


def test_save_removes_tmp_on_error(tmp_path: Path):
    src = make_zip(tmp_path / "b.epub", basic_entries())
    out = tmp_path / "out.epub"
    with pytest.raises(TypeError):
        EpubBook.open(src).save(out, {"OEBPS/ch1.xhtml": 12345})  # type: ignore[dict-item]
    assert not out.exists() and not list(tmp_path.glob("*.tmp"))


# ------------------------------------------------------------------ 5. correzioni e credito
COPYRIGHT_SRC = XHTML.format(
    "<p>Translation by Someone Famous</p><p>All rights reserved. No part of this book may be reproduced.</p>"
)
COPYRIGHT_OUT = XHTML.format(
    "<p>Translation by Someone Famous</p><p>Traduzione in italiano a cura di ShioriShift by LainX84 mediante AI</p>"
    "<p>All rights reserved. No part of this book may be reproduced.</p>"
)


def test_corrections_on_copyright_page_ignore_credit_line(tmp_path: Path):
    def book(path: Path, page: str) -> Path:
        e = basic_entries(("copyright.xhtml",), "3.0")
        e = [(n, page.encode() if n.endswith("copyright.xhtml") else d, c) for n, d, c in e]
        return make_zip(path, e)

    src, out = book(tmp_path / "src.epub", COPYRIGHT_SRC), book(tmp_path / "out.epub", COPYRIGHT_OUT)
    doc_src = XhtmlDocument("OEBPS/copyright.xhtml", COPYRIGHT_SRC.encode())
    index = next(i for i, s in enumerate(doc_src.segments) if "All rights" in s.source)
    item = ReportItem("OEBPS/copyright.xhtml", "segment", index, doc_src.segments[index].source,
                      doc_src.segments[index].source, "non tradotto")
    report = Report(tmp_path / "out_report.json", str(src), str(out), "en", "it", items=[item])
    item.edited = "Tutti i diritti riservati."
    applied, problems = apply_corrections(report)
    assert (applied, problems) == (1, [])
    page = zipfile.ZipFile(out).read("OEBPS/copyright.xhtml").decode()
    assert "<p>Tutti i diritti riservati.</p>" in page and "ShioriShift by LainX84" in page


def test_has_credit_finds_translated_credit():
    assert has_credit("Traduzione in italiano a cura di ShioriShift by LainX84 mediante AI")
    assert has_credit("Deutsche Übersetzung von ShioriShift von LainX84 mithilfe von KI")
    assert has_credit("ShioriShift  di  LainX84")
    assert not has_credit("Translation by Someone Famous") and not is_credit_text("")
    d = doc("<p>Copyright 2020</p><p>Credits: <em>ShioriShift</em> by LainX84</p>")
    assert has_credit(d)
    d2 = doc("<p>Translation by Someone</p>")
    assert not has_credit(d2)
    seg = d2.segments[1]
    d2.apply(seg, "Tradotto da Shiorishift per LainX84")  # tradotto e con maiuscole cambiate
    assert has_credit(seg) and has_credit(d2)


# ------------------------------------------------------------------ 6. lingua XHTML
def test_set_language_updates_inner_source_lang():
    raw = XHTML.format('<section xml:lang="ja"><p lang="ja-JP">こんにちは世界</p><p lang="en">Hello</p></section>')
    raw = raw.replace("<html ", '<html xml:lang="ja" lang="ja" ')
    d = XhtmlDocument("l.xhtml", raw.encode())
    d.set_language("it")
    out = d.serialize().decode()
    assert '<section xml:lang="it"><p lang="it">' in out and '<p lang="en">' in out
    d2 = doc('<p lang="en">Hi there</p>')
    d2.set_language("it", source_code="en")
    assert '<p lang="it">' in d2.serialize().decode()


def test_set_language_xhtml11_does_not_add_lang():
    raw = (
        b'<?xml version="1.0" encoding="utf-8"?><!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" '
        b'"http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd"><html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">'
        b"<head><title>t</title></head><body><p>Hello there.</p></body></html>"
    )
    d = XhtmlDocument("x.xhtml", raw)
    d.set_language("it")
    html_tag = d.serialize().decode().split("<html", 1)[1].split(">", 1)[0]
    assert 'xml:lang="it"' in html_tag and " lang=" not in html_tag


# ------------------------------------------------------------------ 7. lingua OPF
def test_opf_language_single_title_lang_and_modified():
    data = opf("3.0", metadata_extra='<dc:language>ja</dc:language><meta property="dcterms:modified">2020-01-01T00:00:00Z</meta>')
    data = data.replace(b"<dc:title>", b'<dc:title xml:lang="en">')
    out = _set_opf_language(data, "it", now=datetime(2026, 12, 5, 10, 20, 30, tzinfo=UTC))
    root = etree.fromstring(out)
    ns = {"dc": "http://purl.org/dc/elements/1.1/", "opf": "http://www.idpf.org/2007/opf"}
    assert [e.text for e in root.iterfind(".//dc:language", ns)] == ["it"]
    assert root.find(".//dc:title", ns).get("{http://www.w3.org/XML/1998/namespace}lang") == "it"
    assert root.find(".//opf:meta[@property='dcterms:modified']", ns).text == "2026-12-05T10:20:30Z"


# ------------------------------------------------------------------ 8. segnaposto letterali
def test_literal_placeholder_text_is_not_a_tag():
    d = doc("<p>Usa il tag &lt;x1/&gt; e &lt;t2&gt; nel codice<br/>qui.</p>")
    seg = d.segments[1]
    assert set(seg.refs) == {1} and seg.plain == "Usa il tag <x1/> e <t2> nel codicequi."
    assert d.apply(seg, seg.source) == []
    assert "<p>Usa il tag &lt;x1/&gt; e &lt;t2&gt; nel codice<br/>qui.</p>" in body_of(d)
    assert strip_tags(seg.source) == seg.plain


def test_literal_placeholder_in_title_text_mode():
    d = XhtmlDocument("t.xhtml", XHTML.replace("<title>T</title>", "<title>Il tag &lt;t1&gt;</title>").format("").encode())
    seg = d.segments[0]
    assert seg.mode == "text"
    d.apply(seg, seg.source)
    assert "<title>Il tag &lt;t1&gt;</title>" in d.serialize().decode()


# ------------------------------------------------------------------ 9. namespace
def test_pair_element_keeps_local_namespace():
    d = doc('<p>Vedi <a xmlns:e="urn:example:e" e:type="noteref" href="#n1">nota</a> ora.</p>')
    d.apply(d.segments[1], "Guarda <t1>nota</t1> adesso.")
    out = body_of(d)
    assert "ns0" not in out and '<a xmlns:e="urn:example:e" e:type="noteref" href="#n1">nota</a>' in out


def test_epub2_contributor_uses_opf_prefix():
    out = _add_opf_contributor(opf("2.0"), "ShioriShift by LainX84 (AI)").decode()
    assert "ns0" not in out and 'opf:role="trl"' in out and 'xmlns:opf="http://www.idpf.org/2007/opf"' in out
    etree.fromstring(out.encode())


# ------------------------------------------------------------------ 10-11. spazi e punteggiatura
def test_spaces_inside_wrapping_tag_kept():
    d = doc("<p><b> grassetto </b></p><p><em>\n  corsivo\n</em></p>")
    assert [s.source for s in d.segments][1:] == ["grassetto", "corsivo"]
    before = d.serialize()
    for s in d.segments:
        d.apply(s, s.source)
    assert d.serialize() == before
    d.apply(d.segments[1], "bold")
    assert "<p><b> bold </b></p>" in body_of(d)


def test_punctuation_only_span_is_visible_to_model():
    d = doc('<p><span class="q">「</span>おはよう<span class="q">」</span><a id="x"></a></p>')
    seg = d.segments[1]
    assert seg.source == "<t1>「</t1>おはよう<t2>」</t2><x3/>"
    d.apply(seg, "<t1>«</t1>Buongiorno<t2>»</t2><x3/>")
    assert '<span class="q">«</span>Buongiorno<span class="q">»</span><a id="x"/>' in body_of(d)


# ------------------------------------------------------------------ 15. entità nel testo del modello
def test_model_entities_decoded_once():
    d = doc("<p>Tom and <em>Jerry</em> say hi.</p>")
    d.apply(d.segments[1], "Tom &amp; <t1>Jerry&nbsp;&quot;ok&quot;</t1> salutano &#8217;.")
    assert "<p>Tom &amp; <em>Jerry \"ok\"</em> salutano ’.</p>" in body_of(d)
    # un'entità che era testo letterale nel sorgente resta com'è
    d2 = doc("<p>Write &amp;amp; in HTML.</p>")
    seg = d2.segments[1]
    assert seg.source == "Write &amp; in HTML."
    d2.apply(seg, "Scrivi &amp; in HTML.")
    assert "<p>Scrivi &amp;amp; in HTML.</p>" in body_of(d2)


# ------------------------------------------------------------------ 16-17. esportazione revisione
def test_csv_formula_injection_neutralized(tmp_path: Path):
    rows = [ReviewRow("OEBPS/a.xhtml", 0, "=HYPERLINK(\"x\")", "+1+1", []), ReviewRow("b.xhtml", 1, "@cmd", "-2", [])]
    path = tmp_path / "r.csv"
    write_csv(rows, path)
    data = list(csv.reader(path.read_text(encoding="utf-8-sig").splitlines()))
    assert data[1][2:4] == ["'=HYPERLINK(\"x\")", "'+1+1"]
    assert data[2][2:4] == ["'@cmd", "'-2"]
    assert data[1][1] == "1"


def test_review_html_escapes_book_text_and_codes():
    rows = [ReviewRow("OEBPS/a.xhtml", 0, "<script>alert(1)</script> Tom & Jerry", "Tom & Jerry <b>x</b>",
                      [("titles", "<img src=x onerror=alert(1)>")])]
    page = render_html(rows, "<Titolo & co>", "a&b.epub", "c<d.epub", 'en"><script>alert(2)</script>', "it&x")
    assert page.count("<script>") == 1  # solo lo script della pagina
    assert "&lt;script&gt;alert(1)&lt;/script&gt; Tom &amp; Jerry" in page
    assert 'lang="en&quot;&gt;&lt;script&gt;alert(2)&lt;/script&gt;"' in page
    assert '<html lang="it&amp;x">' in page and "<img src=x" not in page
