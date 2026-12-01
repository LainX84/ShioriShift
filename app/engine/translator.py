"""Pipeline di traduzione di un EPUB.

Principi (correzione dei problemi della v1):
* segmenti raggruppati in lotti numerati → meno chiamate, più contesto, coerenza migliore;
* tag inline brevi (<t1>…</t1>) al posto dei segnaposto [[EM_START]] che i modelli perdevano;
* glossario e personaggi inseriti nel prompt solo se compaiono nel lotto (prompt corto);
* validazione leggera con nuovi tentativi mirati e divisione automatica dei lotti;
* nessun errore blocca il libro: nel caso peggiore si applica un ripiego e il problema
  finisce nel report finale, invece di interrompere tutto dopo ore di lavoro;
* la memoria di traduzione permette di riprendere un lavoro interrotto senza perdere nulla.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import logging
from pathlib import Path
import re
import threading
import time

from lxml import etree

from app.engine.credits import COPYRIGHT_DOC, CREDIT_ANCHOR, OPF_CONTRIBUTOR, credit_text
from app.engine.glossary import Glossary, GlossaryTerm
from app.engine.languages import find_language
from app.engine.memory import TranslationMemory
from app.engine.prompts import (
    clean_segment,
    parse_segments,
    review_system_prompt,
    review_user_prompt,
    system_prompt,
    user_prompt,
)
from app.engine.story_context import StoryContext
from app.engine.translation_models import translategemma_prompt
from app.engine.typography import TypographyStyle, detect_style, normalize
from app.epub.book import EpubBook
from app.epub.segmenter import NcxDocument, Segment, XhtmlDocument, check_tags, localname, strip_tags
from app.llm.base import GenParams, LLMCancelled, LLMClient, LLMConnectionError, LLMContextError, LLMError
from app.i18n import t
from app.settings import TranslationSettings

log = logging.getLogger(__name__)

_CJK_RE = re.compile(r"[぀-ヿ㐀-鿿가-힯豈-﫿]")
_SENTENCE_RE = re.compile(r"(?<=[.!?…。！？])[\"'”’»)]*\s+")

BATCH_CAP = {"fast": 1400, "balanced": 900, "quality": 550}
MAX_SEGMENTS = {"fast": 40, "balanced": 25, "quality": 14}


def estimate_tokens(text: str) -> int:
    cjk = len(_CJK_RE.findall(text))
    return int(cjk * 1.1 + (len(text) - cjk) / 3.6) + 1


@dataclass(slots=True)
class Issue:
    doc: str
    excerpt: str
    message: str
    # per l'editor delle correzioni (report .json)
    kind: str = "doc"  # doc | segment | title
    index: int = -1  # posizione del segmento nel documento
    source: str = ""  # testo originale con i tag <tN>/<xN/>
    target: str = ""  # testo finito nell'EPUB


@dataclass(slots=True)
class Progress:
    done: int
    total: int
    cached: int
    doc: str
    doc_index: int
    doc_count: int
    tokens_per_s: float
    eta_seconds: float
    status: str = ""
    preview_source: str = ""
    preview_target: str = ""

    @property
    def percent(self) -> float:
        return 100.0 * self.done / self.total if self.total else 100.0


@dataclass(slots=True)
class JobResult:
    output_path: Path | None
    completed: bool
    issues: list[Issue] = field(default_factory=list)
    segments: int = 0
    from_memory: int = 0
    elapsed: float = 0.0
    tokens_per_s: float = 0.0  # velocità effettiva misurata (0 se troppo poche richieste)
    generated_tokens: int = 0


@dataclass(slots=True)
class _Doc:
    href: str
    document: XhtmlDocument
    is_ncx: bool = False


class TranslationJob:
    def __init__(
        self,
        book: EpubBook,
        client: LLMClient,
        settings: TranslationSettings,
        memory: TranslationMemory,
        model_id: str,
        context_size: int,
        glossary: Glossary | None = None,
        story: StoryContext | None = None,
        book_key: str = "",
        on_progress: Callable[[Progress], None] | None = None,
        prompt_format: str = "chat",
    ) -> None:
        self.book = book
        self.client = client
        self.settings = settings
        self.memory = memory
        self.model_id = model_id
        self.context_size = max(2048, context_size or 8192)
        self.glossary = glossary or Glossary()
        self.story = story if settings.use_story_context else None
        self.book_key = book_key or book.path.stem
        self.on_progress = on_progress
        # "translategemma": un segmento per richiesta con il prompt ufficiale del modello
        self.prompt_format = prompt_format
        self.src = find_language(settings.source_language)
        self.tgt = find_language(settings.target_language)
        self.pause_event = threading.Event()
        self.cancel_event = threading.Event()
        self.issues: list[Issue] = []
        self.docs: list[_Doc] = []
        self._done = 0
        self._cached = 0
        self._total = 0
        self._gen_tokens = 0
        self._gen_seconds = 0.0
        self._started = 0.0
        self._doc_index = 0
        self._current_doc = ""
        self._previous: list[str] = []
        self._sig_cache: dict[str, str] = {}
        self.typography: TypographyStyle | None = None

    # ------------------------------------------------------------ preparing
    def prepare(self) -> int:
        self.docs = []
        for item in self.book.text_documents():
            try:
                doc = XhtmlDocument(item.href, self.book.read(item.href))
            except Exception as exc:  # documento corrotto: lo si lascia invariato
                self.issues.append(Issue(item.href, "", t("documento non leggibile, lasciato invariato ({exc})", exc=exc)))
                continue
            if doc.segments:
                self.docs.append(_Doc(item.href, doc))
        if self.settings.translate_toc:
            ncx = self.book.ncx_document()
            if ncx is not None:
                try:
                    doc = NcxDocument(ncx.href, self.book.read(ncx.href))
                    if doc.segments:
                        self.docs.append(_Doc(ncx.href, doc, is_ncx=True))
                except Exception as exc:
                    self.issues.append(Issue(ncx.href, "", t("indice NCX non leggibile ({exc})", exc=exc)))
        self._total = sum(len(d.document.segments) for d in self.docs)
        if self.settings.normalize_typography:
            # stile tipografico dominante dell'originale (virgolette, puntini, apostrofi, trattini)
            self.typography = detect_style(s.source for d in self.docs if not d.is_ncx for s in d.document.segments)
        return self._total

    @property
    def total_segments(self) -> int:
        return self._total

    def word_count(self) -> int:
        return sum(len(s.plain.split()) for d in self.docs for s in d.document.segments)

    # -------------------------------------------------------------- running
    def run(self, output_path: Path) -> JobResult:
        if not self.docs:
            self.prepare()
        self._started = time.monotonic()
        replacements: dict[str, bytes] = {}
        completed = True
        title: str | None = None
        try:
            if self.settings.translate_title:
                title = self._translate_title()
            for index, doc in enumerate(self.docs):
                self._doc_index = index
                self._current_doc = doc.href.split("/")[-1]
                self._previous = []
                self._translate_document(doc)
                if not doc.is_ncx:
                    doc.document.set_language(self.tgt.code)
                elif title and isinstance(doc.document, NcxDocument):
                    doc.document.set_doc_title(title)
            if self.settings.translator_credit:
                self._add_credit()
            for doc in self.docs:
                replacements[doc.href] = doc.document.serialize()
        except LLMCancelled:
            completed = False
        elapsed = time.monotonic() - self._started
        if not completed:
            log.info("Traduzione interrotta: %s/%s segmenti salvati nella memoria", self._done, self._total)
            return JobResult(None, False, self.issues, self._total, self._cached, elapsed)

        self._emit(t("Scrittura EPUB…"))
        contributor = OPF_CONTRIBUTOR if self.settings.translator_credit else None
        self.book.save(output_path, replacements, language_code=self.tgt.code, title=title, contributor=contributor)
        self._write_report(output_path)
        tps = self._gen_tokens / self._gen_seconds if self._gen_tokens >= 300 and self._gen_seconds > 0 else 0.0
        return JobResult(output_path, True, self.issues, self._total, self._cached, elapsed, tps, self._gen_tokens)

    def _add_credit(self) -> bool:
        """Aggiunge «Traduzione in … a cura di ShioriShift by LainX84 mediante AI» nella pagina del copyright.

        La riga va subito dopo quella del traduttore originale (che resta: è il traduttore
        dell'edizione di partenza); se non c'è, in fondo alla pagina del copyright."""
        text = credit_text(self.tgt)
        pages = [d for d in self.docs if not d.is_ncx]
        for d in pages:
            if any(text in (s.element.text or "") for s in d.document.segments if s.mode == "inner"):
                return True  # già presente (libro già passato da ShioriShift)
        anchor: Segment | None = None
        for d in pages:
            anchor = next((s for s in d.document.segments if s.mode == "inner" and CREDIT_ANCHOR.search(s.plain)), None)
            if anchor is not None:
                break
        if anchor is None:
            page = next((d for d in pages if COPYRIGHT_DOC.search(d.href)), None)
            inner = [s for s in page.document.segments if s.mode == "inner"] if page else []
            anchor = inner[-1] if inner else None
        if anchor is None or localname(anchor.element) not in ("p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6"):
            log.info("Pagina del copyright non trovata: credito solo nei metadati OPF")
            return False
        el = anchor.element
        new = etree.Element(el.tag)
        if el.get("class"):
            new.set("class", el.get("class"))
        new.text = text
        new.tail = el.tail
        el.addnext(new)
        return True

    def _translate_title(self) -> str | None:
        """Titolo del libro nei metadati: tradotto (e salvato in memoria) oppure None se non riesce."""
        source = (self.book.metadata.title or "").strip()
        if not source:
            return None
        seg = Segment(seg_id="opf#title", doc=self.book.opf_path, source=source, element=etree.Element("title"), mode="text")
        key = TranslationMemory.key(source, self.src.code, self.tgt.code, self.model_id, self.settings.quality + "|title")
        manual = self.memory.get(TranslationMemory.manual_key(source, self.src.code, self.tgt.code, "title"))
        if manual:
            return manual
        cached = self.memory.get(key)
        if cached and self._validate(seg, cached) is None:
            return cached
        self._emit(t("Traduzione del titolo…"))
        try:
            text = self._request([seg], hint="This is the title of the book: translate it as a title, nothing else.").get(1)
        except (LLMCancelled, LLMConnectionError):
            raise
        except LLMError as exc:
            text, problem = None, str(exc)
        else:
            problem = t("nessuna risposta utilizzabile") if not text else self._validate(seg, text)
        if text and problem is None:
            title = strip_tags(text)
            self.memory.put(key, source, title, self.model_id, self.src.code, self.tgt.code, self.book_key)
            return title
        self.issues.append(Issue(self.book.opf_path, source, t("titolo non tradotto: {reason}", reason=problem),
                                 kind="title", source=source, target=source))
        return None

    def _write_report(self, output_path: Path) -> None:
        from app.engine.corrections import write_report_json

        report = output_path.with_name(output_path.stem + "_report.txt")
        write_report_json(output_path, self)
        if not self.issues:
            if report.exists():
                report.unlink()
            return
        lines = [t("Report traduzione: {name}", name=output_path.name), t("Segmenti da controllare: {n}", n=len(self.issues)), ""]
        for issue in self.issues:
            lines.append(f"[{issue.doc}] {issue.message}")
            if issue.excerpt:
                lines.append(f"    «{issue.excerpt}»")
        report.write_text("\n".join(lines), encoding="utf-8")

    # ------------------------------------------------------------ documents
    def _translate_document(self, doc: _Doc) -> None:
        pending: list[Segment] = []
        for seg in doc.document.segments:
            manual = self.memory.get(TranslationMemory.manual_key(seg.source, self.src.code, self.tgt.code))
            if manual is not None:  # corretto a mano nell'editor: vale per ogni modello, senza controlli
                self._apply(doc, seg, manual, from_cache=True)
                continue
            cached = self.memory.get(self._tm_key(seg))
            if cached is not None and self._validate(seg, cached) is None:
                self._apply(doc, seg, cached, from_cache=True)
                continue
            pending.append(seg)
        for batch in self._make_batches(pending):
            self._wait_if_paused()
            self._translate_batch(doc, batch, depth=0)

    def _tm_key(self, seg: Segment) -> str:
        # La firma dei termini di glossario presenti nel segmento fa parte della chiave:
        # cambiando il glossario vengono ritradotti solo i segmenti che contengono i termini cambiati.
        sig = self._sig_cache.get(seg.source)
        if sig is None:
            sig = self.glossary.signature(seg.plain)
            self._sig_cache[seg.source] = sig
        quality = self.settings.quality + (f"|g:{sig}" if sig else "")
        return TranslationMemory.key(seg.source, self.src.code, self.tgt.code, self.model_id, quality)

    def _glossary_missing(self, seg: Segment, text: str) -> list[GlossaryTerm]:
        return self.glossary.missing_in(seg.plain, strip_tags(text))

    @staticmethod
    def _glossary_hint(missing: list[GlossaryTerm]) -> str:
        rules = "; ".join(f'"{g.source}" -> "{g.target}"' for g in missing)
        return f"Use these glossary translations exactly (adapt only gender and number to the sentence): {rules}."

    def _retry_glossary(self, doc: _Doc, seg: Segment, draft: str, missing: list[GlossaryTerm]) -> None:
        """Traduzione valida ma che non rispetta il glossario: nuovi tentativi con i termini in evidenza.

        Se nessun tentativo li rispetta si tiene la versione migliore e la si segnala nel report
        (mai il testo originale: un termine sbagliato è meglio di un paragrafo non tradotto)."""
        hint = self._glossary_hint(missing)
        if seg.refs:
            hint += " Keep every tag like <t1>…</t1> and <x1/> from the source."
        tries = 0 if self.prompt_format == "translategemma" else max(1, self.settings.max_retries)
        for attempt in range(tries):
            self._wait_if_paused()
            try:
                text = self._request([seg], temperature=min(0.8, self.settings.temperature + 0.1 * attempt), hint=hint).get(1)
            except (LLMCancelled, LLMConnectionError):
                raise
            except LLMError:
                continue
            if not text or self._validate(seg, text) is not None:
                continue
            still = self._glossary_missing(seg, text)
            if not still:
                self._accept(doc, seg, text)
                return
            if len(still) < len(missing):
                draft, missing = text, still
        self._accept(doc, seg, draft)
        terms = ", ".join(g.source for g in missing)
        self.issues.append(self._seg_issue(doc, seg, draft, t("glossario non rispettato: {terms}", terms=terms)))

    def _make_batches(self, segments: list[Segment]) -> list[list[Segment]]:
        cap = self.settings.batch_tokens or BATCH_CAP.get(self.settings.quality, 900)
        # spazio per prompt di sistema (~700), contesto precedente (~250) e risposta (~1.5x input)
        budget = int((self.context_size - 1100) / 2.6)
        limit = max(120, min(cap, budget))
        max_n = 1 if self.prompt_format == "translategemma" else MAX_SEGMENTS.get(self.settings.quality, 25)
        batches: list[list[Segment]] = []
        current: list[Segment] = []
        size = 0
        for seg in segments:
            tok = estimate_tokens(seg.source)
            if current and (size + tok > limit or len(current) >= max_n):
                batches.append(current)
                current, size = [], 0
            current.append(seg)
            size += tok
        if current:
            batches.append(current)
        return batches

    # --------------------------------------------------------------- batches
    def _translate_batch(self, doc: _Doc, batch: list[Segment], depth: int) -> None:
        if len(batch) == 1 and estimate_tokens(batch[0].source) > (self.context_size - 1100) / 2.6:
            self._translate_oversized(doc, batch[0])
            return
        try:
            results = self._request(batch)
        except LLMContextError:
            results = {}
            if len(batch) == 1:
                self._translate_oversized(doc, batch[0])
                return
        except (LLMCancelled, LLMConnectionError):
            raise
        except LLMError as exc:
            if depth >= 2 or len(batch) == 1:
                for seg in batch:
                    self._retry_single(doc, seg, str(exc))
                return
            log.warning("Errore del modello (%s): divido il lotto", exc)
            results = {}

        failed: list[Segment] = []
        off_glossary: list[tuple[Segment, str, list[GlossaryTerm]]] = []
        for i, seg in enumerate(batch, start=1):
            text = results.get(i)
            reason = t("segmento mancante nella risposta") if text is None else self._validate(seg, text)
            if reason is None:
                missing = self._glossary_missing(seg, text)
                if missing:
                    off_glossary.append((seg, text, missing))
                else:
                    self._accept(doc, seg, text)
            else:
                failed.append(seg)
                log.debug("Segmento da rifare (%s): %s", reason, seg.plain[:80])
        for seg, text, missing in off_glossary:
            self._retry_glossary(doc, seg, text, missing)

        if not failed:
            return
        if len(failed) == len(batch) and len(batch) > 2 and depth < 3:
            mid = len(batch) // 2
            self._translate_batch(doc, batch[:mid], depth + 1)
            self._translate_batch(doc, batch[mid:], depth + 1)
            return
        if len(failed) > 3 and depth < 3:
            self._translate_batch(doc, failed, depth + 1)
            return
        for seg in failed:
            self._retry_single(doc, seg, "")

    def _request(self, batch: list[Segment], temperature: float | None = None, hint: str = "") -> dict[int, str]:
        if self.prompt_format == "translategemma":
            return self._request_translategemma(batch, temperature)
        text_all = " ".join(s.plain for s in batch)
        story_block = self.story.render(text_all, self.tgt.english) if self.story else ""
        terms = self.glossary.find_in(text_all)
        sys_prompt = system_prompt(
            self.src.english, self.tgt.english, self.settings.quality, story_block, terms, self.settings.custom_instructions
        )
        if hint:
            sys_prompt += "\n\nIMPORTANT: " + hint
        numbered = [(i, s.source) for i, s in enumerate(batch, start=1)]
        user = user_prompt(numbered, self._previous[-3:], self.tgt.english)
        src_tokens = sum(estimate_tokens(s.source) for s in batch)
        prompt_tokens = estimate_tokens(sys_prompt) + estimate_tokens(user)
        max_tokens = int(src_tokens * 2.0 + 30 * len(batch) + 200)
        max_tokens = max(256, min(max_tokens, self.context_size - prompt_tokens - 64))
        params = GenParams(
            temperature=self.settings.temperature if temperature is None else temperature,
            top_p=self.settings.top_p,
            repeat_penalty=self.settings.repeat_penalty,
            max_tokens=max_tokens,
        )
        messages = [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user}]
        self._emit(t("Traduzione di {n} segmenti…", n=len(batch)))
        raw = self._chat(messages, params)
        results = parse_segments(raw, [i for i, _ in numbered])

        if self.settings.review_pass and results:  # (i modelli solo-traduzione non arrivano qui)
            results = self._review(batch, results, story_block)
        return results

    def _request_translategemma(self, batch: list[Segment], temperature: float | None) -> dict[int, str]:
        """Formato dei modelli solo-traduzione: un messaggio utente per segmento, nessun prompt di sistema."""
        results: dict[int, str] = {}
        for i, seg in enumerate(batch, start=1):
            prompt = translategemma_prompt(self.src, self.tgt, seg.source)
            src_tokens = estimate_tokens(seg.source)
            params = GenParams(
                temperature=0.0 if temperature is None else max(0.0, temperature - self.settings.temperature),
                top_p=self.settings.top_p,
                repeat_penalty=self.settings.repeat_penalty,
                max_tokens=max(128, min(int(src_tokens * 2.5) + 64, self.context_size - estimate_tokens(prompt) - 64)),
                stop=["<end_of_turn>"],
            )
            self._emit(t("Traduzione di {n} segmenti…", n=1))
            raw = self._chat([{"role": "user", "content": prompt}], params)
            # alcuni server restituiscono anche il marcatore di fine turno di Gemma
            text = clean_segment(re.split(r"<end_of_turn>|<eos>|<start_of_turn>", raw, maxsplit=1)[0])
            if text:
                results[i] = text
        return results

    def _review(self, batch: list[Segment], drafts: dict[int, str], story_block: str) -> dict[int, str]:
        items = [(i, s.source, drafts[i]) for i, s in enumerate(batch, start=1) if i in drafts]
        messages = [
            {"role": "system", "content": review_system_prompt(self.src.english, self.tgt.english, story_block)},
            {"role": "user", "content": review_user_prompt(items)},
        ]
        tokens = sum(estimate_tokens(d) for _, _, d in items)
        params = GenParams(temperature=0.2, top_p=self.settings.top_p, repeat_penalty=self.settings.repeat_penalty,
                           max_tokens=max(256, int(tokens * 1.6) + 200))
        self._emit(t("Revisione del lotto…"))
        try:
            reviewed = parse_segments(self._chat(messages, params), [i for i, _, _ in items])
        except LLMCancelled:
            raise
        except LLMError as exc:
            log.warning("Revisione saltata: %s", exc)
            return drafts
        out = dict(drafts)
        for i, seg in enumerate(batch, start=1):
            if i in reviewed and self._validate(seg, reviewed[i]) is None:
                # la revisione non deve "correggere" via i termini del glossario
                if len(self._glossary_missing(seg, reviewed[i])) <= len(self._glossary_missing(seg, drafts[i])):
                    out[i] = reviewed[i]
        return out

    def _retry_single(self, doc: _Doc, seg: Segment, last_error: str) -> None:
        best: str | None = None
        reason = last_error or t("risposta non valida")
        for attempt in range(max(1, self.settings.max_retries)):
            self._wait_if_paused()
            hint = "Return exactly one segment. Keep every tag like <t1>…</t1> and <x1/> from the source, translated text inside." if seg.refs else ""
            try:
                results = self._request([seg], temperature=min(0.8, self.settings.temperature + 0.15 * (attempt + 1)), hint=hint)
            except (LLMCancelled, LLMConnectionError):
                raise
            except LLMError as exc:
                reason = str(exc)
                continue
            text = results.get(1)
            if text is None:
                reason = t("nessuna risposta utilizzabile")
                continue
            problem = self._validate(seg, text)
            if problem is None:
                self._accept(doc, seg, text)
                missing = self._glossary_missing(seg, text)
                if missing:
                    self.issues.append(self._seg_issue(doc, seg, text, t("glossario non rispettato: {terms}",
                                                                         terms=", ".join(g.source for g in missing))))
                return
            reason = problem
            # il testo è buono ma i tag no: lo si tiene come ripiego
            if best is None and strip_tags(text) and seg.refs and check_tags(text, seg.tag_ids, seg.refs) is not None:
                best = text
        if best is not None:
            self._accept(doc, seg, best, store=False)
            self.issues.append(self._seg_issue(doc, seg, best, t("formattazione corretta automaticamente ({reason})", reason=reason)))
            return
        # Ultimo ripiego: testo originale non tradotto, segnalato nel report.
        self.issues.append(self._seg_issue(doc, seg, seg.source, t("non tradotto: {reason}", reason=reason)))
        self._apply(doc, seg, seg.source, from_cache=False)

    def _translate_oversized(self, doc: _Doc, seg: Segment) -> None:
        """Paragrafo enorme: si divide per frasi (la formattazione inline viene semplificata)."""
        plain = seg.plain
        sentences = [s for s in _SENTENCE_RE.split(plain) if s.strip()]
        limit = int((self.context_size - 1100) / 2.6)
        chunks: list[str] = []
        current = ""
        for s in sentences:
            if current and estimate_tokens(current + " " + s) > limit:
                chunks.append(current)
                current = s
            else:
                current = f"{current} {s}".strip()
        if current:
            chunks.append(current)
        out_parts: list[str] = []
        for chunk in chunks:
            fake = Segment(seg_id=seg.seg_id + "~", doc=seg.doc, source=chunk, element=seg.element)
            try:
                res = self._request([fake]).get(1, "")
            except (LLMCancelled, LLMConnectionError):
                raise
            except LLMError:
                res = ""
            out_parts.append(strip_tags(res) or chunk)
        translated = " ".join(out_parts)
        if seg.refs:
            self.issues.append(self._seg_issue(doc, seg, translated, t("paragrafo molto lungo: formattazione interna semplificata")))
        self._apply(doc, seg, translated, from_cache=False)
        self.memory.put(self._tm_key(seg), seg.source, translated, self.model_id, self.src.code, self.tgt.code, self.book_key)

    @staticmethod
    def _seg_issue(doc: _Doc, seg: Segment, target: str, message: str) -> Issue:
        index = next((i for i, s in enumerate(doc.document.segments) if s is seg), -1)
        return Issue(doc.href, seg.plain[:120], message, kind="segment", index=index, source=seg.source, target=target)

    def translate_one(self, seg: Segment) -> tuple[str | None, str | None]:
        """Ritraduce un solo segmento (editor delle correzioni): (testo, problema)."""
        last = t("nessuna risposta utilizzabile")
        for attempt in range(max(1, self.settings.max_retries)):
            temp = None if attempt == 0 else min(0.8, self.settings.temperature + 0.15 * attempt)
            text = self._request([seg], temperature=temp).get(1)
            if not text:
                continue
            problem = self._validate(seg, text)
            if problem is None:
                return text, None
            last = problem
        return None, last

    # ------------------------------------------------------------ validation
    def _validate(self, seg: Segment, text: str) -> str | None:
        if not text or not text.strip():
            return t("risposta vuota")
        low = text.lower()
        if "<seg" in low or "</seg" in low or "<src" in low:
            return t("marcatori di segmento nel testo")
        if seg.refs:
            problem = check_tags(text, seg.tag_ids, seg.refs)
            if problem:
                return problem
        elif "<t" in low and re.search(r"</?[tx]\d+", low):
            return t("tag inventati")
        src_plain, out_plain = seg.plain, strip_tags(text)
        # Resti di tag (es. "…</" o "seg>") non presenti nel testo originale.
        for ch in "<>":
            if out_plain.count(ch) > src_plain.count(ch):
                return t("frammenti di tag nel testo")
        st, ot = estimate_tokens(src_plain), estimate_tokens(out_plain)
        if st >= 12:
            ratio = ot / st
            if ratio < 0.35:
                return t("traduzione troppo corta (possibile omissione)")
            if ratio > 3.2:
                return t("traduzione troppo lunga (possibile testo aggiunto)")
        if self.src.code != self.tgt.code and len(src_plain.split()) >= 6 and out_plain.strip() == src_plain.strip():
            return t("testo non tradotto")
        return None

    # --------------------------------------------------------------- helpers
    def _accept(self, doc: _Doc, seg: Segment, text: str, store: bool = True) -> None:
        if store:
            self.memory.put(self._tm_key(seg), seg.source, text, self.model_id, self.src.code, self.tgt.code, self.book_key)
        self._apply(doc, seg, text, from_cache=False)

    def _apply(self, doc: _Doc, seg: Segment, text: str, from_cache: bool) -> None:
        if self.typography is not None and text is not seg.source:
            text = normalize(text, self.typography, seg.source)
        warnings = doc.document.apply(seg, text)
        if warnings and not from_cache:
            log.debug("Avvisi ricostruzione %s: %s", seg.seg_id, warnings)
        self._done += 1
        if from_cache:
            self._cached += 1
        plain = strip_tags(text)
        self._previous.append(plain)
        if len(self._previous) > 3:
            self._previous.pop(0)
        if not from_cache or self._done % 25 == 0 or self._done == self._total:
            self._emit("", seg.plain, plain)

    def _chat(self, messages: list[dict[str, str]], params: GenParams) -> str:
        counted = [0]

        def on_token(piece: str) -> None:
            counted[0] += 1
            if self.cancel_event.is_set():
                raise LLMCancelled("Annullato")

        start = time.monotonic()
        try:
            text = self.client.chat(messages, params, cancel=self.cancel_event, on_token=on_token)
        finally:
            dt = time.monotonic() - start
        tokens = counted[0] if counted[0] > 1 else estimate_tokens(text)
        self._gen_tokens += tokens
        self._gen_seconds += dt
        if self.settings and log.isEnabledFor(logging.DEBUG):
            log.debug("Risposta LLM (%s token in %.1fs)", tokens, dt)
        return text

    def _wait_if_paused(self) -> None:
        if self.cancel_event.is_set():
            raise LLMCancelled("Annullato")
        if self.pause_event.is_set():
            self._emit(t("In pausa"))
            while self.pause_event.is_set():
                if self.cancel_event.is_set():
                    raise LLMCancelled("Annullato")
                time.sleep(0.2)

    def _emit(self, status: str, src: str = "", tgt: str = "") -> None:
        if self.on_progress is None:
            return
        tps = self._gen_tokens / self._gen_seconds if self._gen_seconds > 0 else 0.0
        translated_now = self._done - self._cached
        elapsed = time.monotonic() - self._started if self._started else 0.0
        remaining = self._total - self._done
        eta = (elapsed / translated_now * remaining) if translated_now > 3 else 0.0
        self.on_progress(
            Progress(
                done=self._done,
                total=self._total,
                cached=self._cached,
                doc=self._current_doc,
                doc_index=self._doc_index,
                doc_count=len(self.docs),
                tokens_per_s=tps,
                eta_seconds=eta,
                status=status,
                preview_source=src,
                preview_target=tgt,
            )
        )


def default_output_path(source: Path, target_code: str, folder: Path | None = None) -> Path:
    """«Titolo [IT].epub» accanto all'originale, oppure nella cartella indicata."""
    name = f"{source.stem} [{target_code.upper()}].epub"
    return (folder / name) if folder else source.with_name(name)


def full_text(book: EpubBook) -> str:
    """Tutto il testo del libro, dialoghi brevi compresi (per cercare i nomi dei personaggi)."""
    out: list[str] = []
    for item in book.text_documents():
        try:
            doc = XhtmlDocument(item.href, book.read(item.href))
        except Exception:
            continue
        out.extend(s.plain for s in doc.segments if s.plain.strip())
    return "\n".join(out)


def sample_text(book: EpubBook, max_tokens: int = 6000) -> str:
    """Testo semplice dai primi capitoli (per l'analisi della storia)."""
    out: list[str] = []
    total = 0
    for item in book.text_documents():
        try:
            doc = XhtmlDocument(item.href, book.read(item.href))
        except Exception:
            continue
        paragraphs = [s.plain for s in doc.segments if len(s.plain) > 40]
        if len(paragraphs) < 5:  # salta copertine, copyright, indici
            continue
        for p in paragraphs:
            tok = estimate_tokens(p)
            if total + tok > max_tokens:
                return "\n".join(out)
            out.append(p)
            total += tok
    return "\n".join(out)
