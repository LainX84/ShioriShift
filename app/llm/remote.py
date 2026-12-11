"""Client HTTP: OpenAI-compatibile (LM Studio, llama-server, vLLM, cloud), Ollama nativo, Anthropic."""

from __future__ import annotations

import json
import logging
import threading
from typing import Any

import requests

from app.i18n import t

from app.llm.base import (
    GenParams,
    LLMAuthError,
    LLMCancelled,
    LLMClient,
    LLMConnectionError,
    LLMContextError,
    LLMError,
    LLMFatalError,
    LLMTruncated,
    Message,
    TokenCallback,
    clean_output,
    parse_retry_after,
    with_retries,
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
        raise LLMAuthError(t("{where}: chiave API non valida o accesso negato ({detail})", where=where, detail=detail))
    if resp.status_code == 404:
        raise LLMFatalError(t("{where}: modello o endpoint non trovato ({detail})", where=where, detail=detail))
    if resp.status_code >= 500 or resp.status_code in (408, 429):
        raise LLMConnectionError(msg, retry_after=parse_retry_after(resp.headers.get("Retry-After")))
    raise LLMError(msg)


def _json_body(resp: requests.Response, where: str) -> Any:
    """JSON di una risposta 200; un corpo non JSON (proxy, captive portal, corpo vuoto) è un errore di connessione."""
    try:
        return resp.json()
    except ValueError as exc:
        ctype = resp.headers.get("Content-Type", "?")
        raise LLMConnectionError(t("{name}: risposta non valida dal server (non JSON, {ctype})", name=where, ctype=ctype)) from exc


def _lines(resp: requests.Response, where: str):  # noqa: ANN202
    """Righe di uno stream SSE/NDJSON divise solo su «\n» e decodificate in UTF-8.

    ``iter_lines(decode_unicode=True)`` usa ``str.splitlines()``, che spezza anche su U+2028,
    U+2029 e U+0085: caratteri che llama-server e Ollama mandano senza escape nel JSON."""
    try:
        for raw in resp.iter_lines(delimiter=b"\n"):
            yield raw.rstrip(b"\r").decode("utf-8", errors="replace")
    except requests.RequestException as exc:
        raise LLMConnectionError(t("{name}: connessione interrotta ({exc})", name=where, exc=exc)) from exc


def _truncated(where: str, text: str) -> LLMTruncated:
    log.warning("%s: risposta troncata (limite di token raggiunto)", where)
    return LLMTruncated(t("{name}: risposta troncata (limite di token raggiunto)", name=where), clean_output(text))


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
        #: motivo di fine dell'ultima risposta ("stop", "length"...), se il server lo indica
        self.last_finish_reason: str | None = None

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", **self.extra_headers}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def list_models(self) -> list[str]:
        try:
            resp = self._session.get(f"{self.base_url}/models", headers=self._headers(), timeout=15)
            _raise_for(resp, self.name)
            data = _json_body(resp, self.name).get("data", [])
            return sorted(str(m.get("id")) for m in data if m.get("id"))
        except requests.RequestException as exc:
            raise LLMConnectionError(t("{name} non raggiungibile su {url}: {exc}", name=self.name, url=self.base_url, exc=exc)) from exc

    def close(self) -> None:
        self._session.close()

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
        return with_retries(lambda cb: self._stream(body, cancel, cb), name=self.name, cancel=cancel, on_token=on_token)

    def _stream(self, body: dict[str, Any], cancel: threading.Event | None, on_token: TokenCallback | None) -> str:
        url = f"{self.base_url}/chat/completions"
        self.last_finish_reason = None
        try:
            resp = self._session.post(url, headers=self._headers(), json=body, stream=True, timeout=(15, self.timeout))
        except requests.RequestException as exc:
            raise LLMConnectionError(t("{name} non raggiungibile su {url}: {exc}", name=self.name, url=self.base_url, exc=exc)) from exc
        with resp:
            _raise_for(resp, self.name)
            ctype = resp.headers.get("Content-Type", "")
            if "text/event-stream" not in ctype and "stream" not in ctype:
                # alcuni server ignorano stream=true
                data = _json_body(resp, self.name)
                text = self._content_from(data)
                self.last_finish_reason = self._finish_from(data)
                if self.last_finish_reason == "length":
                    raise _truncated(self.name, text)
                return clean_output(text)
            parts: list[str] = []
            finish: str | None = None
            done = False
            bad = 0
            for line in _lines(resp, self.name):
                if cancel is not None and cancel.is_set():
                    raise LLMCancelled("Annullato")
                if not line or not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    done = True
                    break
                try:
                    chunk = json.loads(payload)
                except json.JSONDecodeError:
                    bad += 1
                    log.warning("%s: riga dello stream non valida ignorata: %r", self.name, payload[:200])
                    continue
                if not isinstance(chunk, dict):
                    continue
                if "error" in chunk:
                    raise LLMError(f"{self.name}: {chunk['error']}")
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    piece = delta.get("content") or ""
                    if piece:
                        parts.append(piece)
                        if on_token:
                            on_token(piece)
                    finish = choice.get("finish_reason") or finish
        self.last_finish_reason = finish
        text = "".join(parts)
        if finish == "length":
            raise _truncated(self.name, text)
        if not done and finish is None:
            # connessione chiusa a metà (server caduto, proxy): la risposta non è completa
            raise LLMConnectionError(t("{name}: risposta interrotta prima della fine", name=self.name))
        return clean_output(text)

    @staticmethod
    def _content_from(data: Any) -> str:
        try:
            return str(data["choices"][0]["message"].get("content") or "")
        except (KeyError, IndexError, TypeError, AttributeError):
            return ""

    @staticmethod
    def _finish_from(data: Any) -> str | None:
        try:
            return data["choices"][0].get("finish_reason")
        except (KeyError, IndexError, TypeError, AttributeError):
            return None


def ollama_version(url: str, session: requests.Session | None = None, timeout: float = 3.0) -> str:
    """Versione del server Ollama (``/api/version``); stringa vuota se non raggiungibile. Mai eccezioni."""
    base = url.rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    try:
        resp = (session or requests).get(f"{base}/api/version", timeout=timeout)
        if resp.status_code != 200:
            return ""
        return str(resp.json().get("version") or "").strip()
    except (requests.RequestException, ValueError, AttributeError):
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
        self.last_finish_reason: str | None = None

    def list_models(self) -> list[str]:
        try:
            resp = self._session.get(f"{self.base_url}/api/tags", timeout=10)
            _raise_for(resp, "Ollama")
            return sorted(m["name"] for m in _json_body(resp, "Ollama").get("models", []))
        except requests.RequestException as exc:
            raise LLMConnectionError(t("{name} non raggiungibile su {url}: {exc}", name="Ollama", url=self.base_url, exc=exc)) from exc

    def version(self) -> str:
        """Versione del server Ollama ("" se non raggiungibile)."""
        return ollama_version(self.base_url, self._session)

    def start(self, status=None, cancel=None) -> None:  # noqa: ANN001
        if not self.model:
            raise LLMError(t("Nessun modello Ollama selezionato."))

    def close(self) -> None:
        self._session.close()

    def chat(self, messages, params, cancel=None, on_token=None) -> str:  # noqa: ANN001
        body: dict[str, Any] = {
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
        return with_retries(lambda cb: self._stream(body, cancel, cb), name="Ollama", cancel=cancel, on_token=on_token)

    def _post(self, body: dict[str, Any]) -> requests.Response:
        try:
            return self._session.post(f"{self.base_url}/api/chat", json=body, stream=True, timeout=(15, self.timeout))
        except requests.RequestException as exc:
            raise LLMConnectionError(t("{name} non raggiungibile su {url}: {exc}", name="Ollama", url=self.base_url, exc=exc)) from exc

    def _stream(self, body: dict[str, Any], cancel: threading.Event | None, on_token: TokenCallback | None) -> str:
        self.last_finish_reason = None
        resp = self._post(body)
        if resp.status_code == 400 and "think" in resp.text.lower():
            resp.close()
            body.pop("think", None)  # modelli che non supportano il parametro
            resp = self._post(body)
        parts: list[str] = []
        done = False
        reason: str | None = None
        with resp:
            _raise_for(resp, "Ollama")
            for line in _lines(resp, "Ollama"):
                if cancel is not None and cancel.is_set():
                    raise LLMCancelled("Annullato")
                if not line.strip():
                    continue
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    log.warning("Ollama: riga dello stream non valida ignorata: %r", line[:200])
                    continue
                if not isinstance(chunk, dict):
                    continue
                if chunk.get("error"):
                    raise LLMError(f"Ollama: {chunk['error']}")
                piece = (chunk.get("message") or {}).get("content") or ""
                if piece:
                    parts.append(piece)
                    if on_token:
                        on_token(piece)
                if chunk.get("done"):
                    done = True
                    reason = chunk.get("done_reason")
                    break
        self.last_finish_reason = reason
        text = "".join(parts)
        if reason == "length":
            raise _truncated("Ollama", text)
        if not done:
            raise LLMConnectionError(t("{name}: risposta interrotta prima della fine", name="Ollama"))
        return clean_output(text)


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
        self.last_finish_reason: str | None = None

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}

    def list_models(self) -> list[str]:
        try:
            resp = self._session.get(f"{self.base_url}/v1/models", headers=self._headers(), timeout=15)
        except requests.RequestException as exc:
            raise LLMConnectionError(t("{name} non raggiungibile su {url}: {exc}", name="Anthropic", url=self.base_url, exc=exc)) from exc
        _raise_for(resp, self.name)
        return [m["id"] for m in _json_body(resp, self.name).get("data", [])]

    def close(self) -> None:
        self._session.close()

    def chat(self, messages, params, cancel=None, on_token=None) -> str:  # noqa: ANN001
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        convo = [m for m in messages if m["role"] != "system"]
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": params.max_tokens,
            "temperature": params.temperature,
            "messages": convo,
            "stream": True,  # in streaming l'annullamento interrompe subito la risposta
        }
        if system:
            body["system"] = system
        if params.stop:
            body["stop_sequences"] = params.stop
        return with_retries(lambda cb: self._stream(body, cancel, cb), name=self.name, cancel=cancel, on_token=on_token)

    def _stream(self, body: dict[str, Any], cancel: threading.Event | None, on_token: TokenCallback | None) -> str:
        self.last_finish_reason = None
        try:
            resp = self._session.post(f"{self.base_url}/v1/messages", headers=self._headers(), json=body,
                                      stream=True, timeout=(15, self.timeout))
        except requests.RequestException as exc:
            raise LLMConnectionError(t("{name} non raggiungibile su {url}: {exc}", name="Anthropic", url=self.base_url, exc=exc)) from exc
        parts: list[str] = []
        stop_reason: str | None = None
        finished = False
        with resp:
            _raise_for(resp, self.name)
            if "text/event-stream" not in resp.headers.get("Content-Type", ""):
                data = _json_body(resp, self.name)
                text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
                self.last_finish_reason = data.get("stop_reason")
                if self.last_finish_reason == "max_tokens":
                    raise _truncated(self.name, text)
                if on_token and text:
                    on_token(text)
                return clean_output(text)
            for line in _lines(resp, self.name):
                if cancel is not None and cancel.is_set():
                    raise LLMCancelled("Annullato")
                if not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    log.warning("%s: riga dello stream non valida ignorata: %r", self.name, line[:200])
                    continue
                if not isinstance(event, dict):
                    continue
                kind = event.get("type")
                if kind == "error":
                    err = event.get("error") or {}
                    message = f"{self.name}: {err.get('message') or err}"
                    if err.get("type") in ("overloaded_error", "api_error", "rate_limit_error"):
                        raise LLMConnectionError(message)
                    raise LLMError(message)
                if kind == "content_block_delta":
                    delta = event.get("delta") or {}
                    piece = delta.get("text") or ""
                    if delta.get("type") == "text_delta" and piece:
                        parts.append(piece)
                        if on_token:
                            on_token(piece)
                elif kind == "message_delta":
                    stop_reason = (event.get("delta") or {}).get("stop_reason") or stop_reason
                elif kind == "message_stop":
                    finished = True
                    break
        self.last_finish_reason = stop_reason
        text = "".join(parts)
        if stop_reason == "max_tokens":
            raise _truncated(self.name, text)
        if not finished and stop_reason is None:
            raise LLMConnectionError(t("{name}: risposta interrotta prima della fine", name=self.name))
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
