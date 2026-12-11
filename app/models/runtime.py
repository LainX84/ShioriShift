"""Gestione del binario llama-server (llama.cpp): rilevamento, download automatico da GitHub.

Si usa la build ufficiale precompilata adatta alla GPU (CUDA per NVIDIA, Vulkan per
AMD/Intel, Metal su Mac, CPU altrimenti): niente compilazioni, niente Visual Studio
Build Tools, niente Ollama/LM Studio.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import hashlib
import logging
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import sys
import threading
import time
import zipfile
import tarfile

import requests

from app.i18n import t
from app.llm.remote import ollama_version
from app.models.hardware import HardwareInfo
from app.paths import runtime_dir
from app.updates import CHECK_INTERVAL, USER_AGENT, is_newer, parse_version

log = logging.getLogger(__name__)

RELEASES_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=15"
LLAMACPP_RELEASES_URL = "https://github.com/ggml-org/llama.cpp/releases"
OLLAMA_LATEST_API = "https://api.github.com/repos/ollama/ollama/releases/latest"
OLLAMA_RELEASES_URL = "https://github.com/ollama/ollama/releases/latest"
EXE = "llama-server.exe" if sys.platform == "win32" else "llama-server"


class RuntimeInstallError(Exception):
    pass


@dataclass(slots=True)
class RuntimeAsset:
    tag: str
    name: str
    url: str
    size: int
    extra: list[tuple[str, str, int]]  # file aggiuntivi (es. DLL CUDA): (nome, url, size)
    backend: str
    #: impronte SHA-256 fornite dall'API di GitHub (campo ``digest``), per nome dell'asset
    digests: dict[str, str] = field(default_factory=dict)


def _asset_digest(asset: dict) -> str:
    """«sha256:abcd…» → «abcd…» (vuoto se GitHub non lo fornisce)."""
    digest = str(asset.get("digest") or "")
    if digest.lower().startswith("sha256:"):
        value = digest.split(":", 1)[1].strip().lower()
        if re.fullmatch(r"[0-9a-f]{64}", value):
            return value
    return ""


def installed_server(custom_path: str = "") -> Path | None:
    if custom_path:
        p = Path(custom_path)
        return p if p.is_file() else None
    base = runtime_dir() / "llama.cpp"
    if not base.exists():
        found = shutil.which("llama-server")
        return Path(found) if found else None
    candidates = sorted(base.rglob(EXE), key=lambda p: p.stat().st_mtime, reverse=True)
    if candidates:
        return candidates[0]
    found = shutil.which("llama-server")
    return Path(found) if found else None


def installed_tag() -> str:
    marker = runtime_dir() / "llama.cpp" / "VERSION"
    try:
        return marker.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", text)[:2]) or (0,)


def _github_headers() -> dict[str, str]:
    return {"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT, "X-GitHub-Api-Version": "2022-11-28"}


def _check_rate_limit(resp: requests.Response) -> None:
    if getattr(resp, "status_code", 200) in (403, 429):
        raise RuntimeInstallError(t("Limite di richieste a GitHub raggiunto: riprova più tardi."))


def choose_asset(hw: HardwareInfo, prefer: str = "auto") -> RuntimeAsset:
    try:
        resp = requests.get(RELEASES_API, timeout=20, headers=_github_headers())
        _check_rate_limit(resp)
        resp.raise_for_status()
        releases = resp.json()
    except requests.RequestException as exc:
        raise RuntimeInstallError(t("Impossibile contattare GitHub per scaricare llama.cpp: {exc}", exc=exc)) from exc

    backend = hw.backend if prefer == "auto" else prefer
    machine = platform.machine().lower()
    arm = machine in ("arm64", "aarch64")
    arch = "arm64" if arm else "x64"

    for rel in releases:
        assets = {a["name"]: a for a in rel.get("assets", [])}
        names = list(assets)
        if not any("bin-" in n for n in names):
            continue
        tag = rel.get("tag_name", "")

        def pick(regex: str) -> str | None:
            rx = re.compile(regex, re.IGNORECASE)
            hits = [n for n in names if rx.search(n)]
            return hits[0] if hits else None

        chosen: str | None = None
        extra: list[tuple[str, str, int]] = []
        used = backend
        if sys.platform == "win32":
            if backend == "cuda":
                gpu = hw.best_gpu
                driver = _version_tuple(gpu.cuda_version) if gpu and gpu.cuda_version else (12, 4)
                cuda = []
                for n in names:
                    m = re.search(rf"bin-win-cuda-?(\d+(?:\.\d+)?)-{arch}\.zip$", n, re.IGNORECASE)
                    if m and n.startswith("llama-"):
                        cuda.append((_version_tuple(m.group(1)), m.group(1), n))
                cuda = [c for c in cuda if c[0] <= driver] or sorted(cuda)[:1]
                if cuda:
                    _, ver, chosen = max(cuda)
                    rt = pick(rf"^cudart-.*win-cuda-?{re.escape(ver)}-{arch}\.zip$")
                    if rt:
                        extra.append((rt, assets[rt]["browser_download_url"], int(assets[rt]["size"])))
            if chosen is None and backend in ("cuda", "vulkan"):
                chosen, used = pick(rf"bin-win-vulkan-{arch}\.zip$"), "vulkan"
            if chosen is None:
                chosen, used = pick(rf"bin-win-cpu-{arch}\.zip$") or pick(r"bin-win-avx2-x64\.zip$"), "cpu"
        elif sys.platform == "darwin":
            chosen, used = pick(rf"bin-macos-{'arm64' if arm else 'x64'}\.(zip|tar\.gz)$"), "metal"
        else:
            if backend in ("cuda", "vulkan"):
                chosen, used = pick(rf"bin-ubuntu-vulkan-{arch}\.(zip|tar\.gz)$"), "vulkan"
            if chosen is None:
                chosen, used = pick(rf"bin-ubuntu-{arch}\.(zip|tar\.gz)$"), "cpu"
        if chosen:
            a = assets[chosen]
            digests = {n: _asset_digest(assets[n]) for n in [chosen, *(e[0] for e in extra)] if _asset_digest(assets[n])}
            return RuntimeAsset(tag, chosen, a["browser_download_url"], int(a["size"]), extra, used, digests)
    raise RuntimeInstallError(
        t("Nessuna build di llama.cpp adatta trovata. Scaricala manualmente da https://github.com/ggml-org/llama.cpp/releases e indica il percorso di llama-server nella sezione Motore.")
    )


def install_runtime(
    hw: HardwareInfo,
    progress: Callable[[int, int, str], None] | None = None,
    cancel: threading.Event | None = None,
    prefer: str = "auto",
) -> Path:
    asset = choose_asset(hw, prefer)
    base = runtime_dir() / "llama.cpp"
    target = base / asset.tag
    tmp_dir = runtime_dir() / "downloads"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    downloads = [(asset.name, asset.url, asset.size), *asset.extra]
    total = sum(s for _, _, s in downloads) or 1
    done = 0
    for name, url, size in downloads:
        dest = tmp_dir / name
        if not (dest.exists() and dest.stat().st_size == size):
            try:
                with requests.get(url, stream=True, timeout=(20, 120)) as resp:
                    resp.raise_for_status()
                    with open(dest, "wb") as fh:
                        for chunk in resp.iter_content(1 << 20):
                            if cancel is not None and cancel.is_set():
                                raise RuntimeInstallError(t("Download annullato"))
                            fh.write(chunk)
                            done += len(chunk)
                            if progress:
                                progress(done, total, f"llama.cpp {asset.tag} ({asset.backend}) · {name}")
            except requests.RequestException as exc:
                raise RuntimeInstallError(t("Download di llama.cpp non riuscito: {exc}", exc=exc)) from exc
        else:
            done += size
        verify_download(dest, size, asset.digests.get(name, ""))
        target.mkdir(parents=True, exist_ok=True)
        extract_archive(dest, target)
    exe = next(iter(sorted(target.rglob(EXE))), None)
    if exe is None:
        raise RuntimeInstallError(t("Archivio llama.cpp scaricato ma llama-server non trovato al suo interno."))
    # Le DLL CUDA devono stare accanto all'eseguibile.
    for dll in target.glob("*.dll"):
        if dll.parent != exe.parent and not (exe.parent / dll.name).exists():
            shutil.copy2(dll, exe.parent / dll.name)
    if sys.platform != "win32":
        for f in exe.parent.iterdir():
            if f.is_file() and (f.name.startswith("llama-") or f.suffix in ("", ".so", ".dylib")):
                f.chmod(f.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP)
    (base / "VERSION").write_text(f"{asset.tag} ({asset.backend})", encoding="utf-8")
    for old in base.iterdir():
        if old.is_dir() and old != target:
            shutil.rmtree(old, ignore_errors=True)
    shutil.rmtree(tmp_dir, ignore_errors=True)
    if progress:
        progress(total, total, t("llama.cpp {tag} installato", tag=asset.tag))
    log.info("llama.cpp installato: %s", exe)
    return exe


def verify_download(path: Path, size: int, sha256: str = "") -> None:
    """Dimensione e impronta SHA-256 (se GitHub la fornisce) prima di estrarre: un archivio
    troncato o alterato viene cancellato invece di essere estratto."""
    actual = path.stat().st_size
    if size and actual != size:
        path.unlink(missing_ok=True)
        raise RuntimeInstallError(t("Download di {name} incompleto ({got} di {size} byte): riprova.",
                                    name=path.name, got=actual, size=size))
    if sha256:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            while chunk := fh.read(8 << 20):
                h.update(chunk)
        if h.hexdigest() != sha256.lower():
            path.unlink(missing_ok=True)
            raise RuntimeInstallError(t("Il file {name} scaricato è danneggiato (impronta SHA-256 diversa): riprova il download.",
                                        name=path.name))


def extract_archive(archive: Path, target: Path) -> None:
    """Estrae zip o tar.gz; gli errori dell'archivio diventano RuntimeInstallError.

    Per i tar si usa ``filter="data"`` (niente percorsi assoluti, link fuori cartella, file speciali):
    disponibile da Python 3.11.4, il minimo richiesto in pyproject.toml."""
    try:
        if archive.name.endswith(".zip"):
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(target)  # zipfile neutralizza già percorsi assoluti e «..»
        else:
            with tarfile.open(archive) as tf:
                tf.extractall(target, filter="data")
    except (zipfile.BadZipFile, tarfile.TarError, EOFError) as exc:
        archive.unlink(missing_ok=True)
        raise RuntimeInstallError(t("Archivio llama.cpp danneggiato ({name}): {exc}", name=archive.name, exc=exc)) from exc
    except OSError as exc:
        raise RuntimeInstallError(t("Estrazione di llama.cpp non riuscita: {exc}", exc=exc)) from exc


# --------------------------------------------------------- aggiornamenti
@dataclass(slots=True)
class EngineUpdate:
    """Esito del controllo di un motore. ``installed``/``latest`` sono testi da mostrare (es.
    «b6000 (cuda)», «0.12.3»); vuoto = non rilevato. ``url`` è la pagina delle release."""

    kind: str  # "llama.cpp" | "ollama"
    installed: str
    latest: str
    available: bool
    message: str = ""
    url: str = ""


def update_due(last: float, now: float | None = None, interval: float = CHECK_INTERVAL) -> bool:
    """True se è passato abbastanza dall'ultimo controllo (24 h; vero anche se ``last`` è 0 o nel futuro)."""
    now = time.time() if now is None else now
    return last <= 0 or now - last >= interval or now < last


def _build_number(tag: str) -> int | None:
    m = re.search(r"\d+", tag or "")
    return int(m.group(0)) if m else None


def _split_installed(text: str) -> tuple[str, str]:
    """«b6000 (cuda)» → («b6000», «cuda»)."""
    m = re.match(r"^\s*(\S+)\s*(?:\((\w+)\))?", text or "")
    return (m.group(1), m.group(2) or "") if m else ("", "")


def check_runtime_update(hw: HardwareInfo, prefer: str = "auto") -> EngineUpdate:
    """Confronta la build di llama.cpp installata da ShioriShift con l'ultima adatta all'hardware.

    Si cerca l'ultima build dello STESSO backend di quella installata (es. resta su Vulkan anche se ora
    sarebbe adatta CUDA: il cambio di backend resta una scelta dell'utente in «Installa llama.cpp»).
    Se llama.cpp non è stato installato da ShioriShift (nessun file VERSION: percorso personalizzato o
    llama-server nel PATH) la versione è sconosciuta e non si propone nulla, senza usare la rete.
    Per aggiornare: ``install_runtime`` (scarica la build nuova e rimuove le vecchie); il motore integrato
    va fermato prima. Solleva ``RuntimeInstallError`` se GitHub non risponde (rete, limite di richieste)."""
    text = installed_tag()
    if not text:
        msg = (t("llama.cpp non è stato installato da ShioriShift: versione sconosciuta.")
               if installed_server() else t("llama.cpp non è installato."))
        return EngineUpdate("llama.cpp", "", "", False, msg, LLAMACPP_RELEASES_URL)
    tag, backend = _split_installed(text)
    asset = choose_asset(hw, backend if backend in ("cuda", "vulkan", "cpu", "metal") and prefer == "auto" else prefer)
    latest = f"{asset.tag} ({asset.backend})"
    have, new = _build_number(tag), _build_number(asset.tag)
    available = new > have if (have is not None and new is not None) else asset.tag != tag
    msg = (t("È disponibile llama.cpp {latest} (installata: {installed}).", latest=latest, installed=text) if available
           else t("llama.cpp è aggiornato ({installed}).", installed=text))
    return EngineUpdate("llama.cpp", text, latest, available, msg, LLAMACPP_RELEASES_URL)


def check_ollama_update(url: str, session: requests.Session | None = None, timeout: float = 10.0) -> EngineUpdate:
    """Versione di Ollama in esecuzione (``/api/version``) contro l'ultima release GitHub ``ollama/ollama``.

    Ollama non si aggiorna da ShioriShift: si segnala soltanto (``EngineUpdate.url`` = pagina download).
    Ollama spento → ``installed=""``, ``available=False`` senza usare la rete. Solleva
    ``RuntimeInstallError`` se GitHub non risponde."""
    http = session or requests.Session()
    installed = ollama_version(url, http)
    if not installed:
        return EngineUpdate("ollama", "", "", False, t("Ollama non raggiungibile su {url}.", url=url), OLLAMA_RELEASES_URL)
    try:
        resp = http.get(OLLAMA_LATEST_API, headers=_github_headers(), timeout=timeout)
    except requests.RequestException as exc:
        raise RuntimeInstallError(t("GitHub non raggiungibile: {error}", error=exc)) from exc
    _check_rate_limit(resp)
    if resp.status_code != 200:
        raise RuntimeInstallError(t("Risposta inattesa da GitHub (HTTP {code}).", code=resp.status_code))
    try:
        tag = str(resp.json().get("tag_name") or "")
    except (ValueError, AttributeError) as exc:
        raise RuntimeInstallError(t("Risposta di GitHub non valida.")) from exc
    parsed = parse_version(tag)
    if parsed is None:
        raise RuntimeInstallError(t("Risposta di GitHub non valida."))
    latest = str(parsed)
    available = is_newer(latest, installed)
    msg = (t("È disponibile Ollama {latest} (in uso: {installed}).", latest=latest, installed=installed) if available
           else t("Ollama è aggiornato ({installed}).", installed=installed))
    return EngineUpdate("ollama", installed, latest, available, msg, OLLAMA_RELEASES_URL)


def ensure_executable_env() -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault("LLAMA_ARG_NO_WEBUI", "1")
    return env
