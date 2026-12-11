"""Lettore EPUB integrato: capitoli e HTML per QTextBrowser (EPUB creati a mano in memoria)."""

import base64
from pathlib import Path
import struct
import zipfile
import zlib

import pytest

from app.epub.reader import EpubReader

CONTAINER = (
    '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
)
XH = '<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"'


def png(width: int, height: int) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def make_epub(path: Path, docs: dict[str, bytes | str], spine: list[str], extra: dict[str, bytes] | None = None,
              nav: str | None = None, ncx: str | None = None, lang: str = "en") -> Path:
    manifest = []
    for i, name in enumerate(docs):
        manifest.append(f'<item id="d{i}" href="{name}" media-type="application/xhtml+xml"/>')
    for name in (extra or {}):
        mt = "image/png" if name.endswith(".png") else "image/jpeg"
        manifest.append(f'<item id="x{abs(hash(name)) % 10**6}" href="{name}" media-type="{mt}"/>')
    if nav:
        manifest.append('<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>')
    if ncx:
        manifest.append('<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>')
    ids = {name: f"d{i}" for i, name in enumerate(docs)}
    itemrefs = "".join(f'<itemref idref="{ids[s]}"/>' for s in spine)
    opf = (
        '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="u">'
        f'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>T</dc:title><dc:language>{lang}</dc:language>'
        '<dc:identifier id="u">x</dc:identifier></metadata>'
        f'<manifest>{"".join(manifest)}</manifest><spine>{itemrefs}</spine></package>'
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", CONTAINER)
        zf.writestr("OEBPS/content.opf", opf)
        for name, data in docs.items():
            zf.writestr(f"OEBPS/{name}", data)
        for name, data in (extra or {}).items():
            zf.writestr(f"OEBPS/{name}", data)
        if nav:
            zf.writestr("OEBPS/nav.xhtml", nav)
        if ncx:
            zf.writestr("OEBPS/toc.ncx", ncx)
    return path


def page(body: str, title: str = "") -> str:
    return f'{XH}><head><title>{title}</title><style>p{{color:red}}</style></head><body>{body}</body></html>'


def test_chapters_titles_order_and_fallbacks(tmp_path):
    nav = (f'{XH}><body><nav epub:type="toc"><ol><li><a href="c2.xhtml">Secondo dal nav</a></li>'
           '<li><a href="c1.xhtml#x">Primo dal nav</a></li></ol></nav></body></html>')
    docs = {
        "c1.xhtml": page("<p>uno</p>"),
        "c2.xhtml": page("<p>due</p>"),
        "c3.xhtml": page("<h2>Titolo <em>da</em> h2</h2><p>tre</p>"),
        "c4.xhtml": page("<p>senza titolo</p>"),
    }
    # c4 fuori dalla spine, c3 prima di c2
    path = make_epub(tmp_path / "a.epub", docs, ["c1.xhtml", "c3.xhtml", "c2.xhtml", "c4.xhtml"], nav=nav)
    chapters = EpubReader(path).chapters()
    assert [c.href for c in chapters] == ["OEBPS/c1.xhtml", "OEBPS/c3.xhtml", "OEBPS/c2.xhtml", "OEBPS/c4.xhtml"]
    assert [c.index for c in chapters] == [0, 1, 2, 3]
    assert [c.title for c in chapters] == ["Primo dal nav", "Titolo da h2", "Secondo dal nav", "c4"]


def test_chapter_titles_from_ncx(tmp_path):
    ncx = ('<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap>'
           '<navPoint id="a"><navLabel><text>Capitolo NCX</text></navLabel><content src="c1.xhtml"/></navPoint>'
           '</navMap></ncx>')
    path = make_epub(tmp_path / "n.epub", {"c1.xhtml": page("<h1>Altro</h1>")}, ["c1.xhtml"], ncx=ncx)
    assert EpubReader(path).chapters()[0].title == "Capitolo NCX"


def test_render_keeps_structure_and_strips_dangerous(tmp_path):
    body = (
        '<h1 id="t" onclick="x()">Titolo</h1><p class="a" style="color:red" onmouseover="evil()">Ciao <em>mondo</em> '
        '<strong>forte</strong><br/>riga<script>alert(1)</script></p><hr/>'
        '<ul><li>uno</li><li>due</li></ul><table><tr><th colspan="2">H</th></tr><tr><td>a</td><td>b</td></tr></table>'
        '<form action="x"><input type="text"/><button>Invia</button></form><iframe src="http://e.com"></iframe>'
        '<p><a href="http://example.com" onclick="x()">esterno</a> <a href="c2.xhtml#a">interno</a></p>'
        '<style>body{display:none}</style><object data="x"></object>'
    )
    path = make_epub(tmp_path / "r.epub", {"c1.xhtml": page(body)}, ["c1.xhtml"])
    out = EpubReader(path).render("OEBPS/c1.xhtml")
    for needle in ("<h1>Titolo</h1>", "<em>mondo</em>", "<strong>forte</strong>", "<br/>", "<hr/>", "<li>due</li>",
                   'colspan="2"', "<td>b</td>"):
        assert needle in out
    for bad in ("script", "alert", "onclick", "onmouseover", "style", "<form", "<input", "button", "iframe", "<object",
                "example.com", "c2.xhtml", "color", "display"):
        assert bad not in out.lower(), bad
    assert out.count('<a href="#">') == 2 and "esterno" in out and "interno" in out
    assert out.startswith("<html><body>") and out.endswith("</body></html>")


def test_render_japanese_ruby_keeps_base(tmp_path):
    body = ('<p>これは<ruby>魔法<rp>(</rp><rt>まほう</rt><rp>)</rp></ruby>の<ruby><rb>世</rb><rb>界</rb><rt>せ</rt><rt>かい</rt></ruby>'
            'です。<ruby>漢字</ruby></p>')
    path = make_epub(tmp_path / "j.epub", {"c1.xhtml": page(body, "題")}, ["c1.xhtml"], lang="ja")
    reader = EpubReader(path)
    out = reader.render("OEBPS/c1.xhtml")
    assert "魔法 (まほう)" in out
    assert "世 (せ)" in out and "界 (かい)" in out
    assert "漢字" in out and "<rt" not in out and "<rp" not in out and "ruby" not in out
    assert "これは" in out and "です。" in out


def test_ruby_in_heading_title_uses_base_only(tmp_path):
    path = make_epub(tmp_path / "jt.epub", {"c1.xhtml": page("<h1><ruby>魔法<rt>まほう</rt></ruby>学園</h1>")}, ["c1.xhtml"])
    assert EpubReader(path).chapters()[0].title == "魔法学園"


def test_images_data_uri_resize_and_limit(tmp_path):
    big_png = png(900, 4)
    huge = b"\xff\xd8\xff" + b"0" * 5000
    body = ('<p><img src="../Images/a.png" alt="A"/></p><p><img src="Images/small.png" alt="S"/></p>'
            '<p><img src="../Images/huge.jpg" alt="Enorme"/></p><p><img src="http://e.com/x.png" alt="Remota"/></p>'
            '<p><img src="../Images/mancante.png" alt="Manca"/></p>'
            '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"><image width="600" height="800" '
            'xlink:href="Images/small.png"/></svg>')
    extra = {"Images/small.png": png(10, 10), "huge.jpg": huge}
    path = make_epub(tmp_path / "i.epub", {"Text/c1.xhtml": page(body)}, ["Text/c1.xhtml"], extra=extra)
    # i percorsi di Text/c1.xhtml: "../Images/a.png" -> OEBPS/Images/a.png ; aggiungo a.png e small.png nelle posizioni giuste
    with zipfile.ZipFile(path, "a") as zf:
        zf.writestr("OEBPS/Images/a.png", big_png)
        zf.writestr("OEBPS/Text/Images/small.png", png(10, 10))
        zf.writestr("OEBPS/Images/huge.jpg", huge)
    reader = EpubReader(path, max_image_bytes=4000)
    out = reader.render("OEBPS/Text/c1.xhtml")
    uri = "data:image/png;base64," + base64.b64encode(big_png).decode()
    assert f'src="{uri}" width="640"' in out  # ridimensionata
    assert "data:image/png;base64," + base64.b64encode(png(10, 10)).decode() in out
    assert "[immagine non mostrata: Enorme]" in out and "[immagine non mostrata: Remota]" in out
    assert "[immagine non mostrata: Manca]" in out
    assert "e.com" not in out and 'width="640"' in out
    assert out.count("data:image/") == 3  # a.png, small.png (img) e small.png (svg <image>); huge.jpg e la remota no


def test_svg_cover_image(tmp_path):
    cover = png(20, 30)
    body = ('<div><svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 20 30">'
            '<image width="20" height="30" xlink:href="cover.png"/></svg></div>')
    path = make_epub(tmp_path / "s.epub", {"cover.xhtml": page(body)}, ["cover.xhtml"], extra={"cover.png": cover})
    out = EpubReader(path).render("OEBPS/cover.xhtml")
    assert "data:image/png;base64," + base64.b64encode(cover).decode() in out
    assert "svg" not in out


def test_path_traversal_is_blocked(tmp_path):
    body = ('<p><img src="../../../secret.png" alt="x1"/><img src="/../secret.png" alt="x2"/>'
            '<img src="..%2F..%2Fsecret.png" alt="x3"/><img src="file:///etc/passwd" alt="x4"/></p>')
    path = make_epub(tmp_path / "t.epub", {"c1.xhtml": page(body)}, ["c1.xhtml"])
    with zipfile.ZipFile(path, "a") as zf:
        zf.writestr("secret.png", png(5, 5))
    out = EpubReader(path).render("OEBPS/c1.xhtml")
    assert "data:image" not in out and out.count("[immagine non mostrata") == 4
    assert EpubReader._resolve("OEBPS", "../../x") is None
    assert EpubReader._resolve("OEBPS/Text", "../Images/x.jpg") == "OEBPS/Images/x.jpg"
    assert EpubReader._resolve("", "../x") is None


def test_malformed_and_other_encodings_do_not_raise(tmp_path):
    broken = f'{XH}><body><p>aperto <em>senza chiusura<p>secondo & paragrafo <b>fine</body>'
    sjis = ('<?xml version="1.0" encoding="Shift_JIS"?><html xmlns="http://www.w3.org/1999/xhtml"><body><h1>見出し</h1>'
            '<p>日本語のテキスト</p></body></html>').encode("shift_jis")
    garbage = b"\xff\xfe<<<not xml at all>>>&&&"
    docs = {"a.xhtml": broken, "b.xhtml": sjis, "c.xhtml": garbage, "d.xhtml": b""}
    path = make_epub(tmp_path / "m.epub", docs, list(docs))
    reader = EpubReader(path)
    chapters = reader.chapters()
    assert len(chapters) == 4
    assert chapters[1].title == "見出し"
    outs = [reader.render(c.href) for c in chapters]
    assert "aperto" in outs[0] and "secondo &amp; paragrafo" in outs[0] and "fine" in outs[0]
    assert "日本語のテキスト" in outs[1]
    assert all(o.startswith("<html><body>") for o in outs)


def test_render_unknown_href_raises_keyerror(tmp_path):
    path = make_epub(tmp_path / "k.epub", {"c1.xhtml": page("<p>x</p>")}, ["c1.xhtml"])
    reader = EpubReader(path)
    with pytest.raises(KeyError):
        reader.render("OEBPS/nonesiste.xhtml")
    with pytest.raises(KeyError):
        reader.render("META-INF/container.xml")
    assert "<p>x</p>" in reader.render("OEBPS/c1.xhtml#frag")
