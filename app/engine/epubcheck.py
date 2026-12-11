"""Validazione facoltativa dell'EPUB tradotto con epubcheck (W3C), se installato.

ShioriShift non distribuisce epubcheck: lo cerca (percorso scelto nelle impostazioni, variabile EPUBCHECK,
comando ``epubcheck`` nel PATH, pacchetto Python ``epubcheck`` che contiene il jar). Per un ``.jar`` serve Java.

Molti EPUB hanno già errori nell'originale (web novel convertite, vecchi strumenti): conta solo ciò che la
traduzione ha aggiunto. Se l'EPUB tradotto ha errori si valida anche l'originale e nel report finiscono solo
gli errori nuovi (stesso codice e stesso file non presenti nell'originale).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import importlib.util
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

log = logging.getLogger(__name__)

#: gravità che contano come errori (le altre sono avvisi o suggerimenti)
ERROR_SEVERITIES = ("FATAL", "ERROR")
DEFAULT_TIMEOUT = 300.0


class EpubcheckError(Exception):
    """epubcheck non eseguibile o risposta non leggibile."""


@dataclass(frozen=True, slots=True)
class CheckMessage:
    id: str  # codice epubcheck (es. RSC-005)
    severity: str  # FATAL | ERROR | WARNING | USAGE | INFO
    message: str
    path: str = ""  # file dentro l'EPUB
    line: int = -1

    @property
    def is_error(self) -> bool:
        return self.severity in ERROR_SEVERITIES

    @property
    def signature(self) -> tuple[str, str, str]:
        """Per confrontare traduzione e originale: codice, file e testo senza i dettagli che cambiano (righe)."""
        return self.id, self.path, self.message


@dataclass(slots=True)
class CheckResult:
    messages: list[CheckMessage] = field(default_factory=list)
    version: str = ""

    @property
    def errors(self) -> list[CheckMessage]:
        return [m for m in self.messages if m.is_error]


@dataclass(slots=True)
class Validation:
    """Esito della validazione di un EPUB tradotto."""

    new_errors: list[CheckMessage]  # errori della traduzione assenti nell'originale
    original_errors: int  # errori già presenti nell'originale (non segnalati)
    total_errors: int
    version: str = ""


def _java() -> str | None:
    home = os.environ.get("JAVA_HOME", "")
    if home:
        exe = Path(home) / "bin" / ("java.exe" if sys.platform == "win32" else "java")
        if exe.exists():
            return str(exe)
    return shutil.which("java")


def _bundled_jar() -> Path | None:
    """Jar del pacchetto Python «epubcheck» (pip install epubcheck), se installato."""
    try:
        spec = importlib.util.find_spec("epubcheck")
    except (ImportError, ValueError):
        return None
    if spec is None or not spec.submodule_search_locations:
        return None
    for folder in spec.submodule_search_locations:
        jar = Path(folder) / "epubcheck.jar"
        if jar.exists():
            return jar
    return None


def command_for(path: str | Path) -> list[str] | None:
    """Comando per un percorso indicato dall'utente: un ``.jar`` (con Java) o un eseguibile/script."""
    p = Path(path).expanduser()
    if p.is_dir():
        jar = p / "epubcheck.jar"
        return command_for(jar) if jar.exists() else None
    if not p.exists():
        return None
    if p.suffix.lower() == ".jar":
        java = _java()
        return [java, "-jar", str(p)] if java else None
    if p.suffix.lower() == ".py":
        return [sys.executable, str(p)]
    return [str(p)]


def find_epubcheck(custom: str = "") -> list[str] | None:
    """Comando di epubcheck oppure None se non è installato (o manca Java per il jar)."""
    candidates: list[str | Path] = []
    if custom.strip():
        candidates.append(custom.strip())
    env = os.environ.get("EPUBCHECK", "").strip()
    if env:
        candidates.append(env)
    for name in ("epubcheck", "epubcheck.bat", "epubcheck.cmd"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    jar = _bundled_jar()
    if jar is not None:
        candidates.append(jar)
    for c in candidates:
        cmd = command_for(c)
        if cmd:
            return cmd
    return None


def _parse(report: dict) -> CheckResult:
    if not isinstance(report, dict) or not isinstance(report.get("messages", []), list):
        raise EpubcheckError("risposta JSON di epubcheck non valida")
    out: list[CheckMessage] = []
    for raw in report.get("messages", []):
        if not isinstance(raw, dict):
            continue
        locations = raw.get("locations") or [{}]
        for loc in locations if isinstance(locations, list) else [{}]:
            loc = loc if isinstance(loc, dict) else {}
            try:
                line = int(loc.get("line", -1))
            except (TypeError, ValueError):
                line = -1
            out.append(CheckMessage(
                id=str(raw.get("ID", "")),
                severity=str(raw.get("severity", "")).upper(),
                message=str(raw.get("message", "")).strip(),
                path=str(loc.get("path", "") or ""),
                line=line,
            ))
    checker = report.get("checker") if isinstance(report.get("checker"), dict) else {}
    return CheckResult(out, str(checker.get("checkerVersion", "")))


# Su Windows uno script .bat/.cmd viene eseguito da cmd.exe, che interpreta &, |, <, >, ^, %, !, " e i separatori
# , ; = negli argomenti («Spice & Wolf.epub» lancerebbe «Wolf.epub» come comando). Con gli script si passano solo
# percorsi fatti di caratteri innocui: lettere, cifre, spazi, - _ . : \ / ~ (nomi brevi «RUNNER~1») e le parentesi
# di «Program Files (x86)».
_SCRIPT_SUFFIXES = (".bat", ".cmd")
_SAFE_ARG = re.compile(r"^[\w\-.:\\/ ~()]+$")


def _is_script(cmd: list[str]) -> bool:
    return bool(cmd) and cmd[0].lower().endswith(_SCRIPT_SUFFIXES)


class EpubcheckCancelled(EpubcheckError):
    """Validazione interrotta dall'utente (Annulla)."""


def _run(args: list[str], timeout: float, cancel: threading.Event | None) -> tuple[int, str]:
    """Avvia il processo e lo attende controllando l'annullamento; restituisce (codice, ultime righe di uscita)."""
    flags = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32" else {}
    try:
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", **flags)
    except FileNotFoundError as exc:
        raise EpubcheckError(f"epubcheck non trovato ({exc})") from exc
    except OSError as exc:
        raise EpubcheckError(str(exc)) from exc
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                output, _ = proc.communicate(timeout=0.5)
                return proc.returncode, output or ""
            except subprocess.TimeoutExpired:
                if cancel is not None and cancel.is_set():
                    raise EpubcheckCancelled("validazione annullata") from None
                if time.monotonic() > deadline:
                    raise EpubcheckError(f"epubcheck non ha finito entro {int(timeout)} s") from None
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()


def run_epubcheck(cmd: list[str], epub: Path, timeout: float = DEFAULT_TIMEOUT,
                  cancel: threading.Event | None = None) -> CheckResult:
    """Esegue epubcheck con l'uscita JSON in un file temporaneo.

    Con uno script .bat/.cmd l'EPUB viene prima copiato in un file temporaneo con un nome semplice, e ogni
    argomento con caratteri speciali per cmd.exe viene rifiutato."""
    fd, tmp = tempfile.mkstemp(suffix=".json", prefix="shiorishift_epubcheck_")
    os.close(fd)
    out = Path(tmp)
    copy: Path | None = None
    try:
        if _is_script(cmd):
            fd, name = tempfile.mkstemp(suffix=".epub", prefix="shiorishift_epubcheck_")
            os.close(fd)
            copy = Path(name)
            shutil.copyfile(epub, copy)
            epub = copy
            unsafe = [a for a in (*cmd, str(epub), str(out)) if not _SAFE_ARG.match(a)]
            if unsafe:
                raise EpubcheckError(f"percorso non sicuro per uno script .bat/.cmd: {unsafe[0]} "
                                     "(indica direttamente epubcheck.jar nelle impostazioni)")
        code, output = _run([*cmd, str(epub), "--json", str(out), "-q"], timeout, cancel)
        try:
            data = json.loads(out.read_text(encoding="utf-8")) if out.stat().st_size else None
        except (OSError, json.JSONDecodeError) as exc:
            data = None
            log.debug("Uscita JSON di epubcheck illeggibile: %s", exc)
        if data is None:
            detail = output.strip().splitlines()[-1:] or [f"codice {code}"]
            raise EpubcheckError(f"epubcheck non ha prodotto un risultato: {detail[0][:200]}")
        return _parse(data)
    finally:
        out.unlink(missing_ok=True)
        if copy is not None:
            copy.unlink(missing_ok=True)


def validate_translation(cmd: list[str], translated: Path, original: Path,
                        timeout: float = DEFAULT_TIMEOUT, cancel: threading.Event | None = None) -> Validation:
    """Valida l'EPUB tradotto; se ha errori valida anche l'originale e tiene solo quelli nuovi."""
    result = run_epubcheck(cmd, translated, timeout, cancel)
    errors = result.errors
    if not errors:
        return Validation([], 0, 0, result.version)
    try:
        before = run_epubcheck(cmd, original, timeout, cancel).errors
    except EpubcheckCancelled:
        raise
    except EpubcheckError as exc:
        log.warning("epubcheck sull'originale non riuscito (%s): segnalo tutti gli errori", exc)
        before = []
    known = {m.signature for m in before}
    new = [m for m in errors if m.signature not in known]
    return Validation(new, len(errors) - len(new), len(errors), result.version)
