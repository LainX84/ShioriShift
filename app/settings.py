"""Impostazioni applicazione (config/settings.json) e segreti (config/secrets.json)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, is_dataclass
import json
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any

from app.paths import atomic_write_text, config_dir

log = logging.getLogger(__name__)

# settings.json è scritto dalla GUI e dal worker di traduzione (resolve_model_path):
# un solo scrittore alla volta, e ogni scrittura è atomica (file temporaneo + os.replace).
_WRITE_LOCK = threading.RLock()

PROVIDERS = {
    "builtin": "Motore integrato (llama.cpp)",
    "ollama": "Ollama",
    "lmstudio": "LM Studio",
    "openai_compat": "Server OpenAI-compatibile",
    "cloud": "API cloud (OpenAI, Gemini, DeepSeek, ...)",
}

QUALITY_PRESETS = {
    "fast": "Veloce",
    "balanced": "Bilanciata",
    "quality": "Qualità massima",
}


@dataclass(slots=True)
class EngineSettings:
    provider: str = "builtin"
    # --- motore integrato
    model_path: str = ""
    models_dir: str = ""
    context_size: int = 8192
    gpu_layers: int = -1  # -1 = automatico (llama.cpp --fit)
    n_cpu_moe: int = -1  # -1 = automatico; 0 = tutti gli esperti su GPU
    threads: int = 0  # 0 = automatico
    flash_attention: bool = True
    kv_cache_type: str = "q8_0"
    llama_server_path: str = ""  # vuoto = binario scaricato automaticamente
    server_port: int = 0  # 0 = porta libera casuale
    # --- server locali/remoti
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = ""
    lmstudio_url: str = "http://127.0.0.1:1234/v1"
    lmstudio_model: str = ""
    openai_url: str = "http://127.0.0.1:8080/v1"
    openai_model: str = ""
    cloud_preset: str = "openai"
    cloud_url: str = ""
    cloud_model: str = ""
    timeout_seconds: float = 600.0
    hf_endpoint: str = "https://huggingface.co"
    prompt_format: str = "auto"  # auto | chat | translategemma


@dataclass(slots=True)
class TranslationSettings:
    source_language: str = "en"
    target_language: str = "it"
    quality: str = "balanced"
    batch_tokens: int = 0  # 0 = automatico in base al contesto
    temperature: float = 0.3
    top_p: float = 0.9
    repeat_penalty: float = 1.05
    review_pass: bool = False
    translate_toc: bool = True
    custom_instructions: str = ""
    use_story_context: bool = True
    web_lookup: bool = False  # cerca la serie online (AniList, Wikipedia, Fandom) durante l'analisi del contesto
    translate_title: bool = False  # traduce anche il titolo nei metadati (dc:title dell'OPF)
    translator_credit: bool = True  # «Traduzione in … a cura di ShioriShift by LainX84 mediante AI» + dc:contributor
    normalize_typography: bool = True  # virgolette, puntini, apostrofi e trattini uniformati allo stile dell'originale
    spell_check: bool = True  # segnala nel report le parole che non esistono (elenco di parole della lingua)
    review_flagged: bool = True  # revisione mirata con il modello solo sui segmenti con parole sospette
    max_retries: int = 2
    epubcheck: bool = True  # valida l'EPUB scritto con epubcheck, se installato (errori nuovi nel report)
    epubcheck_path: str = ""  # epubcheck.jar, cartella o eseguibile; vuoto = ricerca automatica


@dataclass(slots=True)
class AppSettings:
    theme: str = "system"  # system | dark | light
    ui_language: str = "system"  # system | it | en
    last_folder: str = ""
    output_mode: str = "beside"  # beside = accanto all'originale | folder = cartella scelta
    output_dir: str = ""
    debug: bool = False
    window_geometry: str = ""
    check_updates: bool = True  # controlla le Release GitHub all'avvio (al massimo una volta al giorno)
    include_prereleases: bool = False  # considera anche le versioni di anteprima (es. v1.2.0-beta.1)
    skipped_version: str = ""  # versione che l'utente ha scelto di ignorare
    last_update_check: float = 0.0  # timestamp dell'ultimo controllo riuscito
    # --- sessioni di lavoro (1.2.0)
    session_limit_minutes: int = 0  # durata massima di una sessione di traduzione (0 = nessun limite)
    unload_on_limit: bool = True  # raggiunto il limite: spegne il motore e libera VRAM/RAM
    end_action: str = "none"  # none | close | shutdown | sleep: cosa fare al termine della traduzione/coda
    end_action_on_limit: bool = False  # esegue l'azione finale anche quando si raggiunge il limite di tempo
    # --- aggiornamenti di modelli e motore (1.2.0)
    check_model_updates: bool = True  # controlla (al massimo una volta al giorno) se i modelli GGUF sono cambiati
    check_engine_updates: bool = True  # controlla nuove versioni di llama.cpp / Ollama
    last_model_check: float = 0.0
    last_engine_check: float = 0.0
    # --- interfaccia (1.2.0)
    collapsed_sections: str = ""  # sezioni contratte della pagina Traduci, separate da virgola (options,queue,session,progress)
    show_cpu_temp: bool = True  # temperatura CPU nel Monitor; disattivabile dove il sistema non la fornisce
    engine: EngineSettings = field(default_factory=EngineSettings)
    translation: TranslationSettings = field(default_factory=TranslationSettings)


def collapsed_sections(settings: AppSettings) -> set[str]:
    """Chiavi delle sezioni contratte dall'utente (AppSettings.collapsed_sections)."""
    return {k.strip() for k in str(settings.collapsed_sections or "").split(",") if k.strip()}


def _fill(cls: type, data: dict[str, Any]) -> Any:
    kwargs: dict[str, Any] = {}
    for f in fields(cls):
        if f.name not in data:
            continue
        value = data[f.name]
        default = getattr(cls(), f.name)
        if is_dataclass(default):
            kwargs[f.name] = _fill(type(default), value if isinstance(value, dict) else {})
            continue
        try:
            if isinstance(default, bool):
                kwargs[f.name] = bool(value)
            elif isinstance(default, int):
                kwargs[f.name] = int(value)
            elif isinstance(default, float):
                kwargs[f.name] = float(value)
            else:
                kwargs[f.name] = str(value)
        except (TypeError, ValueError):
            pass
    return cls(**kwargs)


def _migrate_v1(data: dict[str, Any]) -> AppSettings:
    """Converte il vecchio settings.json (v1.x) nel nuovo formato."""
    from app.engine.languages import find_language

    s = AppSettings()
    llm = data.get("llm", {}) or {}
    provider = {"lm_studio": "lmstudio", "ollama": "ollama", "custom": "openai_compat", "llama_cpp": "builtin"}.get(
        str(llm.get("provider", "")), "builtin"
    )
    s.engine.provider = provider
    model = str(llm.get("model_name", ""))
    if provider == "lmstudio":
        s.engine.lmstudio_url = str(llm.get("lmstudio_endpoint", s.engine.lmstudio_url)).rstrip("/") + "/v1"
        s.engine.lmstudio_model = model
    elif provider == "ollama":
        s.engine.ollama_url = str(llm.get("ollama_endpoint", s.engine.ollama_url))
        s.engine.ollama_model = model
    elif provider == "openai_compat":
        s.engine.openai_url = str(llm.get("custom_endpoint", s.engine.openai_url)).rstrip("/") + "/v1"
        s.engine.openai_model = model
    elif model.lower().endswith(".gguf"):
        s.engine.model_path = model
    try:
        s.engine.context_size = max(8192, int(llm.get("context_size", 8192) or 8192))
    except (TypeError, ValueError):
        s.engine.context_size = 8192
    s.translation.source_language = find_language(str(data.get("source_language", "English"))).code
    s.translation.target_language = find_language(str(data.get("target_language", "Italian"))).code
    s.translation.review_pass = False  # nella v1 peggiorava i risultati: disattivato
    s.last_folder = str(data.get("last_used_folder", ""))
    s.theme = str(data.get("theme", "system"))
    ui = str(data.get("ui_language", "system")).lower()
    s.ui_language = "it" if ui.startswith("it") else "en" if ui.startswith("en") else "system"
    style = str(llm.get("style_prompt", "")).strip()
    if style and style != "Preserve literary tone and character voice.":
        s.translation.custom_instructions = style
    return s


# Percorsi salvati relativi alla cartella del programma quando vi stanno dentro, così
# rinominare o spostare la cartella (es. «LocalBook Translator» → «ShioriShift») non li rompe.
# In memoria restano sempre assoluti: la conversione avviene solo in lettura/scrittura del file.
_PATH_FIELDS: tuple[tuple[str | None, str], ...] = (
    ("engine", "model_path"),
    ("engine", "models_dir"),
    ("engine", "llama_server_path"),
    (None, "last_folder"),
    (None, "output_dir"),
)


def to_portable(value: str, base: Path) -> str:
    """Assoluto dentro ``base`` → relativo con «/» (es. ``LLM/modello.gguf``); altrimenti invariato."""
    if not value or not Path(value).is_absolute():
        return value
    try:
        return Path(value).resolve().relative_to(base.resolve()).as_posix() or "."
    except (ValueError, OSError):
        return value


def from_portable(value: str, base: Path) -> str:
    """Relativo → assoluto rispetto a ``base``; un percorso già assoluto resta com'è."""
    if not value or Path(value).is_absolute():
        return value
    return str((base / value).resolve())


class SettingsManager:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (config_dir() / "settings.json")
        self.base_dir = self.path.parent.parent  # config/ sta nella cartella del programma

    def _convert(self, settings: AppSettings, fn) -> None:  # noqa: ANN001
        for section, name in _PATH_FIELDS:
            obj = getattr(settings, section) if section else settings
            setattr(obj, name, fn(getattr(obj, name), self.base_dir))

    def load(self) -> AppSettings:
        if not self.path.exists():
            return AppSettings()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("settings.json illeggibile (%s): uso valori predefiniti", exc)
            return AppSettings()
        if "llm" in data and "engine" not in data:
            log.info("Migrazione impostazioni dalla versione 1.x")
            backup = self.path.with_name("settings.v1.backup.json")
            if not backup.exists():
                atomic_write_text(backup, json.dumps(data, indent=2, ensure_ascii=False))
            try:
                settings = _migrate_v1(data)
            except Exception as exc:  # file v1 con valori inattesi: meglio i predefiniti che un crash all'avvio
                log.warning("Migrazione v1 non riuscita (%s): uso valori predefiniti", exc)
                settings = AppSettings()
            self._convert(settings, from_portable)
            self.save(settings)
            return settings
        settings = _fill(AppSettings, data)
        self._convert(settings, from_portable)
        return settings

    def save(self, settings: AppSettings) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = asdict(settings)
        for section, name in _PATH_FIELDS:
            obj = data[section] if section else data
            obj[name] = to_portable(obj[name], self.base_dir)
        with _WRITE_LOCK:
            atomic_write_text(self.path, json.dumps(data, indent=2, ensure_ascii=False))


class SecretStore:
    """Chiavi API salvate in config/secrets.json (escluso da git).

    Se il file è illeggibile non viene mai riscritto sopra: lo si rinomina in ``secrets.json.bak``
    (le altre chiavi restano recuperabili a mano) e ``warning`` contiene il messaggio da mostrare."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (config_dir() / "secrets.json")
        #: avviso per l'utente (es. file corrotto messo da parte); vuoto se tutto è a posto
        self.warning = ""

    def _load(self) -> dict[str, str] | None:
        """Contenuto del file; ``{}`` se non esiste, ``None`` se esiste ma non è leggibile."""
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("non è un oggetto JSON")
            return {str(k): str(v) for k, v in data.items()}
        except (OSError, ValueError) as exc:
            log.warning("secrets.json illeggibile: %s", exc)
            return None

    def _read(self) -> dict[str, str]:
        return self._load() or {}

    def get(self, key: str) -> str:
        env = os.environ.get(f"SHIORISHIFT_{key.upper()}_API_KEY")
        return env or self._read().get(key, "")

    def _set_aside(self) -> None:
        """Rinomina il file corrotto in .bak (senza sovrascrivere un .bak precedente)."""
        backup = self.path.with_name(self.path.name + ".bak")
        if backup.exists():
            backup = self.path.with_name(f"{self.path.name}.{int(time.time())}.bak")
        os.replace(self.path, backup)
        from app.i18n import t

        self.warning = t("Il file delle chiavi API era illeggibile: è stato rinominato in {name}. "
                         "Reinserisci le chiavi che mancano.", name=backup.name)
        log.warning("secrets.json illeggibile rinominato in %s", backup)

    def set(self, key: str, value: str) -> None:
        with _WRITE_LOCK:
            data = self._load()
            if data is None:
                self._set_aside()
                data = {}
            if value:
                data[key] = value
            else:
                data.pop(key, None)
            atomic_write_text(self.path, json.dumps(data, indent=2), mode=0o600)
