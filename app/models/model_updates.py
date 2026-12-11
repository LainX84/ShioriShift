"""Aggiornamento dei modelli: registro dei download e confronto con Hugging Face (e con il registro Ollama).

Il registro ``<cartella modelli>/.shiorishift_models.json`` viene scritto da ``HuggingFaceHub.download``
a fine download (repo, file remoto, SHA-256, dimensione, revisione, data). I modelli scaricati prima che
il registro esistesse funzionano comunque: il repository si deduce dal nome della cartella
(``owner__nome`` → ``owner/nome``) e, senza impronta locale, il confronto è sulla dimensione del file.

Nessuna funzione qui scrive in un file GGUF esistente se non tramite ``update_model``, che scarica in
``.part`` e sostituisce il vecchio file solo a verifica riuscita.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import re
import shutil
import threading
from typing import Any

import requests

from app.i18n import t
from app.models.hub import _SPLIT_RE, HubError, HuggingFaceHub, LocalModel, RemoteFile, file_sha256, safe_remote_name
from app.paths import atomic_write_text
from app.updates import USER_AGENT

log = logging.getLogger(__name__)

REGISTRY_NAME = ".shiorishift_models.json"
OLLAMA_REGISTRY = "https://registry.ollama.ai"

UP_TO_DATE = "up_to_date"
UPDATE_AVAILABLE = "update_available"
UNKNOWN = "unknown"
NOT_FROM_HF = "not_from_hf"
STATUSES = (UP_TO_DATE, UPDATE_AVAILABLE, UNKNOWN, NOT_FROM_HF)

_LOCK = threading.RLock()  # il registro si legge e si scrive da thread diversi (download, controllo)


@dataclass(slots=True)
class ModelUpdate:
    """Esito del controllo di un modello.

    ``status``: ``up_to_date`` | ``update_available`` | ``unknown`` | ``not_from_hf``
    (per Ollama ``not_from_hf`` significa «non proviene dal registro ufficiale»).
    ``path`` è il primo file del modello (per Ollama: ``Path(<nome del modello>)``)."""

    path: Path
    repo: str
    status: str
    local_sha256: str = ""
    remote_sha256: str = ""
    remote_size: int = 0
    message: str = ""
    local_size: int = 0
    #: file remoti che compongono il modello (più di uno se diviso in parti); usati da ``update_model``
    remote_files: list[RemoteFile] = field(default_factory=list)


# ---------------------------------------------------------------- registro
def registry_path(models_dir: Path) -> Path:
    return Path(models_dir) / REGISTRY_NAME


def load_registry(models_dir: Path) -> dict[str, dict[str, Any]]:
    """Voci del registro per percorso relativo (``cartella/file.gguf``). File assente o corrotto → {}."""
    try:
        data = json.loads(registry_path(models_dir).read_text(encoding="utf-8"))
        files = data.get("files") if isinstance(data, dict) else None
        if isinstance(files, dict):
            return {str(k): v for k, v in files.items() if isinstance(v, dict)}
    except (OSError, ValueError):
        pass
    return {}


def _save_registry(models_dir: Path, files: dict[str, dict[str, Any]]) -> None:
    payload = {"version": 1, "files": files}
    atomic_write_text(registry_path(models_dir), json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True))


def _key(models_dir: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(Path(models_dir).resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _entry(repo: str, remote_path: str, sha256: str, path: Path, revision: str) -> dict[str, Any]:
    st = path.stat()
    return {
        "repo": repo,
        "file": remote_path,
        "sha256": sha256.lower(),
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "revision": revision,
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def record_download(models_dir: Path, repo: str, remote: RemoteFile, dest: Path, revision: str = "") -> None:
    """Registra un file appena scaricato (chiamata da ``HuggingFaceHub.download``)."""
    with _LOCK:
        files = load_registry(models_dir)
        files[_key(models_dir, dest)] = _entry(repo, remote.path, remote.sha256, dest, revision)
        _save_registry(models_dir, files)


def _trusted_sha(entry: dict[str, Any] | None, path: Path) -> str:
    """SHA-256 del registro, valido solo se dimensione e mtime del file non sono cambiati."""
    if not entry or not entry.get("sha256"):
        return ""
    try:
        st = path.stat()
    except OSError:
        return ""
    if entry.get("size") == st.st_size and entry.get("mtime_ns") == st.st_mtime_ns:
        return str(entry["sha256"]).lower()
    return ""


def _store_local_sha(models_dir: Path, path: Path, repo: str, remote_path: str, sha256: str) -> None:
    with _LOCK:
        files = load_registry(models_dir)
        key = _key(models_dir, path)
        old = files.get(key) or {}
        entry = _entry(repo, remote_path, sha256, path, str(old.get("revision", "")))
        if old.get("date") and old.get("sha256") == sha256:
            entry["date"] = old["date"]
        files[key] = entry
        _save_registry(models_dir, files)


# ------------------------------------------------------------------- utilità
def valid_repo(repo: str) -> bool:
    """«owner/nome» con caratteri ordinari: niente ``\\``, ``:``, ``..`` né segmenti vuoti."""
    parts = repo.split("/")
    return len(parts) == 2 and all(p and p not in (".", "..") and re.fullmatch(r"[\w.-]+", p) for p in parts)


def repo_from_folder(path: Path, models_dir: Path) -> str:
    """«unsloth__gemma-GGUF» → «unsloth/gemma-GGUF»; stringa vuota se la cartella non ha quel formato."""
    folder = path.parent
    try:
        if folder.resolve() == Path(models_dir).resolve():
            return ""
    except OSError:
        return ""
    owner, sep, name = folder.name.partition("__")
    if not sep or not owner or not name or " " in folder.name:
        return ""
    repo = f"{owner}/{name}"
    return repo if valid_repo(repo) else ""


def _local_parts(model: LocalModel) -> list[Path]:
    m = _SPLIT_RE.search(model.path.name)
    if not m:
        return [model.path]
    return sorted(model.path.parent.glob(_SPLIT_RE.sub("", model.path.name) + "-*-of-*.gguf")) or [model.path]


def _pick_variant(groups: dict[str, list[RemoteFile]], name: str, local_size: int) -> list[RemoteFile] | None:
    keys = [k for k in groups if k.split("/")[-1] == name]
    if not keys:
        return None
    keys.sort(key=lambda k: abs(sum(f.size for f in groups[k]) - local_size))
    return groups[keys[0]]


def _compare_part(
    models_dir: Path,
    repo: str,
    entry: dict[str, Any] | None,
    local: Path,
    remote: RemoteFile,
    verify_hash: bool,
    cancel: threading.Event | None,
) -> tuple[str, str]:
    """(esito, sha locale): esito ∈ same | same_size | different | unknown."""
    try:
        size = local.stat().st_size
    except OSError:
        return "different", ""
    if remote.size and size != remote.size:
        return "different", ""
    sha = _trusted_sha(entry, local)
    if not sha and verify_hash and remote.sha256:
        sha = file_sha256(local, cancel)
        _store_local_sha(models_dir, local, repo, remote.path, sha)
    if sha and remote.sha256:
        return ("same" if sha == remote.sha256 else "different"), sha
    if remote.size:
        return "same_size", sha
    return "unknown", sha


# ------------------------------------------------------------ controllo HF
def check_model_updates(
    models: list[LocalModel],
    hub: HuggingFaceHub,
    models_dir: Path,
    verify_hash: bool = False,
    cancel: threading.Event | None = None,
) -> list[ModelUpdate]:
    """Confronta i modelli locali con Hugging Face. Una richiesta per repository, mai eccezioni per
    singolo modello (errori di rete → ``unknown``); solleva ``HubError`` solo se ``cancel`` è impostato.

    Per ogni modello: repo dal registro o dal nome della cartella (``owner__nome``). Con impronta locale
    nota (registro, ancora valido se dimensione e mtime del file non sono cambiati, oppure calcolata con
    ``verify_hash=True`` e poi salvata nel registro) si confronta lo SHA-256 con quello di Hugging Face;
    altrimenti si confronta la dimensione. ``verify_hash=True`` legge tutto il file (decine di secondi
    per un modello da 15 GB): da usare solo su richiesta e in un thread.
    Bloccante: da eseguire in un thread."""
    registry = load_registry(models_dir)
    listings: dict[str, tuple[dict[str, list[RemoteFile]] | None, str]] = {}
    results: list[ModelUpdate] = []
    for model in models:
        if cancel is not None and cancel.is_set():
            raise HubError(t("Controllo annullato"))
        parts = _local_parts(model)
        entry = registry.get(_key(models_dir, model.path))
        repo = str((entry or {}).get("repo") or "")
        if not valid_repo(repo):  # voce del registro manomessa: ripiega sul nome della cartella
            repo = repo_from_folder(model.path, models_dir)
        base = ModelUpdate(model.path, repo, UNKNOWN, local_size=model.size)
        if not repo:
            base.status = NOT_FROM_HF
            base.message = t("Il modello non proviene da Hugging Face (o non è in una cartella «autore__nome»): impossibile controllarlo.")
            results.append(base)
            continue
        if repo not in listings:
            try:
                listings[repo] = (hub.group_variants(hub.list_gguf(repo)), "")
            except HubError as exc:
                listings[repo] = (None, str(exc))
            except Exception as exc:  # noqa: BLE001 - un controllo non deve mai far cadere la GUI
                listings[repo] = (None, str(exc))
        groups, error = listings[repo]
        if groups is None:
            base.message = t("Impossibile controllare {repo}: {exc}", repo=repo, exc=error)
            results.append(base)
            continue
        remote = _pick_variant(groups, model.name, model.size)
        if remote is None:
            base.message = t("Il file non è più presente nel repository {repo}.", repo=repo)
            results.append(base)
            continue
        base.remote_files = remote
        base.remote_size = sum(f.size for f in remote)
        base.remote_sha256 = remote[0].sha256
        verdicts: list[str] = []
        local_shas: list[str] = []
        by_name = {p.name: p for p in parts}
        for rf in remote:
            local = by_name.get(rf.path.split("/")[-1])
            if local is None:  # parte mancante in locale
                verdicts.append("different")
                local_shas.append("")
                continue
            part_entry = registry.get(_key(models_dir, local))
            verdict, sha = _compare_part(models_dir, repo, part_entry, local, rf, verify_hash, cancel)
            verdicts.append(verdict)
            local_shas.append(sha)
        base.local_sha256 = local_shas[0] if local_shas else ""
        if "different" in verdicts:
            base.status = UPDATE_AVAILABLE
            base.message = t("È disponibile una versione diversa del modello (dimensione o impronta SHA-256 differenti).")
        elif all(v == "same" for v in verdicts):
            base.status = UP_TO_DATE
            base.message = t("Il modello è aggiornato.")
        elif "unknown" in verdicts:
            base.message = t("Impossibile confrontare: il repository non fornisce né dimensione né impronta.")
        else:
            base.status = UP_TO_DATE
            base.message = t("Stessa dimensione del file remoto (impronta non verificata).")
        results.append(base)
    return results


def update_model(
    update: ModelUpdate,
    hub: HuggingFaceHub,
    models_dir: Path,
    progress: Callable[[int, int, str], None] | None = None,
    cancel: threading.Event | None = None,
) -> Path:
    """Riscarica il modello (tutte le parti) nella stessa cartella e ne ritorna il percorso.

    Sicuro contro le interruzioni: ``HuggingFaceHub.download(overwrite=True)`` scarica e verifica TUTTE le
    parti in ``.part`` e solo alla fine le sostituisce; fino ad allora il modello sul disco è interamente il
    vecchio. Se la sostituzione fallisce a metà, i ``.part`` verificati restano e il tentativo successivo
    non riscarica nulla.

    REQUISITO PER CHI CHIAMA: non aggiornare un modello in uso. Il motore integrato (llama-server) tiene
    il file aperto/mappato: su Windows la sostituzione finale fallisce con ``HubError`` («file in uso»).
    Fermare ``BuiltinLlamaClient.stop()`` (e rilasciare il modello dalla GUI) PRIMA di chiamare questa
    funzione. Bloccante: da eseguire in un thread. Solleva ``HubError`` (annullamento incluso)."""
    if not update.repo:
        raise HubError(t("Il modello non proviene da Hugging Face: impossibile aggiornarlo."))
    files = update.remote_files or _remote_files_for(update, hub)
    for f in files:
        safe_remote_name(f.path)  # prima di qualsiasi accesso al disco
    target = update.path.parent
    _check_disk_space(target, files)
    return hub.download(update.repo, files, Path(models_dir), progress=progress, cancel=cancel,
                        overwrite=True, target_dir=target)


def _remote_files_for(update: ModelUpdate, hub: HuggingFaceHub) -> list[RemoteFile]:
    name = _SPLIT_RE.sub(".gguf", update.path.name)
    found = _pick_variant(hub.group_variants(hub.list_gguf(update.repo)), name, update.local_size)
    if not found:
        raise HubError(t("Il file non è più presente nel repository {repo}.", repo=update.repo))
    return found


def _check_disk_space(target: Path, files: list[RemoteFile], margin: int = 256 * 2**20) -> None:
    """Il vecchio file resta fino alla fine: serve spazio per il nuovo oltre a quello già occupato."""
    need = 0
    for f in files:
        part = target / (f.path.split("/")[-1] + ".part")
        have = part.stat().st_size if part.exists() else 0
        need += max(0, f.size - have)
    try:
        free = shutil.disk_usage(target if target.exists() else target.parent).free
    except OSError:
        return
    if need and free < need + margin:
        raise HubError(t("Spazio su disco insufficiente: servono circa {gb} GB liberi per scaricare la nuova versione.",
                         gb=f"{(need + margin) / 2**30:.1f}"))


# ------------------------------------------------------------------ Ollama
def _ollama_ref(model: str) -> tuple[str, str, str] | None:
    """«nome[:tag]» → (namespace, nome, tag) del registro ufficiale; None per host diversi (es. hf.co/...)."""
    name = (model or "").strip()
    if not name:
        return None
    tag = "latest"
    head, _, last = name.rpartition("/")
    if ":" in last:
        last, tag = last.split(":", 1)
    segments = [s for s in (head.split("/") if head else []) if s] + [last]
    if len(segments) == 1:
        return "library", segments[0], tag or "latest"
    if len(segments) == 2:
        return segments[0], segments[1], tag or "latest"
    return None  # host/namespace/nome: registro non ufficiale


def ollama_model_update(
    url: str,
    model: str,
    session: requests.Session | None = None,
    timeout: float = 10.0,
) -> ModelUpdate:
    """Confronta il digest locale di un modello Ollama (``/api/tags``) con quello del registro ufficiale
    (manifest su registry.ollama.ai). Non solleva eccezioni: gli errori diventano ``status="unknown"``.

    Il digest del registro è quello del manifest (intestazione ``Docker-Content-Digest``, o SHA-256 del
    corpo), che Ollama mostra come ID del modello. Aggiornare significa ``ollama pull <modello>``: da
    qui si segnala soltanto."""
    http = session or requests.Session()
    base = url.rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    result = ModelUpdate(Path(model), f"ollama/{model}", UNKNOWN)
    ref = _ollama_ref(model)
    if ref is None:
        result.status = NOT_FROM_HF
        result.message = t("Il modello Ollama non proviene dal registro ufficiale: impossibile controllarlo.")
        return result
    namespace, name, tag = ref
    wanted = {model, f"{model}:latest"} if ":" not in model.rsplit("/", 1)[-1] else {model}
    try:
        resp = http.get(f"{base}/api/tags", timeout=timeout)
        resp.raise_for_status()
        entries = resp.json().get("models", [])
    except (requests.RequestException, ValueError, AttributeError) as exc:
        result.message = t("{name} non raggiungibile su {url}: {exc}", name="Ollama", url=base, exc=exc)
        return result
    local = next((m for m in entries if isinstance(m, dict) and (m.get("name") in wanted or m.get("model") in wanted)), None)
    if local is None:
        result.message = t("Modello {model} non trovato in Ollama.", model=model)
        return result
    result.local_sha256 = str(local.get("digest") or "").removeprefix("sha256:").lower()
    result.local_size = int(local.get("size") or 0)
    headers = {
        "Accept": "application/vnd.docker.distribution.manifest.v2+json",
        "User-Agent": USER_AGENT,
    }
    try:
        resp = http.get(f"{OLLAMA_REGISTRY}/v2/{namespace}/{name}/manifests/{tag}", headers=headers, timeout=timeout)
    except requests.RequestException as exc:
        result.message = t("Impossibile controllare {repo}: {exc}", repo=f"{namespace}/{name}:{tag}", exc=exc)
        return result
    if resp.status_code == 404:
        result.status = NOT_FROM_HF
        result.message = t("Il modello Ollama non proviene dal registro ufficiale: impossibile controllarlo.")
        return result
    if resp.status_code != 200:
        result.message = t("Impossibile controllare {repo}: {exc}", repo=f"{namespace}/{name}:{tag}",
                           exc=f"HTTP {resp.status_code}")
        return result
    digest = str(resp.headers.get("Docker-Content-Digest") or "").removeprefix("sha256:").lower()
    if not digest:
        digest = hashlib.sha256(resp.content).hexdigest()
    try:
        manifest = resp.json()
        layers = [*manifest.get("layers", []), manifest.get("config") or {}]
        result.remote_size = sum(int(x.get("size") or 0) for x in layers if isinstance(x, dict))
    except (ValueError, AttributeError, TypeError):
        pass
    result.remote_sha256 = digest
    if result.local_sha256 and digest == result.local_sha256:
        result.status = UP_TO_DATE
        result.message = t("Il modello è aggiornato.")
    elif result.local_sha256:
        result.status = UPDATE_AVAILABLE
        result.message = t("Su Ollama è disponibile una versione più recente: esegui «ollama pull {model}».", model=model)
    else:
        result.message = t("Impossibile confrontare: il repository non fornisce né dimensione né impronta.")
    return result
