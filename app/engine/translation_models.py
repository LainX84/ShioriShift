"""Modelli addestrati solo per tradurre (es. TranslateGemma) e il loro formato di prompt.

I modelli di chat generici ricevono istruzioni di sistema e lotti di segmenti numerati
(<seg id="N">). I modelli specifici per la traduzione invece sono addestrati su un solo
formato di prompt: un unico messaggio utente con lingue e testo, senza ruolo di sistema.
Usare il loro formato originale dà risultati migliori, al prezzo di:
* un segmento per richiesta (niente lotti numerati);
* niente glossario, contesto della storia, istruzioni personali né revisione.

Tag di formattazione: il segmentatore toglie già dal testo i tag che avvolgono l'intero blocco
(``Segment.wrap``, es. ``<p><em>…</em></p>``), quindi per i segmenti che hanno solo tag di wrap
``seg.source`` coincide con ``seg.plain`` e al modello arriva testo semplice. I tag interni
(``<t1>…</t1>``, ``<x2/>``) invece restano: toglierli farebbe perdere corsivi, note e a capo, e la
validazione scarterebbe la traduzione; TranslateGemma di solito li conserva.
"""

from __future__ import annotations

from app.engine.languages import Language
# spostate in app.llm (la factory dei client non deve dipendere da app.engine): re-export compatibile
from app.llm.prompt_format import detect_prompt_format, resolve_prompt_format

__all__ = ["PROMPT_FORMATS", "detect_prompt_format", "resolve_prompt_format", "translategemma_prompt"]

PROMPT_FORMATS = {
    "auto": "Automatico (dal nome del modello)",
    "chat": "Chat: istruzioni e lotti di segmenti",
    "translategemma": "TranslateGemma",
}

# Codici attesi da TranslateGemma quando differiscono da quelli di ShioriShift.
_TG_CODES = {"zh": "zh-Hans"}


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
