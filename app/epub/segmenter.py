"""Estrazione dei segmenti traducibili da un documento XHTML e ricostruzione.

Ogni blocco "foglia" (p, h1..h6, li, td, ...) diventa un segmento. La
formattazione inline viene rappresentata con tag brevi e numerati che i
modelli LLM conservano molto meglio dei vecchi segnaposto ``[[EM_START]]``:

    <p>I love <em>magic</em>.<a id="p2"/></p>   ->   I love <t1>magic</t1>.<x2/>

``<tN>...</tN>`` = formattazione con testo (em, strong, span, a con testo...)
``<xN/>``        = elemento senza testo da conservare identico (br, img, ancore)

Alla ricostruzione si ripristinano gli elementi originali con tutti gli
attributi. Se il modello rovina i tag, ``apply`` usa un ripiego tollerante
invece di interrompere la traduzione del libro.
"""

from __future__ import annotations

import codecs
import copy
from dataclasses import dataclass, field
import html
import html.entities
import logging
import re

from lxml import etree

from app.i18n import t

log = logging.getLogger(__name__)

BLOCK_TAGS = {
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "dt", "dd", "td", "th",
    "caption", "figcaption", "blockquote", "div", "section", "article", "aside",
    "header", "footer", "nav", "main", "figure", "ul", "ol", "dl", "table",
    "thead", "tbody", "tfoot", "tr", "body", "hgroup", "details", "summary",
    "address", "center",
}
# Elementi il cui contenuto non va mai tradotto (vengono conservati identici).
# <ruby> NON è qui: vedi RUBY_READING_TAGS e _ruby_base.
SKIP_TAGS = {"script", "style", "svg", "math", "code", "pre", "rt", "rp", "rtc", "kbd", "samp", "var", "head", "object",
             "iframe", "noscript", "template"}

# Ruby/furigana. Decisione (documentata anche nei test):
# * in estrazione il testo base (<rb> oppure i nodi di testo diretti di <ruby>) entra nel segmento come
#   testo normale, senza segnaposto; le letture <rt>/<rtc> e le parentesi <rp> NON vanno al modello;
# * in ricostruzione l'elemento <ruby> viene sostituito dal testo tradotto, cioè sparisce insieme a
#   <rt>/<rp>: le lingue d'arrivo supportate (diverse dal giapponese) non usano il furigana;
# * un blocco fatto solo di ruby (es. <h1><ruby>魔法<rt>まほう</rt></ruby></h1>) produce comunque un segmento;
# * senza apply() il documento serializzato resta identico all'originale (il ruby c'è ancora).
RUBY_READING_TAGS = {"rt", "rp", "rtc"}

_TAG_RE = re.compile(r"<(/?)\s*([tx])\s*(\d+)\s*(/?)\s*>", re.IGNORECASE)
_WS_RE = re.compile(r"[ \t\r\n\f]+")
_WS = " \t\r\n\f"
_ENTITY_RE = re.compile(r"&([A-Za-z][A-Za-z0-9]*);")
_XML_ENTITIES = {"amp", "lt", "gt", "quot", "apos"}

# Testo letterale che somiglia a un segnaposto (es. «&lt;x1/&gt;» nel libro): nel segmento si inserisce un
# WORD JOINER dopo «<», così _TAG_RE non lo riconosce come tag; viene tolto in ricostruzione.
_ESC = "\u2060"
# Entità HTML che un modello può scrivere nel testo tradotto (&amp; &nbsp; &#8217; ...).
_TEXT_ENTITY_RE = re.compile(r"&(?:[A-Za-z][A-Za-z0-9]*|#[0-9]+|#[xX][0-9A-Fa-f]+);")


def localname(el: etree._Element) -> str:
    tag = el.tag
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        tag = tag.split("}", 1)[1]
    return tag.lower()


def has_letters(text: str) -> bool:
    return any(ch.isalpha() for ch in text)


def _escape_placeholders(text: str) -> str:
    """Rende inoffensive le sequenze del testo che il parser dei tag scambierebbe per <tN>/<xN/>."""
    return _TAG_RE.sub(lambda m: "<" + _ESC + m.group(0)[1:], text)


def _unescape_placeholders(text: str) -> str:
    return text.replace("<" + _ESC, "<")


def _decode_entities(text: str, keep: set[str] | frozenset[str] = frozenset()) -> str:
    """Decodifica le entità HTML scritte dal modello (``&amp;`` → ``&``), tranne quelle già presenti
    letteralmente nel testo sorgente (``keep``): lì erano testo vero e vanno conservate."""

    def repl(m: re.Match[str]) -> str:
        token = m.group(0)
        if token in keep:
            return token
        decoded = html.unescape(token)
        return token if decoded == token else decoded

    return _TEXT_ENTITY_RE.sub(repl, text) if "&" in text else text


# ------------------------------------------------------------- codifica e parsing
_BOMS: tuple[tuple[bytes, str], ...] = (
    (codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"), (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16"),
)
_XML_DECL_ENC_RE = re.compile(r"""^\s*<\?xml[^>]*?\bencoding\s*=\s*(["'])([A-Za-z0-9._:-]+)\1""", re.IGNORECASE)
_META_CHARSET_RE = re.compile(r"""(<meta\b[^>]*?\bcharset\s*=\s*["']?\s*)([A-Za-z0-9._:-]+)""", re.IGNORECASE)
# Ripieghi se la codifica dichiarata non decodifica il file (codifiche "sorelle" più ampie).
_FALLBACKS = {"shift_jis": ("cp932",), "euc_jp": ("euc_jis_2004",), "iso8859-1": ("cp1252", "latin-1"),
              "cp1252": ("latin-1",), "ascii": ("cp1252", "latin-1"), "gb2312": ("gb18030",), "gbk": ("gb18030",),
              "euc_kr": ("cp949",)}


def _codec_name(name: str) -> str | None:
    try:
        return codecs.lookup(name).name
    except LookupError:
        return None


def detect_encoding(data: bytes) -> str:
    """Codifica di un documento: BOM → dichiarazione XML → UTF-8 se valido → <meta charset>/http-equiv → utf-8."""
    for bom, enc in _BOMS:
        if data.startswith(bom):
            return enc
    if data.startswith(b"<\x00?\x00"):
        return "utf-16-le"
    if data.startswith(b"\x00<\x00?"):
        return "utf-16-be"
    head = data[:4096].decode("latin-1")
    m = _XML_DECL_ENC_RE.match(head)
    if m and _codec_name(m.group(2)):
        return _codec_name(m.group(2)) or "utf-8"
    # Senza dichiarazione XML il default di XML è UTF-8: il <meta charset> conta solo se i byte non
    # sono UTF-8 valido (molti EPUB hanno un meta "iso-8859-1" rimasto dal modello ma testo UTF-8).
    try:
        data.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        pass
    m = _META_CHARSET_RE.search(head)
    if m and _codec_name(m.group(2)):
        return _codec_name(m.group(2)) or "utf-8"
    return "utf-8"


def _fix_entities(data: bytes) -> bytes:
    """Converte le entità HTML (&nbsp; ...) in riferimenti numerici, validi in XML (documento UTF-8)."""
    return _replace_entities(data.decode("utf-8", errors="replace")).encode("utf-8")


def _replace_entities(text: str) -> str:
    def repl(m: re.Match[str]) -> str:
        name = m.group(1)
        if name in _XML_ENTITIES:
            return m.group(0)
        cp = html.entities.name2codepoint.get(name)
        return f"&#{cp};" if cp else m.group(0)

    return _ENTITY_RE.sub(repl, text)


def decode_document(data: bytes) -> tuple[str, str, list[str]]:
    """Decodifica un documento XHTML/XML. Restituisce (testo pronto per il parser UTF-8, codifica
    originale, avvisi). I documenti non UTF-8 vengono convertiti: la dichiarazione XML e il
    <meta charset> vengono riscritti in utf-8 (l'EPUB richiede UTF-8 o UTF-16)."""
    warnings: list[str] = []
    enc = detect_encoding(data)
    if enc in ("utf-8", "utf-8-sig"):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("utf-8", errors="replace")
            warnings.append(t("byte non validi in UTF-8 sostituiti con «�»"))
        # documento già UTF-8: nessuna riscrittura, il round-trip resta identico
        return _replace_entities(text), "utf-8", warnings

    text: str | None = None
    for candidate in (enc, *_FALLBACKS.get(enc, ())):
        try:
            text = data.decode(candidate)
            break
        except (UnicodeDecodeError, LookupError):
            continue
    if text is None:
        text = data.decode(enc, errors="replace")
        warnings.append(t("byte non validi nella codifica {enc} sostituiti con «�»", enc=enc))
    text = text.lstrip("\ufeff")
    # dichiarazione XML e meta charset coerenti con l'uscita UTF-8
    text = _XML_DECL_ENC_RE.sub(lambda m: m.group(0)[: m.start(2) - m.start(0)] + "utf-8" + m.group(1), text, count=1)
    text = _META_CHARSET_RE.sub(lambda m: m.group(1) + "utf-8", text)
    return _replace_entities(text), enc, warnings


_PROTECTED_RE = re.compile(r"<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>|<!DOCTYPE(?:[^\[>]|\[.*?\])*>",
                           re.DOTALL | re.IGNORECASE)
_BARE_AMP_RE = re.compile(r"&(?!(?:[A-Za-z_][A-Za-z0-9._-]*|#[0-9]+|#[xX][0-9A-Fa-f]+);)")
_BARE_LT_RE = re.compile(r"<(?![A-Za-z_:/!?])")
_VOID_HTML = "br|hr|img|meta|link|input|wbr"
_VOID_OPEN_RE = re.compile(rf"""<({_VOID_HTML})\b((?:[^>"']|"[^"]*"|'[^']*')*)>""", re.IGNORECASE)
_VOID_CLOSE_RE = re.compile(rf"</({_VOID_HTML})\s*>", re.IGNORECASE)


def repair_markup(text: str) -> tuple[str, list[str]]:
    """Corregge gli errori più comuni dell'XHTML scritto a mano: «&» e «<» nudi nel testo, elementi
    vuoti HTML non chiusi (<br>, <img ...>). Commenti, CDATA, PI e DOCTYPE non vengono toccati."""
    counts = {"amp": 0, "lt": 0, "void": 0}

    def void(m: re.Match[str]) -> str:
        attrs = m.group(2)
        if attrs.rstrip().endswith("/"):
            return m.group(0)
        counts["void"] += 1
        return f"<{m.group(1)}{attrs.rstrip()}/>"

    def fix(chunk: str) -> str:
        chunk, n = _BARE_AMP_RE.subn("&amp;", chunk)
        counts["amp"] += n
        chunk, n = _BARE_LT_RE.subn("&lt;", chunk)
        counts["lt"] += n
        chunk = _VOID_OPEN_RE.sub(void, chunk)
        if counts["void"]:
            chunk = _VOID_CLOSE_RE.sub("", chunk)  # </br> rimasti orfani dopo la chiusura
        return chunk

    out: list[str] = []
    pos = 0
    for m in _PROTECTED_RE.finditer(text):
        out.append(fix(text[pos : m.start()]))
        out.append(m.group(0))
        pos = m.end()
    out.append(fix(text[pos:]))
    fixes: list[str] = []
    if counts["amp"]:
        fixes.append(t("{n} «&» non validi convertiti in &amp;", n=counts["amp"]))
    if counts["lt"]:
        fixes.append(t("{n} «<» nel testo convertiti in &lt;", n=counts["lt"]))
    if counts["void"]:
        fixes.append(t("{n} elementi vuoti non chiusi (br, img…) chiusi", n=counts["void"]))
    return "".join(out), fixes


def _visible_chars(text: str) -> int:
    """Numero di caratteri di testo (non spazi) in un sorgente XML, per stimare le perdite del recover."""
    text = re.sub(r"<!--.*?-->|<\?.*?\?>|<!DOCTYPE(?:[^\[>]|\[.*?\])*>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", text, flags=re.DOTALL)
    text = html.unescape(re.sub(r"<[^>]*>", "", text))
    return sum(1 for ch in text if not ch.isspace())


def parse_markup(text: str) -> tuple[etree._Element | None, list[str]]:
    """Parser rigoroso; se fallisce ripara il markup e riprova; solo come ultima spiaggia recover=True.
    Restituisce la radice (None se illeggibile) e l'elenco delle riparazioni fatte."""
    strict = etree.XMLParser(recover=False, resolve_entities=False, huge_tree=True, remove_blank_text=False)
    try:
        return etree.fromstring(text.encode("utf-8"), strict), []
    except etree.XMLSyntaxError as exc:
        error = str(exc)
    repaired, fixes = repair_markup(text)
    if fixes:
        try:
            return etree.fromstring(repaired.encode("utf-8"), strict), fixes
        except etree.XMLSyntaxError as exc:
            error = str(exc)
    tolerant = etree.XMLParser(recover=True, resolve_entities=False, huge_tree=True, remove_blank_text=False)
    try:
        root = etree.fromstring(repaired.encode("utf-8"), tolerant)
    except etree.XMLSyntaxError:
        root = None
    if root is None:
        return None, fixes
    fixes.append(t("XHTML malformato letto in modo tollerante ({error})", error=error[:120]))
    lost = _visible_chars(repaired) - sum(1 for ch in root.xpath("string()") if not ch.isspace())
    if lost > 0:
        fixes.append(t("possibile perdita di testo: {n} caratteri", n=lost))
    return root, fixes


@dataclass(slots=True)
class InlineRef:
    kind: str  # "pair" | "void"
    element: etree._Element


@dataclass(slots=True)
class Segment:
    """Unità di traduzione."""

    seg_id: str
    doc: str
    source: str  # testo con tag <tN>/<xN/>
    element: etree._Element = field(repr=False)
    mode: str = "inner"  # "inner" (contenuto del blocco) | "text" | "tail"
    refs: dict[int, InlineRef] = field(default_factory=dict, repr=False)
    wrap: list[int] = field(default_factory=list)  # tag pair che avvolgono tutto il blocco
    lead_ws: str = ""
    trail_ws: str = ""
    # spazi iniziali/finali DENTRO ciascun tag di ``wrap`` (<b> x </b>), nello stesso ordine
    wrap_ws: list[tuple[str, str]] = field(default_factory=list)

    @property
    def plain(self) -> str:
        return strip_tags(self.source)

    @property
    def tag_ids(self) -> set[int]:
        return set(self.refs) - set(self.wrap)


def strip_tags(text: str) -> str:
    """Testo senza segnaposto (le sequenze letterali protette con _ESC tornano testo normale)."""
    return _unescape_placeholders(_WS_RE.sub(" ", _TAG_RE.sub("", text)).strip(_WS))


def _ruby_base(ruby: etree._Element) -> str:
    """Testo base di un <ruby>: <rb> o nodi di testo diretti, senza letture (<rt>, <rtc>) né <rp>."""
    parts: list[str] = [ruby.text or ""]
    for child in ruby:
        if isinstance(child.tag, str) and localname(child) not in RUBY_READING_TAGS:
            parts.append(_visible_text(child))
        parts.append(child.tail or "")
    return "".join(parts)


def _visible_text(el: etree._Element) -> str:
    """Testo che il lettore vede (e che va al modello): senza SKIP_TAGS e senza le letture ruby."""
    name = localname(el)
    if name == "ruby":
        return _ruby_base(el)
    if name in SKIP_TAGS or not isinstance(el.tag, str):
        return ""
    parts: list[str] = [el.text or ""]
    for child in el:
        parts.append(_visible_text(child))
        parts.append(child.tail or "")
    return "".join(parts)


class XhtmlDocument:
    """Documento XHTML parsato con l'elenco dei segmenti traducibili."""

    def __init__(self, name: str, data: bytes) -> None:
        self.name = name
        text, self.encoding, warnings = decode_document(data)
        root, repairs = parse_markup(text)
        if root is None:
            raise ValueError(f"Documento non leggibile: {name}")
        # Problemi riparati in lettura (codifica, XHTML malformato): da riportare nel report.
        self.warnings: list[str] = warnings + repairs
        for w in self.warnings:
            log.warning("%s: %s", name, w)
        self.tree = root.getroottree()
        self.root = root
        xml_lang = "{http://www.w3.org/XML/1998/namespace}lang"
        self.original_lang: str | None = root.get(xml_lang) or root.get("lang")
        self.segments: list[Segment] = []
        self._counter = 0
        self._collect()

    # -------------------------------------------------------------- extract
    def _next_id(self) -> str:
        self._counter += 1
        return f"{self.name}#{self._counter}"

    def _collect(self) -> None:
        for el in self.root.iter():
            if localname(el) == "title" and el.getparent() is not None and localname(el.getparent()) == "head":
                if el.text and has_letters(el.text) and len(el) == 0:
                    self._add_text_segment(el, "text")
        body = next((e for e in self.root.iter() if localname(e) == "body"), self.root)
        self._walk(body)

    def _walk(self, el: etree._Element) -> None:
        name = localname(el)
        if name in SKIP_TAGS or not isinstance(el.tag, str):
            return
        if name in BLOCK_TAGS:
            if not self._has_block_descendant(el):
                self._add_inner_segment(el)
                return
            # Contenitore misto: testo "sciolto" tra blocchi tradotto a parte.
            if el.text and has_letters(el.text):
                self._add_text_segment(el, "text")
            for child in el:
                self._walk(child)
                if child.tail and has_letters(child.tail):
                    self._add_text_segment(child, "tail")
            return
        # Elemento inline fuori da un blocco (raro): traducilo come blocco.
        if self._has_block_descendant(el):
            for child in el:
                self._walk(child)
        else:
            self._add_inner_segment(el)

    def _has_block_descendant(self, el: etree._Element) -> bool:
        for d in el.iterdescendants():
            if localname(d) in BLOCK_TAGS:
                return True
        return False

    def _add_text_segment(self, el: etree._Element, mode: str) -> None:
        raw = el.text if mode == "text" else el.tail
        if not raw:
            return
        stripped = raw.strip(_WS)
        lead = raw[: len(raw) - len(raw.lstrip(_WS))]
        trail = raw[len(raw.rstrip(_WS)) :]
        self.segments.append(
            Segment(
                seg_id=self._next_id(),
                doc=self.name,
                source=_escape_placeholders(_WS_RE.sub(" ", stripped)),
                element=el,
                mode=mode,
                lead_ws=lead,
                trail_ws=trail,
            )
        )

    def _add_inner_segment(self, el: etree._Element) -> None:
        refs: dict[int, InlineRef] = {}
        counter = [0]

        def encode_children(parent: etree._Element) -> str:
            parts: list[str] = [_escape_placeholders(parent.text or "")]
            for child in parent:
                if not isinstance(child.tag, str):  # commenti / processing instruction
                    counter[0] += 1
                    refs[counter[0]] = InlineRef("void", child)
                    parts.append(f"<x{counter[0]}/>")
                elif localname(child) == "ruby":
                    # solo il testo base, come testo normale (vedi RUBY_READING_TAGS)
                    parts.append(_escape_placeholders(_ruby_base(child)))
                else:
                    counter[0] += 1
                    idx = counter[0]
                    # Elemento senza testo visibile → <xN/>; con testo, anche di sola punteggiatura
                    # (<span>「</span>, <span>“</span>) → <tN>…</tN>, così il modello la vede.
                    if localname(child) in SKIP_TAGS or not _visible_text(child).strip():
                        refs[idx] = InlineRef("void", child)
                        parts.append(f"<x{idx}/>")
                    else:
                        refs[idx] = InlineRef("pair", child)
                        parts.append(f"<t{idx}>{encode_children(child)}</t{idx}>")
                parts.append(_escape_placeholders(child.tail or ""))
            return "".join(parts)

        if localname(el) == "ruby":  # ruby fuori da un blocco: diventa il suo testo base
            encoded = _escape_placeholders(_ruby_base(el))
        else:
            encoded = encode_children(el)
        if not has_letters(strip_tags(encoded)):
            return
        lead = encoded[: len(encoded) - len(encoded.lstrip(_WS))]
        trail = encoded[len(encoded.rstrip(_WS)) :]
        raw = encoded.strip(_WS)

        # Se un unico tag avvolge tutto (<p><em>...</em></p>) lo togliamo dal prompt, ricordando gli
        # spazi interni (<b> x </b>) per rimetterli in ricostruzione.
        wrap: list[int] = []
        wrap_ws: list[tuple[str, str]] = []
        while True:
            m = re.fullmatch(r"<t(\d+)>(.*)</t\1>", raw, flags=re.DOTALL)
            if not m:
                break
            inner = m.group(2)
            idx = int(m.group(1))
            # verifica che il tag di chiusura trovato sia proprio quello d'apertura
            if f"<t{idx}>" in inner:
                break
            wrap.append(idx)
            stripped = inner.strip(_WS)
            if not stripped:
                wrap_ws.append((inner, ""))
            else:
                wrap_ws.append((inner[: len(inner) - len(inner.lstrip(_WS))], inner[len(inner.rstrip(_WS)) :]))
            raw = stripped
        source = _WS_RE.sub(" ", raw)

        self.segments.append(
            Segment(
                seg_id=self._next_id(),
                doc=self.name,
                source=source,
                element=el,
                mode="inner",
                refs=refs,
                wrap=wrap,
                lead_ws=lead,
                trail_ws=trail,
                wrap_ws=wrap_ws,
            )
        )

    # ---------------------------------------------------------------- apply
    def apply(self, segment: Segment, translation: str) -> list[str]:
        """Applica la traduzione al DOM. Restituisce eventuali avvisi (mai eccezioni)."""
        warnings: list[str] = []
        translation = translation.strip()
        # entità scritte dal modello (&amp; &nbsp;...) → caratteri, tranne quelle già letterali nel sorgente
        keep = set(_TEXT_ENTITY_RE.findall(segment.source))
        if segment.mode == "text":
            segment.element.text = segment.lead_ws + _decode_entities(strip_tags(translation), keep) + segment.trail_ws
            return warnings
        if segment.mode == "tail":
            segment.element.tail = segment.lead_ws + _decode_entities(strip_tags(translation), keep) + segment.trail_ws
            return warnings

        full = translation
        wrap_ws = segment.wrap_ws if len(segment.wrap_ws) == len(segment.wrap) else [("", "")] * len(segment.wrap)
        for idx, (lead, trail) in zip(reversed(segment.wrap), reversed(wrap_ws), strict=True):
            full = f"<t{idx}>{lead}{full}{trail}</t{idx}>"

        nodes, problems = parse_tagged(full, segment.refs)
        warnings.extend(problems)

        el = segment.element
        tail = el.tail
        for child in list(el):
            el.remove(child)
        el.text = None
        _build(el, nodes, segment.refs, keep)
        if segment.lead_ws:
            el.text = segment.lead_ws + (el.text or "")
        el.tail = tail
        if segment.trail_ws:
            if len(el):
                last = el[-1]
                last.tail = (last.tail or "").rstrip() + segment.trail_ws
            else:
                el.text = (el.text or "").rstrip() + segment.trail_ws
        return warnings

    def _is_xhtml1(self) -> bool:
        """DOCTYPE XHTML 1.0/1.1: lì l'attributo «lang» non va aggiunto su <html> (solo xml:lang)."""
        info = self.tree.docinfo
        ident = f"{info.public_id or ''} {info.system_url or ''}"
        return bool(re.search(r"XHTML\s+1\.|xhtml1", ident, re.IGNORECASE))

    def set_language(self, code: str, source_code: str | None = None) -> None:
        """Imposta la lingua del documento e degli elementi interni che avevano la lingua di partenza.

        ``source_code``: lingua di partenza; se None si usa quella originale della radice."""
        xml_lang = "{http://www.w3.org/XML/1998/namespace}lang"
        source = (source_code or self.original_lang or "").strip().lower()
        if localname(self.root) == "html" and self._is_xhtml1():
            if self.root.get("lang") is not None:
                self.root.set("lang", code)
            self.root.set(xml_lang, code)
        else:
            if self.root.get("lang") is not None or localname(self.root) == "html":
                self.root.set("lang", code)
            if self.root.get(xml_lang) is not None:
                self.root.set(xml_lang, code)
        if not source:
            return

        def same(value: str | None) -> bool:
            v = (value or "").strip().lower()
            return bool(v) and (v == source or v.split("-")[0] == source.split("-")[0])

        for el in self.root.iterdescendants():
            if not isinstance(el.tag, str):
                continue
            for attr in ("lang", xml_lang):
                if same(el.get(attr)):
                    el.set(attr, code)

    def serialize(self) -> bytes:
        return etree.tostring(self.tree, xml_declaration=True, encoding="utf-8")


# ---------------------------------------------------------------- tag parsing
@dataclass(slots=True)
class _Node:
    kind: str  # "text" | "pair" | "void"
    text: str = ""
    idx: int = 0
    children: list[_Node] = field(default_factory=list)


def check_tags(text: str, expected: set[int], refs: dict[int, InlineRef]) -> str | None:
    """Verifica rigorosa dei tag. Ritorna None se ok, altrimenti il motivo."""
    stack: list[int] = []
    seen: list[int] = []
    for m in _TAG_RE.finditer(text):
        closing, kind, num, selfclose = m.group(1), m.group(2).lower(), int(m.group(3)), m.group(4)
        ref = refs.get(num)
        if ref is None or num not in expected:
            return t("tag sconosciuto <{tag}>", tag=f"{kind}{num}")
        if kind == "x":
            if ref.kind != "void":
                return t("tag <{tag}> non previsto", tag=f"x{num}/")
            seen.append(num)
            continue
        if ref.kind != "pair":
            return t("tag <{tag}> non previsto", tag=f"t{num}")
        if selfclose:
            return t("tag <{tag}> malformato", tag=f"t{num}/")
        if not closing:
            stack.append(num)
            seen.append(num)
        else:
            if not stack or stack[-1] != num:
                return t("chiusura </t{n}> fuori ordine", n=num)
            stack.pop()
    if stack:
        return t("tag <t{n}> non chiuso", n=stack[-1])
    if sorted(seen) != sorted(expected):
        missing = sorted(set(expected) - set(seen))
        dup = sorted({n for n in seen if seen.count(n) > 1})
        if missing:
            return t("tag mancanti: ") + ", ".join(f"{n}" for n in missing)
        if dup:
            return t("tag duplicati: ") + ", ".join(f"{n}" for n in dup)
    return None


def parse_tagged(text: str, refs: dict[int, InlineRef]) -> tuple[list[_Node], list[str]]:
    """Parser tollerante: tag sconosciuti/sbilanciati vengono scartati, quelli mancanti reinseriti."""
    problems: list[str] = []
    root = _Node("pair")
    stack: list[_Node] = [root]
    used: set[int] = set()
    pos = 0
    for m in _TAG_RE.finditer(text):
        if m.start() > pos:
            stack[-1].children.append(_Node("text", text=text[pos : m.start()]))
        pos = m.end()
        closing, kind, num = m.group(1), m.group(2).lower(), int(m.group(3))
        ref = refs.get(num)
        if ref is None or num in used and not closing:
            problems.append(f"tag ignorato <{kind}{num}>")
            continue
        if ref.kind == "void" or kind == "x":
            if ref.kind == "void" and num not in used:
                stack[-1].children.append(_Node("void", idx=num))
                used.add(num)
            continue
        if not closing:
            node = _Node("pair", idx=num)
            stack[-1].children.append(node)
            stack.append(node)
            used.add(num)
        else:
            if any(n.idx == num for n in stack[1:]):
                while stack[-1].idx != num:
                    stack.pop()
                stack.pop()
            else:
                problems.append(f"chiusura orfana </t{num}>")
    if pos < len(text):
        stack[-1].children.append(_Node("text", text=text[pos:]))
    if len(stack) > 1:
        problems.append("tag non chiusi corretti automaticamente")

    # Elementi vuoti mancanti (ancore, immagini, a capo): reinseriti in posizione plausibile.
    for num, ref in refs.items():
        if ref.kind == "void" and num not in used:
            problems.append(f"elemento <x{num}/> reinserito")
            node = _Node("void", idx=num)
            if num == min(refs):
                root.children.insert(0, node)
            else:
                root.children.append(node)
    missing_pairs = [n for n, r in refs.items() if r.kind == "pair" and n not in used]
    if missing_pairs:
        problems.append("formattazione persa: " + ", ".join(f"t{n}" for n in missing_pairs))
    return root.children, problems


def _build(
    parent: etree._Element,
    nodes: list[_Node],
    refs: dict[int, InlineRef],
    keep: set[str] | frozenset[str] = frozenset(),
) -> None:
    last: etree._Element | None = None
    for node in nodes:
        if node.kind == "text":
            text = _decode_entities(_unescape_placeholders(node.text), keep)
            if last is None:
                parent.text = (parent.text or "") + text
            else:
                last.tail = (last.tail or "") + text
            continue
        original = refs[node.idx].element
        new = copy.deepcopy(original)  # conserva attributi e dichiarazioni di namespace locali (nsmap)
        new.tail = None
        if node.kind == "pair":
            for child in list(new):
                new.remove(child)
            new.text = None
            _build(new, node.children, refs, keep)
        parent.append(new)
        last = new


class NcxDocument(XhtmlDocument):
    """Indice toc.ncx (EPUB2): si traducono solo le etichette <navLabel><text>."""

    def _collect(self) -> None:
        for el in self.root.iter():
            parent = el.getparent()
            if (
                localname(el) == "text"
                and parent is not None
                and localname(parent) == "navlabel"
                and el.text
                and has_letters(el.text)
                and len(el) == 0
            ):
                self._add_text_segment(el, "text")

    def set_language(self, code: str, source_code: str | None = None) -> None:  # l'NCX non ha lingua significativa
        return

    def set_doc_title(self, title: str) -> None:
        """Titolo del libro nell'indice (<docTitle><text>)."""
        for el in self.root.iter():
            parent = el.getparent()
            if localname(el) == "text" and parent is not None and localname(parent) == "doctitle":
                el.text = title
