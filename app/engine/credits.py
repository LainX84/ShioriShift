"""Riga di credito della traduzione aggiunta nella pagina del copyright e nei metadati OPF.

Il credito originale (es. «Translation by Haydn Trowell») resta com'è: chi ha tradotto
l'edizione di partenza va citato. ShioriShift aggiunge una riga subito dopo, nella lingua
di destinazione, e un dc:contributor con ruolo «trl» nell'OPF.
"""

from __future__ import annotations

import re

from app.engine.languages import Language

APP_CREDIT = "ShioriShift by LainX84"
OPF_CONTRIBUTOR = f"{APP_CREDIT} (AI)"

CREDIT_TEXT = {
    "it": "Traduzione in italiano a cura di {app} mediante AI",
    "en": "English translation by {app} using AI",
    "es": "Traducción al español a cargo de {app} mediante IA",
    "fr": "Traduction française par {app} au moyen de l'IA",
    "de": "Deutsche Übersetzung von {app} mithilfe von KI",
    "pt": "Tradução para português por {app} com recurso a IA",
    "pt-br": "Tradução para o português por {app} usando IA",
}

# Riga del copyright dopo cui inserire il credito (nel testo ORIGINALE, in varie lingue).
CREDIT_ANCHOR = re.compile(
    r"\b(?:translation|translated|english\s+translation)\s+(?:by|from)\b|\btranslator\b|"
    r"\btraduzione\s+di\b|\btradotto\s+da\b|\btraduction\b|\bübersetzung\b|\btraducción\b|\btradução\b|翻訳|訳者",
    re.IGNORECASE,
)
COPYRIGHT_DOC = re.compile(r"copyright|colophon|credits|impressum|legal", re.IGNORECASE)


def credit_text(lang: Language) -> str:
    template = CREDIT_TEXT.get(lang.code.lower()) or CREDIT_TEXT.get(lang.code.split("-")[0].lower())
    if template is None:
        return f"{lang.english} translation by {APP_CREDIT} using AI"
    return template.format(app=APP_CREDIT)
