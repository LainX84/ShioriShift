"""Riga di credito della traduzione aggiunta nella pagina del copyright e nei metadati OPF.

Il credito originale (es. «Translation by Haydn Trowell») resta com'è: chi ha tradotto
l'edizione di partenza va citato. ShioriShift aggiunge una riga subito dopo, nella lingua
di destinazione, e un dc:contributor con ruolo «trl» nell'OPF.
"""

from __future__ import annotations

import re
from typing import Any

from lxml import etree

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

# Segno distintivo della riga di credito di ShioriShift (usato anche dalla revisione affiancata).
# Il nome dell'app non viene tradotto: la riga si riconosce anche se un passaggio successivo l'ha
# tradotta in un'altra lingua («… a cura di ShioriShift by LainX84 …» → «… von ShioriShift …»).
CREDIT_MARK = "ShioriShift"
_CREDIT_RE = re.compile(r"\bShioriShift\b", re.IGNORECASE)


def is_credit_text(text: str) -> bool:
    """True se il testo contiene la riga di credito di ShioriShift (in qualsiasi lingua)."""
    return bool(text) and _CREDIT_RE.search(text) is not None


def has_credit(doc_or_text: Any) -> bool:
    """True se un documento, un segmento, un elemento XML o un testo contiene già il credito di ShioriShift.

    Accetta: ``str``; un oggetto con ``segments`` (XhtmlDocument) o con ``document`` (documento del
    traduttore); un ``Segment`` (usa il testo attuale del suo elemento, quindi anche se già tradotto);
    un elemento lxml (tutto il testo che contiene)."""
    if doc_or_text is None:
        return False
    if isinstance(doc_or_text, str):
        return is_credit_text(doc_or_text)
    if isinstance(doc_or_text, etree._Element):
        return is_credit_text(" ".join(doc_or_text.itertext()))
    document = getattr(doc_or_text, "document", None)
    if document is not None and document is not doc_or_text:
        return has_credit(document)
    root = getattr(doc_or_text, "root", None)
    if isinstance(root, etree._Element):  # XhtmlDocument: tutto il testo, segmenti già tradotti compresi
        body = next((e for e in root.iter() if isinstance(e.tag, str) and e.tag.rsplit("}", 1)[-1] == "body"), root)
        return has_credit(body)
    element = getattr(doc_or_text, "element", None)
    if isinstance(element, etree._Element):  # Segment
        return has_credit(element) or is_credit_text(getattr(doc_or_text, "source", "") or "")
    return is_credit_text(str(doc_or_text))


def credit_text(lang: Language) -> str:
    template = CREDIT_TEXT.get(lang.code.lower()) or CREDIT_TEXT.get(lang.code.split("-")[0].lower())
    if template is None:
        return f"{lang.english} translation by {APP_CREDIT} using AI"
    return template.format(app=APP_CREDIT)
