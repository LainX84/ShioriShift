"""Stato della sessione di traduzione su disco (config/session.json).

Serve a riprendere dopo una chiusura imprevista, una sospensione per limite di tempo o uno spegnimento.
Il lavoro vero è nella memoria di traduzione: qui c'è solo ciò che la memoria non sa (quale libro, quale coda,
quanto tempo attivo è già passato). Lettura tollerante: un file mancante o corrotto non è mai un errore.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import logging
from pathlib import Path
import threading
import time

from app.paths import atomic_write_text, config_dir

log = logging.getLogger(__name__)

STATES = ("running", "paused", "suspended", "interrupted", "done")
FORMAT_VERSION = 1


@dataclass(slots=True)
class SessionState:
    book: str = ""  # percorso dell'EPUB in lavorazione
    output: str = ""  # percorso del file di destinazione
    queue: list[str] = field(default_factory=list)  # libri ancora da tradurre dopo questo
    state: str = "running"  # running | paused | suspended | interrupted | done
    reason: str = ""  # perché sospeso/interrotto (testo libero o chiave, deciso dalla GUI)
    active_seconds: float = 0.0  # tempo attivo accumulato nella sessione (per il limite di tempo)
    updated: float = 0.0  # time.time() dell'ultimo salvataggio (impostato da SessionStore.save)
    model_id: str = ""
    target_language: str = ""


def _as_float(value: object) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
    return number if number == number and number not in (float("inf"), float("-inf")) else 0.0  # niente NaN/inf


class SessionStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else config_dir() / "session.json"
        self._lock = threading.Lock()

    def load(self) -> SessionState | None:
        """Stato salvato, oppure None (file assente, illeggibile o senza libro). Mai eccezioni.

        Uno stato «running» o «paused» trovato all'avvio non può essere vivo: il programma è stato chiuso
        senza salvare la fine, quindi lo si restituisce come «interrupted»."""
        with self._lock:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):  # include UnicodeDecodeError e JSON corrotto
                return None
        if not isinstance(raw, dict):
            return None
        book = raw.get("book")
        if not isinstance(book, str) or not book.strip():
            return None
        state = raw.get("state")
        if state not in STATES:
            return None
        if state in ("running", "paused"):
            state = "interrupted"
        queue = raw.get("queue")
        return SessionState(
            book=book,
            output=raw.get("output") if isinstance(raw.get("output"), str) else "",
            queue=[q for q in queue if isinstance(q, str) and q] if isinstance(queue, list) else [],
            state=state,
            reason=raw.get("reason") if isinstance(raw.get("reason"), str) else "",
            active_seconds=max(0.0, _as_float(raw.get("active_seconds"))),
            updated=_as_float(raw.get("updated")),
            model_id=raw.get("model_id") if isinstance(raw.get("model_id"), str) else "",
            target_language=raw.get("target_language") if isinstance(raw.get("target_language"), str) else "",
        )

    def save(self, state: SessionState) -> bool:
        """Scrive lo stato in modo atomico (aggiorna ``state.updated``). False se il disco non lo permette."""
        state.updated = time.time()
        data = {"version": FORMAT_VERSION, **asdict(state)}
        with self._lock:
            try:
                atomic_write_text(self.path, json.dumps(data, ensure_ascii=False, indent=2))
            except OSError as exc:
                log.warning("Sessione non salvata: %s", exc)
                return False
        return True

    def clear(self) -> None:
        with self._lock:
            try:
                self.path.unlink(missing_ok=True)
            except OSError as exc:
                log.warning("Sessione non eliminata: %s", exc)
