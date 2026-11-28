from __future__ import annotations

import os
import sys
from pathlib import Path


def app_root() -> Path:
    """Cartella radice dell'applicazione (funziona anche da eseguibile PyInstaller)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def user_data_dir() -> Path:
    """Cartella dati dell'utente secondo le convenzioni del sistema operativo."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "ShioriShift"


def _writable(folder: Path) -> bool:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / ".shiorishift-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def data_dir() -> Path:
    """Cartella dati scrivibile (config, cache, log, LLM). Override con SHIORISHIFT_DATA.

    Da sorgente e con l'eseguibile portabile (Windows, Linux) i dati stanno accanto al programma.
    Su macOS l'app è un pacchetto .app di sola lettura: i dati vanno in ~/Library/Application Support.
    Lo stesso vale se la cartella del programma non è scrivibile (es. installato in Program Files o /opt).
    """
    override = os.environ.get("SHIORISHIFT_DATA")
    if override:
        return Path(override)
    root = app_root()
    if getattr(sys, "frozen", False) and (sys.platform == "darwin" or not _writable(root)):
        return user_data_dir()
    return root


def config_dir() -> Path:
    path = data_dir() / "config"
    path.mkdir(parents=True, exist_ok=True)
    return path


def cache_dir() -> Path:
    path = data_dir() / "cache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def logs_dir() -> Path:
    path = data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def context_dir() -> Path:
    path = data_dir() / "epub_context"
    path.mkdir(parents=True, exist_ok=True)
    return path


def llm_dir() -> Path:
    """Cartella LLM/: modelli GGUF scaricati o importati e motore llama.cpp."""
    path = data_dir() / "LLM"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_models_dir() -> Path:
    return llm_dir()


def runtime_dir() -> Path:
    """Binari di llama.cpp (LLM/_engine)."""
    path = llm_dir() / "_engine"
    path.mkdir(parents=True, exist_ok=True)
    return path
