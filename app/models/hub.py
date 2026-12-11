"""Ricerca e download di modelli GGUF da Hugging Face (con ripresa dei download interrotti)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import json
import logging
from pathlib import Path
import re
import threading
import time
from urllib.parse import quote

import requests

from app.i18n import t

log = logging.getLogger(__name__)

DEFAULT_ENDPOINT = "https://huggingface.co"
_SPLIT_RE = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)

ProgressCallback = Callable[[int, int, str], None]  # (scaricati, totali, messaggio)


class HubError(Exception):
    pass


def safe_remote_name(path: str) -> str:
    """Nome locale (ultimo segmento) di un file remoto; HubError se il percorso è sospetto.

    Rifiuta nomi vuoti e percorsi con ``\\``, ``:`` o segmenti ``..``/``.``: scriverebbero fuori dalla
    cartella del modello (o su un flusso/unità di Windows)."""
    parts = path.split("/")
    name = parts[-1]
    if not name or "\\" in path or ":" in path or "\x00" in path or any(p in ("..", ".") for p in parts):
        raise HubError(t("Nome di file remoto non valido: {name}", name=repr(path)))
    return name


@dataclass(slots=True)
class RemoteFile:
    path: str
    size: int
    sha256: str = ""  # lfs.oid dall'API (quando disponibile): verifica dell'integrità a fine download


@dataclass(slots=True)
class RepoSearchResult:
    repo: str
    downloads: int
    likes: int
    updated: str


class HuggingFaceHub:
    def __init__(self, endpoint: str = DEFAULT_ENDPOINT, token: str = "") -> None:
        self.endpoint = (endpoint or DEFAULT_ENDPOINT).rstrip("/")
        self.token = token
        self._session = requests.Session()
        self._session.headers["User-Agent"] = "ShioriShift/1.0"

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    # ----------------------------------------------------------------- query
    def search(self, query: str, limit: int = 40) -> list[RepoSearchResult]:
        params = {"search": query, "filter": "gguf", "sort": "downloads", "direction": "-1", "limit": str(limit)}
        try:
            resp = self._session.get(f"{self.endpoint}/api/models", params=params, headers=self._headers(), timeout=20)
            resp.raise_for_status()
        except requests.RequestException as exc:
            raise HubError(t("Ricerca su Hugging Face non riuscita: {exc}", exc=exc)) from exc
        return [
            RepoSearchResult(repo=m["id"], downloads=int(m.get("downloads", 0)), likes=int(m.get("likes", 0)), updated=str(m.get("lastModified", ""))[:10])
            for m in resp.json()
        ]

    def list_gguf(self, repo: str) -> list[RemoteFile]:
        url = f"{self.endpoint}/api/models/{repo}/tree/main"
        files: list[RemoteFile] = []
        try:
            resp = self._session.get(url, params={"recursive": "true"}, headers=self._headers(), timeout=20)
            if resp.status_code == 404:
                raise HubError(t("Repository non trovato: {repo}", repo=repo))
            if resp.status_code in (401, 403):
                raise HubError(t("Accesso negato a {repo}: il modello potrebbe richiedere l'accettazione della licenza e un token HF.", repo=repo))
            resp.raise_for_status()
        except requests.RequestException as exc:
            raise HubError(t("Impossibile leggere {repo}: {exc}", repo=repo, exc=exc)) from exc
        for entry in resp.json():
            path = entry.get("path", "")
            if entry.get("type") == "file" and path.lower().endswith(".gguf"):
                try:
                    safe_remote_name(path)
                except HubError:
                    log.warning("File remoto ignorato (nome non valido): %r", path)
                    continue
                lfs = entry.get("lfs") or {}
                size = int(lfs.get("size") or entry.get("size") or 0)
                oid = str(lfs.get("oid") or lfs.get("sha256") or "").lower()
                files.append(RemoteFile(path, size, oid if re.fullmatch(r"[0-9a-f]{64}", oid) else ""))
        return files

    @staticmethod
    def group_variants(files: list[RemoteFile]) -> dict[str, list[RemoteFile]]:
        """Raggruppa i file divisi in parti (-00001-of-00003) in un'unica variante."""
        groups: dict[str, list[RemoteFile]] = {}
        for f in files:
            name = f.path.split("/")[-1]
            if "mmproj" in name.lower():
                continue  # proiettori per immagini: inutili per la traduzione
            key = _SPLIT_RE.sub(".gguf", f.path)
            groups.setdefault(key, []).append(f)
        for parts in groups.values():
            parts.sort(key=lambda x: x.path)
        return groups

    def pick_variant(self, repo: str, patterns: tuple[str, ...] | list[str]) -> tuple[str, list[RemoteFile]]:
        groups = self.group_variants(self.list_gguf(repo))
        if not groups:
            raise HubError(t("Nessun file GGUF in {repo}", repo=repo))
        for pattern in patterns:
            pat = pattern.lower()
            matches = [k for k in groups if pat in k.split("/")[-1].lower()]
            if matches:
                # preferisci il match più "stretto" (es. Q4_K_M rispetto a UD-Q4_K_M se il pattern è Q4_K_M)
                matches.sort(key=lambda k: (len(k.split("/")[-1]), k))
                key = matches[0]
                return key, groups[key]
        key = min(groups, key=lambda k: abs(sum(f.size for f in groups[k]) - 8 * 2**30))
        return key, groups[key]

    # -------------------------------------------------------------- download
    def download(
        self,
        repo: str,
        files: list[RemoteFile],
        dest_dir: Path,
        progress: ProgressCallback | None = None,
        cancel: threading.Event | None = None,
        overwrite: bool = False,
        target_dir: Path | None = None,
    ) -> Path:
        """Scarica i file indicati in dest_dir/<repo>; ritorna il percorso del primo file.

        ``overwrite=True`` riscarica anche i file già presenti (aggiornamento di un modello): il nuovo
        file si scrive in ``<nome>.part`` e, solo dopo il controllo di dimensione e SHA-256, sostituisce
        il vecchio con ``replace``; fino a quel momento il vecchio file resta intatto e utilizzabile.
        Un'interruzione non lascia mai un GGUF a metà. ATTENZIONE: la sostituzione finale non è possibile
        (su Windows dà «file in uso») se llama-server ha il modello aperto: chi chiama deve fermare il
        motore integrato (``BuiltinLlamaClient.stop()``) prima di aggiornare il modello in uso. Se la
        sostituzione fallisce, il ``.part`` completo resta sul disco e un nuovo tentativo lo riusa.

        ``target_dir`` forza la cartella di destinazione (di default ``dest_dir/<owner>__<nome>``).
        A fine download di ogni file, il registro ``.shiorishift_models.json`` viene aggiornato."""
        target_dir = Path(target_dir) if target_dir is not None else Path(dest_dir) / repo.replace("/", "__")
        target_dir.mkdir(parents=True, exist_ok=True)
        total = sum(f.size for f in files) or 1
        done_before = 0
        first: Path | None = None
        dests = [target_dir / safe_remote_name(f.path) for f in files]  # prima di toccare il disco
        if overwrite:
            return self._download_atomic(repo, files, dests, dest_dir, total, progress, cancel)
        for f, dest in zip(files, dests):
            first = first or dest
            if dest.exists() and (f.size == 0 or dest.stat().st_size == f.size):
                done_before += dest.stat().st_size
                continue
            revision = self._download_file(repo, f, dest, total, done_before, progress, cancel)
            self._register(Path(dest_dir), repo, f, dest, revision)
            done_before += f.size
        if progress:
            progress(total, total, t("Download completato"))
        assert first is not None
        return first

    def _download_atomic(
        self,
        repo: str,
        files: list[RemoteFile],
        dests: list[Path],
        dest_dir: Path,
        total: int,
        progress: ProgressCallback | None,
        cancel: threading.Event | None,
    ) -> Path:
        """Aggiornamento: scarica e verifica TUTTE le parti in ``.part``, poi le sostituisce di seguito.

        Fino alla fine il modello sul disco è interamente quello vecchio. Se una sostituzione fallisce
        (file in uso) le parti non ancora sostituite restano come ``.part`` verificati: il tentativo
        successivo non riscarica nulla (né i ``.part`` completi, né le parti già sostituite)."""
        done_before = 0
        pending: list[tuple[RemoteFile, Path, str]] = []
        for f, dest in zip(files, dests):
            if self._already_updated(Path(dest_dir), f, dest):
                done_before += f.size
                continue
            revision = self._download_file(repo, f, dest, total, done_before, progress, cancel, commit=False)
            pending.append((f, dest, revision))
            done_before += f.size
        for f, dest, revision in pending:
            self._commit_part(dest)
            self._register(Path(dest_dir), repo, f, dest, revision)
        if progress:
            progress(total, total, t("Download completato"))
        return dests[0]

    @staticmethod
    def _already_updated(models_dir: Path, f: RemoteFile, dest: Path) -> bool:
        """Parte già sostituita da un tentativo precedente: il registro ha l'impronta remota e il file coincide."""
        if not f.sha256 or not dest.exists():
            return False
        part = dest.with_suffix(dest.suffix + ".part")
        if part.exists():
            return False
        try:
            from app.models.model_updates import _key, _trusted_sha, load_registry

            entry = load_registry(models_dir).get(_key(models_dir, dest))
            return _trusted_sha(entry, dest) == f.sha256
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _verified_path(part: Path) -> Path:
        return part.with_name(part.name + ".verified")

    def _reuse_part(self, f: RemoteFile, part: Path) -> str | None:
        """Revisione registrata se esiste un ``.part`` completo già verificato per ``f``; altrimenti None."""
        mark = self._verified_path(part)
        try:
            data = json.loads(mark.read_text(encoding="utf-8"))
            if (part.exists() and f.size and part.stat().st_size == f.size == data.get("size")
                    and data.get("sha256", "") == f.sha256):
                return str(data.get("revision", ""))
        except (OSError, ValueError, AttributeError):
            pass
        return None

    @staticmethod
    def _commit_part(dest: Path) -> None:
        part = dest.with_suffix(dest.suffix + ".part")
        try:
            part.replace(dest)
        except OSError as exc:
            # su Windows: il vecchio file è aperto da llama-server (o da un antivirus). Il .part è completo
            # e verificato: resta dov'è, così il tentativo successivo salta il download.
            raise HubError(t("Impossibile sostituire {name}: il file è in uso (ferma il motore integrato e riprova).",
                             name=dest.name)) from exc
        part.with_name(part.name + ".etag").unlink(missing_ok=True)
        part.with_name(part.name + ".verified").unlink(missing_ok=True)

    def _download_file(
        self,
        repo: str,
        f: RemoteFile,
        dest: Path,
        total: int,
        offset: int,
        progress: ProgressCallback | None,
        cancel: threading.Event | None,
        commit: bool = True,
    ) -> str:
        """Scarica ``f`` in ``dest``; ritorna la revisione (commit) del repository se il server la indica.

        Con ``commit=False`` si ferma al ``.part`` verificato (marcato in ``.verified``) senza sostituire ``dest``;
        un ``.part`` già completo e verificato non viene riscaricato."""
        url = f"{self.endpoint}/{repo}/resolve/main/{quote(f.path)}?download=true"
        revision = ""
        part = dest.with_suffix(dest.suffix + ".part")
        if not commit:
            reused = self._reuse_part(f, part)
            if reused is not None:
                return reused
            self._verified_path(part).unlink(missing_ok=True)
        # ETag del file remoto con cui è iniziato il .part: con If-Range il server riprende solo se
        # il file non è cambiato, altrimenti rimanda il file intero (e il .part si riscrive da capo).
        etag_file = part.with_name(part.name + ".etag")
        attempts = 0
        restarts = 0
        from_zero = 0  # ripartenze da capo perché il server ha ignorato Range/If-Range
        while True:
            have = part.stat().st_size if part.exists() else 0
            if have and f.size and have > f.size:
                log.warning("%s più grande del file remoto (%s > %s): riparto da zero", part.name, have, f.size)
                self._discard(part, etag_file)
                have = 0
            headers = self._headers()
            if have:
                headers["Range"] = f"bytes={have}-"
                etag = etag_file.read_text(encoding="utf-8").strip() if etag_file.exists() else ""
                if etag:
                    headers["If-Range"] = etag
            got = 0
            try:
                with self._session.get(url, headers=headers, stream=True, timeout=(20, 60), allow_redirects=True) as resp:
                    if resp.status_code == 416:
                        remote = self._range_total(resp.headers.get("Content-Range", ""))
                        if have and (have == f.size or (not f.size and remote == have)):
                            break  # già completo
                        # .part non coerente con il file remoto (cambiato o scritto due volte): da capo
                        restarts += 1
                        if restarts > 2:
                            raise HubError(t("Dimensione inattesa per {name}: file incompleto, riprova il download.", name=dest.name))
                        self._discard(part, etag_file)
                        continue
                    if resp.status_code in (401, 403):
                        raise HubError(t("Download negato: accetta la licenza del modello su huggingface.co e imposta un token HF."))
                    resp.raise_for_status()
                    revision = resp.headers.get("X-Repo-Commit", "") or revision
                    if have and resp.status_code != 206:
                        have = 0  # il server non supporta la ripresa o il file è cambiato
                        from_zero += 1
                        if from_zero > 5:  # connessione che cade sempre e nessuna ripresa: non finirebbe mai
                            raise HubError(t("Il server non permette di riprendere il download di {name}: riprova più tardi.",
                                             name=dest.name))
                    if not have:
                        etag = resp.headers.get("ETag", "")
                        if etag and not etag.startswith("W/"):
                            etag_file.write_text(etag, encoding="utf-8")
                        else:
                            etag_file.unlink(missing_ok=True)
                    mode = "ab" if have else "wb"
                    last_emit = 0.0
                    started = time.monotonic()
                    with open(part, mode) as fh:
                        for chunk in resp.iter_content(chunk_size=1 << 20):
                            if cancel is not None and cancel.is_set():
                                raise HubError(t("Download annullato"))
                            if not chunk:
                                continue
                            fh.write(chunk)
                            got += len(chunk)
                            now = time.monotonic()
                            if progress and now - last_emit > 0.3:
                                speed = got / max(0.001, now - started)
                                progress(offset + have + got, total, f"{dest.name} · {speed / 2**20:.1f} MB/s")
                                last_emit = now
                break
            except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as exc:
                # il contatore riparte quando il download avanza: solo le interruzioni a vuoto lo esauriscono
                attempts = 1 if got > 0 else attempts + 1
                if attempts > 8:
                    raise HubError(t("Download interrotto troppe volte: {exc}", exc=exc)) from exc
                log.warning("Download interrotto (%s), ripresa tra 3s...", exc)
                if cancel is not None:
                    if cancel.wait(3):
                        raise HubError(t("Download annullato")) from exc
                else:
                    time.sleep(3)
            except requests.HTTPError as exc:
                raise HubError(t("Errore download {path}: {exc}", path=f.path, exc=exc)) from exc
        size = part.stat().st_size
        if f.size and size != f.size:
            if size > f.size:
                self._discard(part, etag_file)
            raise HubError(t("Dimensione inattesa per {name}: file incompleto, riprova il download.", name=dest.name))
        if f.sha256:
            if progress:
                progress(offset + size, total, t("Verifica dell'integrità di {name}…", name=dest.name))
            digest = file_sha256(part, cancel)
            if digest != f.sha256:
                self._discard(part, etag_file)
                raise HubError(t("Il file {name} scaricato è danneggiato (impronta SHA-256 diversa): riprova il download.",
                                 name=dest.name))
        if not commit:
            self._verified_path(part).write_text(
                json.dumps({"size": size, "sha256": f.sha256, "revision": revision}), encoding="utf-8")
            return revision
        self._commit_part(dest)
        return revision

    def _register(self, models_dir: Path, repo: str, f: RemoteFile, dest: Path, revision: str) -> None:
        """Annota il file scaricato nel registro dei modelli (mai un errore fatale per il download)."""
        try:
            from app.models.model_updates import record_download

            record_download(models_dir, repo, f, dest, revision)
        except Exception:  # noqa: BLE001
            log.warning("Registro dei modelli non aggiornato per %s", dest.name, exc_info=True)

    @staticmethod
    def _discard(part: Path, etag_file: Path) -> None:
        part.unlink(missing_ok=True)
        etag_file.unlink(missing_ok=True)

    @staticmethod
    def _range_total(content_range: str) -> int:
        """Dimensione totale da «bytes */1234» (risposta 416); 0 se assente."""
        m = re.search(r"/(\d+)\s*$", content_range or "")
        return int(m.group(1)) if m else 0


def file_sha256(path: Path, cancel: threading.Event | None = None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(8 << 20):
            if cancel is not None and cancel.is_set():
                raise HubError(t("Download annullato"))
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------ local models
@dataclass(slots=True)
class LocalModel:
    path: Path
    name: str
    size: int
    parts: int


def scan_local_models(models_dir: Path) -> list[LocalModel]:
    out: list[LocalModel] = []
    if not models_dir.exists():
        return out
    for path in sorted(models_dir.rglob("*.gguf")):
        name = path.name
        if "mmproj" in name.lower():
            continue
        m = _SPLIT_RE.search(name)
        if m and m.group(1) != "00001":
            continue
        parts = [path]
        if m:
            parts = sorted(path.parent.glob(_SPLIT_RE.sub("", name) + "-*-of-*.gguf"))
        size = sum(p.stat().st_size for p in parts if p.exists())
        out.append(LocalModel(path=path, name=_SPLIT_RE.sub(".gguf", name), size=size, parts=len(parts)))
    return out


def relocate_model(saved: str, models_dir: Path) -> Path | None:
    """Ritrova un modello salvato con un percorso assoluto non più valido.

    Succede se la cartella del programma viene rinominata o spostata (es. «LocalBook Translator» →
    «ShioriShift»): si cerca lo stesso file nella cartella modelli attuale, preferendo quello che sta
    nella sottocartella con lo stesso nome (es. ``unsloth__gemma-…-GGUF``).
    """
    if not saved:
        return None
    if Path(saved).exists():
        return Path(saved)
    parts = [p for p in re.split(r"[\\/]", saved) if p]  # indipendente dal sistema operativo
    name, parent = parts[-1], (parts[-2] if len(parts) > 1 else "")
    if not models_dir.exists():
        return None
    candidates = sorted(p for p in models_dir.rglob("*.gguf") if p.name == name and p.is_file())
    if not candidates:
        return None
    same_parent = [p for p in candidates if p.parent.name == parent]
    return (same_parent or candidates)[0]


def import_model(src: Path, dest_dir: Path, move: bool = False, progress: Callable[[int, int], None] | None = None) -> Path:
    """Copia (o sposta) un GGUF nella cartella LLM, incluse le eventuali altre parti di un file diviso."""

    m = _SPLIT_RE.search(src.name)
    parts = sorted(src.parent.glob(_SPLIT_RE.sub("", src.name) + "-*-of-*.gguf")) if m else [src]
    dest_dir.mkdir(parents=True, exist_ok=True)
    total = sum(p.stat().st_size for p in parts) or 1
    done = 0
    first: Path | None = None
    for part in parts:
        dest = dest_dir / part.name
        first = first or dest
        if dest.resolve() == part.resolve():
            continue
        if move:
            try:
                part.replace(dest)  # stesso disco: istantaneo
                done += dest.stat().st_size
                if progress:
                    progress(done, total)
                continue
            except OSError:
                pass
        with open(part, "rb") as fin, open(dest.with_suffix(".gguf.part"), "wb") as fout:
            while chunk := fin.read(8 << 20):
                fout.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        dest.with_suffix(".gguf.part").replace(dest)
        if move:
            part.unlink(missing_ok=True)
    assert first is not None
    return dest_dir / src.name
