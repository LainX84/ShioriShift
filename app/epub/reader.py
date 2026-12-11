"""Lettore EPUB integrato: elenco dei capitoli e HTML semplice per ``QTextBrowser``.

Il modulo non dipende da Qt. L'HTML prodotto usa solo il sottoinsieme che ``QTextBrowser`` sa
disegnare (HTML4 / CSS2 ridotto) ed è costruito con una lista bianca di elementi e attributi:

* script, stili, form, iframe, oggetti incorporati e attributi (eventi, ``style``, ``class``, ``id``) vengono scartati;
* tutti i link diventano ``href="#"`` (il testo resta): il lettore è offline e non apre nulla;
* le immagini (``<img>`` e ``<image>`` dentro ``<svg>``, tipico delle copertine) sono incorporate come data URI se
  stanno sotto ``max_image_bytes``, altrimenti compare un segnaposto testuale; i percorsi relativi sono risolti
  rispetto al documento e non possono mai uscire dall'archivio;
* ruby: ``<ruby>base<rt>lettura</rt></ruby>`` diventa «base (lettura)»; la base non si perde mai;
* XHTML malformato o in altre codifiche: si riusa il parsing tollerante di ``segmenter`` e non si sollevano eccezioni.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import html
import logging
import mimetypes
from pathlib import Path
import posixpath
import re
import struct
from urllib.parse import unquote, urlsplit

from lxml import etree

from app.epub.book import XHTML_TYPES, EpubBook, open_zip
from app.epub.segmenter import decode_document, localname, parse_markup
from app.i18n import t

log = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 3 * 1024 * 1024
MAX_IMAGE_WIDTH = 640
_MAX_DEPTH = 120

NS_XLINK = "http://www.w3.org/1999/xlink"
NS_OPS = "http://www.idpf.org/2007/ops"

# elementi mantenuti con lo stesso nome
_KEEP = {
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "em", "i", "strong", "b", "u", "s", "strike", "del", "ins", "sub", "sup",
    "small", "big", "blockquote", "ul", "ol", "li", "dl", "dt", "dd", "table", "thead", "tbody", "tfoot", "tr", "td",
    "th", "caption", "pre", "code", "tt", "kbd", "samp", "var", "cite", "q", "center", "address",
}
# contenitori di blocco senza equivalente utile: diventano <div>
_AS_DIV = {"div", "section", "article", "aside", "header", "footer", "nav", "main", "figure", "figcaption", "hgroup",
           "details", "summary", "body"}
# elementi scartati insieme al contenuto
_DROP = {
    "script", "style", "head", "form", "iframe", "frame", "frameset", "object", "embed", "applet", "noscript", "template",
    "input", "button", "select", "textarea", "option", "link", "meta", "title", "audio", "video", "source", "track",
    "canvas", "math", "rp", "rt", "rtc", "map", "area", "base",
}
_IMG_MIMES = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp", "image/svg+xml"}
_NUM_RE = re.compile(r"^\d{1,3}$")
_WS_RE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class Chapter:
    href: str  # percorso completo dentro lo zip (come in ``ManifestItem.href``)
    title: str
    index: int  # posizione nell'elenco (ordine della spine)


def _clean(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


def _image_size(data: bytes) -> tuple[int, int] | None:
    """Dimensioni dalle intestazioni di PNG, GIF, BMP, JPEG (senza librerie esterne)."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
            return struct.unpack(">II", data[16:24])
        if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
            return struct.unpack("<HH", data[6:10])
        if data[:2] == b"BM" and len(data) >= 26:
            w, h = struct.unpack("<ii", data[18:26])
            return abs(w), abs(h)
        if data[:2] == b"\xff\xd8":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7 or marker == 0xFF:
                    i += 1 if marker == 0xFF else 2
                    continue
                length = struct.unpack(">H", data[i + 2:i + 4])[0]
                if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return w, h
                i += 2 + length
    except (struct.error, IndexError):
        pass
    return None


def _sniff_mime(data: bytes) -> str | None:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:2] == b"BM":
        return "image/bmp"
    if b"<svg" in data[:2048]:
        return "image/svg+xml"
    return None


class EpubReader:
    """Lettura di un EPUB: ``chapters()`` e ``render(href)``."""

    def __init__(self, path: Path | str, max_image_bytes: int = MAX_IMAGE_BYTES, max_image_width: int = MAX_IMAGE_WIDTH) -> None:
        self.book = EpubBook.open(Path(path))
        self.max_image_bytes = max_image_bytes
        self.max_image_width = max_image_width
        self._chapters: list[Chapter] | None = None
        self._images: dict[str, str | None] = {}
        self._sizes: dict[str, tuple[int, int] | None] = {}
        self._file_sizes: dict[str, int] | None = None

    # ------------------------------------------------------------ capitoli
    def chapters(self) -> list[Chapter]:
        """Documenti di testo nell'ordine della spine; titolo da nav/NCX, poi primo h1-h3, poi nome file."""
        if self._chapters is not None:
            return list(self._chapters)
        toc = self._toc_titles()
        result: list[Chapter] = []
        seen: set[str] = set()
        for idref in self.book.spine:
            item = self.book.manifest.get(idref)
            if item is None or item.media_type not in XHTML_TYPES or item.href in seen or item.href not in self.book._names:
                continue
            seen.add(item.href)
            title = toc.get(item.href) or self._heading_title(item.href) or posixpath.splitext(posixpath.basename(item.href))[0]
            result.append(Chapter(item.href, title, len(result)))
        self._chapters = result
        return list(result)

    def _toc_titles(self) -> dict[str, str]:
        titles: dict[str, str] = {}
        for item in self.book.manifest.values():
            if "nav" in item.properties.split() and item.href in self.book._names:
                self._read_toc(item.href, titles, ncx=False)
        ncx = self.book.ncx_document()
        if ncx is not None:
            self._read_toc(ncx.href, titles, ncx=True)
        return titles

    def _read_toc(self, href: str, titles: dict[str, str], ncx: bool) -> None:
        try:
            text, _enc, _warn = decode_document(self.book.read(href))
            root, _fixes = parse_markup(text)
            if root is None:
                return
            base = posixpath.dirname(href)
            pairs: list[tuple[str, str]] = []
            if ncx:
                for point in root.iter():
                    if localname(point) != "navpoint":
                        continue
                    label = src = ""
                    for child in point:
                        name = localname(child)
                        if name == "navlabel" and not label:
                            label = _clean("".join(child.itertext()))
                        elif name == "content" and not src:
                            src = child.get("src") or ""
                    pairs.append((src, label))
            else:
                navs = [n for n in root.iter() if localname(n) == "nav"]
                toc_navs = [n for n in navs if "toc" in (n.get(f"{{{NS_OPS}}}type") or n.get("type") or "").split()]
                for nav in (toc_navs or navs[:1]):
                    for a in nav.iter():
                        if localname(a) == "a":
                            pairs.append((a.get("href") or "", _clean("".join(a.itertext()))))
            for src, label in pairs:
                target = self._resolve(base, src)
                if target and label:
                    titles.setdefault(target, label)
        except Exception as exc:  # noqa: BLE001 - un indice rotto non deve impedire la lettura
            log.warning("Indice %s non leggibile: %s", href, exc)

    def _heading_title(self, href: str) -> str:
        try:
            root = self._parse(href)
            if root is None:
                return ""
            for el in root.iter():
                if localname(el) in ("h1", "h2", "h3"):
                    title = _clean("".join(self._plain_text(el)))
                    if title:
                        return title
        except Exception as exc:  # noqa: BLE001
            log.warning("Titolo di %s non leggibile: %s", href, exc)
        return ""

    @staticmethod
    def _plain_text(el: etree._Element) -> str:
        """Testo di un elemento senza letture ruby (``rt``/``rp``)."""
        parts: list[str] = [el.text or ""] if localname(el) not in ("rt", "rp", "rtc") else []
        for child in el:
            if localname(child) not in ("rt", "rp", "rtc"):
                parts.append(EpubReader._plain_text(child))
            parts.append(child.tail or "")
        return "".join(parts)

    def _parse(self, href: str) -> etree._Element | None:
        text, _enc, _warn = decode_document(self.book.read(href))
        root, _fixes = parse_markup(text)
        return root

    # ------------------------------------------------------------- percorsi
    @staticmethod
    def _resolve(base_dir: str, ref: str) -> str | None:
        """Percorso dentro lo zip di ``ref`` relativo a ``base_dir``; None se esterno, vuoto o fuori dall'archivio."""
        ref = (ref or "").strip()
        if not ref or ref.startswith("#"):
            return None
        parts = urlsplit(ref)
        if parts.scheme or parts.netloc:
            return None
        path = unquote(parts.path).replace("\\", "/")
        if not path or "\x00" in path:
            return None
        full = posixpath.normpath(path.lstrip("/") if path.startswith("/") else posixpath.join(base_dir, path))
        if full in ("", ".") or full == ".." or full.startswith("../") or full.startswith("/"):
            return None
        return full

    # -------------------------------------------------------------- render
    def render(self, href: str) -> str:
        """HTML semplice e sicuro del capitolo ``href`` (come in ``Chapter.href``). ``KeyError`` se non è un capitolo."""
        key = unquote(href.split("#", 1)[0]) if href not in self.book._names else href
        if key not in {c.href for c in self.chapters()}:
            raise KeyError(href)
        try:
            root = self._parse(key)
        except Exception as exc:  # noqa: BLE001
            log.warning("%s: documento non leggibile (%s)", key, exc)
            root = None
        if root is None:
            return "<html><body></body></html>"
        body = next((el for el in root.iter() if localname(el) == "body"), root)
        out: list[str] = []
        try:
            self._emit_children(body, posixpath.dirname(key), out, 0)
        except Exception as exc:  # noqa: BLE001 - ripiego: solo il testo
            log.warning("%s: resa HTML fallita (%s), uso il solo testo", key, exc)
            out = [f"<p>{html.escape(_clean(self._plain_text(body)))}</p>"]
        return "<html><body>" + "".join(out) + "</body></html>"

    def _emit_children(self, el: etree._Element, base: str, out: list[str], depth: int) -> None:
        if el.text:
            out.append(html.escape(el.text, quote=False))
        for child in el:
            self._emit(child, base, out, depth + 1)
            if child.tail:
                out.append(html.escape(child.tail, quote=False))

    def _emit(self, el: etree._Element, base: str, out: list[str], depth: int) -> None:
        name = localname(el)
        if not name or name in _DROP:
            return
        if depth > _MAX_DEPTH:
            out.append(html.escape(self._plain_text(el), quote=False))
            return
        if name == "svg":
            for img in el.iter():
                if localname(img) == "image":
                    out.append(self._image(img.get(f"{{{NS_XLINK}}}href") or img.get("href") or "", "", base))
            return
        if name == "img":
            out.append(self._image(el.get("src") or "", el.get("alt") or "", base))
            return
        if name == "br" or name == "hr":
            out.append(f"<{name}/>")
            return
        if name == "ruby":
            self._emit_ruby(el, base, out, depth)
            return
        if name == "a":
            if el.get("href"):
                out.append('<a href="#">')
                self._emit_children(el, base, out, depth)
                out.append("</a>")
            else:
                self._emit_children(el, base, out, depth)
            return
        if name in _KEEP:
            attrs = ""
            if name in ("td", "th"):
                for attr in ("colspan", "rowspan"):
                    value = (el.get(attr) or "").strip()
                    if _NUM_RE.match(value) and int(value) > 0:
                        attrs += f' {attr}="{int(value)}"'
            elif name == "table":
                attrs = ' border="1" cellspacing="0" cellpadding="4"'
            out.append(f"<{name}{attrs}>")
            self._emit_children(el, base, out, depth)
            out.append(f"</{name}>")
        elif name in _AS_DIV:
            out.append("<div>")
            self._emit_children(el, base, out, depth)
            out.append("</div>")
        else:  # span e sconosciuti: solo il contenuto
            self._emit_children(el, base, out, depth)

    def _emit_ruby(self, ruby: etree._Element, base: str, out: list[str], depth: int) -> None:
        """«base (lettura)». Ogni ``rb`` è una base a sé, il resto si accumula nella base corrente; le ``rt`` che
        seguono si abbinano alle basi (una a una se i numeri coincidono, altrimenti unite). La base non si perde mai."""
        bases: list[list[str]] = []
        readings: list[str] = []
        plain_open = False  # l'ultima base è testo semplice e può ancora crescere

        def flush() -> None:
            nonlocal bases, readings
            texts = ["".join(b) for b in bases]
            if len(texts) > 1 and len(texts) == len(readings):
                pairs = list(zip(texts, readings, strict=True))
            else:
                pairs = [("".join(texts), " ".join(r for r in readings if r))]
            for text, reading in pairs:
                out.append(f"{text} ({reading})" if reading and text.strip() else text)
            bases, readings = [], []

        def add_base(piece: list[str], is_rb: bool) -> None:
            nonlocal plain_open
            if readings:
                flush()
            if is_rb or not plain_open or not bases:
                bases.append([])
            bases[-1].extend(piece)
            plain_open = not is_rb

        if ruby.text:
            add_base([html.escape(ruby.text, quote=False)], False)
        for child in ruby:
            name = localname(child)
            if name in ("rt", "rtc"):
                readings.append(html.escape(_clean(self._plain_text_all(child)), quote=False))
                plain_open = False
            elif name != "rp":
                piece: list[str] = []
                if name == "rb":
                    self._emit_children(child, base, piece, depth + 1)
                else:
                    self._emit(child, base, piece, depth + 1)
                add_base(piece, name == "rb")
            if child.tail:
                add_base([html.escape(child.tail, quote=False)], False)
        flush()

    @staticmethod
    def _plain_text_all(el: etree._Element) -> str:
        return "".join(el.itertext())

    # ------------------------------------------------------------ immagini
    def _placeholder(self, label: str) -> str:
        return html.escape(t("[immagine non mostrata: {name}]", name=label or "?"), quote=False)

    def _image(self, ref: str, alt: str, base: str) -> str:
        label = _clean(alt) or posixpath.basename(unquote(urlsplit(ref).path)) or ""
        ref = (ref or "").strip()
        if ref.lower().startswith("data:"):
            ok = ref.lower().startswith("data:image/") and len(ref) <= self.max_image_bytes * 4 // 3 + 64 and '"' not in ref
            return f'<img src="{ref}"/>' if ok else self._placeholder(label)
        target = self._resolve(base, ref)
        if target is None:
            return self._placeholder(label)
        if target not in self._images:
            self._images[target] = self._load_image(target)
        uri = self._images[target]
        if uri is None:
            return self._placeholder(label)
        return f'<img src="{uri}"{self._width_attr(target)} alt="{html.escape(label)}"/>'

    def _load_image(self, target: str) -> str | None:
        if target not in self.book._names:
            return None
        size = self._file_size(target)
        if size is None or size > self.max_image_bytes:
            return None
        try:
            data = self.book.read(target)
        except Exception as exc:  # noqa: BLE001
            log.warning("Immagine %s non leggibile: %s", target, exc)
            return None
        if len(data) > self.max_image_bytes:
            return None
        manifest_type = next((i.media_type for i in self.book.manifest.values() if i.href == target), "")
        mime = _sniff_mime(data) or (manifest_type if manifest_type in _IMG_MIMES else None) \
            or (mimetypes.guess_type(target)[0] if (mimetypes.guess_type(target)[0] or "") in _IMG_MIMES else None)
        if mime not in _IMG_MIMES:
            return None
        self._sizes[target] = _image_size(data)
        return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"

    def _width_attr(self, target: str) -> str:
        size = self._sizes.get(target)
        if size and size[0] > self.max_image_width:
            return f' width="{self.max_image_width}"'
        return ""

    def _file_size(self, name: str) -> int | None:
        if self._file_sizes is None:
            with open_zip(self.book.path) as zf:
                self._file_sizes = {i.filename: i.file_size for i in zf.infolist()}
        return self._file_sizes.get(name)
