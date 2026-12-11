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


#: file che l'installer per Windows mette accanto all'eseguibile: versione installata, non portabile
INSTALLED_MARKER = "installed.ini"


def is_installed() -> bool:
    """True per l'eseguibile installato con il setup per Windows (non per la versione portabile né da sorgente)."""
    return bool(getattr(sys, "frozen", False)) and (app_root() / INSTALLED_MARKER).exists()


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
    Lo stesso vale per la versione installata con il setup di Windows (programma e dati separati: aggiornare
    o disinstallare non tocca modelli, memoria e impostazioni) e se la cartella del programma non è scrivibile.
    """
    override = os.environ.get("SHIORISHIFT_DATA")
    if override:
        return Path(override)
    root = app_root()
    if getattr(sys, "frozen", False) and (sys.platform == "darwin" or is_installed() or not _writable(root)):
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


def atomic_write_text(path: Path, text: str, mode: int | None = None) -> None:
    """Scrive ``path`` in modo atomico: file temporaneo nella stessa cartella, fsync e ``os.replace``.

    Un'interruzione (crash, disco pieno, chiusura forzata) lascia il file precedente intatto invece
    di un file vuoto o troncato. ``mode`` (es. 0o600) viene applicato dove il sistema lo supporta."""
    import tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if mode is not None:
            try:
                os.chmod(tmp, mode)
            except OSError:  # file system che non supporta i permessi POSIX
                pass
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
