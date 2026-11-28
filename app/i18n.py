"""Localizzazione dell'interfaccia (italiano / inglese).

Le stringhe del codice sono scritte in italiano e passano da ``t()``; le traduzioni inglesi
stanno in ``app/i18n_en.py``. Un test verifica che ogni stringa abbia la sua traduzione.
"""

from __future__ import annotations

import locale

SUPPORTED = {"it": "Italiano", "en": "English"}
_current = "it"


def system_language() -> str:
    try:
        from PySide6.QtCore import QLocale

        name = QLocale.system().name()
    except Exception:  # noqa: BLE001
        name = (locale.getlocale()[0] or "")
    return "it" if name.lower().startswith("it") else "en"


def set_language(code: str) -> str:
    """Imposta la lingua ('it', 'en' o 'system'); ritorna quella effettiva."""
    global _current
    _current = system_language() if code in ("system", "", None) else (code if code in SUPPORTED else "en")
    return _current


def current_language() -> str:
    return _current


def t(text: str, **kwargs: object) -> str:
    if _current == "en":
        from app.i18n_en import EN

        text = EN.get(text, text)
    return text.format(**kwargs) if kwargs else text
