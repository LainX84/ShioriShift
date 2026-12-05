from __future__ import annotations

from dataclasses import dataclass
import logging
import re

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Language:
    code: str
    english: str  # nome usato nei prompt
    label: str  # nome mostrato nell'interfaccia


LANGUAGES: list[Language] = [
    Language("it", "Italian", "Italiano"),
    Language("en", "English", "Inglese"),
    Language("ja", "Japanese", "Giapponese"),
    Language("zh", "Chinese (Simplified)", "Cinese semplificato"),
    Language("zh-Hant", "Chinese (Traditional)", "Cinese tradizionale"),
    Language("ko", "Korean", "Coreano"),
    Language("fr", "French", "Francese"),
    Language("de", "German", "Tedesco"),
    Language("es", "Spanish", "Spagnolo"),
    Language("pt", "Portuguese", "Portoghese"),
    Language("pt-BR", "Brazilian Portuguese", "Portoghese (Brasile)"),
    Language("ru", "Russian", "Russo"),
    Language("uk", "Ukrainian", "Ucraino"),
    Language("pl", "Polish", "Polacco"),
    Language("nl", "Dutch", "Olandese"),
    Language("sv", "Swedish", "Svedese"),
    Language("da", "Danish", "Danese"),
    Language("no", "Norwegian", "Norvegese"),
    Language("fi", "Finnish", "Finlandese"),
    Language("cs", "Czech", "Ceco"),
    Language("ro", "Romanian", "Rumeno"),
    Language("hu", "Hungarian", "Ungherese"),
    Language("el", "Greek", "Greco"),
    Language("tr", "Turkish", "Turco"),
    Language("ar", "Arabic", "Arabo"),
    Language("he", "Hebrew", "Ebraico"),
    Language("hi", "Hindi", "Hindi"),
    Language("vi", "Vietnamese", "Vietnamita"),
    Language("th", "Thai", "Thailandese"),
    Language("id", "Indonesian", "Indonesiano"),
]

_BY_CODE = {lang.code.lower(): lang for lang in LANGUAGES}
_BY_NAME = {lang.english.lower(): lang for lang in LANGUAGES} | {lang.label.lower(): lang for lang in LANGUAGES}
# Codici e nomi alternativi (BCP 47, metadati EPUB, abitudini): tutti verso lingue della tabella.
# Le varianti senza una voce propria finiscono sulla più vicina presente: zh-SG → cinese
# semplificato, zh-MO → tradizionale, pt-PT → portoghese europeo, nb/nn → norvegese.
_ALIASES = {
    "jp": "ja", "jpn": "ja", "japanese": "ja",
    "zh-cn": "zh", "zh-sg": "zh", "zh-hans": "zh", "zh-hans-cn": "zh", "chinese": "zh", "chinese simplified": "zh",
    "zh-tw": "zh-Hant", "zh-hk": "zh-Hant", "zh-mo": "zh-Hant", "zh-hant": "zh-Hant", "zh-hant-tw": "zh-Hant",
    "zh-hant-hk": "zh-Hant", "chinese traditional": "zh-Hant", "traditional chinese": "zh-Hant",
    "pt-br": "pt-BR", "brazilian": "pt-BR", "pt-pt": "pt", "nb": "no", "nn": "no", "iw": "he", "in": "id",
    "kr": "ko", "eng": "en", "ita": "it", "kor": "ko", "zho": "zh", "chi": "zh",
}


def find_language(value: str) -> Language:
    """Accetta codice ISO/BCP 47 («ja», «zh_TW», «pt-BR», «jp»), nome inglese o italiano.

    Le lingue che non sono in tabella non vengono inventate: si usa il codice principale, se è
    noto, altrimenti l'inglese (con un avviso nel log)."""
    raw = (value or "").strip()
    key = re.sub(r"\s+", " ", raw.lower().replace("_", "-"))
    key = key.replace("(", "").replace(")", "").strip()
    alias = _ALIASES.get(key)
    if alias:
        return _BY_CODE[alias.lower()]
    if key in _BY_CODE:
        return _BY_CODE[key]
    if key in _BY_NAME:
        return _BY_NAME[key]
    for name, lang in _BY_NAME.items():  # «Chinese (Simplified)» senza parentesi
        if name.replace("(", "").replace(")", "") == key:
            return lang
    parts = key.split("-")
    if len(parts) > 1:
        # «zh-hant-xx», «pt-br-xx»: prima la coppia lingua-scrittura/paese, poi la lingua
        pair = "-".join(parts[:2])
        if pair in _ALIASES:
            return _BY_CODE[_ALIASES[pair].lower()]
        if pair in _BY_CODE:
            return _BY_CODE[pair]
    short = parts[0]
    if short in _ALIASES:
        return _BY_CODE[_ALIASES[short].lower()]
    if short in _BY_CODE:
        return _BY_CODE[short]
    if raw:
        log.warning("Lingua sconosciuta %r: uso l'inglese", raw)
    return _BY_CODE["en"]
