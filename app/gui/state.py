"""Stato condiviso dell'applicazione (impostazioni, libro corrente, motore LLM)."""

from __future__ import annotations

from dataclasses import astuple
import logging
from pathlib import Path
import re
import threading

from app.i18n import t
from PySide6.QtCore import QObject, Signal

from app.engine.glossary import Glossary, GlossaryTerm
from app.engine.memory import TranslationMemory
from app.engine.story_context import StoryContext
from app.epub.book import EpubBook
from app.llm import LLMClient, create_client
from app.models.hardware import HardwareInfo
from app.paths import cache_dir, config_dir, context_dir, default_models_dir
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

    def __init__(self) -> None:
        super().__init__()
        self.settings_manager = SettingsManager()
        self.settings: AppSettings = self.settings_manager.load()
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
        self._client: LLMClient | None = None
        self._client_sig: tuple | None = None
        self._engine_lock = threading.Lock()
        self.engine_state = "off"
        from app.models.benchmark import BenchmarkStore

        self.benchmarks = BenchmarkStore(config_dir() / "benchmarks.json")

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

    # ------------------------------------------------------------------ book
    @property
    def book_key(self) -> str:
        return self.book.path.stem if self.book else ""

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
        self.book_glossary = Glossary.load(self.book_glossary_path())
        self.series_glossary = Glossary.load(self.series_glossary_path())
        self.story = self._load_story(book)
        self.settings.last_folder = str(path.parent)
        self.save_settings()
        self.book_changed.emit()
        self.context_changed.emit()
        self.glossary_changed.emit()
        return book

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

    def get_client(self, status=None) -> LLMClient:  # noqa: ANN001 - chiamare da thread secondario
        with self._engine_lock:
            sig = self._signature()
            if self._client is not None and self._client_sig == sig and self.engine_state == "ready":
                return self._client
            if self._client is not None:
                self._client.stop()
                self._client = None
            self._set_engine("loading", "Avvio del motore…")
            if self.settings.engine.provider == "builtin":
                self.resolve_model_path()
                sig = self._signature()
            try:
                client = create_client(self.settings.engine, self.secrets)
                client.start(status=lambda m: self._set_engine("loading", m) or (status(m) if status else None))
            except Exception as exc:
                self._set_engine("error", str(exc).splitlines()[0][:200])
                raise
            self._client = client
            self._client_sig = sig
            self._set_engine("ready", client.describe())
            return client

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
                self._set_engine("off", "Motore spento")
        return self.benchmarks.put_benchmark(path.name, gen, prompt, engine.context_size, method)

    def stop_engine(self) -> None:
        with self._engine_lock:
            if self._client is not None:
                self._client.stop()
            self._client = None
            self._client_sig = None
            self._set_engine("off", "Motore spento")

    def _set_engine(self, state: str, message: str) -> None:
        self.engine_state = state
        self.engine_status.emit(state, message)

    def shutdown(self) -> None:
        try:
            self.stop_engine()
        finally:
            self.memory.close()
