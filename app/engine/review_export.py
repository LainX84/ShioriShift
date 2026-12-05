"""Revisione affiancata: originale e traduzione paragrafo per paragrafo, con i controlli automatici.

Funziona su due EPUB qualsiasi (anche tradotti con versioni precedenti): i documenti vengono
appaiati per percorso e i segmenti per posizione, dato che la traduzione conserva la struttura.
Produce una pagina HTML autonoma (filtri, ricerca, riepilogo dei controlli) e un CSV.

Controlli, tutti euristici e solo segnalati (nessuna correzione automatica):
* testo non tradotto, rapporto di lunghezza anomalo, numeri diversi dall'originale;
* virgolette sbilanciate, apostrofi/virgolette dritti in un libro con stile tipografico curvo;
* parole della lingua d'origine rimaste nel testo e titoli non tradotti (es. «Miss»);
* parole che non esistono (controllo ortografico) e termini bloccati del glossario non rispettati.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
import csv
from difflib import SequenceMatcher
from dataclasses import dataclass, field
import html
from pathlib import Path
import re

from app.engine.credits import CREDIT_MARK as CREDIT_MARK, is_credit_text  # CREDIT_MARK: ri-esportato
from app.engine.glossary import Glossary
from app.engine.spelling import SpellChecker, frequent_words
from app.engine.typography import detect_style
from app.epub.book import EpubBook
from app.epub.segmenter import NcxDocument, Segment, XhtmlDocument, localname
from app.i18n import t

# Etichette dei controlli (chiave stabile → testo dell'interfaccia)
CHECKS: dict[str, str] = {
    "untranslated": "non tradotto",
    "length": "lunghezza anomala",
    "numbers": "numeri diversi",
    "quotes": "virgolette sbilanciate",
    "straight": "apostrofi o virgolette dritti",
    "residue": "parole della lingua d'origine",
    "titles": "titoli non tradotti",
    "spelling": "parole inesistenti",
    "glossary": "glossario non rispettato",
    "structure": "struttura diversa",
}

# Parole che in un testo tradotto dall'inglese non dovrebbero comparire
_RESIDUE = {
    "en": {"the", "and", "with", "that", "which", "would", "could", "should", "was", "were", "have", "had",
           "this", "from", "they", "their", "there", "what", "when", "because", "about", "you", "your"},
}
# Titoli che vanno tradotti (lingua d'origine, lingua di arrivo) → parole da segnalare se restano
_TITLES = {
    ("en", "it"): ["Miss", "Mister", "Mr", "Mrs", "Sir", "Madam", "Duke", "Duchess", "Count", "Countess",
                   "Baron", "Baroness", "Marquis", "Viscount", "Your Highness", "Your Majesty", "my lord"],
}
_WORD_RE = re.compile(r"[^\W\d_]+")
_NUM_RE = re.compile(r"\d+")


@dataclass(slots=True)
class ReviewRow:
    doc: str
    index: int
    source: str
    target: str
    flags: list[tuple[str, str]] = field(default_factory=list)  # (chiave controllo, dettaglio)


@dataclass(slots=True)
class ReviewResult:
    rows: list[ReviewRow]
    html_path: Path
    csv_path: Path

    @property
    def flagged(self) -> int:
        return sum(1 for r in self.rows if r.flags)

    def counts(self) -> Counter[str]:
        return Counter(k for r in self.rows for k, _ in r.flags)


def _documents(book: EpubBook) -> dict[str, XhtmlDocument]:
    docs: dict[str, XhtmlDocument] = {}
    for item in book.text_documents():
        try:
            docs[item.href] = XhtmlDocument(item.href, book.read(item.href))
        except Exception:  # noqa: BLE001 - documento corrotto: escluso dalla revisione
            continue
    ncx = book.ncx_document()
    if ncx is not None:
        try:
            docs[ncx.href] = NcxDocument(ncx.href, book.read(ncx.href))
        except Exception:  # noqa: BLE001
            pass
    return docs


def _shape(seg: Segment) -> tuple[str, tuple[str, ...], bool]:
    """Impronta di un segmento indipendente dalla lingua: tipo di elemento, numeri, dialogo o no."""
    text = seg.plain.lstrip()
    return localname(seg.element), tuple(_NUM_RE.findall(text)), text[:1] in "“\"«‘'—"


def pair_segments(original: EpubBook, translated: EpubBook) -> list[ReviewRow]:
    """Appaia i segmenti; se un documento ha un numero diverso di paragrafi (es. la riga del credito
    aggiunta nella pagina del copyright) li allinea per tipo di elemento e numeri contenuti."""
    src_docs, tgt_docs = _documents(original), _documents(translated)
    rows: list[ReviewRow] = []
    for href, tdoc in tgt_docs.items():
        sdoc = src_docs.get(href)
        if sdoc is None:
            continue
        s_segs, t_segs = sdoc.segments, tdoc.segments
        pairs: list[tuple[Segment | None, Segment | None]] = []
        extra = len(t_segs) - len(s_segs)
        credits = [x for x in t_segs if is_credit_text(x.plain)]
        if extra > 0 and len(credits) == extra:  # solo la riga del credito in più: la si toglie e si appaia
            pairs = list(zip(s_segs, [x for x in t_segs if not is_credit_text(x.plain)]))
            pairs += [(None, x) for x in credits]
        elif len(s_segs) == len(t_segs):
            pairs = list(zip(s_segs, t_segs))
        else:
            matcher = SequenceMatcher(None, [_shape(x) for x in s_segs], [_shape(x) for x in t_segs], autojunk=False)
            for op, a1, a2, b1, b2 in matcher.get_opcodes():
                if op == "equal" or (op == "replace" and a2 - a1 == b2 - b1):
                    pairs += list(zip(s_segs[a1:a2], t_segs[b1:b2]))
                else:
                    pairs += [(x, None) for x in s_segs[a1:a2]] + [(None, y) for y in t_segs[b1:b2]]
        for i, (a, b) in enumerate(pairs):
            src, tgt = (a.plain if a else ""), (b.plain if b else "")
            if not src.strip() and not tgt.strip():
                continue
            row = ReviewRow(href, i, src, tgt)
            if a is None and not is_credit_text(tgt):
                row.flags.append(("structure", t("paragrafo in più")))
            elif b is None:
                row.flags.append(("structure", t("paragrafo mancante")))
            rows.append(row)
    return rows


def run_checks(
    rows: list[ReviewRow],
    source_code: str,
    target_code: str,
    glossary: Glossary | None = None,
    allowed_words: list[str] | None = None,
) -> None:
    """Aggiunge a ogni riga i controlli automatici che falliscono."""
    style = detect_style(r.source for r in rows)
    spelling = SpellChecker.for_language(target_code) if source_code != target_code else None
    frequent = frequent_words(r.target for r in rows) if spelling else set()
    allowed = list(allowed_words or []) + ([g.target for g in glossary.terms] if glossary else [])
    residue = _RESIDUE.get(source_code, set()) if source_code != target_code else set()
    titles = _TITLES.get((source_code, target_code), [])
    for row in rows:
        src, tgt = row.source, row.target
        if not tgt.strip() or not src.strip():  # paragrafo aggiunto (es. credito) o mancante
            continue
        words_src = len(src.split())
        if source_code != target_code and words_src >= 6 and src.strip() == tgt.strip():
            row.flags.append(("untranslated", ""))
            continue
        if len(src) >= 40:
            ratio = len(tgt) / max(1, len(src))
            if ratio < 0.6 or ratio > 1.9:
                row.flags.append(("length", f"{ratio:.2f}"))
        ns, nt = sorted(_NUM_RE.findall(src)), sorted(_NUM_RE.findall(tgt))
        if ns != nt:
            row.flags.append(("numbers", f"{' '.join(ns) or '–'} → {' '.join(nt) or '–'}"))
        if src.count("“") == src.count("”") and tgt.count("“") != tgt.count("”"):
            row.flags.append(("quotes", f"“{tgt.count('“')} ”{tgt.count('”')}"))
        straight = []
        if style.apostrophe == "’" and "'" in tgt:
            straight.append("'")
        if style.double_quotes in ("curly", "guillemets") and '"' in tgt:
            straight.append('"')
        if straight:
            row.flags.append(("straight", " ".join(straight)))
        if residue:
            src_words = {w.casefold() for w in _WORD_RE.findall(src)}
            hits = sorted({w for w in _WORD_RE.findall(tgt) if w.casefold() in residue} - src_words)
            if len(hits) >= 2:
                row.flags.append(("residue", ", ".join(hits)))
        left = [x for x in titles if re.search(rf"(?<![\w-]){re.escape(x)}(?![\w-])", tgt)]
        if left:
            row.flags.append(("titles", ", ".join(left)))
        if spelling is not None:
            bad = [w for w in spelling.suspicious(tgt, src, allowed) if w.casefold() not in frequent]
            if bad:
                row.flags.append(("spelling", ", ".join(bad)))
        if glossary is not None:
            missing = glossary.missing_in(src, tgt)
            if missing:
                row.flags.append(("glossary", ", ".join(f"{g.source} → {g.target}" for g in missing)))


def review_paths(translated: Path) -> tuple[Path, Path]:
    base = translated.with_name(translated.stem + "_revisione")
    return base.with_suffix(".html"), base.with_suffix(".csv")


def export_review(
    original_path: Path,
    translated_path: Path,
    source_code: str = "",
    target_code: str = "",
    glossary: Glossary | None = None,
    allowed_words: list[str] | None = None,
    on_status: Callable[[str], None] | None = None,
) -> ReviewResult:
    """Scrive «<tradotto>_revisione.html» e «…_revisione.csv» accanto all'EPUB tradotto."""
    original, translated = EpubBook.open(original_path), EpubBook.open(translated_path)
    source_code = (source_code or original.metadata.language or "en").split("-")[0].lower()
    target_code = (target_code or translated.metadata.language or "it").split("-")[0].lower()
    if on_status:
        on_status(t("Confronto dei paragrafi…"))
    rows = pair_segments(original, translated)
    run_checks(rows, source_code, target_code, glossary, allowed_words)
    html_path, csv_path = review_paths(translated_path)
    title = translated.metadata.title or translated_path.stem
    html_path.write_text(render_html(rows, title, original_path.name, translated_path.name, source_code, target_code),
                         encoding="utf-8")
    write_csv(rows, csv_path)
    return ReviewResult(rows, html_path, csv_path)


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _csv_cell(value: object) -> object:
    """Protegge dalla «CSV injection»: una cella che inizia con = + - @ TAB o CR verrebbe eseguita come
    formula da Excel/LibreOffice; l'apostrofo iniziale la fa leggere come testo."""
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value


def write_csv(rows: list[ReviewRow], path: Path) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:  # BOM: Excel riconosce l'UTF-8
        w = csv.writer(f)
        w.writerow([t("Documento"), t("Paragrafo"), t("Originale"), t("Traduzione"), t("Controlli")])
        for r in rows:
            flags = "; ".join(t(CHECKS[k]) + (f": {d}" if d else "") for k, d in r.flags)
            w.writerow([_csv_cell(x) for x in (r.doc.split("/")[-1], r.index + 1, r.source, r.target, flags)])


_CSS = """
:root{--bg:#fff;--fg:#1d1d1f;--muted:#6e6e73;--line:#e5e5ea;--flag:#fff4e5;--chip:#ffe0b2;--chipfg:#8a4b00;--accent:#5b5bd6}
@media (prefers-color-scheme:dark){:root{--bg:#161618;--fg:#ececf0;--muted:#9a9aa2;--line:#2c2c30;--flag:#2a2116;--chip:#4a3315;--chipfg:#ffcf8a;--accent:#9b9bff}}
*{box-sizing:border-box}body{margin:0;font:15px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif;background:var(--bg);color:var(--fg)}
header{position:sticky;top:0;background:var(--bg);border-bottom:1px solid var(--line);padding:14px 24px;z-index:2}
h1{font-size:18px;margin:0 0 4px}.sub{color:var(--muted);font-size:13px}
.bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:10px}
.bar input[type=search]{flex:1;min-width:200px;padding:6px 10px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--fg)}
.f{border:1px solid var(--line);background:var(--bg);color:var(--fg);border-radius:999px;padding:4px 10px;font-size:13px;cursor:pointer}
.f.on{border-color:var(--accent);color:var(--accent);font-weight:600}
table{width:100%;border-collapse:collapse;table-layout:fixed}td{vertical-align:top;padding:10px 12px;border-bottom:1px solid var(--line)}
td.n{width:110px;color:var(--muted);font-size:12px}td.c{width:220px}
tr.flag td{background:var(--flag)}
.chip{display:inline-block;background:var(--chip);color:var(--chipfg);border-radius:6px;padding:1px 7px;margin:0 4px 4px 0;font-size:12px}
.chip b{font-weight:600}mark{background:#ffd54f;color:#000;border-radius:3px}
"""

_JS = """
const rows=[...document.querySelectorAll('tbody tr')];let only=true,check='',q='';
function apply(){let n=0;for(const r of rows){const ok=(!only||r.classList.contains('flag'))&&(!check||r.dataset.c.split(' ').includes(check))&&(!q||r.textContent.toLowerCase().includes(q));r.style.display=ok?'':'none';if(ok)n++}document.getElementById('shown').textContent=n}
document.getElementById('only').onchange=e=>{only=e.target.checked;apply()};
document.getElementById('q').oninput=e=>{q=e.target.value.toLowerCase();apply()};
for(const b of document.querySelectorAll('.f')){b.onclick=()=>{const on=b.classList.contains('on');document.querySelectorAll('.f').forEach(x=>x.classList.remove('on'));check=on?'':b.dataset.k;if(!on)b.classList.add('on');apply()}}
apply();
"""


def _highlight(text: str, words: list[str]) -> str:
    out = html.escape(text)
    for w in sorted(set(words), key=len, reverse=True):
        out = re.sub(rf"(?<![\w-])({re.escape(html.escape(w))})(?![\w-])", r"<mark>\1</mark>", out)
    return out


def render_html(rows: list[ReviewRow], title: str, src_name: str, tgt_name: str, src_code: str, tgt_code: str) -> str:
    counts = Counter(k for r in rows for k, _ in r.flags)
    flagged = sum(1 for r in rows if r.flags)
    src_code, tgt_code = html.escape(src_code, quote=True), html.escape(tgt_code, quote=True)
    chips = "".join(
        f'<button class="f" data-k="{k}">{html.escape(t(label))} · {counts[k]}</button>'
        for k, label in CHECKS.items() if counts[k]
    )
    body: list[str] = []
    for r in rows:
        marks: list[str] = []
        for k, d in r.flags:
            if k in ("spelling", "titles", "residue"):
                marks += [x.strip() for x in d.split(",")]
        flags = "".join(
            f'<span class="chip"><b>{html.escape(t(CHECKS[k]))}</b>{(": " + html.escape(d)) if d else ""}</span>'
            for k, d in r.flags
        )
        cls = ' class="flag"' if r.flags else ""
        keys = " ".join(sorted({k for k, _ in r.flags}))
        body.append(
            f'<tr{cls} data-c="{keys}"><td class="n">{html.escape(r.doc.split("/")[-1])}<br>§ {r.index + 1}</td>'
            f'<td lang="{src_code}">{html.escape(r.source)}</td><td lang="{tgt_code}">{_highlight(r.target, marks)}</td>'
            f'<td class="c">{flags}</td></tr>'
        )
    summary = t("{rows} paragrafi · {flagged} da controllare", rows=len(rows), flagged=flagged)
    return f"""<!DOCTYPE html>
<html lang="{tgt_code}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(t("Revisione"))} · {html.escape(title)}</title><style>{_CSS}</style></head><body>
<header><h1>{html.escape(title)}</h1>
<div class="sub">{html.escape(src_name)} → {html.escape(tgt_name)} · {html.escape(summary)}</div>
<div class="bar"><label><input type="checkbox" id="only" checked> {html.escape(t("Solo i paragrafi segnalati"))}</label>
<input type="search" id="q" placeholder="{html.escape(t("Cerca nel testo…"))}">
<span class="sub">{html.escape(t("Visibili:"))} <span id="shown"></span></span></div>
<div class="bar">{chips}</div></header>
<table><thead><tr><td class="n"></td><td><b>{html.escape(t("Originale"))}</b> ({src_code})</td>
<td><b>{html.escape(t("Traduzione"))}</b> ({tgt_code})</td><td class="c"><b>{html.escape(t("Controlli"))}</b></td></tr></thead>
<tbody>{"".join(body)}</tbody></table><script>{_JS}</script></body></html>
"""
