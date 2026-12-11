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
import html
import json
import logging
from pathlib import Path
import re
import threading
import time

from lxml import etree

from app.engine.credits import COPYRIGHT_DOC, CREDIT_ANCHOR, OPF_CONTRIBUTOR, credit_text, has_credit
from app.engine.glossary import Glossary, GlossaryTerm
from app.engine.languages import find_language
from app.engine.memory import MARKER, TranslationMemory
from app.engine.prompts import (
    clean_segment,
    parse_segments,
    review_system_prompt,
    review_user_prompt,
    system_prompt,
    targeted_review_hint,
    has_honorifics,
    user_prompt,
)
from app.engine.spelling import SpellChecker, frequent_words
from app.engine.story_context import PovNarrator, StoryContext, pov_label, pov_narration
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
RECENT_REQUESTS = 10  # richieste considerate per la velocità «recente» in JobStats
CONTEXT_MARGIN = 96  # token di sicurezza (template di chat, stima approssimata)
SAME_ERROR_LIMIT = 5  # stesso errore su richieste senza testo in comune: il modello/servizio è rotto, stop
SAME_ERROR_TOTAL_LIMIT = 25  # stesso errore di fila in assoluto (cascata di un solo paragrafo ≈ 6-10 richieste)


# errori che fermano il libro invece di finire in un ripiego
_STOP = (LLMCancelled, LLMConnectionError, LLMFatalError)


class JobSuspended(LLMCancelled):
    """Sospensione richiesta (``suspend_event``): sollevata solo tra un lotto e l'altro, mai a metà di un lotto.

    Tutto ciò che è stato validato è già nella memoria di traduzione: rilanciando il job si riprende da qui."""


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
class JobStats:
    """Istantanea dell'andamento del job (lettura sicura da un altro thread, nessun lock)."""

    done: int = 0
    total: int = 0
    cached: int = 0  # segmenti presi dalla memoria (inclusi i corretti a mano)
    translated_now: int = 0  # segmenti completati in questa esecuzione (done - cached)
    words_done: int = 0  # parole del testo originale dei segmenti completati
    gen_tokens: int = 0
    gen_seconds: float = 0.0
    avg_tokens_per_s: float = 0.0
    recent_tokens_per_s: float = 0.0  # media sulle ultime ~10 richieste
    requests: int = 0  # richieste inviate al modello
    failed_requests: int = 0  # richieste finite in errore (rete, troncamento, contesto...)
    retries: int = 0  # richieste di ripetizione fatte dal job (segmento singolo, glossario, pezzi, nuovi giri di rete)
    segments_per_min: float = 0.0  # sui soli segmenti tradotti ora, sul tempo attivo
    eta_seconds: float = 0.0  # 0 = non ancora stimabile
    active_seconds: float = 0.0
    paused: bool = False  # il job è fermo in attesa (pausa effettiva, non solo richiesta)
    suspended: bool = False  # il job si è fermato per una sospensione
    doc_index: int = 0
    doc_count: int = 0
    current_doc: str = ""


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
    suspended: bool = False  # fermato da suspend_event tra due lotti: completed=False, error="", lavoro in memoria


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
        # politica sugli onorifici del libro: vale anche senza il contesto della storia nel prompt
        self.honorifics = story.honorifics if story is not None else "keep"
        self.book_key = book_key or book.book_key
        self.on_progress = on_progress
        # "translategemma": un segmento per richiesta con il prompt ufficiale del modello
        self.prompt_format = prompt_format
        self.src = find_language(settings.source_language)
        self.tgt = find_language(settings.target_language)
        self.pause_event = threading.Event()
        self.cancel_event = threading.Event()
        # sospensione (limite di tempo, spegnimento...): il job si ferma tra un lotto e l'altro e restituisce suspended=True
        self.suspend_event = threading.Event()
        self.issues: list[Issue] = []
        self.docs: list[_Doc] = []
        self._done = 0
        self._cached = 0
        self._total = 0
        self._gen_tokens = 0
        self._gen_seconds = 0.0
        self._started = 0.0
        self._ended = 0.0
        # (secondi di pausa già conclusi, inizio della pausa in corso): un solo attributo, sostituito per intero,
        # così chi legge da un altro thread non vede mai valori a metà
        self._pause: tuple[float, float | None] = (0.0, None)
        self._suspended = False
        self._words_done = 0
        self._requests = 0
        self._failed_requests = 0
        self._retries = 0
        self._recent: tuple[tuple[int, float], ...] = ()  # (token, secondi) delle ultime richieste riuscite
        self._doc_index = 0
        self._current_doc = ""
        self._previous: list[str] = []
        self._sig_cache: dict[str, str] = {}
        # narratore dei segmenti nelle parti con un altro punto di vista (id(seg) -> narratore)
        self._pov: dict[int, PovNarrator] = {}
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
        self._map_pov()
        if self.settings.normalize_typography:
            # stile tipografico dominante dell'originale (virgolette, puntini, apostrofi, trattini)
            self.typography = detect_style(
                (s.source for d in self.docs if not d.is_ncx for s in d.document.segments), target=self.tgt.code
            )
        if self.settings.spell_check and self.src.code != self.tgt.code:
            self.spelling = SpellChecker.for_language(self.tgt.code)
        return self._total

    def _map_pov(self) -> None:
        """Narratore di ogni segmento nelle parti con un altro punto di vista.

        Le web novel e molte light novel cambiano narratore con un'intestazione («—Miyuki’s Perspective—»,
        «Side: Kondo», «美雪視点»): da lì fino all'intestazione successiva (o alla fine del capitolo) la prima
        persona è quel personaggio, non il narratore principale. Senza questa informazione il modello
        concorda al maschile anche le narratrici («sono rimasto» detto da Miyuki)."""
        self._pov = {}
        story = self.story or StoryContext()
        unknown: dict[str, str] = {}  # narratore senza genere -> documento della prima occorrenza
        for doc in self.docs:
            if doc.is_ncx:
                continue
            current: PovNarrator | None = None  # ogni capitolo riparte dal narratore principale
            for seg in doc.document.segments:
                label = pov_label(seg.plain)
                if label is not None:
                    current = story.resolve_pov(label)
                    if current is not None and current.gender == "unknown" and not any(
                            n.casefold() == current.name.casefold() for n in unknown):
                        unknown[current.name] = doc.href
                if current is not None:
                    self._pov[id(seg)] = current
        if unknown:
            names = ", ".join(sorted(unknown, key=str.casefold))
            first = next(iter(unknown.values()))  # documento in cui compare il primo
            self.issues.append(Issue(first, names, t(
                "narratori di capitolo senza genere nel contesto della storia: {names}. Aggiungili ai personaggi "
                "con il genere, così la prima persona concorda correttamente", names=names)))

    def _adopt_pov(self, seg: Segment) -> None:
        """Segmento letto fuori dal job (editor): prende il narratore dello stesso segmento del libro."""
        if id(seg) in self._pov or not seg.doc or seg.mode == "text" and seg.seg_id.startswith("opf#"):
            return
        if not self.docs:
            try:
                self.prepare()
            except Exception as exc:  # il narratore è un aiuto: mai bloccare la ritraduzione per questo
                log.warning("Narratore del segmento non ricavabile: %s", exc)
                return
        doc = next((d for d in self.docs if d.href == seg.doc), None)
        if doc is None:
            return
        same = [s for s in doc.document.segments if s.seg_id == seg.seg_id and s.source == seg.source]
        if not same:
            same = [s for s in doc.document.segments if s.source == seg.source]
        pov = self._pov.get(id(same[0])) if same else None
        if pov is not None:
            self._pov[id(seg)] = pov

    def _story_block(self, text: str, seg: Segment | None) -> str:
        """Contesto della storia per il prompt, con il narratore della parte in cui si trova ``seg``."""
        pov = self._pov.get(id(seg)) if seg is not None else None
        if self.story is not None:
            return self.story.render(text, self.tgt.english, pov=pov)
        return pov_narration(pov, self.tgt.english) if pov is not None else ""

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
        self._ended = 0.0
        self._pause = (0.0, None)
        replacements: dict[str, bytes] = {}
        completed = True
        suspended = False
        error = ""
        title: str | None = None
        description: str | None = None
        try:
            if self.settings.translate_title:
                title = self._translate_title()
            description = self._translate_description()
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
        except JobSuspended:
            # sospeso tra due lotti: ogni segmento validato è già nella memoria, la ripresa non perde nulla
            completed = False
            suspended = True
            self._suspended = True
        except LLMCancelled:
            completed = False
        except (LLMConnectionError, LLMFatalError) as exc:
            # chiave non valida, modello inesistente, server irraggiungibile: inutile continuare.
            # Quanto già tradotto è nella memoria: rilanciando si riprende da qui.
            completed = False
            error = str(exc)
            log.error("Traduzione fermata: %s", error)
        self._ended = time.monotonic()
        elapsed = self._ended - self._started
        if not completed:
            log.info("Traduzione %s: %s/%s segmenti salvati nella memoria", "sospesa" if suspended else "interrotta",
                     self._done, self._total)
            return JobResult(None, False, self.issues, self._total, self._cached, elapsed, error=error, suspended=suspended)

        self._emit(t("Scrittura EPUB…"))
        contributor = OPF_CONTRIBUTOR if self.settings.translator_credit else None
        self.book.save(output_path, replacements, language_code=self.tgt.code, title=title, contributor=contributor,
                       description=description)
        if self.settings.epubcheck:
            self._validate_epub(output_path)
        self._write_report(output_path)
        tps = self._gen_tokens / self._gen_seconds if self._gen_tokens >= 300 and self._gen_seconds > 0 else 0.0
        return JobResult(output_path, True, self.issues, self._total, self._cached, elapsed, tps, self._gen_tokens)

    #: errori di epubcheck elencati uno per uno nel report (gli altri vengono solo contati)
    EPUBCHECK_LIST_LIMIT = 30

    def _validate_epub(self, output_path: Path) -> None:
        """epubcheck sull'EPUB scritto (se installato): nel report solo gli errori che l'originale non aveva."""
        from app.engine.epubcheck import EpubcheckCancelled, EpubcheckError, find_epubcheck, validate_translation

        cmd = find_epubcheck(self.settings.epubcheck_path)
        if cmd is None:
            log.info("epubcheck non installato: validazione saltata")
            return
        self._emit(t("Validazione con epubcheck…"))
        try:
            # l'EPUB è già scritto: Annulla interrompe solo la validazione, che viene segnalata come non fatta
            result = validate_translation(cmd, output_path, self.book.path, cancel=self.cancel_event)
        except EpubcheckCancelled:
            self.issues.append(Issue(output_path.name, "", t("epubcheck non eseguito: validazione annullata")))
            return
        except EpubcheckError as exc:
            self.issues.append(Issue(output_path.name, "", t("epubcheck non riuscito: {reason}", reason=exc)))
            return
        if result.original_errors:
            log.info("epubcheck: %d errori erano già nell'originale (non segnalati)", result.original_errors)
        for m in result.new_errors[: self.EPUBCHECK_LIST_LIMIT]:
            where = m.path or self.book.opf_path
            line = f":{m.line}" if m.line >= 0 else ""
            self.issues.append(Issue(where, f"{m.id}{line}", t("epubcheck {id}: {message}", id=m.id, message=m.message)))
        extra = len(result.new_errors) - self.EPUBCHECK_LIST_LIMIT
        if extra > 0:
            self.issues.append(Issue(output_path.name, "", t("epubcheck: altri {n} errori non elencati", n=extra)))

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
        seg = self._title_segment(source)
        key = self._title_key(source)
        known = self.cached_title()
        if known:
            return known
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

    def _translate_description(self) -> str | None:
        """Descrizione del libro nei metadati (dc:description), tradotta paragrafo per paragrafo.

        Molti EPUB la scrivono come HTML con escape («<p>…</p>»): si traduce solo il testo e si ricostruiscono
        i paragrafi. Se un paragrafo non riesce resta l'originale e lo si segnala nel report."""
        source = (self.book.metadata.description or "").strip()
        if not source or self.src.code == self.tgt.code:
            return None
        has_html = bool(re.search(r"<\s*(?:p|br|div)\b", source, re.IGNORECASE))
        if has_html:
            blocks = re.split(r"<\s*/\s*p\s*>|<\s*br\s*/?\s*>|<\s*/\s*div\s*>", source, flags=re.IGNORECASE)
        else:
            blocks = re.split(r"\n\s*\n", source)
        paragraphs = [p for p in (re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", b))).strip() for b in blocks) if p]
        if not paragraphs:
            return None
        self._emit(t("Traduzione della descrizione…"))
        out: list[str] = []
        failed = False
        for i, para in enumerate(paragraphs):
            seg = Segment(seg_id=f"opf#description{i}", doc=self.book.opf_path, source=para,
                          element=etree.Element("description"), mode="text")
            key = TranslationMemory.key(para, self.src.code, self.tgt.code, self.model_id,
                                        self.settings.quality + "|description")
            text = self.memory.get(key)
            if text is None or self._validate(seg, text) is not None:
                text = None
                problem = t("nessuna risposta utilizzabile")
                for attempt in range(max(1, self.settings.max_retries)):
                    try:
                        temp = None if attempt == 0 else min(0.8, self.settings.temperature + 0.15 * attempt)
                        got = self._request([seg], temperature=temp,
                                            hint="This is the blurb of the book shown by reading apps: translate it, nothing else.").get(1)
                    except _STOP:
                        raise
                    except LLMError as exc:
                        problem = str(exc)
                        continue
                    problem = t("nessuna risposta utilizzabile") if not got else self._validate(seg, got)
                    if got and problem is None:
                        text = strip_tags(got)
                        self.memory.put(key, para, text, self.model_id, self.src.code, self.tgt.code, self.book_key)
                        break
                if text is None:
                    failed = True
                    self.issues.append(Issue(self.book.opf_path, para[:120],
                                             t("descrizione non tradotta: {reason}", reason=problem)))
                    text = para
            if self.typography is not None:
                text = normalize(text, self.typography, para)
            out.append(text)
        if failed and all(a == b for a, b in zip(out, paragraphs)):
            return None  # niente di tradotto: la descrizione originale resta com'è
        if has_html:
            return "".join(f"<p>{html.escape(p, quote=False)}</p>" for p in out)
        return "\n\n".join(out)

    def _title_segment(self, source: str) -> Segment:
        return Segment(seg_id="opf#title", doc=self.book.opf_path, source=source, element=etree.Element("title"), mode="text")

    def _title_key(self, source: str) -> str:
        return TranslationMemory.key(source, self.src.code, self.tgt.code, self.model_id, self.settings.quality + "|title")

    def cached_title(self) -> str | None:
        """Titolo già tradotto nella memoria (correzione manuale o traduzione valida), senza chiamare il modello."""
        source = (self.book.metadata.title or "").strip()
        if not source:
            return None
        manual = self.memory.get(TranslationMemory.manual_key(source, self.src.code, self.tgt.code, "title"))
        if manual:
            return manual
        cached = self.memory.get(self._title_key(source))
        if cached and self._validate(self._title_segment(source), cached) is None:
            return cached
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
        """Traduce il documento a lotti.

        La memoria si consulta lotto per lotto (non tutta all'inizio): un segmento identico a uno appena
        tradotto riusa quel testo, in un'esecuzione continua come dopo una sospensione. Così riprendere
        un libro dà lo stesso risultato che si sarebbe ottenuto senza interruzioni."""
        self._current_href = doc.href
        pos = 0
        while True:
            batch, first, pos = self._next_batch(doc, pos)
            if not batch:
                return
            self._wait_if_paused(boundary=True)
            self._set_previous(doc, first)
            self._translate_batch(doc, batch, depth=0)

    def _resolve_cached(self, doc: _Doc, seg: Segment, report: bool = True) -> bool:
        """Applica il segmento dalla memoria (correzione manuale o traduzione valida): True se non serve il modello."""
        manual = self.memory.get(TranslationMemory.manual_key(seg.source, self.src.code, self.tgt.code))
        if manual is not None:  # corretto a mano nell'editor: vale per ogni modello, senza controlli
            self._manual.add(id(seg))
            self._apply(doc, seg, manual, from_cache=True)
            return True
        cached = self.memory.get(self._tm_key(seg))
        if cached is None or self._validate(seg, cached) is not None:
            return False
        self._apply(doc, seg, cached, from_cache=True)
        if report:
            # accettata in un'esecuzione precedente nonostante il glossario (versione migliore tra i tentativi):
            # la segnalazione non è nella memoria, quindi la si ricostruisce
            missing = self._glossary_missing(seg, cached)
            if missing:
                self.issues.append(self._seg_issue(doc, seg, cached, t("glossario non rispettato: {terms}",
                                                                      terms=", ".join(g.source for g in missing))))
        return True

    def apply_memory(self) -> list[tuple[str, int, int]]:
        """Applica ai documenti tutto ciò che è già in memoria, senza chiamare il modello (anteprima parziale).

        Restituisce (href, segmenti tradotti, segmenti totali) per ogni documento con testo."""
        out: list[tuple[str, int, int]] = []
        for doc in self.docs:
            segments = doc.document.segments
            done = sum(1 for seg in segments if self._resolve_cached(doc, seg, report=False))
            out.append((doc.href, done, len(segments)))
        return out

    def _batch_limits(self) -> tuple[int, int]:
        """(token sorgente massimi, segmenti massimi) di un lotto."""
        cap = self.settings.batch_tokens or BATCH_CAP.get(self.settings.quality, 900)
        limit = max(120, min(cap, self._input_limit()))
        max_n = 1 if self.prompt_format == "translategemma" else MAX_SEGMENTS.get(self.settings.quality, 25)
        return limit, max_n

    def _next_batch(self, doc: _Doc, start: int) -> tuple[list[Segment], int, int]:
        """Prossimo lotto da tradurre a partire dal segmento ``start``: (lotto, indice del primo segmento, posizione
        successiva). I segmenti già in memoria incontrati lungo la strada vengono applicati subito."""
        limit, max_n = self._batch_limits()
        segments = doc.document.segments
        batch: list[Segment] = []
        first = start
        size = 0
        pos = start
        while pos < len(segments):
            seg = segments[pos]
            if self._resolve_cached(doc, seg):
                pos += 1
                continue
            tok = estimate_tokens(seg.source)
            if batch and (size + tok > limit or len(batch) >= max_n):
                break
            if batch and self._pov.get(id(seg)) != self._pov.get(id(batch[0])):
                break  # cambio di narratore: un lotto ha un solo punto di vista
            if not batch:
                first = pos
            batch.append(seg)
            size += tok
            pos += 1
        return batch, first, pos

    def _set_previous(self, doc: _Doc, first: int) -> None:
        """Contesto dei paragrafi precedenti: gli ultimi 3 che precedono il lotto nel documento (già tradotti o presi
        dalla memoria), non quelli accettati per ultimi. Dipende solo dal testo, quindi è uguale dopo una ripresa."""
        segments = doc.document.segments
        texts = [self._applied.get(id(s)) for s in segments[max(0, first - 3):first]]
        self._previous = [strip_tags(x) for x in texts if x is not None]

    def _tm_extra(self, seg: Segment) -> str:
        # La firma dei termini di glossario presenti nel segmento fa parte della chiave:
        # cambiando il glossario vengono ritradotti solo i segmenti che contengono i termini cambiati.
        sig = self._sig_cache.get(seg.source)
        if sig is None:
            sig = self.glossary.signature(seg.plain)
            self._sig_cache[seg.source] = sig
        extra = self.settings.quality + (f"|g:{sig}" if sig else "")
        pov = self._pov.get(id(seg))
        if pov is not None:
            # stesso testo, narratore diverso (o genere corretto dopo): traduzione diversa
            extra += f"|pov:{pov.name.casefold()}:{pov.gender}"
        if self._honorifics == "adapt" and has_honorifics(self.src.english, seg.plain):
            extra += "|hon:adapt"  # solo i segmenti con onorifici cambiano chiave: il resto della memoria resta valido
        return extra

    @property
    def _honorifics(self) -> str:
        """Politica sugli onorifici del libro (contesto della storia): "keep" o "adapt"."""
        return self.honorifics

    def _tm_key(self, seg: Segment) -> str:
        return TranslationMemory.key(seg.source, self.src.code, self.tgt.code, self.model_id, self._tm_extra(seg))

    def _review_marker(self, seg: Segment) -> tuple[str, str] | None:
        """Esito salvato della revisione mirata di questo segmento: (bozza, testo finale) oppure None."""
        raw = self.memory.get(TranslationMemory.key(seg.source, self.src.code, self.tgt.code, self.model_id,
                                                    "spellrev|" + self._tm_extra(seg)))
        if not raw:
            return None
        try:
            data = json.loads(raw)
            return str(data["draft"]), str(data["text"])
        except (ValueError, KeyError, TypeError):
            return None

    def _save_review_marker(self, seg: Segment, draft: str, text: str) -> None:
        key = TranslationMemory.key(seg.source, self.src.code, self.tgt.code, self.model_id, "spellrev|" + self._tm_extra(seg))
        self.memory.put(key, seg.source, json.dumps({"draft": draft, "text": text}, ensure_ascii=False), MARKER,
                        self.src.code, self.tgt.code, self.book_key)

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
            self._retries += 1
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
        story_block = self._story_block(text_all, batch[0] if batch else None)
        terms = self.glossary.find_in(text_all)
        sys_prompt = system_prompt(
            self.src.english, self.tgt.english, self.settings.quality, story_block, terms, self.settings.custom_instructions,
            source_text=text_all, honorifics=self._honorifics,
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
            self.src.english, self.tgt.english, story_block, terms, self.settings.custom_instructions, source_text=text_all,
            honorifics=self._honorifics,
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
        voluti, non refusi: senza il conteggio sull'intero testo diventerebbero falsi allarmi.

        Riprendibile: l'esito di ogni revisione mirata (bozza → testo finale) è salvato nella memoria. Dopo una
        sospensione o un nuovo avvio i segmenti già rivisti non vengono richiesti di nuovo, e le parole
        «frequenti» e i segmenti sospetti si calcolano sulle bozze originali: stesso risultato di una corsa continua."""
        self._emit(t("Controllo ortografico…"))
        targeted = self.settings.review_flagged and self.prompt_format != "translategemma"
        pages = [d for d in self.docs if not d.is_ncx]
        # testo di ogni segmento prima della revisione mirata (dopo una ripresa la memoria contiene già la versione rivista)
        before: dict[int, str] = {}
        markers: dict[int, tuple[str, str]] = {}
        drafts: dict[int, str] = {}  # id segmento → bozza, per i segmenti già rivistati (anche manuali/non tradotti)
        for d in pages:
            for seg in d.document.segments:
                text = self._applied.get(id(seg))
                if text is None:
                    continue
                marker = self._review_marker(seg) if targeted else None
                if marker is not None and text in marker:
                    drafts[id(seg)] = marker[0]
                    if text is not seg.source and id(seg) not in self._manual:
                        markers[id(seg)] = marker
                if text is seg.source or id(seg) in self._manual:
                    continue
                before[id(seg)] = drafts.get(id(seg), text)
        # parole «frequenti»: su tutti i testi applicati (come nella 1.1.0), con le bozze al posto delle versioni
        # già rivistate; manuali e non tradotti contano qui ma non sono segmenti da controllare
        frequent = frequent_words([drafts.get(k, v) for k, v in self._applied.items()])
        allowed = self._spelling_allowed()
        flagged: list[tuple[_Doc, Segment, str, list[str]]] = []
        for d in pages:
            for seg in d.document.segments:
                text = before.get(id(seg))
                if text is None:
                    continue
                words = self._suspicious(seg, text, frequent, allowed)
                if words:
                    flagged.append((d, seg, text, words))
        for n, (d, seg, text, words) in enumerate(flagged, start=1):
            if targeted:
                marker = markers.get(id(seg)) or self._review_marker(seg)  # anche da un duplicato rivisto poco fa
                if marker is not None and marker[0] == text:
                    final = marker[1]
                    if self._applied.get(id(seg)) != final:
                        self._applied[id(seg)] = final
                        d.document.apply(seg, final)
                    if final != text:
                        words = self._suspicious(seg, final, frequent, allowed)
                    text = final
                else:
                    self._wait_if_paused(boundary=True)
                    self._emit(t("Revisione mirata {n}/{total}…", n=n, total=len(flagged)))
                    text, words = self._targeted_review(d, seg, text, words, frequent, allowed)
            if words:
                self.issues.append(self._seg_issue(d, seg, text, t("possibili parole inesistenti: {words}",
                                                                   words=", ".join(words))))

    def _targeted_review(
        self, doc: _Doc, seg: Segment, draft: str, words: list[str], frequent: set[str], allowed: list[str]
    ) -> tuple[str, list[str]]:
        """Seconda passata con il modello su un solo segmento, indicando le parole sospette.

        Un esito definitivo (rivisto o lasciato com'è) viene ricordato nella memoria; un errore del modello no,
        così alla ripresa si riprova."""
        story_block = self._story_block(seg.plain, seg)
        try:
            reviewed = self._review([seg], {1: draft}, story_block, hint=targeted_review_hint(words)).get(1, draft)
        except _STOP:
            raise
        except LLMError:
            return draft, words
        if reviewed == draft:
            self._save_review_marker(seg, draft, draft)
            return draft, words
        still = self._suspicious(seg, reviewed, frequent, allowed)
        if len(still) >= len(words):
            self._save_review_marker(seg, draft, draft)
            return draft, words
        self.memory.put(self._tm_key(seg), seg.source, reviewed, self.model_id, self.src.code, self.tgt.code, self.book_key)
        text = normalize(reviewed, self.typography, seg.source) if self.typography is not None else reviewed
        self._applied[id(seg)] = text
        doc.document.apply(seg, text)
        self._save_review_marker(seg, draft, text)
        return text, still

    def _retry_single(self, doc: _Doc, seg: Segment, last_error: str) -> None:
        best: str | None = None
        reason = last_error or t("risposta non valida")
        for attempt in range(max(1, self.settings.max_retries)):
            self._wait_if_paused()
            self._retries += 1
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
            pov = self._pov.get(id(seg))
            if pov is not None:
                self._pov[id(fake)] = pov
            try:
                text, problem = self._translate_piece(fake)
            finally:
                self._pov.pop(id(fake), None)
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
            self._retries += attempt > 0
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
        self._adopt_pov(seg)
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
        self._words_done += len(seg.plain.split())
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
                self._retries += 1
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
        self._requests += 1
        try:
            text = self.client.chat(messages, params, cancel=self.cancel_event, on_token=on_token)
        except LLMCancelled:
            raise
        except Exception:
            self._failed_requests += 1
            raise
        finally:
            dt = time.monotonic() - start
            tokens = counted[0] if counted[0] > 1 else estimate_tokens(text)
            self._gen_tokens += tokens
            self._gen_seconds += dt
        if tokens > 0 and dt > 0:
            self._recent = (*self._recent[-(RECENT_REQUESTS - 1):], (tokens, dt))
        if log.isEnabledFor(logging.DEBUG):
            log.debug("Risposta LLM (%s token in %.1fs)", tokens, dt)
        return text

    def request_suspend(self) -> None:
        """Chiede la sospensione: il lotto in corso termina, poi il job si ferma con ``JobResult.suspended``."""
        self.suspend_event.set()

    def _wait_if_paused(self, boundary: bool = False) -> None:
        """Punto di controllo di annullamento, pausa e sospensione.

        ``boundary=True`` è un confine tra due lotti (o tra due revisioni mirate): lì una sospensione richiesta ferma
        il job, anche se era in pausa. Negli altri punti (nuovi tentativi dentro un lotto) la pausa attende ma la
        sospensione no: il lotto in corso finisce sempre e i suoi segmenti validati finiscono in memoria."""
        if self.cancel_event.is_set():
            raise LLMCancelled("Annullato")
        if boundary and self.suspend_event.is_set():
            raise JobSuspended("Sospeso")
        if not self.pause_event.is_set():
            return
        self._emit(t("In pausa"))
        total, _ = self._pause
        since = time.monotonic()
        self._pause = (total, since)
        try:
            while self.pause_event.is_set():
                if self.cancel_event.is_set():
                    raise LLMCancelled("Annullato")
                if self.suspend_event.is_set():
                    if boundary:
                        raise JobSuspended("Sospeso")
                    break  # a metà lotto: la pausa cade, il lotto finisce e si sospende al confine successivo
                time.sleep(0.2)
        finally:
            self._pause = (total + time.monotonic() - since, None)

    @property
    def active_seconds(self) -> float:
        """Secondi di lavoro effettivo dall'inizio di run(), escluse le pause (si ferma a fine job)."""
        started = self._started
        if not started:
            return 0.0
        end = self._ended or time.monotonic()
        total, since = self._pause
        paused = total + (end - since if since is not None else 0.0)
        return max(0.0, end - started - paused)

    def stats(self) -> JobStats:
        """Istantanea dell'andamento; chiamabile da qualunque thread (solo letture di numeri)."""
        active = self.active_seconds
        done, total, cached = self._done, self._total, self._cached
        translated = max(0, done - cached)
        recent = self._recent
        recent_time = sum(dt for _, dt in recent)
        gen_seconds = self._gen_seconds
        per_min = translated / active * 60 if translated and active > 0 else 0.0
        eta = (active / translated * (total - done)) if translated > 3 and total > done else 0.0
        return JobStats(
            done=done,
            total=total,
            cached=cached,
            translated_now=translated,
            words_done=self._words_done,
            gen_tokens=self._gen_tokens,
            gen_seconds=gen_seconds,
            avg_tokens_per_s=self._gen_tokens / gen_seconds if gen_seconds > 0 else 0.0,
            recent_tokens_per_s=sum(n for n, _ in recent) / recent_time if recent_time > 0 else 0.0,
            requests=self._requests,
            failed_requests=self._failed_requests,
            retries=self._retries,
            segments_per_min=per_min,
            eta_seconds=eta,
            active_seconds=active,
            paused=self._pause[1] is not None,
            suspended=self._suspended,
            doc_index=self._doc_index,
            doc_count=len(self.docs),
            current_doc=self._current_doc,
        )

    def _emit(self, status: str, src: str = "", tgt: str = "") -> None:
        if self.on_progress is None:
            return
        tps = self._gen_tokens / self._gen_seconds if self._gen_seconds > 0 else 0.0
        translated_now = self._done - self._cached
        elapsed = self.active_seconds  # senza le pause: l'ora stimata non si allunga mentre il job aspetta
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
