"""Ogni stringa passata a t() deve avere la traduzione inglese con gli stessi segnaposto."""

import ast
from pathlib import Path
import re

from app.engine.languages import LANGUAGES
from app.i18n import set_language, t
from app.i18n_en import EN
from app.models.catalog import CATALOG
from app.settings import PROVIDERS, QUALITY_PRESETS

ROOT = Path(__file__).resolve().parents[1]


def _literal_keys() -> set[str]:
    keys: set[str] = set()
    for f in ROOT.rglob("*.py"):
        if "tests" in f.parts:
            continue
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "t" and n.args:
                a = n.args[0]
                if isinstance(a, ast.Constant) and isinstance(a.value, str):
                    keys.add(a.value)
                elif isinstance(a, ast.Subscript) and isinstance(a.value, ast.Dict):
                    keys |= {v.value for v in a.value.values if isinstance(v, ast.Constant)}
    return keys


def _dynamic_keys() -> set[str]:
    from app.gui.main_window import NAV, STATE_TEXT
    from app.gui.page_context import GENDER_LABELS, HONORIFIC_LABELS, POV_LABELS
    from app.gui.page_engine import DESCRIPTIONS

    keys = {x[2] for x in NAV} | set(STATE_TEXT.values()) | set(DESCRIPTIONS.values())
    keys |= set(GENDER_LABELS.values()) | set(POV_LABELS.values()) | set(HONORIFIC_LABELS.values()) | set(PROVIDERS.values()) | set(QUALITY_PRESETS.values())
    from app.engine.translation_models import PROMPT_FORMATS

    keys |= set(PROMPT_FORMATS.values())
    from app.engine.review_export import CHECKS

    keys |= set(CHECKS.values())
    from app.system_actions import END_ACTIONS

    keys |= set(END_ACTIONS.values())
    from app.gui.page_monitor import TEMP_SOURCES

    keys |= set(TEMP_SOURCES.values())
    keys |= {lang.label for lang in LANGUAGES} | {m.notes for m in CATALOG} | {tag for m in CATALOG for tag in m.tags}
    return keys


def test_every_string_translated():
    missing = sorted((_literal_keys() | _dynamic_keys()) - set(EN))
    assert not missing, "Traduzioni mancanti:\n" + "\n".join(missing)


def test_placeholders_match():
    for it, en in EN.items():
        assert set(re.findall(r"\{\w+\}", it)) == set(re.findall(r"\{\w+\}", en)), it


def test_switch_language():
    set_language("en")
    assert t("Traduci") == "Translate"
    assert t("Lingua: {lang}", lang="it") == "Language: it"
    set_language("it")
    assert t("Traduci") == "Traduci"
