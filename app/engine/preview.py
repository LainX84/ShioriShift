"""Anteprima parziale: un EPUB con i segmenti già presenti nella memoria di traduzione e l'originale per il resto.

Non chiama mai il modello e usa la stessa logica del job vero (chiavi della memoria con modello, qualità e
firma del glossario, correzioni manuali, validazione, normalizzazione tipografica): ciò che si vede qui è ciò
che finirebbe nel libro. Si può chiamare da un altro thread mentre un job traduce lo stesso libro: la memoria
ha il suo lock e l'anteprima lavora su una propria copia del libro e dei documenti.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import logging
from pathlib import Path

from app.engine.glossary import Glossary
from app.engine.memory import TranslationMemory
from app.engine.story_context import StoryContext
from app.engine.translator import TranslationJob
from app.epub.book import EpubBook
from app.epub.segmenter import NcxDocument
from app.llm.base import GenParams, LLMClient, LLMError
from app.settings import TranslationSettings

log = logging.getLogger(__name__)


@dataclass(slots=True)
class DocPreview:
    href: str
    translated: int
    total: int


@dataclass(slots=True)
class PreviewResult:
    path: Path
    translated: int
    total: int
    docs: list[DocPreview] = field(default_factory=list)


class _NoModel(LLMClient):
    """Client segnaposto: l'anteprima non deve mai interrogare un modello."""

    name = "nessun modello"

    def chat(self, messages, params: GenParams, cancel=None, on_token=None) -> str:  # noqa: ANN001
        raise LLMError("l'anteprima non usa il modello")


def preview_path_for(output_path: Path) -> Path:
    """«<nome>_anteprima.epub» accanto al file di destinazione."""
    return output_path.with_name(output_path.stem + "_anteprima.epub")


def build_partial_preview(
    book_path: Path,
    output_path: Path,
    settings: TranslationSettings,
    memory: TranslationMemory,
    model_id: str,
    glossary: Glossary | None = None,
    story: StoryContext | None = None,
    book_key: str = "",
    prompt_format: str = "chat",
) -> PreviewResult:
    """Scrive in ``output_path`` l'EPUB parziale (i documenti senza traduzioni restano byte per byte l'originale)."""
    book = EpubBook.open(Path(book_path))
    # il controllo ortografico serve solo al libro finito: qui sarebbe caricare un dizionario per nulla
    job = TranslationJob(book, _NoModel(), replace(settings, spell_check=False), memory, model_id, 8192,
                         glossary=glossary, story=story, book_key=book_key, prompt_format=prompt_format)
    job.prepare()
    counts = job.apply_memory()
    title = job.cached_title() if settings.translate_title else None
    replacements: dict[str, bytes] = {}
    docs: list[DocPreview] = []
    for doc, (href, translated, total) in zip(job.docs, counts, strict=True):
        docs.append(DocPreview(href, translated, total))
        if translated:
            if not doc.is_ncx:
                job._set_language(doc.document)
            replacements[doc.href] = doc.document.serialize()
    translated_total = sum(d.translated for d in docs)
    if title:
        for doc in job.docs:
            if isinstance(doc.document, NcxDocument) and doc.href in replacements:
                doc.document.set_doc_title(title)
                replacements[doc.href] = doc.document.serialize()
    language = job.tgt.code if translated_total or title else None
    book.save(Path(output_path), replacements, language_code=language, title=title)
    total = sum(d.total for d in docs)
    log.info("Anteprima parziale: %s/%s segmenti tradotti → %s", translated_total, total, output_path)
    return PreviewResult(Path(output_path), translated_total, total, docs)
