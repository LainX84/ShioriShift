"""Modelli addestrati solo per tradurre (es. TranslateGemma) e il loro formato di prompt.

I modelli di chat generici ricevono istruzioni di sistema e lotti di segmenti numerati
(<seg id="N">). I modelli specifici per la traduzione invece sono addestrati su un solo
formato di prompt: un unico messaggio utente con lingue e testo, senza ruolo di sistema.
Usare il loro formato originale dà risultati migliori, al prezzo di:
* un segmento per richiesta (niente lotti numerati);
* niente glossario, contesto della storia, istruzioni personali né revisione.
"""

from __future__ import annotations

from app.engine.languages import Language

PROMPT_FORMATS = {
    "auto": "Automatico (dal nome del modello)",
    "chat": "Chat: istruzioni e lotti di segmenti",
    "translategemma": "TranslateGemma",
}

# Codici attesi da TranslateGemma quando differiscono da quelli di ShioriShift.
_TG_CODES = {"zh": "zh-Hans"}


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


def _tg_name(lang: Language) -> str:
    # "Chinese (Simplified)" -> "Chinese", "Brazilian Portuguese" -> "Portuguese"
    name = lang.english.split(" (")[0]
    return name.split()[-1] if lang.code == "pt-BR" else name


def translategemma_prompt(src: Language, tgt: Language, text: str) -> str:
    """Prompt ufficiale di TranslateGemma (due righe vuote prima del testo)."""
    s, t = _tg_name(src), _tg_name(tgt)
    sc, tc = _TG_CODES.get(src.code, src.code), _TG_CODES.get(tgt.code, tgt.code)
    return (
        f"You are a professional {s} ({sc}) to {t} ({tc}) translator. Your goal is to accurately convey the meaning "
        f"and nuances of the original {s} text while adhering to {t} grammar, vocabulary, and cultural sensitivities.\n"
        f"Produce only the {t} translation, without any additional explanations or commentary. "
        f"Please translate the following {s} text into {t}:\n\n\n{text}"
    )
