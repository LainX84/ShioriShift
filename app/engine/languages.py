from __future__ import annotations

from dataclasses import dataclass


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


def find_language(value: str) -> Language:
    """Accetta codice ISO, nome inglese o italiano. Le lingue sconosciute vengono create al volo."""
    key = (value or "").strip().lower()
    if key in _BY_CODE:
        return _BY_CODE[key]
    if key in _BY_NAME:
        return _BY_NAME[key]
    short = key.split("-")[0].split("_")[0]
    if short in _BY_CODE:
        return _BY_CODE[short]
    clean = (value or "").strip() or "English"
    return Language(clean[:2].lower(), clean, clean)
