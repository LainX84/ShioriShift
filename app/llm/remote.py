"""Client HTTP: OpenAI-compatibile (LM Studio, llama-server, vLLM, cloud), Ollama nativo, Anthropic."""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

import requests

from app.i18n import t

from app.llm.base import (
    GenParams,
    LLMCancelled,
    LLMClient,
    LLMConnectionError,
    LLMContextError,
    LLMError,
    Message,
    TokenCallback,
    clean_output,
)

log = logging.getLogger(__name__)

_CONTEXT_HINTS = ("context", "n_ctx", "too long", "maximum context", "exceeds", "token limit", "prompt is too long")


def _error_text(resp: requests.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict):
            err = data.get("error", data)
            if isinstance(err, dict):
                return str(err.get("message") or err)
            return str(err)
    except ValueError:
        pass
    return resp.text[:500]


def _raise_for(resp: requests.Response, where: str) -> None:
    if resp.status_code < 400:
        return
    detail = _error_text(resp)
    msg = f"{where}: HTTP {resp.status_code} – {detail}"
    if resp.status_code in (400, 413, 422) and any(h in detail.lower() for h in _CONTEXT_HINTS):
        raise LLMContextError(msg)
    if resp.status_code in (401, 403):
        raise LLMError(t("{where}: chiave API non valida o accesso negato ({detail})", where=where, detail=detail))
    if resp.status_code == 404:
        raise LLMError(t("{where}: modello o endpoint non trovato ({detail})", where=where, detail=detail))
    raise LLMConnectionError(msg) if resp.status_code >= 500 or resp.status_code == 429 else LLMError(msg)


class OpenAICompatClient(LLMClient):
    """Qualsiasi server con API /v1/chat/completions."""

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "",
        name: str = "OpenAI-compatibile",
        timeout: float = 600.0,
        extra_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        send_repeat_penalty: bool = False,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.name = name
        self.timeout = timeout
        self.extra_body = extra_body or {}
        self.extra_headers = extra_headers or {}
        self.send_repeat_penalty = send_repeat_penalty
        self._session = requests.Session()

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", **self.extra_headers}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def list_models(self) -> list[str]:
        try:
            resp = self._session.get(f"{self.base_url}/models", headers=self._headers(), timeout=15)
            _raise_for(resp, self.name)
            data = resp.json().get("data", [])
            return sorted(str(m.get("id")) for m in data if m.get("id"))
        except requests.RequestException as exc:
            raise LLMConnectionError(t("{name} non raggiungibile su {url}: {exc}", name=self.name, url=self.base_url, exc=exc)) from exc

    def chat(
        self,
        messages: list[Message],
        params: GenParams,
        cancel: threading.Event | None = None,
        on_token: TokenCallback | None = None,
    ) -> str:
        body: dict[str, Any] = {
            "messages": messages,
            "temperature": params.temperature,
            "top_p": params.top_p,
            "max_tokens": params.max_tokens,
            "stream": True,
        }
        if self.model:
            body["model"] = self.model
        if params.stop:
            body["stop"] = params.stop
        if self.send_repeat_penalty:
            body["repeat_penalty"] = params.repeat_penalty
        body.update(self.extra_body)

        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                return self._stream(body, cancel, on_token)
            except LLMConnectionError as exc:
                last_exc = exc
                if cancel is not None and cancel.is_set():
                    raise LLMCancelled("Annullato") from exc
                wait = 2 * (attempt + 1)
                log.warning("%s: errore temporaneo (%s), nuovo tentativo tra %ss", self.name, exc, wait)
                time.sleep(wait)
        raise last_exc or LLMConnectionError("errore sconosciuto")

    def _stream(self, body: dict[str, Any], cancel: threading.Event | None, on_token: TokenCallback | None) -> str:
        url = f"{self.base_url}/chat/completions"
        try:
            resp = self._session.post(url, headers=self._headers(), json=body, stream=True, timeout=(15, self.timeout))
        except requests.RequestException as exc:
            raise LLMConnectionError(t("{name} non raggiungibile su {url}: {exc}", name=self.name, url=self.base_url, exc=exc)) from exc
        with resp:
            _raise_for(resp, self.name)
            ctype = resp.headers.get("Content-Type", "")
            if "text/event-stream" not in ctype and "stream" not in ctype:
                # alcuni server ignorano stream=true
                data = resp.json()
                return clean_output(self._content_from(data))
            # Gli stream SSE non dichiarano il charset: requests userebbe ISO-8859-1 e
            # rovinerebbe accenti e virgolette tipografiche (“ → â). Il protocollo è sempre UTF-8.
            resp.encoding = "utf-8"
            parts: list[str] = []
            finish = None
            try:
                for raw in resp.iter_lines(decode_unicode=True):
                    if cancel is not None and cancel.is_set():
                        raise LLMCancelled("Annullato")
                    if not raw or not raw.startswith("data:"):
                        continue
                    payload = raw[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    if "error" in chunk:
                        raise LLMError(f"{self.name}: {chunk['error']}")
                    for choice in chunk.get("choices", []):
                        delta = choice.get("delta") or {}
                        piece = delta.get("content") or ""
                        if piece:
                            parts.append(piece)
                            if on_token:
                                on_token(piece)
                        finish = choice.get("finish_reason") or finish
            except requests.RequestException as exc:
                raise LLMConnectionError(t("{name}: connessione interrotta ({exc})", name=self.name, exc=exc)) from exc
        text = clean_output("".join(parts))
        if finish == "length":
            log.warning("%s: risposta troncata (max_tokens raggiunto)", self.name)
        return text

    @staticmethod
    def _content_from(data: dict[str, Any]) -> str:
        try:
            return str(data["choices"][0]["message"].get("content") or "")
        except (KeyError, IndexError, TypeError):
            return ""


class OllamaClient(LLMClient):
    """API nativa di Ollama: permette di impostare num_ctx (l'endpoint /v1 non lo consente
    e Ollama tronca silenziosamente il prompt a 2048-4096 token: causa principale di
    traduzioni incomplete nella versione precedente)."""

    name = "Ollama"

    def __init__(self, base_url: str, model: str, context_size: int, timeout: float = 600.0) -> None:
        self.base_url = base_url.rstrip("/")
        if self.base_url.endswith("/v1"):
            self.base_url = self.base_url[:-3]
        self.model = model
        self.context_size = context_size
        self.timeout = timeout
        self._session = requests.Session()

    def list_models(self) -> list[str]:
        try:
            resp = self._session.get(f"{self.base_url}/api/tags", timeout=10)
            _raise_for(resp, "Ollama")
            return sorted(m["name"] for m in resp.json().get("models", []))
        except requests.RequestException as exc:
            raise LLMConnectionError(t("{name} non raggiungibile su {url}: {exc}", name="Ollama", url=self.base_url, exc=exc)) from exc

    def start(self, status=None) -> None:
        if not self.model:
            raise LLMError(t("Nessun modello Ollama selezionato."))

    def chat(self, messages, params, cancel=None, on_token=None) -> str:
        body = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "think": False,
            "keep_alive": "30m",
            "options": {
                "num_ctx": self.context_size,
                "temperature": params.temperature,
                "top_p": params.top_p,
                "repeat_penalty": params.repeat_penalty,
                "num_predict": params.max_tokens,
            },
        }
        if params.stop:
            body["options"]["stop"] = params.stop
        try:
            resp = self._session.post(f"{self.base_url}/api/chat", json=body, stream=True, timeout=(15, self.timeout))
        except requests.RequestException as exc:
            raise LLMConnectionError(t("{name} non raggiungibile su {url}: {exc}", name="Ollama", url=self.base_url, exc=exc)) from exc
        if resp.status_code == 400 and "think" in resp.text.lower():
            body.pop("think")  # modelli che non supportano il parametro
            resp = self._session.post(f"{self.base_url}/api/chat", json=body, stream=True, timeout=(15, self.timeout))
        parts: list[str] = []
        with resp:
            _raise_for(resp, "Ollama")
            resp.encoding = "utf-8"
            for raw in resp.iter_lines(decode_unicode=True):
                if cancel is not None and cancel.is_set():
                    raise LLMCancelled("Annullato")
                if not raw:
                    continue
                try:
                    chunk = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if chunk.get("error"):
                    raise LLMError(f"Ollama: {chunk['error']}")
                piece = (chunk.get("message") or {}).get("content") or ""
                if piece:
                    parts.append(piece)
                    if on_token:
                        on_token(piece)
                if chunk.get("done"):
                    break
        return clean_output("".join(parts))


class AnthropicClient(LLMClient):
    name = "Anthropic Claude"

    def __init__(self, api_key: str, model: str, base_url: str = "https://api.anthropic.com", timeout: float = 600.0) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        if self.base_url.endswith("/v1"):
            self.base_url = self.base_url[:-3]
        self.timeout = timeout
        self._session = requests.Session()

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}

    def list_models(self) -> list[str]:
        resp = self._session.get(f"{self.base_url}/v1/models", headers=self._headers(), timeout=15)
        _raise_for(resp, self.name)
        return [m["id"] for m in resp.json().get("data", [])]

    def chat(self, messages, params, cancel=None, on_token=None) -> str:
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        convo = [m for m in messages if m["role"] != "system"]
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": params.max_tokens,
            "temperature": params.temperature,
            "messages": convo,
        }
        if system:
            body["system"] = system
        if params.stop:
            body["stop_sequences"] = params.stop
        try:
            resp = self._session.post(f"{self.base_url}/v1/messages", headers=self._headers(), json=body, timeout=(15, self.timeout))
        except requests.RequestException as exc:
            raise LLMConnectionError(t("{name} non raggiungibile su {url}: {exc}", name="Anthropic", url=self.base_url, exc=exc)) from exc
        _raise_for(resp, self.name)
        data = resp.json()
        text = "".join(block.get("text", "") for block in data.get("content", []) if block.get("type") == "text")
        if on_token:
            on_token(text)
        return clean_output(text)


CLOUD_PRESETS: dict[str, dict[str, str]] = {
    "openai": {"label": "OpenAI", "url": "https://api.openai.com/v1", "hint": "gpt-…"},
    "gemini": {"label": "Google Gemini", "url": "https://generativelanguage.googleapis.com/v1beta/openai", "hint": "gemini-…"},
    "anthropic": {"label": "Anthropic Claude", "url": "https://api.anthropic.com", "hint": "claude-…"},
    "deepseek": {"label": "DeepSeek", "url": "https://api.deepseek.com/v1", "hint": "deepseek-chat"},
    "mistral": {"label": "Mistral AI", "url": "https://api.mistral.ai/v1", "hint": "mistral-large-latest"},
    "openrouter": {"label": "OpenRouter", "url": "https://openrouter.ai/api/v1", "hint": "vendor/model"},
    "groq": {"label": "Groq", "url": "https://api.groq.com/openai/v1", "hint": "vendor/model"},
    "custom": {"label": "Custom", "url": "", "hint": "model"},
}
