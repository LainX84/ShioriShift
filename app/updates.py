"""Verifica di nuove versioni tramite le Release GitHub del progetto.

Contatta solo ``api.github.com`` (nessun dato personale: solo l'User-Agent con la versione) e non scarica
né installa nulla: trova la release più recente, la confronta con ``__version__`` e indica il pacchetto
giusto per il sistema in uso. Il download resta all'utente, dal browser.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import platform
import re
import sys
import time

import requests

from app import __version__
from app.i18n import t
from app.paths import is_installed

log = logging.getLogger(__name__)

REPO = "LainX84/ShioriShift"
API_URL = f"https://api.github.com/repos/{REPO}/releases"
RELEASES_URL = f"https://github.com/{REPO}/releases"
USER_AGENT = f"ShioriShift/{__version__} (+https://github.com/{REPO})"
CHECK_INTERVAL = 24 * 3600  # controllo automatico al massimo una volta al giorno

_VERSION_RE = re.compile(r"^\s*v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z.\-]+))?(?:\+[0-9A-Za-z.\-]+)?\s*$")


class UpdateError(Exception):
    """Controllo non riuscito (rete, limite di richieste GitHub, risposta inattesa)."""


@dataclass(frozen=True, slots=True)
class Version:
    major: int
    minor: int
    patch: int
    pre: tuple[int | str, ...] = ()  # vuoto = versione stabile

    @property
    def prerelease(self) -> bool:
        return bool(self.pre)

    def _key(self) -> tuple:
        # SemVer: 1.1.0-beta < 1.1.0; identificatori numerici < alfanumerici
        pre = tuple((0, p, "") if isinstance(p, int) else (1, 0, p) for p in self.pre)
        return (self.major, self.minor, self.patch, 0 if self.pre else 1, pre)

    def __lt__(self, other: Version) -> bool:
        return self._key() < other._key()

    def __le__(self, other: Version) -> bool:
        return self._key() <= other._key()

    def __gt__(self, other: Version) -> bool:
        return self._key() > other._key()

    def __ge__(self, other: Version) -> bool:
        return self._key() >= other._key()

    def __str__(self) -> str:
        base = f"{self.major}.{self.minor}.{self.patch}"
        return base + ("-" + ".".join(str(p) for p in self.pre) if self.pre else "")


def parse_version(text: str) -> Version | None:
    """«v1.2.0», «1.2», «1.3.0-beta.2» → Version; None se il testo non è una versione."""
    m = _VERSION_RE.match(text or "")
    if not m:
        return None
    major, minor, patch, pre = m.groups()
    parts: tuple[int | str, ...] = ()
    if pre:
        parts = tuple(int(p) if p.isdigit() else p.lower() for p in pre.split(".") if p)
    return Version(int(major), int(minor or 0), int(patch or 0), parts)


def is_newer(candidate: str, current: str = __version__) -> bool:
    new, cur = parse_version(candidate), parse_version(current)
    return bool(new and cur and new > cur)


@dataclass(frozen=True, slots=True)
class ReleaseAsset:
    name: str
    url: str
    size: int


@dataclass(frozen=True, slots=True)
class UpdateInfo:
    version: str  # es. "1.1.0"
    tag: str  # es. "v1.1.0"
    title: str
    notes: str  # testo della release (Markdown)
    page_url: str  # pagina della release su GitHub
    published: str  # data ISO
    prerelease: bool
    asset: ReleaseAsset | None  # pacchetto per questo sistema, se presente


@dataclass(frozen=True, slots=True)
class CheckResult:
    current: str
    latest: UpdateInfo | None  # None = nessuna release pubblicata (o solo bozze)

    @property
    def update_available(self) -> bool:
        return self.latest is not None and is_newer(self.latest.version, self.current)


def platform_target(system: str | None = None, machine: str | None = None) -> str:
    """Nome del pacchetto usato dal workflow di build: windows-x64, linux-x64, macos-intel, macos-apple-silicon."""
    system = (system or sys.platform).lower()
    machine = (machine or platform.machine()).lower()
    if system.startswith("win"):
        return "windows-x64"
    if system == "darwin":
        return "macos-apple-silicon" if machine in ("arm64", "aarch64") else "macos-intel"
    return "linux-x64"


def pick_asset(assets: list[dict], target: str, installer: bool = False) -> ReleaseAsset | None:
    """Pacchetto per ``target``: con ``installer`` (versione installata su Windows) prima il setup ``…-setup.exe``,
    altrimenti (o se il setup manca) l'archivio portabile ``.zip`` / ``.tar.gz``."""
    def find(suffixes: tuple[str, ...]) -> ReleaseAsset | None:
        for a in assets or []:
            name = str(a.get("name", ""))
            if target in name and name.lower().endswith(suffixes):
                return ReleaseAsset(name, str(a.get("browser_download_url", "")), int(a.get("size", 0) or 0))
        return None

    if installer:
        found = find(("-setup.exe",))
        if found is not None:
            return found
    return find((".zip", ".tar.gz"))


def latest_release(releases: list[dict], include_prerelease: bool = False, target: str | None = None,
                   installer: bool | None = None) -> UpdateInfo | None:
    """La release con la versione più alta (bozze escluse; anteprime solo se richieste)."""
    best: tuple[Version, dict] | None = None
    for rel in releases or []:
        if not isinstance(rel, dict) or rel.get("draft"):
            continue
        ver = parse_version(str(rel.get("tag_name", "")))
        if ver is None:
            continue
        if (rel.get("prerelease") or ver.prerelease) and not include_prerelease:
            continue
        if best is None or ver > best[0]:
            best = (ver, rel)
    if best is None:
        return None
    ver, rel = best
    tag = str(rel.get("tag_name", ""))
    return UpdateInfo(
        version=str(ver),
        tag=tag,
        title=str(rel.get("name") or tag),
        notes=str(rel.get("body") or ""),
        page_url=str(rel.get("html_url") or f"{RELEASES_URL}/tag/{tag}"),
        published=str(rel.get("published_at") or ""),
        prerelease=bool(rel.get("prerelease") or ver.prerelease),
        asset=pick_asset(rel.get("assets") or [], target or platform_target(),
                         is_installed() if installer is None else installer),
    )


def check_for_updates(include_prerelease: bool = False, current: str = __version__,
                      session: requests.Session | None = None, timeout: float = 10.0) -> CheckResult:
    """Interroga GitHub e ritorna la release più recente. Solleva UpdateError se il controllo non riesce."""
    http = session or requests.Session()
    headers = {"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT, "X-GitHub-Api-Version": "2022-11-28"}
    try:
        resp = http.get(API_URL, params={"per_page": 20}, headers=headers, timeout=timeout)
    except requests.RequestException as exc:
        raise UpdateError(t("GitHub non raggiungibile: {error}", error=exc)) from exc
    if resp.status_code == 404:
        return CheckResult(current, None)
    if resp.status_code in (403, 429):
        raise UpdateError(t("Limite di richieste a GitHub raggiunto: riprova più tardi."))
    if resp.status_code != 200:
        raise UpdateError(t("Risposta inattesa da GitHub (HTTP {code}).", code=resp.status_code))
    try:
        data = resp.json()
    except ValueError as exc:
        raise UpdateError(t("Risposta di GitHub non valida.")) from exc
    if not isinstance(data, list):
        raise UpdateError(t("Risposta di GitHub non valida."))
    result = CheckResult(current, latest_release(data, include_prerelease))
    if result.latest:
        log.info("Aggiornamenti: versione attuale %s, ultima su GitHub %s", current, result.latest.version)
    return result


def check_due(last_check: float, now: float | None = None, interval: float = CHECK_INTERVAL) -> bool:
    """True se è passato abbastanza tempo dall'ultimo controllo automatico (o l'orologio è tornato indietro)."""
    now = time.time() if now is None else now
    return last_check <= 0 or now - last_check >= interval or now < last_check


def running_from_source() -> bool:
    """Avviato da sorgente (ShioriShift.pyw / python -m) e non dall'eseguibile PyInstaller."""
    return not getattr(sys, "frozen", False)
