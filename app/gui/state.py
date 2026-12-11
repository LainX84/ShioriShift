"""Stato condiviso dell'applicazione (impostazioni, libro corrente, motore LLM)."""

from __future__ import annotations

from dataclasses import astuple
import logging
from pathlib import Path
import re
import threading
import time

from app.i18n import t
from PySide6.QtCore import QObject, Signal

from app.engine.glossary import Glossary, GlossaryTerm
from app.engine.memory import TranslationMemory
from app.engine.story_context import StoryContext
from app.epub.book import EpubBook
from app.llm import LLMClient, create_client
from app.models.hardware import HardwareInfo
from app.paths import cache_dir, config_dir, context_dir, default_models_dir
from app.session import SessionStore
from app.settings import AppSettings, SecretStore, SettingsManager

log = logging.getLogger(__name__)
# Numero del volume nel nome del file. Niente \b: «Magirevo_v01_Eng» ha "_" prima della "v" (carattere di parola).
_VOL_RE = re.compile(r"[\s_\-.,]*(?<![^\W_])(?:vol(?:ume)?\.?|v|tomo|book|libro)[\s_]*\d+(?![^\W_]).*$", re.IGNORECASE)
_TITLE_VOL_RE = re.compile(r"(?<![^\W_])(?:vol(?:ume)?\.?|v|tomo|book|libro)[\s_]*(\d+)(?![^\W_])", re.IGNORECASE)


def volume_number(text: str) -> int | None:
    m = _TITLE_VOL_RE.search(text or "")
    return int(m.group(1)) if m else None


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "libro"


class AppState(QObject):
    book_changed = Signal()
    settings_changed = Signal()
    models_changed = Signal()
    hardware_changed = Signal()
    engine_status = Signal(str, str)  # (stato: off|loading|ready|error, messaggio)
    glossary_changed = Signal()
    context_changed = Signal()
    navigate = Signal(str)
    language_changed = Signal()
    theme_changed = Signal()
    output_changed = Signal()  # cambiata la cartella di destinazione predefinita
    update_checked = Signal(object, str)  # (CheckResult | None, messaggio di errore) a fine verifica
    update_found = Signal(object)  # UpdateInfo da segnalare nella barra laterale, None = nascondi
    job_changed = Signal()  # iniziato/finito un TranslationJob (current_job); usato dal Monitor

    def __init__(self) -> None:
        super().__init__()
        self.settings_manager = SettingsManager()
        self.settings: AppSettings = self.settings_manager.load()
        # «Spegni/Sospendi il computer» non devono mai sopravvivere a un riavvio del programma
        self.end_action_reset = ""  # azione che è stata riportata su «Nessuna» all'avvio (per il suggerimento nella pagina Traduci)
        if self.settings.end_action in ("shutdown", "sleep"):
            self.end_action_reset = self.settings.end_action
            self.settings.end_action = "none"
            self.settings_manager.save(self.settings)
        self.secrets = SecretStore()
        self.hardware: HardwareInfo | None = None
        self.memory = TranslationMemory(cache_dir() / "translation_memory_v2.db")
        self.global_glossary_path = config_dir() / "glossary.json"
        self.global_glossary = Glossary.load(self.global_glossary_path)
        self.book: EpubBook | None = None
        self.book_glossary = Glossary()
        self.series_glossary = Glossary()
        self.story: StoryContext | None = None
        self.translating = False
        self.current_job = None  # TranslationJob in esecuzione (impostato dalla pagina Traduci), None altrimenti
        self.session_store = SessionStore()  # sessione di traduzione su disco (config/session.json)
        # altro lavoro aperto nell'app (chiave → descrizione già tradotta): lo impostano le pagine, lo legge l'azione finale
        self._open_work: dict[str, str] = {}
        self._client: LLMClient | None = None
        self._client_sig: tuple | None = None
        self._engine_lock = threading.Lock()
        self.engine_state = "off"
        self.update_info = None  # UpdateInfo della versione nuova da segnalare (None = nessuna)
        self.update_checking = False
        self.auto_update_checked = False  # il controllo automatico si fa una sola volta per sessione
        from app.models.benchmark import BenchmarkStore

        self.benchmarks = BenchmarkStore(config_dir() / "benchmarks.json")

    # ------------------------------------------------------------ altro lavoro
    def set_open_work(self, key: str, description: str | None) -> None:
        """Segnala (descrizione) o toglie (None) un lavoro aperto che l'azione finale non deve interrompere."""
        if description:
            self._open_work[key] = description
        else:
            self._open_work.pop(key, None)

    def open_work(self) -> list[str]:
        """Descrizioni del lavoro aperto: editor con modifiche non salvate, download o installazioni in corso."""
        return list(self._open_work.values())

    # -------------------------------------------------------------- settings
    def save_settings(self) -> None:
        self.settings_manager.save(self.settings)
        self.settings_changed.emit()

    @property
    def models_dir(self) -> Path:
        d = Path(self.settings.engine.models_dir) if self.settings.engine.models_dir else default_models_dir()
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def output_folder(self) -> Path | None:
        """Cartella per i file tradotti; None = accanto all'originale."""
        if self.settings.output_mode == "folder" and self.settings.output_dir:
            return Path(self.settings.output_dir)
        return None

    # --------------------------------------------------------------- updates
    def auto_check_updates(self) -> None:
        """Controllo all'avvio: solo se attivo e non già fatto nelle ultime 24 ore."""
        from app.updates import check_due

        if self.auto_update_checked:
            return
        self.auto_update_checked = True
        if self.settings.check_updates and check_due(self.settings.last_update_check):
            self.check_updates(manual=False)

    def check_updates(self, manual: bool = True) -> bool:
        """Verifica in background le Release GitHub; ritorna False se una verifica è già in corso."""
        from app.gui.widgets import run_task
        from app.updates import UpdateError, check_for_updates

        if self.update_checking:
            return False
        self.update_checking = True

        def work(include_prereleases: bool) -> tuple[object, str]:
            try:
                return check_for_updates(include_prereleases), ""
            except UpdateError as exc:  # rete assente ecc.: niente traceback nel log
                return None, str(exc)

        def done(outcome: tuple[object, str]) -> None:
            result, error = outcome
            self.update_checking = False
            if result is None:
                log.warning("Verifica aggiornamenti non riuscita: %s", error)
                self.update_checked.emit(None, error)
                return
            self.settings.last_update_check = time.time()
            self.settings_manager.save(self.settings)
            info = result.latest if result.update_available else None
            if info is not None and info.version == self.settings.skipped_version and not manual:
                log.info("Aggiornamenti: la versione %s è stata ignorata dall'utente", info.version)
                info = None
            self.update_info = info
            self.update_found.emit(info)
            self.update_checked.emit(result, "")

        def failed(message: str) -> None:
            self.update_checking = False
            self.update_checked.emit(None, message)

        run_task(work, self.settings.include_prereleases, on_done=done, on_error=failed)
        return True

    def skip_update(self, version: str) -> None:
        """Non segnalare più questa versione (le successive sì)."""
        self.settings.skipped_version = version
        self.settings_manager.save(self.settings)
        self.update_info = None
        self.update_found.emit(None)

    # ------------------------------------------------------------------ book
    @property
    def book_key(self) -> str:
        """Nome del file + impronta del libro: volumi con lo stesso nome di file non si mescolano più."""
        return self.book.book_key if self.book else ""

    @property
    def series_key(self) -> str:
        if not self.book:
            return ""
        return slug(_VOL_RE.sub("", self.book.path.stem)) or slug(self.book.path.stem)

    def book_glossary_path(self) -> Path:
        return context_dir() / f"{self.book_key}_glossary.json"

    def series_glossary_path(self) -> Path:
        return context_dir() / "series" / f"{self.series_key}_glossary.json"

    def story_path(self) -> Path:
        return context_dir() / f"{self.book_key}_story_context.json"

    def series_story_path(self) -> Path:
        return context_dir() / "series" / f"{self.series_key}_story_context.json"

    def open_book(self, path: Path) -> EpubBook:
        book = EpubBook.open(path)
        self.book = book
        self._adopt_legacy_files(book)
        self.book_glossary = Glossary.load(self.book_glossary_path())
        self.series_glossary = Glossary.load(self.series_glossary_path())
        self.story = self._load_story(book)
        self.settings.last_folder = str(path.parent)
        self.save_settings()
        self.book_changed.emit()
        self.context_changed.emit()
        self.glossary_changed.emit()
        return book

    def _adopt_legacy_files(self, book: EpubBook) -> None:
        """Fino alla 1.1 glossario e contesto del libro erano «<nome del file>_….json» e la memoria usava il solo
        nome del file: due volumi con lo stesso nome li condividevano. Il primo libro aperto con quel nome che
        risulta loro (stesso volume, se il contesto lo dice) li prende con la nuova chiave; gli altri partono puliti."""
        old, new = book.path.stem, book.book_key
        folder = context_dir()
        story_old = folder / f"{old}_story_context.json"
        if story_old.exists():
            ctx = StoryContext.load(story_old)
            vol, other = volume_number(book.metadata.title or old), volume_number(ctx.title) if ctx else None
            if vol is not None and other is not None and vol != other:
                log.info("Contesto «%s» di un altro volume: non viene assegnato a «%s»", story_old.name, new)
                return  # appartiene a un altro volume con lo stesso nome di file: niente da prendere
        adopted = False
        for suffix in ("_glossary.json", "_story_context.json"):
            src, dst = folder / f"{old}{suffix}", folder / f"{new}{suffix}"
            if src.exists() and not dst.exists():
                try:
                    src.replace(dst)
                    adopted = True
                    log.info("File del libro rinominato con la nuova chiave: %s -> %s", src.name, dst.name)
                except OSError as exc:
                    log.warning("Impossibile rinominare %s: %s", src, exc)
        if adopted or self.memory.count_for_book(new) == 0:
            moved = self.memory.rename_book(old, new)
            if moved:
                log.info("Memoria di traduzione: %d righe di «%s» assegnate a «%s»", moved, old, new)

    def _load_story(self, book: EpubBook) -> StoryContext | None:
        """Contesto del libro, accanto all'EPUB o della serie.

        Volumi diversi con lo stesso nome di file (es. «Titolo - Autore.epub» in cartelle diverse)
        condividono il file del contesto: se questo appartiene a un altro volume (narratore, punto di
        vista e riassunto possono essere sbagliati) si passa al successivo."""
        title = book.metadata.title or book.path.stem
        vol = volume_number(title)
        series = StoryContext.load(self.series_story_path())
        for ctx in (StoryContext.load(self.story_path()),
                    StoryContext.load(book.path.with_name(f"{book.path.stem}_story_context.json"))):
            if ctx is None:
                continue
            other = volume_number(ctx.title)
            if vol is not None and other is not None and other != vol:
                log.info("Contesto di un altro volume (%s) ignorato per «%s»", ctx.title, title)
                continue
            return ctx
        if series is not None and volume_number(series.title) not in (None, vol):
            series.title = title  # personaggi e termini valgono per la serie, il titolo no
        return series

    def reload_story(self) -> None:
        """Rilegge il contesto salvato su disco, scartando quello in memoria (modifiche non salvate)."""
        self.story = self._load_story(self.book) if self.book is not None else None
        self.context_changed.emit()

    def save_story(self, ctx: StoryContext) -> None:
        self.story = ctx
        if self.book:
            ctx.save(self.story_path())
            ctx.save(self.series_story_path())  # condiviso tra i volumi della serie
        self.context_changed.emit()

    def save_book_glossary(self, terms: list[GlossaryTerm]) -> None:
        self.book_glossary.set_terms(terms)
        if self.book:
            self.book_glossary.save(self.book_glossary_path())
        self.glossary_changed.emit()

    def save_series_glossary(self, terms: list[GlossaryTerm]) -> None:
        self.series_glossary.set_terms(terms)
        if self.book:
            self.series_glossary.save(self.series_glossary_path())
        self.glossary_changed.emit()

    def save_global_glossary(self, terms: list[GlossaryTerm]) -> None:
        self.global_glossary.set_terms(terms)
        self.global_glossary.save(self.global_glossary_path)
        self.glossary_changed.emit()

    def effective_glossary(self) -> Glossary:
        story_terms = Glossary([GlossaryTerm(k, v, locked=False) for k, v in (self.story.terms if self.story else {}).items()])
        # priorità crescente: termini della storia < globale < serie < libro
        return story_terms.merged(self.global_glossary).merged(self.series_glossary).merged(self.book_glossary)

    # ---------------------------------------------------------------- engine
    def model_id(self) -> str:
        e = self.settings.engine
        model = {
            "builtin": Path(e.model_path).name,
            "ollama": e.ollama_model,
            "lmstudio": e.lmstudio_model,
            "openai_compat": e.openai_model,
            "cloud": f"{e.cloud_preset}/{e.cloud_model}",
        }.get(e.provider, "")
        return f"{e.provider}:{model}"

    def prompt_format(self) -> str:
        """Formato di prompt effettivo per il modello scelto (chat | translategemma)."""
        from app.engine.translation_models import resolve_prompt_format

        return resolve_prompt_format(self.settings.engine.prompt_format, self.model_id().split(":", 1)[1])

    def engine_summary(self) -> str:
        e = self.settings.engine
        if e.provider == "builtin":
            return t("Integrato") + " · " + (Path(e.model_path).name if e.model_path else t("nessun modello scelto"))
        from app.settings import PROVIDERS

        return f"{t(PROVIDERS[e.provider]).split(' (')[0]} · {self.model_id().split(':', 1)[1] or t('modello non scelto')}"

    def resolve_model_path(self) -> Path | None:
        """Percorso del modello GGUF in uso; se la cartella è stata spostata lo ricollega e lo salva."""
        from app.models.hub import relocate_model

        saved = self.settings.engine.model_path
        found = relocate_model(saved, self.models_dir)
        if found is not None and str(found) != saved:
            log.info("Modello ricollegato: %s -> %s", saved, found)
            self.settings.engine.model_path = str(found)
            self.save_settings()
        return found

    def _signature(self) -> tuple:
        return (astuple(self.settings.engine), self.secrets.get(self.settings.engine.cloud_preset))

    def get_client(self, status=None, cancel: threading.Event | None = None) -> LLMClient:  # noqa: ANN001 - da thread secondario
        """Client pronto all'uso; ``cancel`` interrompe il caricamento del modello (LLMCancelled)."""
        from app.llm.base import LLMCancelled

        with self._engine_lock:
            sig = self._signature()
            if self._client is not None and self._client_sig == sig and self.engine_state == "ready":
                return self._client
            if self._client is not None:
                self._client.stop()
                self._client = None
            self._set_engine("loading", t("Avvio del motore…"))
            if self.settings.engine.provider == "builtin":
                self.resolve_model_path()
                sig = self._signature()
            client: LLMClient | None = None
            try:
                client = create_client(self.settings.engine, self.secrets)
                client.start(status=lambda m: self._set_engine("loading", m) or (status(m) if status else None), cancel=cancel)
            except BaseException as exc:
                if client is not None:
                    try:
                        client.stop()  # mai lasciare un llama-server a metà caricamento
                    except Exception:  # noqa: BLE001
                        log.exception("Arresto del motore non riuscito")
                if isinstance(exc, LLMCancelled):
                    self._set_engine("off", t("Motore spento"))
                else:
                    self._set_engine("error", str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__)
                raise
            self._client = client
            self._client_sig = sig
            self._set_engine("ready", client.describe())
            return client

    def engine_pid(self) -> int | None:
        """PID del processo llama-server del motore integrato (None se spento o con altri provider)."""
        client = self._client
        return getattr(client, "pid", None) if client is not None else None

    def set_current_job(self, job) -> None:  # noqa: ANN001 - TranslationJob | None, da qualsiasi thread
        self.current_job = job
        self.job_changed.emit()

    # ------------------------------------------------------------ benchmark
    def bench_key(self, model_path: Path | None = None) -> str:
        """Nome con cui si salvano le velocità: file GGUF per il motore integrato, id del modello per gli altri."""
        if model_path is not None:
            return model_path.name
        return self.model_id().split(":", 1)[1] if self.settings.engine.provider != "builtin" else Path(self.settings.engine.model_path).name

    def benchmark_current(self, status=None):  # noqa: ANN001, ANN201 - da thread secondario
        """Misura la velocità del motore e del modello attuali e la salva."""
        from app.models.benchmark import run_benchmark

        client = self.get_client(status=status)
        if status:
            status(t("Misura della velocità in corso…"))
        gen, prompt, method = run_benchmark(client, self.prompt_format(), self.settings.translation.target_language)
        ctx = client.context_size or self.settings.engine.context_size
        return self.benchmarks.put_benchmark(self.bench_key(), gen, prompt, ctx, method)

    def benchmark_model(self, path: Path, status=None):  # noqa: ANN001, ANN201 - da thread secondario
        """Misura un modello GGUF locale con il motore integrato (anche se non è quello in uso)."""
        from dataclasses import replace

        from app.engine.translation_models import resolve_prompt_format
        from app.models.benchmark import run_benchmark

        e = self.settings.engine
        if e.provider == "builtin" and Path(e.model_path) == path:
            return self.benchmark_current(status)
        self.stop_engine()  # libera la VRAM per il modello da misurare
        engine = replace(e, provider="builtin", model_path=str(path))
        with self._engine_lock:
            self._set_engine("loading", t("Caricamento di {name}…", name=path.name))
            client = create_client(engine, self.secrets)
            try:
                client.start(status=status)
                if status:
                    status(t("Misura della velocità in corso…"))
                fmt = resolve_prompt_format(e.prompt_format, path.name)
                gen, prompt, method = run_benchmark(client, fmt, self.settings.translation.target_language)
            finally:
                client.stop()
                self._set_engine("off", t("Motore spento"))
        return self.benchmarks.put_benchmark(path.name, gen, prompt, engine.context_size, method)

    def stop_engine(self, timeout: float | None = None) -> bool:
        """Ferma il motore. Con ``timeout`` (secondi; 0 = non aspettare) non blocca chi chiama se il
        motore è occupato (es. caricamento di un modello in un altro thread): restituisce False."""
        if timeout is None:
            acquired = self._engine_lock.acquire()
        else:
            acquired = self._engine_lock.acquire(timeout=timeout) if timeout > 0 else self._engine_lock.acquire(blocking=False)
        if not acquired:
            return False
        try:
            if self._client is not None:
                self._client.stop()
            self._client = None
            self._client_sig = None
            self._set_engine("off", t("Motore spento"))
        finally:
            self._engine_lock.release()
        return True

    def _set_engine(self, state: str, message: str) -> None:
        self.engine_state = state
        self.engine_status.emit(state, message)

    def shutdown(self) -> None:
        try:
            # niente attese infinite all'uscita: se il motore è occupato, llama-server viene comunque
            # chiuso dall'hook atexit di app.llm.builtin
            self.stop_engine(timeout=5)
        finally:
            self.memory.close()
