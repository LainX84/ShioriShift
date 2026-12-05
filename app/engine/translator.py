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

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
import logging
from pathlib import Path
import re
import threading
import time

from lxml import etree

from app.engine.credits import COPYRIGHT_DOC, CREDIT_ANCHOR, OPF_CONTRIBUTOR, credit_text, has_credit
from app.engine.glossary import Glossary, GlossaryTerm
from app.engine.languages import find_language
from app.engine.memory import TranslationMemory
from app.engine.prompts import (
    clean_segment,
    parse_segments,
    review_system_prompt,
    review_user_prompt,
    system_prompt,
    targeted_review_hint,
    user_prompt,
)
from app.engine.spelling import SpellChecker, frequent_words
from app.engine.story_context import StoryContext
from app.engine.translation_models import translategemma_prompt
from app.engine.typography import TypographyStyle, detect_style, normalize
from app.epub.book import EpubBook
from app.epub.segmenter import NcxDocument, Segment, XhtmlDocument, check_tags, localname, strip_tags
from app.llm.base import (
    GenParams,
    LLMCancelled,
    LLMClient,
    LLMConnectionError,
    LLMContextError,
    LLMError,
    LLMFatalError,
    LLMTruncated,
    interruptible_wait,
)
from app.i18n import t
from app.settings import TranslationSettings

log = logging.getLogger(__name__)

# Caratteri CJK per la stima dei token: anche punteggiatura CJK (U+3000-303F) e forme a larghezza piena (U+FF00-FFEF).
_CJK_RE = re.compile(r"[\u3000-\u303f\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]")
# Lettere CJK (kana, kanji, hangul) per riconoscere un testo rimasto in giapponese/cinese/coreano.
_CJK_LETTER_RE = re.compile(r"[\u1100-\u11ff\u3040-\u309f\u30a0-\u30ff\u3130-\u318f\u3400-\u4dbf\u4e00-\u9fff"
                            r"\uac00-\ud7af\uf900-\ufaff\uff66-\uff9f]")
CJK_LANGS = ("ja", "zh", "zh-Hant", "ko")
# Fine frase: dopo .!?… seguiti da spazio (le virgolette di chiusura restano attaccate alla frase),
# oppure dopo 。！？ anche senza spazio (giapponese e cinese non separano le frasi con spazi).
_SENTENCE_RE = re.compile(
    r"(?:(?<=[.!?…])|(?<=[.!?…][\"'”’»)\]])|(?<=[.!?…][\"'”’»)\]]{2}))\s+"
    r"|(?<=[。！？])(?![」』”’）)\]。！？…])\s*"
    r"|(?<=[。！？][」』”’）)\]])(?![」』”’）)\]])\s*"
)
_WORD_RE = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")
_SEG_OPEN_RE = re.compile(r"<seg\s+id\s*=\s*[\"']?\s*(\d+)", re.IGNORECASE)
_SEG_CLOSE_RE = re.compile(r"<\s*/\s*seg\s*>", re.IGNORECASE)

BATCH_CAP = {"fast": 1400, "balanced": 900, "quality": 550}
MAX_SEGMENTS = {"fast": 40, "balanced": 25, "quality": 14}
CONTEXT_MARGIN = 96  # token di sicurezza (template di chat, stima approssimata)
SAME_ERROR_LIMIT = 5  # stesso errore su richieste senza testo in comune: il modello/servizio è rotto, stop
SAME_ERROR_TOTAL_LIMIT = 25  # stesso errore di fila in assoluto (cascata di un solo paragrafo ≈ 6-10 richieste)


# errori che fermano il libro invece di finire in un ripiego
_STOP = (LLMCancelled, LLMConnectionError, LLMFatalError)


class _PromptTooLarge(Exception):
    """Il lotto (prompt + risposta prevista) non entra nel contesto: va diviso prima di inviarlo."""


def split_sentences(text: str) -> list[str]:
    return [s for s in _SENTENCE_RE.split(text) if s.strip()]


def _hard_split(text: str, limit: int, joiner: str) -> list[str]:
    """Frase senza punteggiatura più lunga del limite: divisa per parole (o per caratteri nel CJK)."""
    units = text.split() if joiner else list(text)
    out: list[str] = []
    current: list[str] = []
    for u in units:
        if current and estimate_tokens(joiner.join([*current, u])) > limit:
            out.append(joiner.join(current))
            current = []
        current.append(u)
    if current:
        out.append(joiner.join(current))
    return out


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
    error: str = ""  # motivo dell'arresto (chiave non valida, server irraggiungibile...); vuoto se annullato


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
        self.spelling: SpellChecker | None = None
        # testo applicato a ogni segmento (id(seg) -> testo) e segmenti corretti a mano nell'editor
        self._applied: dict[int, str] = {}
        self._manual: set[int] = set()
        # documenti di testo senza segmenti: ricevono solo la lingua
        self._bare: list[_Doc] = []
        self._current_href = ""
        self._truncated = False  # l'ultima risposta di _request era troncata (limite di token)
        # interruttore: (messaggio, testi delle richieste fallite, richieste indipendenti, richieste totali)
        self._same_error: tuple[str, set[str], int, int] = ("", set(), 0, 0)
        self._overhead: int | None = None
    #: giri di tentativi del job dopo che il client ha esaurito i suoi (server irraggiungibile)
    CONNECTION_ROUNDS = 2
    #: pausa tra un giro e l'altro (secondi, interrompibile con Annulla)
    CONNECTION_PAUSE = 30.0

    # ------------------------------------------------------------ preparing
    def prepare(self) -> int:
        self.docs = []
        self._bare = []
        for href in self.book.missing_spine:  # voci della spine senza file
            self.issues.append(Issue(str(href), "", t("voce dell'indice di lettura (spine) senza file nell'EPUB")))
        for item in self.book.text_documents():
            try:
                doc = XhtmlDocument(item.href, self.book.read(item.href))
            except Exception as exc:  # documento corrotto: lo si lascia invariato
                self.issues.append(Issue(item.href, "", t("documento non leggibile, lasciato invariato ({exc})", exc=exc)))
                continue
            for warning in doc.warnings:  # riparazioni fatte dal parser (codifica, markup)
                self.issues.append(Issue(item.href, "", warning))
            if doc.segments:
                self.docs.append(_Doc(item.href, doc))
            else:
                self._bare.append(_Doc(item.href, doc))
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
            self.typography = detect_style(
                (s.source for d in self.docs if not d.is_ncx for s in d.document.segments), target=self.tgt.code
            )
        if self.settings.spell_check and self.src.code != self.tgt.code:
            self.spelling = SpellChecker.for_language(self.tgt.code)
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
                    self._set_language(doc.document)
                elif title and isinstance(doc.document, NcxDocument):
                    doc.document.set_doc_title(title)
            if self.spelling is not None:
                self._spell_pass()
            if self.settings.translator_credit:
                self._add_credit()
            for doc in self.docs:
                replacements[doc.href] = doc.document.serialize()
            for doc in self._bare:
                # Documenti senza testo (copertine, pagine di immagini): solo la lingua. Se per leggerli è
                # servita una riparazione si lasciano identici all'originale invece di riscriverli.
                if doc.document.warnings:
                    continue
                self._set_language(doc.document)
                replacements[doc.href] = doc.document.serialize()
        except LLMCancelled:
            completed = False
            error = ""
        except (LLMConnectionError, LLMFatalError) as exc:
            # chiave non valida, modello inesistente, server irraggiungibile: inutile continuare.
            # Quanto già tradotto è nella memoria: rilanciando si riprende da qui.
            completed = False
            error = str(exc)
            log.error("Traduzione fermata: %s", error)
        elapsed = time.monotonic() - self._started
        if not completed:
            log.info("Traduzione interrotta: %s/%s segmenti salvati nella memoria", self._done, self._total)
            return JobResult(None, False, self.issues, self._total, self._cached, elapsed, error=error)

        self._emit(t("Scrittura EPUB…"))
        contributor = OPF_CONTRIBUTOR if self.settings.translator_credit else None
        self.book.save(output_path, replacements, language_code=self.tgt.code, title=title, contributor=contributor)
        self._write_report(output_path)
        tps = self._gen_tokens / self._gen_seconds if self._gen_tokens >= 300 and self._gen_seconds > 0 else 0.0
        return JobResult(output_path, True, self.issues, self._total, self._cached, elapsed, tps, self._gen_tokens)

    def _set_language(self, document: XhtmlDocument) -> None:
        """Lingua d'arrivo nel documento; aggiorna anche gli elementi interni con la lingua d'origine."""
        document.set_language(self.tgt.code, source_code=self.src.code)

    def _add_credit(self) -> bool:
        """Aggiunge «Traduzione in … a cura di ShioriShift by LainX84 mediante AI» nella pagina del copyright.

        La riga va subito dopo quella del traduttore originale (che resta: è il traduttore
        dell'edizione di partenza); se non c'è, in fondo alla pagina del copyright."""
        text = credit_text(self.tgt)
        pages = [d for d in self.docs if not d.is_ncx]
        if any(has_credit(d.document) for d in pages):
            return True  # già presente, anche tradotto (libro già passato da ShioriShift)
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
        except _STOP:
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
                self._manual.add(id(seg))
                self._apply(doc, seg, manual, from_cache=True)
                continue
            cached = self.memory.get(self._tm_key(seg))
            if cached is not None and self._validate(seg, cached) is None:
                self._apply(doc, seg, cached, from_cache=True)
                continue
            pending.append(seg)
        self._current_href = doc.href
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
            except _STOP:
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

    def _fixed_overhead(self) -> int:
        """Token del prompt che non dipendono dal lotto: istruzioni, note di lingua, istruzioni personali,
        contesto precedente (stima). Glossario e storia, che dipendono dal lotto, si misurano all'invio."""
        if self._overhead is None:
            base = system_prompt(self.src.english, self.tgt.english, self.settings.quality, "", [],
                                 self.settings.custom_instructions)
            self._overhead = estimate_tokens(base) + 300 + CONTEXT_MARGIN
        return self._overhead

    def _input_limit(self) -> int:
        """Token di testo sorgente che un lotto può contenere: input + risposta prevista (~2x) nel contesto residuo."""
        return max(120, int((self.context_size - self._fixed_overhead()) / 3.2))

    @staticmethod
    def _expected_output(src_tokens: int, n: int) -> int:
        return int(src_tokens * 2.0 + 30 * n + 200)

    def _make_batches(self, segments: list[Segment]) -> list[list[Segment]]:
        cap = self.settings.batch_tokens or BATCH_CAP.get(self.settings.quality, 900)
        limit = max(120, min(cap, self._input_limit()))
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
        if len(batch) == 1 and estimate_tokens(batch[0].source) > self._input_limit():
            self._translate_oversized(doc, batch[0])
            return
        self._truncated = False
        try:
            try:
                results = self._request(batch, fit=True)
            except _PromptTooLarge:
                # glossario/contesto/istruzioni lasciano poco spazio: lotti più piccoli prima di inviare
                if len(batch) > 1:
                    mid = len(batch) // 2
                    self._translate_batch(doc, batch[:mid], depth)
                    self._translate_batch(doc, batch[mid:], depth)
                    return
                # Un paragrafo di dimensione normale: lo si prova comunque intero (con i suoi tag) usando
                # tutto il contesto residuo; se la risposta viene troncata il recupero sotto lo ritenta,
                # e solo se il prompt non entra proprio si passa alla divisione per frasi.
                results = self._request(batch)
        except LLMContextError:
            results = {}
            if len(batch) == 1:
                self._translate_oversized(doc, batch[0])
                return
        except _STOP:
            raise
        except LLMError as exc:
            if depth >= 2 or len(batch) == 1:
                for seg in batch:
                    self._retry_single(doc, seg, str(exc))
                return
            log.warning("Errore del modello (%s): divido il lotto", exc)
            results = {}
        truncated = self._truncated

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
        if truncated and len(failed) > 1 and depth < 6:
            # risposta tagliata dal limite di token: i segmenti mancanti si rifanno in lotti più piccoli
            mid = len(failed) // 2
            self._translate_batch(doc, failed[:mid], depth + 1)
            self._translate_batch(doc, failed[mid:], depth + 1)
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

    def _request(self, batch: list[Segment], temperature: float | None = None, hint: str = "",
                 fit: bool = False) -> dict[int, str]:
        """Invia un lotto e restituisce i segmenti tradotti per numero.

        ``fit``: se il prompt reale più la risposta prevista non entrano nel contesto solleva
        _PromptTooLarge (il chiamante divide il lotto) invece di ridurre max_tokens e troncare."""
        self._truncated = False
        if self.prompt_format == "translategemma":
            return self._request_translategemma(batch, temperature)
        # "\n\n": un termine del glossario non deve combaciare a cavallo tra due segmenti
        text_all = "\n\n".join(s.plain for s in batch)
        story_block = self.story.render(text_all, self.tgt.english) if self.story else ""
        terms = self.glossary.find_in(text_all)
        sys_prompt = system_prompt(
            self.src.english, self.tgt.english, self.settings.quality, story_block, terms, self.settings.custom_instructions,
            source_text=text_all,
        )
        if hint:
            sys_prompt += "\n\nIMPORTANT: " + hint
        numbered = [(i, s.source) for i, s in enumerate(batch, start=1)]
        user = user_prompt(numbered, self._previous[-3:], self.tgt.english)
        src_tokens = sum(estimate_tokens(s.source) for s in batch)
        prompt_tokens = estimate_tokens(sys_prompt) + estimate_tokens(user) + 16 * 2  # + template di chat
        expected = self._expected_output(src_tokens, len(batch))
        residual = self.context_size - prompt_tokens - CONTEXT_MARGIN
        if fit and residual < expected:
            raise _PromptTooLarge()
        if residual < min(expected, 64):
            raise LLMContextError(t("il prompt non entra nel contesto del modello"))
        max_tokens = min(max(256, expected), residual)  # mai oltre il contesto residuo
        params = GenParams(
            temperature=self.settings.temperature if temperature is None else temperature,
            top_p=self.settings.top_p,
            repeat_penalty=self.settings.repeat_penalty,
            max_tokens=max_tokens,
        )
        messages = [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user}]
        self._emit(t("Traduzione di {n} segmenti…", n=len(batch)))
        ids = [i for i, _ in numbered]
        try:
            raw = self._chat(messages, params)
            results = parse_segments(raw, ids)
        except LLMTruncated as exc:
            log.warning("Risposta troncata (%s segmenti): rifaccio quelli mancanti", len(batch))
            results = self._complete_segments(exc.partial, ids)
            truncated = True
        else:
            truncated = False

        if self.settings.review_pass and results:  # (i modelli solo-traduzione non arrivano qui)
            results = self._review(batch, results, story_block)
        self._truncated = truncated
        return results

    @staticmethod
    def _complete_segments(partial: str, ids: list[int]) -> dict[int, str]:
        """Segmenti di una risposta troncata: si scarta l'ultimo se non ha la chiusura </seg>."""
        results = parse_segments(partial, ids)
        last: re.Match[str] | None = None
        for m in _SEG_OPEN_RE.finditer(partial):
            if int(m.group(1)) in results:
                last = m
        if last is None:
            return {}  # nessun <seg>: il ripiego "testo intero = unico segmento" sarebbe incompleto
        if not _SEG_CLOSE_RE.search(partial, last.end()):
            results.pop(int(last.group(1)), None)
        return results

    def _request_translategemma(self, batch: list[Segment], temperature: float | None) -> dict[int, str]:
        """Formato dei modelli solo-traduzione: un messaggio utente per segmento, nessun prompt di sistema."""
        results: dict[int, str] = {}
        truncated = False
        for i, seg in enumerate(batch, start=1):
            prompt = translategemma_prompt(self.src, self.tgt, seg.source)
            src_tokens = estimate_tokens(seg.source)
            params = GenParams(
                temperature=0.0 if temperature is None else max(0.0, temperature - self.settings.temperature),
                top_p=self.settings.top_p,
                repeat_penalty=self.settings.repeat_penalty,
                max_tokens=max(1, min(int(src_tokens * 2.5) + 64, self.context_size - estimate_tokens(prompt) - CONTEXT_MARGIN)),
                stop=["<end_of_turn>"],
            )
            self._emit(t("Traduzione di {n} segmenti…", n=1))
            try:
                raw = self._chat([{"role": "user", "content": prompt}], params)
            except LLMTruncated:
                truncated = True
                continue  # testo incompleto: il segmento viene rifatto
            # alcuni server restituiscono anche il marcatore di fine turno di Gemma
            text = clean_segment(re.split(r"<end_of_turn>|<eos>|<start_of_turn>", raw, maxsplit=1)[0])
            if text:
                results[i] = text
        self._truncated = truncated
        return results

    def _review(self, batch: list[Segment], drafts: dict[int, str], story_block: str, hint: str = "") -> dict[int, str]:
        items = [(i, s.source, drafts[i]) for i, s in enumerate(batch, start=1) if i in drafts]
        text_all = "\n\n".join(s.plain for s in batch)
        terms = self.glossary.find_in(text_all)
        system = review_system_prompt(
            self.src.english, self.tgt.english, story_block, terms, self.settings.custom_instructions, source_text=text_all
        )
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": review_user_prompt(items, hint)},
        ]
        tokens = sum(estimate_tokens(d) for _, _, d in items)
        prompt_tokens = sum(estimate_tokens(m["content"]) for m in messages) + 32
        residual = self.context_size - prompt_tokens - CONTEXT_MARGIN
        wanted = max(256, int(tokens * 1.6) + 200)
        if residual < int(tokens * 1.2) + 32:
            self._review_skipped(batch, t("contesto del modello insufficiente"))
            return drafts
        params = GenParams(temperature=0.2, top_p=self.settings.top_p, repeat_penalty=self.settings.repeat_penalty,
                           max_tokens=min(wanted, residual))  # mai oltre il contesto residuo
        self._emit(t("Revisione del lotto…"))
        ids = [i for i, _, _ in items]
        try:
            reviewed = parse_segments(self._chat(messages, params), ids)
        except LLMTruncated as exc:
            reviewed = self._complete_segments(exc.partial, ids)  # le bozze restano per i segmenti mancanti
        except (LLMCancelled, LLMFatalError):
            raise
        except LLMError as exc:
            log.warning("Revisione saltata: %s", exc)
            self._review_skipped(batch, str(exc))
            return drafts
        out = dict(drafts)
        for i, seg in enumerate(batch, start=1):
            if i in reviewed and i in drafts and self._validate(seg, reviewed[i]) is None:
                # la revisione non deve "correggere" via i termini del glossario
                if len(self._glossary_missing(seg, reviewed[i])) <= len(self._glossary_missing(seg, drafts[i])):
                    out[i] = reviewed[i]
        return out

    def _review_skipped(self, batch: list[Segment], reason: str) -> None:
        """La revisione non è stata fatta: lo si dice nel report (le bozze vengono comunque usate)."""
        first = batch[0].plain[:120] if batch else ""
        self.issues.append(Issue((batch[0].doc if batch else "") or self._current_href, first,
                                 t("revisione non eseguita per {n} segmenti: {reason}", n=len(batch), reason=reason)))

    # ------------------------------------------------------------- spelling
    def _spelling_allowed(self) -> list[str]:
        """Parole sempre ammesse: rese del glossario, termini e nomi del contesto della storia."""
        allowed = [g.target for g in self.glossary.terms]
        if self.story is not None:
            allowed += list(self.story.terms.values())
            for c in self.story.characters:
                allowed += [c.name, *c.aliases]
        return allowed

    def _suspicious(self, seg: Segment, text: str, frequent: set[str], allowed: list[str]) -> list[str]:
        assert self.spelling is not None
        return [w for w in self.spelling.suspicious(text, seg.source, allowed) if w.casefold() not in frequent]

    def _spell_pass(self) -> None:
        """Controllo ortografico a fine libro; con la revisione mirata, nuova richiesta solo per i segmenti sospetti.

        Si fa a libro finito perché le parole ripetute in tutto il libro (es. «magicologia») sono termini
        voluti, non refusi: senza il conteggio sull'intero testo diventerebbero falsi allarmi."""
        self._emit(t("Controllo ortografico…"))
        pages = [d for d in self.docs if not d.is_ncx]
        texts = [self._applied[id(s)] for d in pages for s in d.document.segments if id(s) in self._applied]
        frequent = frequent_words(texts)
        allowed = self._spelling_allowed()
        flagged: list[tuple[_Doc, Segment, str, list[str]]] = []
        for d in pages:
            for seg in d.document.segments:
                text = self._applied.get(id(seg))
                if text is None or text is seg.source or id(seg) in self._manual:
                    continue
                words = self._suspicious(seg, text, frequent, allowed)
                if words:
                    flagged.append((d, seg, text, words))
        targeted = self.settings.review_flagged and self.prompt_format != "translategemma"
        for n, (d, seg, text, words) in enumerate(flagged, start=1):
            if targeted:
                self._wait_if_paused()
                self._emit(t("Revisione mirata {n}/{total}…", n=n, total=len(flagged)))
                text, words = self._targeted_review(d, seg, text, words, frequent, allowed)
            if words:
                self.issues.append(self._seg_issue(d, seg, text, t("possibili parole inesistenti: {words}",
                                                                   words=", ".join(words))))

    def _targeted_review(
        self, doc: _Doc, seg: Segment, draft: str, words: list[str], frequent: set[str], allowed: list[str]
    ) -> tuple[str, list[str]]:
        """Seconda passata con il modello su un solo segmento, indicando le parole sospette."""
        story_block = self.story.render(seg.plain, self.tgt.english) if self.story else ""
        try:
            reviewed = self._review([seg], {1: draft}, story_block, hint=targeted_review_hint(words)).get(1, draft)
        except _STOP:
            raise
        except LLMError:
            return draft, words
        if reviewed == draft:
            return draft, words
        still = self._suspicious(seg, reviewed, frequent, allowed)
        if len(still) >= len(words):
            return draft, words
        self.memory.put(self._tm_key(seg), seg.source, reviewed, self.model_id, self.src.code, self.tgt.code, self.book_key)
        text = normalize(reviewed, self.typography, seg.source) if self.typography is not None else reviewed
        self._applied[id(seg)] = text
        doc.document.apply(seg, text)
        return text, still

    def _retry_single(self, doc: _Doc, seg: Segment, last_error: str) -> None:
        best: str | None = None
        reason = last_error or t("risposta non valida")
        for attempt in range(max(1, self.settings.max_retries)):
            self._wait_if_paused()
            hint = "Return exactly one segment. Keep every tag like <t1>…</t1> and <x1/> from the source, translated text inside." if seg.refs else ""
            try:
                results = self._request([seg], temperature=min(0.8, self.settings.temperature + 0.15 * (attempt + 1)), hint=hint)
            except _STOP:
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
            # il testo è buono ma i tag no: lo si tiene come ripiego, solo se supera i controlli sul testo
            # (lunghezza, omissioni, testo non tradotto) ripetuti senza i tag
            if (best is None and strip_tags(text) and seg.refs and check_tags(text, seg.tag_ids, seg.refs) is not None
                    and self._text_problem(seg, strip_tags(text)) is None):
                best = text
        if best is not None:
            self._accept(doc, seg, best, store=False)
            self.issues.append(self._seg_issue(doc, seg, best, t("formattazione corretta automaticamente ({reason})", reason=reason)))
            return
        # Ultimo ripiego: testo originale non tradotto, segnalato nel report.
        self.issues.append(self._seg_issue(doc, seg, seg.source, t("non tradotto: {reason}", reason=reason)))
        self._apply(doc, seg, seg.source, from_cache=False)

    def _translate_oversized(self, doc: _Doc, seg: Segment) -> None:
        """Paragrafo enorme: si divide per frasi (la formattazione inline viene semplificata).

        Ogni pezzo viene validato; un pezzo che non si riesce a tradurre resta nell'originale,
        il problema finisce nel report e il paragrafo NON viene salvato in memoria (alla ripresa
        si ritenta invece di considerarlo tradotto)."""
        src_join = "" if self.src.code in CJK_LANGS else " "
        tgt_join = "" if self.tgt.code in CJK_LANGS else " "
        limit = max(60, self._input_limit())
        sentences: list[str] = []
        for sentence in split_sentences(seg.plain):
            sentences += _hard_split(sentence, limit, src_join) if estimate_tokens(sentence) > limit else [sentence]
        chunks: list[str] = []
        current = ""
        for sentence in sentences:
            if current and estimate_tokens(current + src_join + sentence) > limit:
                chunks.append(current)
                current = sentence
            else:
                current = f"{current}{src_join}{sentence}" if current else sentence
        if current:
            chunks.append(current)
        out_parts: list[str] = []
        failed: list[str] = []
        for chunk in chunks:
            fake = Segment(seg_id=seg.seg_id + "~", doc=seg.doc, source=chunk, element=seg.element)
            text, problem = self._translate_piece(fake)
            if text is None:
                failed.append(problem or t("risposta non valida"))
                out_parts.append(chunk)
            else:
                out_parts.append(strip_tags(text))
        translated = tgt_join.join(p.strip() for p in out_parts)
        if failed:
            self.issues.append(self._seg_issue(doc, seg, translated, t(
                "paragrafo molto lungo: {n} parti su {total} non tradotte ({reason})",
                n=len(failed), total=len(chunks), reason=failed[0])))
            self._apply(doc, seg, translated, from_cache=False)
            return
        if seg.refs:
            self.issues.append(self._seg_issue(doc, seg, translated, t("paragrafo molto lungo: formattazione interna semplificata")))
        self._apply(doc, seg, translated, from_cache=False)
        self.memory.put(self._tm_key(seg), seg.source, translated, self.model_id, self.src.code, self.tgt.code, self.book_key)

    def _translate_piece(self, piece: Segment) -> tuple[str | None, str | None]:
        """Un pezzo di paragrafo lungo: (testo validato, None) oppure (None, motivo)."""
        problem: str | None = None
        for attempt in range(max(1, self.settings.max_retries)):
            self._wait_if_paused()
            temp = None if attempt == 0 else min(0.8, self.settings.temperature + 0.15 * attempt)
            try:
                text = self._request([piece], temperature=temp).get(1)
            except _STOP:
                raise
            except LLMError as exc:
                problem = str(exc)
                continue
            if not text:
                problem = t("nessuna risposta utilizzabile")
                continue
            problem = self._validate(piece, text)
            if problem is None:
                return text, None
        return None, problem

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
        elif re.search(r"</?[tx]\d+", low):
            return t("tag inventati")
        return self._text_problem(seg, strip_tags(text))

    def _text_problem(self, seg: Segment, out_plain: str) -> str | None:
        """Controlli sul testo senza tag: frammenti di tag, lunghezza, testo non tradotto."""
        src_plain = seg.plain
        if not out_plain.strip():
            return t("risposta vuota")
        # Frase brevissima ridotta alla sola punteggiatura (es. «“Oh…?”» → «“»): il controllo
        # sulla lunghezza vale solo dai 12 token in su, quindi senza questo passerebbe.
        if _has_words(src_plain) and not any(ch.isalpha() for ch in out_plain):
            return t("risposta senza testo")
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
        if self.src.code != self.tgt.code and self._untranslated(src_plain, out_plain):
            return t("testo non tradotto")
        return None

    def _untranslated(self, src_plain: str, out_plain: str) -> bool:
        """Risposta rimasta nella lingua di partenza (eco del testo, anche con un piccolo prefisso)."""
        # 1. Lingua d'arrivo non CJK ma l'output è in buona parte kana/kanji/hangul.
        if self.tgt.code not in CJK_LANGS:
            letters = sum(1 for ch in out_plain if ch.isalpha())
            cjk = len(_CJK_LETTER_RE.findall(out_plain))
            if cjk >= 2 and cjk > 0.3 * letters:
                return True
        # 2. Sorgente con spazi: sovrapposizione delle parole.
        if self.src.code in CJK_LANGS:
            return False
        src_words = _WORD_RE.findall(src_plain)
        if len(src_words) < 6:
            return False
        out_words = [w.casefold() for w in _WORD_RE.findall(out_plain)]
        if [w.casefold() for w in src_words] == out_words:
            # copia identica: vale solo se ci sono parole comuni (un elenco di soli nomi propri resta uguale)
            return sum(1 for w in src_words if w[:1].islower()) >= 2
        # Solo le parole minuscole dell'originale: i nomi propri restano uguali anche in una buona traduzione.
        common = [w.casefold() for w in src_words if w[:1].islower()]
        if len(common) < 5:
            return False
        shared = sum((Counter(common) & Counter(out_words)).values())
        return shared / len(common) >= 0.8 and shared / max(1, len(out_words)) >= 0.6

    # --------------------------------------------------------------- helpers
    def _accept(self, doc: _Doc, seg: Segment, text: str, store: bool = True) -> None:
        if store:
            self.memory.put(self._tm_key(seg), seg.source, text, self.model_id, self.src.code, self.tgt.code, self.book_key)
        self._apply(doc, seg, text, from_cache=False)

    def _apply(self, doc: _Doc, seg: Segment, text: str, from_cache: bool) -> None:
        if self.typography is not None and text is not seg.source:
            text = normalize(text, self.typography, seg.source)
        self._applied[id(seg)] = text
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
        """Chiamata al modello con i controlli del job:

        * server irraggiungibile anche dopo i tentativi del client: pausa (interrompibile) e nuovo giro,
          poi LLMConnectionError che ferma il libro (la memoria permette di riprendere);
        * lo stesso errore del modello per SAME_ERROR_LIMIT volte di fila: LLMFatalError (stop)."""
        rounds = max(1, self.CONNECTION_ROUNDS)
        for round_ in range(rounds):
            try:
                text = self._chat_once(messages, params)
            except LLMConnectionError as exc:
                if self.cancel_event.is_set():
                    raise LLMCancelled("Annullato") from exc
                if round_ >= rounds - 1:
                    raise LLMConnectionError(t("Il server del modello non risponde ({error}). La traduzione è stata "
                                               "fermata: quanto già tradotto è salvato e verrà ripreso al prossimo avvio.",
                                               error=exc)) from exc
                log.warning("Server non raggiungibile (%s): nuovo giro di tentativi tra %.0fs", exc, self.CONNECTION_PAUSE)
                self._emit(t("Server non raggiungibile, nuovo tentativo tra {s} s…", s=int(self.CONNECTION_PAUSE)))
                interruptible_wait(self.CONNECTION_PAUSE, self.cancel_event)
                continue
            except (LLMCancelled, LLMTruncated, LLMContextError, LLMFatalError):
                raise
            except LLMError as exc:
                # Si contano solo le richieste che non hanno testo in comune con quelle già fallite:
                # un singolo paragrafo che provoca sempre lo stesso errore (es. un filtro dei contenuti)
                # fallisce in tutta la cascata divisione → segmento singolo → nuovi tentativi, ma non
                # deve fermare il libro. Lo stesso errore su parti diverse del libro invece sì.
                message = str(exc)
                content = _request_content(messages)
                prev_message, seen, count, total = self._same_error
                if message != prev_message:
                    seen, count, total = set(), 0, 0
                if not (content & seen):
                    count += 1
                total += 1
                self._same_error = (message, seen | content, count, total)
                if count >= SAME_ERROR_LIMIT or total >= SAME_ERROR_TOTAL_LIMIT:
                    raise LLMFatalError(t("Il modello ha restituito {n} volte di fila lo stesso errore: {error}",
                                          n=total, error=message)) from exc
                raise
            self._same_error = ("", set(), 0, 0)
            return text
        raise AssertionError("irraggiungibile")

    def _chat_once(self, messages: list[dict[str, str]], params: GenParams) -> str:
        counted = [0]

        def on_token(piece: str) -> None:
            counted[0] += 1
            if self.cancel_event.is_set():
                raise LLMCancelled("Annullato")

        start = time.monotonic()
        text = ""
        try:
            text = self.client.chat(messages, params, cancel=self.cancel_event, on_token=on_token)
        finally:
            dt = time.monotonic() - start
            tokens = counted[0] if counted[0] > 1 else estimate_tokens(text)
            self._gen_tokens += tokens
            self._gen_seconds += dt
        if log.isEnabledFor(logging.DEBUG):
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


# Kana che da soli formano sussulti e onomatopee («ッ！», «っ！？», «ーー»): una resa come «—!» è corretta.
_INTERJECTION_KANA = set("ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮヵヶーゝゞヽヾ")


def _has_words(text: str) -> bool:
    """True se il testo contiene parole vere (non solo un sussulto in kana), quindi la traduzione deve avere lettere."""
    letters = [ch for ch in text if ch.isalpha() and ch not in _INTERJECTION_KANA]
    if any(not _CJK_LETTER_RE.match(ch) for ch in letters):
        return True  # lettere latine, cirilliche…: anche «Oh…?» va tradotto con lettere
    return len(letters) >= 3


_REQ_SEG_RE = re.compile(r"<seg\b[^>]*>(.*?)</seg>", re.DOTALL)


def _request_content(messages: list[dict[str, str]]) -> set[str]:
    """Testi dei segmenti chiesti al modello (o l'intero messaggio se non ce ne sono), per l'interruttore."""
    user = messages[-1].get("content", "") if messages else ""
    segs = {m.strip() for m in _REQ_SEG_RE.findall(user) if m.strip()}
    return segs or {user}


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
