"""Scelta del formato di prompt in base al modello (chat a lotti oppure TranslateGemma).

Sta in ``app/llm`` perché serve alla factory dei client: così ``app/llm`` non dipende da
``app/engine`` (``app.engine.translation_models`` re-esporta queste funzioni per compatibilità)."""

from __future__ import annotations


def detect_prompt_format(model_name: str) -> str:
    """Formato di prompt adatto al modello, riconosciuto dal nome (file GGUF o nome sul server)."""
    low = model_name.lower().replace("_", "-").replace(" ", "-")
    if "translategemma" in low or "translate-gemma" in low:
        return "translategemma"
    from app.models.catalog import find_catalog_model

    model = find_catalog_model(model_name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]) if model_name else None
    return model.prompt_format if model is not None else "chat"


def resolve_prompt_format(setting: str, model_name: str) -> str:
    return setting if setting in ("chat", "translategemma") else detect_prompt_format(model_name)
