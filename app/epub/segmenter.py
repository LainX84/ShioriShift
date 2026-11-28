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

import copy
from dataclasses import dataclass, field
import html.entities
import re

from lxml import etree

from app.i18n import t

BLOCK_TAGS = {
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "dt", "dd", "td", "th",
    "caption", "figcaption", "blockquote", "div", "section", "article", "aside",
    "header", "footer", "nav", "main", "figure", "ul", "ol", "dl", "table",
    "thead", "tbody", "tfoot", "tr", "body", "hgroup", "details", "summary",
    "address", "center",
}
# Elementi il cui contenuto non va mai tradotto (vengono conservati identici).
SKIP_TAGS = {"script", "style", "svg", "math", "code", "pre", "rt", "rp", "ruby", "kbd", "samp", "var", "head", "object", "iframe", "noscript", "template"}

_TAG_RE = re.compile(r"<(/?)\s*([tx])\s*(\d+)\s*(/?)\s*>", re.IGNORECASE)
_WS_RE = re.compile(r"[ \t\r\n\f]+")
_WS = " \t\r\n\f"
_ENTITY_RE = re.compile(r"&([A-Za-z][A-Za-z0-9]*);")
_XML_ENTITIES = {"amp", "lt", "gt", "quot", "apos"}


def localname(el: etree._Element) -> str:
    tag = el.tag
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        tag = tag.split("}", 1)[1]
    return tag.lower()


def has_letters(text: str) -> bool:
    return any(ch.isalpha() for ch in text)


def _fix_entities(data: bytes) -> bytes:
    """Converte le entità HTML (&nbsp; ...) in riferimenti numerici, validi in XML."""
    text = data.decode("utf-8", errors="replace")

    def repl(m: re.Match[str]) -> str:
        name = m.group(1)
        if name in _XML_ENTITIES:
            return m.group(0)
        cp = html.entities.name2codepoint.get(name)
        return f"&#{cp};" if cp else m.group(0)

    return _ENTITY_RE.sub(repl, text).encode("utf-8")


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

    @property
    def plain(self) -> str:
        return strip_tags(self.source)

    @property
    def tag_ids(self) -> set[int]:
        return set(self.refs) - set(self.wrap)


def strip_tags(text: str) -> str:
    return _WS_RE.sub(" ", _TAG_RE.sub("", text)).strip(_WS)


class XhtmlDocument:
    """Documento XHTML parsato con l'elenco dei segmenti traducibili."""

    def __init__(self, name: str, data: bytes) -> None:
        self.name = name
        parser = etree.XMLParser(recover=True, resolve_entities=False, huge_tree=True, remove_blank_text=False)
        root = etree.fromstring(_fix_entities(data), parser)
        if root is None:
            raise ValueError(f"Documento non leggibile: {name}")
        self.tree = root.getroottree()
        self.root = root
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
                source=_WS_RE.sub(" ", stripped),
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
            parts: list[str] = [parent.text or ""]
            for child in parent:
                if not isinstance(child.tag, str):  # commenti / processing instruction
                    counter[0] += 1
                    refs[counter[0]] = InlineRef("void", child)
                    parts.append(f"<x{counter[0]}/>")
                else:
                    counter[0] += 1
                    idx = counter[0]
                    text_inside = "".join(child.itertext()) if localname(child) not in SKIP_TAGS else ""
                    if localname(child) in SKIP_TAGS or not has_letters(text_inside) and not any(c.isdigit() for c in text_inside):
                        refs[idx] = InlineRef("void", child)
                        parts.append(f"<x{idx}/>")
                    else:
                        refs[idx] = InlineRef("pair", child)
                        parts.append(f"<t{idx}>{encode_children(child)}</t{idx}>")
                parts.append(child.tail or "")
            return "".join(parts)

        encoded = encode_children(el)
        if not has_letters(strip_tags(encoded)):
            return
        lead = encoded[: len(encoded) - len(encoded.lstrip(_WS))]
        trail = encoded[len(encoded.rstrip(_WS)) :]
        source = _WS_RE.sub(" ", encoded).strip(_WS)

        # Se un unico tag avvolge tutto (<p><em>...</em></p>) lo togliamo dal prompt.
        wrap: list[int] = []
        while True:
            m = re.fullmatch(r"<t(\d+)>(.*)</t\1>", source, flags=re.DOTALL)
            if not m:
                break
            inner = m.group(2)
            idx = int(m.group(1))
            # verifica che il tag di chiusura trovato sia proprio quello d'apertura
            if f"<t{idx}>" in inner:
                break
            wrap.append(idx)
            source = inner.strip(_WS)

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
            )
        )

    # ---------------------------------------------------------------- apply
    def apply(self, segment: Segment, translation: str) -> list[str]:
        """Applica la traduzione al DOM. Restituisce eventuali avvisi (mai eccezioni)."""
        warnings: list[str] = []
        translation = translation.strip()
        if segment.mode == "text":
            segment.element.text = segment.lead_ws + strip_tags(translation) + segment.trail_ws
            return warnings
        if segment.mode == "tail":
            segment.element.tail = segment.lead_ws + strip_tags(translation) + segment.trail_ws
            return warnings

        full = translation
        for idx in reversed(segment.wrap):
            full = f"<t{idx}>{full}</t{idx}>"

        nodes, problems = parse_tagged(full, segment.refs)
        warnings.extend(problems)

        el = segment.element
        tail = el.tail
        for child in list(el):
            el.remove(child)
        el.text = None
        _build(el, nodes, segment.refs)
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

    def set_language(self, code: str) -> None:
        xml_lang = "{http://www.w3.org/XML/1998/namespace}lang"
        if self.root.get("lang") is not None or localname(self.root) == "html":
            self.root.set("lang", code)
        if self.root.get(xml_lang) is not None:
            self.root.set(xml_lang, code)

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


def _build(parent: etree._Element, nodes: list[_Node], refs: dict[int, InlineRef]) -> None:
    last: etree._Element | None = None
    for node in nodes:
        if node.kind == "text":
            if last is None:
                parent.text = (parent.text or "") + node.text
            else:
                last.tail = (last.tail or "") + node.text
            continue
        original = refs[node.idx].element
        if node.kind == "void":
            new = copy.deepcopy(original)
            new.tail = None
        else:
            new = original.makeelement(original.tag, original.attrib, nsmap=None)
            _build(new, node.children, refs)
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

    def set_language(self, code: str) -> None:  # l'NCX non ha attributo lingua significativo
        return

    def set_doc_title(self, title: str) -> None:
        """Titolo del libro nell'indice (<docTitle><text>)."""
        for el in self.root.iter():
            parent = el.getparent()
            if localname(el) == "text" and parent is not None and localname(parent) == "doctitle":
                el.text = title
