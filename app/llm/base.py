from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
import re
import threading


class LLMError(Exception):
    """Errore generico del provider (messaggio già leggibile per l'utente)."""


class LLMConnectionError(LLMError):
    pass


class LLMContextError(LLMError):
    """Il prompt non entra nel contesto del modello."""


class LLMCancelled(LLMError):
    pass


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


class LLMClient(ABC):
    """Interfaccia comune a tutti i provider."""

    name: str = "LLM"
    #: dimensione contesto nota (token); 0 = sconosciuta
    context_size: int = 0

    def start(self, status: Callable[[str], None] | None = None) -> None:
        """Prepara il provider (avvio server, caricamento modello). Default: nulla."""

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
