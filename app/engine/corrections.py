"""Correzione a mano dei segmenti elencati nel report.

Accanto all'EPUB tradotto viene scritto «<nome>_report.json» con, per ogni problema,
documento, posizione del segmento, testo originale (con i tag <tN>/<xN/>) e testo finito
nel libro. L'editor affiancato modifica questi testi e `apply_corrections`:
* applica le correzioni direttamente all'EPUB tradotto, senza ritradurre nulla: il segmento
  viene ricostruito sull'elemento del libro tradotto usando i tag del documento originale
  (la struttura dei blocchi è la stessa, cambia solo il contenuto);
* salva le correzioni nella memoria di traduzione come «manuali», così una nuova traduzione
  dello stesso libro (anche con un altro modello) le riusa invece di ritradurle;
* toglie i segmenti corretti dal report (.json e .txt).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, replace
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.engine.credits import is_credit_text
from app.engine.memory import TranslationMemory
from app.epub.book import NCX_TYPE, EpubBook
from app.epub.segmenter import NcxDocument, Segment, XhtmlDocument, check_tags, strip_tags
from app.i18n import t

if TYPE_CHECKING:
    from app.engine.translator import TranslationJob

log = logging.getLogger(__name__)
REPORT_VERSION = 1


@dataclass(slots=True)
class ReportItem:
    doc: str
    kind: str  # segment | title
    index: int
    source: str
    target: str
    message: str
    edited: str | None = None  # correzione in sospeso (solo in memoria, non salvata nel file)

    @property
    def text(self) -> str:
        return self.target if self.edited is None else self.edited


@dataclass(slots=True)
class Report:
    path: Path
    source: str
    output: str
    src_lang: str
    tgt_lang: str
    model_id: str = ""
    quality: str = ""
    items: list[ReportItem] = field(default_factory=list)

    @property
    def source_path(self) -> Path:
        return Path(self.source)

    @property
    def output_path(self) -> Path:
        return Path(self.output)

    @classmethod
    def load(cls, path: Path) -> Report:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        names = {f.name for f in fields(ReportItem)} - {"edited"}
        items = [ReportItem(**{k: v for k, v in raw.items() if k in names}) for raw in data.get("items", [])]
        report = cls(Path(path), str(data["source"]), str(data["output"]), str(data["src_lang"]), str(data["tgt_lang"]),
                     str(data.get("model_id", "")), str(data.get("quality", "")), items)
        # file spostati insieme: se i percorsi salvati non esistono più si cercano accanto al report
        if not report.output_path.exists() and (report.path.parent / report.output_path.name).exists():
            report.output = str(report.path.parent / report.output_path.name)
        if not report.source_path.exists() and (report.path.parent / report.source_path.name).exists():
            report.source = str(report.path.parent / report.source_path.name)
        return report

    def write_json(self) -> None:
        if not self.items:
            self.path.unlink(missing_ok=True)
            return
        data: dict[str, Any] = {
            "version": REPORT_VERSION, "source": self.source, "output": self.output, "src_lang": self.src_lang,
            "tgt_lang": self.tgt_lang, "model_id": self.model_id, "quality": self.quality,
            "items": [{k: v for k, v in asdict(i).items() if k != "edited"} for i in self.items],
        }
        self.path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    def save(self) -> None:
        """Riscrive il report .json e il .txt leggibile (o li elimina se non resta nulla)."""
        txt = self.path.with_suffix(".txt")
        self.write_json()
        if not self.items:
            txt.unlink(missing_ok=True)
            return
        lines = [t("Report traduzione: {name}", name=self.output_path.name), t("Segmenti da controllare: {n}", n=len(self.items)), ""]
        for item in self.items:
            lines.append(f"[{item.doc}] {item.message}")
            lines.append(f"    «{strip_tags(item.source)[:120]}»")
        txt.write_text("\n".join(lines), encoding="utf-8")


def report_path_for(output_path: Path) -> Path:
    return output_path.with_name(output_path.stem + "_report.json")


def write_report_json(output_path: Path, job: TranslationJob) -> None:
    """Chiamato a fine traduzione: salva i problemi correggibili (segmenti e titolo)."""
    path = report_path_for(output_path)
    items = [ReportItem(i.doc, i.kind, i.index, i.source, i.target, i.message)
             for i in job.issues if i.kind == "title" or (i.kind == "segment" and i.index >= 0)]
    Report(path, str(job.book.path), str(output_path), job.src.code, job.tgt.code, job.model_id,
           job.settings.quality, items).write_json()


# ------------------------------------------------------------------ segmenti
def _is_credit_segment(seg: Segment) -> bool:
    return is_credit_text(seg.plain)


def _open_document(book: EpubBook, href: str) -> XhtmlDocument:
    data = book.read(href)
    is_ncx = any(i.href == href and i.media_type == NCX_TYPE for i in book.manifest.values())
    return NcxDocument(href, data) if is_ncx else XhtmlDocument(href, data)


def _segment_index(doc: XhtmlDocument, item: ReportItem) -> int:
    if 0 <= item.index < len(doc.segments) and doc.segments[item.index].source == item.source:
        return item.index
    # posizione non più valida (libro modificato): si cerca lo stesso testo
    return next((i for i, s in enumerate(doc.segments) if s.source == item.source), -1)


def original_segment(report: Report, item: ReportItem, book: EpubBook | None = None) -> Segment | None:
    """Il segmento dal libro originale (con i suoi tag), per controllare o ritradurre una correzione."""
    if item.kind != "segment":
        return None
    doc = _open_document(book or EpubBook.open(report.source_path), item.doc)
    index = _segment_index(doc, item)
    return doc.segments[index] if index >= 0 else None


def check_correction(item: ReportItem, text: str, seg: Segment | None) -> str | None:
    """Problema nella correzione (tag sbagliati, testo vuoto) oppure None."""
    if not text.strip():
        return t("risposta vuota")
    if item.kind == "title" or seg is None:
        return None
    if seg.refs:
        return check_tags(text, seg.tag_ids, seg.refs)
    return None


def tag_hint(seg: Segment | None) -> str:
    """Elenco dei tag da conservare, mostrato sotto il campo di modifica."""
    if seg is None or not seg.tag_ids:
        return ""
    parts = []
    for n in sorted(seg.tag_ids):
        ref = seg.refs[n]
        parts.append(f"<x{n}/>" if ref.kind == "void" else f"<t{n}>…</t{n}>")
    return " ".join(parts)


def apply_corrections(report: Report, memory: TranslationMemory | None = None) -> tuple[int, list[str]]:
    """Scrive nell'EPUB tradotto le correzioni in sospeso. Restituisce (applicate, problemi)."""
    pending = [i for i in report.items if i.edited is not None]
    if not pending:
        return 0, []
    original = EpubBook.open(report.source_path)
    translated = EpubBook.open(report.output_path)
    problems: list[str] = []
    applied: list[ReportItem] = []
    replacements: dict[str, bytes] = {}
    title: str | None = None

    by_doc: dict[str, list[ReportItem]] = {}
    for item in pending:
        if item.kind == "title":
            title = strip_tags(item.edited or "").strip() or None
            if title:
                applied.append(item)
        else:
            by_doc.setdefault(item.doc, []).append(item)

    for href, items in by_doc.items():
        try:
            src_doc = _open_document(original, href)
            out_doc = _open_document(translated, href)
        except Exception as exc:  # noqa: BLE001
            problems.append(t("{doc}: documento non leggibile ({exc})", doc=href, exc=exc))
            continue
        # la riga di credito aggiunta da ShioriShift (pagina del copyright) non ha corrispondente nell'originale
        src_segs = [s for s in src_doc.segments if not _is_credit_segment(s)]
        out_segs = [s for s in out_doc.segments if not _is_credit_segment(s)]
        if len(src_segs) != len(out_segs):
            problems.append(t("{doc}: struttura diversa dall'originale, correzioni non applicate", doc=href))
            continue
        for item in items:
            index = _segment_index(src_doc, item)
            seg = src_doc.segments[index] if index >= 0 else None
            pos = next((i for i, s in enumerate(src_segs) if s is seg), -1)
            if seg is None or pos < 0:
                problems.append(t("{doc}: segmento non trovato «{text}»", doc=href, text=strip_tags(item.source)[:60]))
                continue
            target = out_segs[pos]
            # elemento del libro tradotto + tag del documento originale
            hybrid: Segment = replace(seg, doc=href, element=target.element)
            out_doc.apply(hybrid, item.edited or "")
            applied.append(item)
        if any(i in applied for i in items):
            replacements[href] = out_doc.serialize()

    if replacements or title:
        translated.save(report.output_path, replacements, title=title)

    if memory is not None:
        for item in applied:
            extra = "title" if item.kind == "title" else ""
            text = strip_tags(item.edited or "") if item.kind == "title" else (item.edited or "")
            key = TranslationMemory.manual_key(item.source, report.src_lang, report.tgt_lang, extra)
            memory.put(key, item.source, text, "manual", report.src_lang, report.tgt_lang, original.path.stem)

    done = {id(i) for i in applied}
    report.items = [i for i in report.items if id(i) not in done]
    report.save()
    log.info("Correzioni applicate a %s: %s (%s problemi)", report.output_path.name, len(applied), len(problems))
    return len(applied), problems
