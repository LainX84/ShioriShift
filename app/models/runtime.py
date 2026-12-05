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
import zipfile
import tarfile

import requests

from app.i18n import t
from app.models.hardware import HardwareInfo
from app.paths import runtime_dir

log = logging.getLogger(__name__)

RELEASES_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=15"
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


def choose_asset(hw: HardwareInfo, prefer: str = "auto") -> RuntimeAsset:
    try:
        resp = requests.get(RELEASES_API, timeout=20, headers={"Accept": "application/vnd.github+json"})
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


def ensure_executable_env() -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault("LLAMA_ARG_NO_WEBUI", "1")
    return env
