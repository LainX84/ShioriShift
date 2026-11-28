from __future__ import annotations

from pathlib import Path

from app.engine.translation_models import resolve_prompt_format
from app.i18n import t
from app.llm.base import LLMClient, LLMError
from app.llm.remote import CLOUD_PRESETS, AnthropicClient, OllamaClient, OpenAICompatClient
from app.settings import EngineSettings, SecretStore


def create_client(engine: EngineSettings, secrets: SecretStore | None = None) -> LLMClient:
    secrets = secrets or SecretStore()
    p = engine.provider
    if p == "builtin":
        from app.llm.builtin import BuiltinLlamaClient

        return BuiltinLlamaClient(
            model_path=engine.model_path,
            context_size=engine.context_size,
            gpu_layers=engine.gpu_layers,
            n_cpu_moe=engine.n_cpu_moe,
            threads=engine.threads,
            flash_attention=engine.flash_attention,
            kv_cache_type=engine.kv_cache_type,
            server_path=engine.llama_server_path,
            port=engine.server_port,
            timeout=engine.timeout_seconds,
            prompt_format=resolve_prompt_format(engine.prompt_format, Path(engine.model_path).name if engine.model_path else ""),
        )
    if p == "ollama":
        return OllamaClient(engine.ollama_url, engine.ollama_model, engine.context_size, engine.timeout_seconds)
    if p == "lmstudio":
        client = OpenAICompatClient(engine.lmstudio_url, engine.lmstudio_model, name="LM Studio", timeout=engine.timeout_seconds)
        client.context_size = engine.context_size
        return client
    if p == "openai_compat":
        client = OpenAICompatClient(engine.openai_url, engine.openai_model, api_key=secrets.get("openai_compat"),
                                    name=t("Server OpenAI-compatibile"), timeout=engine.timeout_seconds)
        client.context_size = engine.context_size
        return client
    if p == "cloud":
        preset = CLOUD_PRESETS.get(engine.cloud_preset, CLOUD_PRESETS["custom"])
        url = engine.cloud_url or preset["url"]
        key = secrets.get(engine.cloud_preset)
        if not key:
            raise LLMError(t("Manca la chiave API per {name} (sezione Motore).", name=preset["label"]))
        if not engine.cloud_model:
            raise LLMError(t("Indica il nome del modello cloud da usare."))
        if engine.cloud_preset == "anthropic":
            client: LLMClient = AnthropicClient(key, engine.cloud_model, url, engine.timeout_seconds)
        else:
            headers = {"HTTP-Referer": "https://github.com/LainX84/ShioriShift", "X-Title": "ShioriShift"} if engine.cloud_preset == "openrouter" else {}
            client = OpenAICompatClient(url, engine.cloud_model, api_key=key, name=preset["label"],
                                        timeout=engine.timeout_seconds, extra_headers=headers)
        client.context_size = max(engine.context_size, 32768)
        return client
    raise LLMError(t("Provider sconosciuto: {p}", p=p))
