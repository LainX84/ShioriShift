"""Motore integrato: avvia e gestisce un processo llama-server locale.

Vantaggi rispetto a llama-cpp-python: binari ufficiali precompilati con CUDA/Vulkan,
supporto immediato ai nuovi modelli, adattamento automatico alla memoria (--fit) e
offload degli esperti MoE in RAM (--n-cpu-moe), che permette di usare modelli MoE
da 20-35B con una GPU da 8 GB.
"""

from __future__ import annotations

import atexit
from collections import deque
import logging
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
from typing import Any

import requests

from app.i18n import t
from app.llm.base import LLMError
from app.llm.remote import OpenAICompatClient, _raise_for
from app.models.catalog import find_catalog_model
from app.models.runtime import ensure_executable_env, installed_server
from app.paths import logs_dir

log = logging.getLogger(__name__)
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class BuiltinLlamaClient(OpenAICompatClient):
    name = "Motore integrato"

    def __init__(
        self,
        model_path: str,
        context_size: int = 8192,
        gpu_layers: int = -1,
        n_cpu_moe: int = -1,
        threads: int = 0,
        flash_attention: bool = True,
        kv_cache_type: str = "q8_0",
        server_path: str = "",
        port: int = 0,
        timeout: float = 600.0,
        prompt_format: str = "chat",
    ) -> None:
        self.model_path = Path(model_path) if model_path else None
        self.context_size = context_size
        self.gpu_layers = gpu_layers
        self.n_cpu_moe = n_cpu_moe
        self.threads = threads
        self.flash_attention = flash_attention
        self.kv_cache_type = kv_cache_type
        self.server_path = server_path
        self.port = port or 0
        self._proc: subprocess.Popen[str] | None = None
        self._tail: deque[str] = deque(maxlen=60)
        self._reader: threading.Thread | None = None
        self.prompt_format = prompt_format
        extra: dict[str, Any] = {}
        model = find_catalog_model(self.model_path.name if self.model_path else "")
        if prompt_format == "translategemma":
            pass  # niente thinking; il template viene impostato in build_command
        elif model is not None and model.thinking == "reasoning":
            extra["chat_template_kwargs"] = {"reasoning_effort": "low"}
            extra["reasoning_format"] = "auto"
        else:
            # Disattiva il "thinking" nei modelli ibridi (Qwen 3.5/3.6, Gemma 4...): più veloce e niente testo spurio.
            extra["chat_template_kwargs"] = {"enable_thinking": False}
        super().__init__(base_url="http://127.0.0.1:0/v1", model="", name="Motore integrato", timeout=timeout,
                         extra_body=extra, send_repeat_penalty=True)

    def describe(self) -> str:
        return t("Motore integrato") + " · " + (self.model_path.name if self.model_path else t("nessun modello"))

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def build_command(self, exe: Path) -> list[str]:
        assert self.model_path is not None
        cmd = [
            str(exe), "-m", str(self.model_path),
            "--host", "127.0.0.1", "--port", str(self.port),
            "-c", str(self.context_size),
            "-np", "1",
            "--no-webui",
        ]
        if self.prompt_format == "translategemma":
            # Il template Jinja di TranslateGemma vuole contenuti strutturati (source_lang_code...):
            # si usa il template Gemma semplice e il prompt ufficiale viene scritto da ShioriShift.
            cmd += ["--chat-template", "gemma"]
        else:
            cmd.append("--jinja")
        if self.gpu_layers >= 0:
            cmd += ["-ngl", str(self.gpu_layers)]
        if self.n_cpu_moe >= 0:
            cmd += ["--n-cpu-moe", str(self.n_cpu_moe)]
        if self.threads > 0:
            cmd += ["-t", str(self.threads)]
        if self.flash_attention:
            cmd += ["-fa", "on"]
            if self.kv_cache_type and self.kv_cache_type != "f16":
                cmd += ["-ctk", self.kv_cache_type, "-ctv", self.kv_cache_type]
        return cmd

    def start(self, status=None) -> None:
        if self.running:
            return
        if self.model_path is None or not self.model_path.exists():
            raise LLMError(t("Nessun modello GGUF selezionato o file inesistente. Scaricane uno dalla sezione Modelli."))
        exe = installed_server(self.server_path)
        if exe is None:
            raise LLMError(t("llama.cpp non è installato: vai in Modelli e premi «Installa llama.cpp»."))
        if not self.port:
            self.port = _free_port()
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        cmd = self.build_command(exe)
        log.info("Avvio llama-server: %s", " ".join(cmd))
        if status:
            status(t("Caricamento di {name}…", name=self.model_path.name))
        self._spawn(cmd, exe)
        try:
            self._wait_ready(status)
        except LLMError as exc:
            # Le build più vecchie non conoscono alcune opzioni: secondo tentativo con il minimo indispensabile.
            text = "\n".join(self._tail).lower()
            if "invalid argument" in text or "unknown argument" in text or "error: invalid" in text:
                self.stop()
                minimal = [c for c in cmd if c not in ("--no-webui",)]
                if "-fa" in minimal:
                    i = minimal.index("-fa")
                    del minimal[i : i + 2]
                log.warning("Riprovo llama-server con opzioni minime")
                self._spawn(minimal, exe)
                self._wait_ready(status)
            else:
                raise exc

    def _spawn(self, cmd: list[str], exe: Path) -> None:
        self._tail.clear()
        log_file = logs_dir() / "llama-server.log"
        self._proc = subprocess.Popen(
            cmd,
            cwd=str(exe.parent),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=ensure_executable_env(),
            creationflags=_NO_WINDOW,
        )

        def reader() -> None:
            assert self._proc is not None and self._proc.stdout is not None
            with open(log_file, "a", encoding="utf-8") as fh:
                for line in self._proc.stdout:
                    self._tail.append(line.rstrip())
                    fh.write(line)

        self._reader = threading.Thread(target=reader, daemon=True)
        self._reader.start()
        atexit.register(self.stop)  # mai lasciare llama-server orfano a occupare la VRAM

    def _wait_ready(self, status=None) -> None:
        url = f"http://127.0.0.1:{self.port}/health"
        deadline = time.monotonic() + 900
        last = ""
        while time.monotonic() < deadline:
            if self._proc is None or self._proc.poll() is not None:
                raise LLMError(t("llama-server si è chiuso durante il caricamento (memoria insufficiente o modello non supportato):") + "\n" + self.last_output())
            try:
                r = requests.get(url, timeout=2)
                if r.status_code == 200:
                    log.info("llama-server pronto sulla porta %s", self.port)
                    return
            except requests.RequestException:
                pass
            if status and self._tail:
                line = self._tail[-1]
                if line != last and ("load" in line or "fit" in line or "offload" in line):
                    status(line[-120:])
                    last = line
            time.sleep(0.5)
        raise LLMError(t("Timeout nel caricamento del modello.") + "\n" + self.last_output())

    def timed_chat(self, messages: list[dict[str, str]], params) -> dict[str, Any]:  # noqa: ANN001
        """Richiesta senza streaming né cache del prompt: restituisce i tempi misurati da llama-server."""
        body: dict[str, Any] = {
            "messages": messages, "temperature": params.temperature, "top_p": params.top_p,
            "max_tokens": params.max_tokens, "stream": False, "cache_prompt": False, **self.extra_body,
        }
        if params.stop:
            body["stop"] = params.stop
        try:
            resp = self._session.post(f"{self.base_url}/chat/completions", json=body, timeout=(15, self.timeout))
        except requests.RequestException as exc:
            raise LLMError(str(exc)) from exc
        _raise_for(resp, self.name)
        return dict(resp.json().get("timings") or {})

    def last_output(self, lines: int = 25) -> str:
        return "\n".join(list(self._tail)[-lines:])

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None or proc.poll() is not None:
            return
        log.info("Arresto llama-server")
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill()
            except OSError:
                pass

    def __del__(self) -> None:  # pragma: no cover
        try:
            self.stop()
        except Exception:
            pass
