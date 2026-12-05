from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import logging
import random
import re
import threading
import time

log = logging.getLogger(__name__)


class LLMError(Exception):
    """Errore generico del provider (messaggio già leggibile per l'utente)."""


class LLMConnectionError(LLMError):
    """Errore temporaneo (rete, 5xx, 429, stream interrotto): ha senso riprovare.

    ``retry_after``: secondi suggeriti dal server (intestazione Retry-After), se presenti."""

    def __init__(self, message: str = "", retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class LLMContextError(LLMError):
    """Il prompt non entra nel contesto del modello."""


class LLMCancelled(LLMError):
    pass


class LLMFatalError(LLMError):
    """Errore che nessun nuovo tentativo può risolvere (modello o endpoint inesistente...):
    il libro va fermato con un messaggio chiaro invece di riempirlo di ripieghi."""


class LLMAuthError(LLMFatalError):
    """Chiave API non valida o accesso negato (HTTP 401/403)."""


class LLMTruncated(LLMError):
    """La risposta si è fermata per il limite di token (finish_reason=length, done_reason=length,
    stop_reason=max_tokens): ``partial`` contiene il testo ricevuto, l'ultimo pezzo è incompleto."""

    def __init__(self, message: str, partial: str = "") -> None:
        super().__init__(message)
        self.partial = partial


@dataclass(slots=True)
class GenParams:
    temperature: float = 0.3
    top_p: float = 0.9
    repeat_penalty: float = 1.05
    max_tokens: int = 2048
    stop: list[str] = field(default_factory=list)


Message = dict[str, str]
TokenCallback = Callable[[str], None]

_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL | re.IGNORECASE)
_THINK_OPEN_RE = re.compile(r"^.*?</think>\s*", re.DOTALL | re.IGNORECASE)


def clean_output(text: str) -> str:
    """Rimuove blocchi di "ragionamento" che alcuni modelli inseriscono nella risposta."""
    text = _THINK_RE.sub("", text)
    if "</think>" in text.lower():
        text = _THINK_OPEN_RE.sub("", text)
    for marker in ("<|channel|>final<|message|>", "<|start|>assistant<|channel|>final<|message|>"):
        if marker in text:
            text = text.split(marker, 1)[1]
    return text.replace("<|end|>", "").replace("<|return|>", "").strip()


# ---------------------------------------------------------------- retry comuni
#: tetto all'attesa chiesta dal server con Retry-After (oltre si riprova comunque)
MAX_RETRY_AFTER = 120.0


def parse_retry_after(value: str | None, now: float | None = None) -> float | None:
    """Intestazione Retry-After: secondi («30») oppure data HTTP («Wed, 21 Oct 2026 07:28:00 GMT»)."""
    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    current = datetime.now(timezone.utc).timestamp() if now is None else now
    return max(0.0, when.timestamp() - current)


def interruptible_wait(seconds: float, cancel: threading.Event | None) -> None:
    """Attende ``seconds`` secondi; si interrompe subito (LLMCancelled) se arriva l'annullamento."""
    if seconds <= 0:
        return
    if cancel is None:
        time.sleep(seconds)
        return
    if cancel.wait(seconds):
        raise LLMCancelled("Annullato")


def backoff_delay(attempt: int, base: float = 2.0, cap: float = 60.0, retry_after: float | None = None) -> float:
    """Attesa prima del tentativo ``attempt + 1``: esponenziale con jitter, oppure Retry-After (con tetto)."""
    if retry_after is not None:
        return min(MAX_RETRY_AFTER, retry_after) + random.uniform(0.0, 0.5)
    exp = min(cap, base * (2 ** attempt))
    return random.uniform(exp / 2, exp)


def with_retries(
    call: Callable[[TokenCallback | None], str],
    *,
    name: str,
    cancel: threading.Event | None = None,
    on_token: TokenCallback | None = None,
    attempts: int = 3,
    base_delay: float = 2.0,
) -> str:
    """Esegue ``call`` ritentando gli errori temporanei (LLMConnectionError).

    * backoff esponenziale con jitter, oppure l'attesa chiesta dal server (Retry-After, max 120 s);
    * attesa interrompibile con l'evento di annullamento, nessuna attesa dopo l'ultimo tentativo;
    * i token già passati a ``on_token`` da un tentativo interrotto non vengono riemessi."""
    emitted = 0  # pezzi già inoltrati a on_token (sul tentativo che è arrivato più avanti)
    last: LLMConnectionError | None = None
    for attempt in range(max(1, attempts)):
        seen = 0

        def forward(piece: str) -> None:
            nonlocal seen, emitted
            seen += 1
            if seen > emitted:
                emitted = seen
                if on_token is not None:
                    on_token(piece)

        try:
            return call(forward if on_token is not None else None)
        except LLMConnectionError as exc:
            last = exc
            if cancel is not None and cancel.is_set():
                raise LLMCancelled("Annullato") from exc
            if attempt >= attempts - 1:
                break
            wait = backoff_delay(attempt, base_delay, retry_after=exc.retry_after)
            log.warning("%s: errore temporaneo (%s), nuovo tentativo tra %.1fs", name, exc, wait)
            interruptible_wait(wait, cancel)
    assert last is not None
    raise last


class LLMClient(ABC):
    """Interfaccia comune a tutti i provider."""

    name: str = "LLM"
    #: dimensione contesto nota (token); 0 = sconosciuta
    context_size: int = 0

    def start(self, status: Callable[[str], None] | None = None, cancel: threading.Event | None = None) -> None:
        """Prepara il provider (avvio server, caricamento modello). Default: nulla.

        ``cancel``: se impostato durante il caricamento, si interrompe con LLMCancelled."""

    def stop(self) -> None:
        """Rilascia le risorse."""

    @abstractmethod
    def chat(
        self,
        messages: list[Message],
        params: GenParams,
        cancel: threading.Event | None = None,
        on_token: TokenCallback | None = None,
    ) -> str: ...

    def list_models(self) -> list[str]:
        return []

    def describe(self) -> str:
        return self.name
