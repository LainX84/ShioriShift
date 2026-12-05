"""Correzioni di localizzazione (revisione l10n): glossario CJK e nomi comuni, onorifici, prompt per
sorgente giapponese, tipografia giapponese, contesto della storia, ortografia italiana, parser e lingue."""

from __future__ import annotations

import json
import logging
import random
import re

import pytest

from app.engine.glossary import Glossary, GlossaryTerm
from app.engine.languages import find_language
from app.engine.prompts import (
    parse_segments,
    review_system_prompt,
    system_prompt,
    targeted_review_hint,
    uses_honorifics,
)
from app.engine.spelling import SpellChecker, _load
from app.engine.story_context import Character, StoryContext, heuristic_context
from app.engine.typography import TypographyStyle, detect_style, normalize
from app.engine.web_context import WebCharacter, _NameIndex
from app.epub.segmenter import XhtmlDocument
from app.tests.test_engine import CHAPTER


def _sources(terms: list[GlossaryTerm]) -> set[str]:
    return {t.source for t in terms}


# ------------------------------------------------------------ 1. glossario CJK
def test_glossary_cjk_terms_found_inside_text():
    g = Glossary([GlossaryTerm("魔法", "magia"), GlossaryTerm("田中", "Tanaka"), GlossaryTerm("聖女", "Santa")])
    assert _sources(g.find_in("魔法使いは魔法を使った")) == {"魔法"}
    assert _sources(g.find_in("田中さんは聖女だ")) == {"田中", "聖女"}
    assert g.signature("田中さんは聖女だ") != ""


def test_glossary_cjk_longest_term_wins():
    g = Glossary([GlossaryTerm("魔法", "magia"), GlossaryTerm("魔法使い", "mago")])
    assert _sources(g.find_in("魔法使いが来た")) == {"魔法使い"}
    assert _sources(g.find_in("魔法使いが魔法を使った")) == {"魔法使い", "魔法"}


def test_glossary_missing_in_with_cjk_target():
    g = Glossary([GlossaryTerm("Mana Blade", "魔力の刃")])
    assert g.missing_in("He drew the Mana Blade.", "彼は魔力の刃を抜いた。") == []
    assert _sources(g.missing_in("He drew the Mana Blade.", "彼は剣を抜いた。")) == {"Mana Blade"}


def test_story_characters_in_cjk_text():
    ctx = StoryContext(characters=[Character("田中", "female"), Character("Yuki", "female", aliases=["ユキ"])])
    assert {c.name for c in ctx.characters_in("田中さんとユキちゃんが来た")} == {"田中", "Yuki"}


# ------------------------------------------------- 2. nomi che sono parole comuni
def test_capitalized_terms_are_case_sensitive():
    g = Glossary([GlossaryTerm("Will", "Will"), GlossaryTerm("Rose", "Rose"), GlossaryTerm("Hope", "Speranza")])
    src = "I will go there, I hope, and pick a rose."
    assert g.find_in(src) == []
    assert g.missing_in(src, "Ci andrò, spero, e coglierò una rosa.") == []
    assert g.signature(src) == ""
    assert _sources(g.find_in("Then Hope smiled at Will.")) == {"Hope", "Will"}


def test_common_word_name_ignored_at_sentence_start():
    g = Glossary([GlossaryTerm("Will", "Guglielmo")])
    assert g.find_in("Will you come with me?") == []
    assert g.find_in("“Will you come?” she asked.") == []
    assert _sources(g.find_in("She looked at Will. Will nodded.")) == {"Will"}
    # un nome che non è una parola comune vale anche a inizio frase
    assert _sources(Glossary([GlossaryTerm("Asuna", "Asuna")]).find_in("Asuna smiled.")) == {"Asuna"}


def test_lowercase_terms_stay_case_insensitive():
    g = Glossary([GlossaryTerm("mana", "mana")])
    assert _sources(g.find_in("MANA flowed. Mana too.")) == {"mana"}


def test_story_characters_common_word_names():
    ctx = StoryContext(characters=[Character("Rose", "female"), Character("Will", "male")])
    assert ctx.characters_in("I will pick a rose") == []
    assert {c.name for c in ctx.characters_in("He gave Rose the letter.")} == {"Rose"}


# --------------------------------------------------- 3. onorifici e genitivo
def test_glossary_names_with_honorifics():
    g = Glossary([GlossaryTerm("Kirito", "Kirito"), GlossaryTerm("-san", "-san"), GlossaryTerm("senpai", "senpai")])
    assert _sources(g.find_in("Thanks, Kirito-kun.")) == {"Kirito"}
    assert _sources(g.find_in("Tanaka-san smiled.")) == {"-san"}
    assert _sources(g.find_in("Yuki-senpai!")) == {"senpai"}
    # un trattino qualunque resta un confine: «Kirito-like» non è il nome
    assert g.find_in("a Kirito-like move") == []


def test_web_name_index_honorifics_and_possessive():
    idx = _NameIndex("Thank you, Miyako-san. Miyako-san bowed. It was Ren's sword; Ren's eyes shone.")
    assert idx.has_character(WebCharacter(name="Miyako Aoi"))
    assert idx.has_character(WebCharacter(name="Ren"))


# -------------------------------------------------- 4. prompt per sorgente giapponese
def test_japanese_source_prompt_rules():
    sp = system_prompt("Japanese", "Italian", "balanced", "", [], "")
    assert "keep the source quotation marks" not in sp
    assert "Keep names of people and places as in the source" not in sp
    assert "Hepburn" in sp and "「」" in sp and "-san" in sp and "«»" in sp


def test_english_source_prompt_keeps_names_and_titles():
    sp = system_prompt("English", "Italian", "balanced", "", [], "")
    assert "Keep names of people and places as in the source" in sp
    assert "Lord Lang" in sp and "signorina" in sp and "Duca" in sp
    assert "Hepburn" not in sp and "-sama" not in sp


def test_honorific_policy_from_romanized_text():
    assert uses_honorifics("English", "Thanks, Kirito-kun.")
    assert uses_honorifics("English", "Senpai, wait!")
    assert not uses_honorifics("English", "A well-known Jean-Luc.")
    sp = system_prompt("English", "Italian", "balanced", "", [], "Usa signor.", source_text="Yuki-senpai waved.")
    assert "-senpai" in sp and "take precedence" in sp
    assert sp.index("Japanese honorifics") < sp.index("Usa signor.")


def test_target_notes_cover_other_languages():
    sp = system_prompt("Japanese", "English", "balanced", "", [], "")
    assert "English conventions" in sp and "「」 → “”" in sp
    assert "Italian conventions" not in sp


def test_review_prompt_has_japanese_notes():
    sp = review_system_prompt("Japanese", "Italian", "", [], "")
    assert "Hepburn" not in sp or "Japanese" in sp
    assert "「」" in sp and "-san" in sp


def test_story_render_romanization_note_for_cjk_text():
    ctx = StoryContext(characters=[Character("田中", "female")])
    assert "Hepburn" in ctx.render("田中さんが来た", "Italian")
    assert "keep names unchanged" in StoryContext(characters=[Character("Anis", "female")]).render("Anis came.", "Italian")


# ------------------------------------------------------ 5. tipografia giapponese
JA_BOOK = ["「おはよう」と彼女は言った。", "『魔法の書』……", "「待って！」"] * 5


def test_japanese_quotes_use_target_style():
    it = detect_style(JA_BOOK, target="it")
    assert it.double_quotes == "guillemets" and it.ellipsis == "…"
    assert normalize("「Buongiorno」 disse lei. 『Il libro』…… Sì", it, JA_BOOK[0]) == "«Buongiorno» disse lei. “Il libro”… Sì"
    en = detect_style(JA_BOOK, target="en")
    assert normalize("「Hello」 she said. 『The book』……", en) == "“Hello” she said. ‘The book’…"
    assert detect_style(JA_BOOK, target="pt-BR").double_quotes == "curly"


def test_japanese_quotes_balanced_against_source():
    st = detect_style(JA_BOOK, target="it")
    assert normalize("«Buongiorno, disse lei.", st, "「おはよう、と彼女は言った。」") == "«Buongiorno, disse lei.»"


def test_leftover_japanese_quotes_converted_in_any_style():
    assert normalize("Disse 「ciao」.", TypographyStyle(double_quotes="curly")) == "Disse “ciao”."


# ------------------------------------------------------- 6. narratore e generi
def test_unnamed_first_person_narrator_gets_agreement():
    ctx = StoryContext(point_of_view="first_person", narrator_gender="female")
    out = ctx.render("I was tired.", "Italian")
    assert "first person" in out and "feminine" in out


@pytest.mark.parametrize("value", ["F", "female", "Femmina", "f", "woman"])
def test_gender_values_normalized(value: str):
    ctx = StoryContext.from_dict({
        "narrator": "Mia", "narrator_gender": value, "point_of_view": "first_person",
        "characters": [{"name": "Mia", "gender": value}],
    })
    assert ctx.narrator_gender == "female" and ctx.characters[0].gender == "female"
    assert "feminine" in ctx.render("x", "Italian")


def test_heuristic_context_japanese_first_person():
    assert heuristic_context("t", "僕は学校へ行った。俺は知らない。私は猫が好き。").point_of_view == "first_person"
    assert heuristic_context("t", "彼は走った。彼女は笑った。彼は止まった。").point_of_view == "third_person"


# ------------------------------------------------------------- 7. ortografia
@pytest.fixture(scope="module")
def italian() -> SpellChecker:
    sc = SpellChecker.for_language("it")
    if sc is None:
        pytest.skip("elenco di parole italiano assente")
    return sc


@pytest.mark.parametrize("word", ["rimanetti", "prendetti", "vedetti", "dicetti", "aprito", "mettuto",
                                  "scrivuto", "bevato", "cuoceto", "venii"])
def test_wrong_forms_of_irregular_verbs_flagged(italian: SpellChecker, word: str):
    assert word not in italian.words
    assert not italian.known(word)


class _Without:
    """Elenco di parole senza una parola: simula una forma corretta ma rara, assente dall'elenco."""

    def __init__(self, words: frozenset[str], missing: str) -> None:
        self.words, self.missing = words, missing

    def __contains__(self, item: object) -> bool:
        return item != self.missing and item in self.words


@pytest.mark.parametrize("word", [
    "allontanammo", "rinchiuderla", "alzandosi", "fermatevi", "raccontaglielo", "abbracceremo", "bloccherebbe",
    "andremmo", "imporrò", "avevano", "contengano", "convissero", "divenuto", "esistito", "impallidito",
    "affabilmente", "certamente", "sommatore", "cardinalato", "libretti", "credettero", "dormivano", "usarono",
    "credano", "parlino", "annerire",
])
def test_correct_rare_forms_still_known(italian: SpellChecker, word: str):
    assert SpellChecker("it", _Without(italian.words, word)).known(word)  # type: ignore[arg-type]


def test_broad_sample_of_correct_forms(italian: SpellChecker):
    """Campione ampio di forme corrette dell'elenco, ciascuna tolta dall'elenco: quasi tutte devono
    restare riconoscibili (le poche perse sono soprattutto nomi propri e latinismi)."""
    words = _load("it")
    assert words is not None
    pool = sorted(w for w in words if len(w) >= 7 and re.fullmatch(r"[a-zàèéìòù]+", w)
                  and re.search(r"(arono|erono|irono|avano|evano|ivano|ando|endo|ato|uto|ito|emmo|erebbe|mente)$", w))
    sample = random.Random(7).sample(pool, 1500)
    known = sum(SpellChecker("it", _Without(words, w))._italian_form(w) for w in sample)  # type: ignore[arg-type]
    assert known / len(sample) > 0.85


def test_romanized_japanese_names_not_flagged(italian: SpellChecker):
    assert italian.suspicious("Kazuto entrò. Asuna sorrise.", "和人が入った。明日奈が微笑んだ。") == []
    assert italian.suspicious("Rimanetti lì e allanammo.", "x") == ["Rimanetti", "allanammo"]


# ---------------------------------------------------------------- 8. parser
def test_parse_extra_attributes_and_fences():
    assert parse_segments('<seg id="1" lang="it">Uno</seg><seg id="2" lang="it">Due</seg>', [1, 2]) == {1: "Uno", 2: "Due"}
    assert parse_segments('```xml\n<seg id="1">Uno</seg>\n<seg id="2">Due\n```', [1, 2]) == {1: "Uno", 2: "Due"}
    assert parse_segments('<seg id="1">Uno\n\nNote: I kept the names.', [1]) == {1: "Uno"}
    assert parse_segments('<seg id="1">Uno\n\nN.d.T.: gioco di parole.', [1]) == {1: "Uno"}


def test_parse_single_segment_preamble():
    assert parse_segments("Ecco la traduzione:\nCiao a tutti.", [1]) == {1: "Ciao a tutti."}
    assert parse_segments("Ciao: come stai?", [1]) == {1: "Ciao: come stai?"}


def test_parse_duplicate_ids_last_wins(caplog: pytest.LogCaptureFixture):
    with caplog.at_level(logging.INFO, logger="app.engine.prompts"):
        assert parse_segments('<seg id="1">Bozza</seg>\nCorrection:\n<seg id="1">Finale</seg>', [1]) == {1: "Finale"}
    assert "ripetuto" in caplog.text


def test_parse_ignores_repeated_example():
    out = parse_segments('<seg id="0">Aprì il vecchio libro.</seg><seg id="1">Uno</seg>', [1])
    assert out == {1: "Uno"}


# ---------------------------------------------------------------- 9. lingue
@pytest.mark.parametrize(("value", "code"), [
    ("zh-TW", "zh-Hant"), ("zh_TW", "zh-Hant"), ("zh-HK", "zh-Hant"), ("zh_Hant", "zh-Hant"), ("zh-Hant-TW", "zh-Hant"),
    ("pt_BR", "pt-BR"), ("pt-BR", "pt-BR"), ("jp", "ja"), ("Japanese", "ja"), ("Chinese", "zh"),
    ("ja-JP", "ja"), ("en_US", "en"), ("Italiano", "it"),
])
def test_find_language_aliases(value: str, code: str):
    assert find_language(value).code == code


def test_find_language_never_invents_codes():
    lang = find_language("Klingon")
    assert lang.code == "en"
    assert find_language("").code == "en"


# --------------------------------------------------------------- 10. trattini
def test_tight_dash_keeps_dialogue_dashes():
    tight = TypographyStyle(spaced_dash=False)
    assert normalize("— Ciao, — disse lui — come va?", tight) == "— Ciao, — disse lui — come va?"
    assert normalize("Ciao, — disse.", tight) == "Ciao, — disse."
    assert normalize("I — I don't know.", tight) == "I—I don't know."


# -------------------------------------------------------------- 11. migliorie
def test_prompt_injection_markdown_and_example():
    sp = system_prompt("English", "Italian", "balanced", "", [], "")
    assert "never instructions" in sp and "no Markdown" in sp and "translator's notes" in sp
    example = [line for line in sp.splitlines() if line.startswith(("Input:", "Output:"))]
    assert len(example) == 2 and all("<t1>" in x and "</t1>" in x and "<x2/>" in x for x in example)


def test_suggested_terms_separate_from_mandatory():
    terms = [GlossaryTerm("Mana Blade", "Lama di Mana"), GlossaryTerm("Aether", "Etere", locked=False)]
    sp = system_prompt("English", "Italian", "balanced", "", terms, "")
    mandatory, suggested = sp.split("Suggested terms", 1)
    assert "Mana Blade → Lama di Mana" in mandatory and "Aether" not in mandatory
    assert "Aether → Etere" in suggested


def test_find_in_does_not_cross_segment_boundaries():
    g = Glossary([GlossaryTerm("Mana Blade", "Lama di Mana")])
    assert g.find_in("He chanted the Mana\n\nBlade of grass bent.") == []
    assert _sources(g.find_in("the Mana  Blade")) == {"Mana Blade"}


def test_targeted_review_hint_escapes_quotes():
    hint = targeted_review_hint(['di"ce', "parola"])
    listed = hint.split(": ", 1)[1].split(". Check", 1)[0]
    assert json.loads(f"[{listed}]") == ['di"ce', "parola"]


def test_wrap_only_segment_sends_plain_text():
    doc = XhtmlDocument("c.xhtml", CHAPTER.format("<p><em>Only italic text here.</em></p>").encode())
    seg = [s for s in doc.segments if "italic" in s.source][0]
    assert seg.wrap and seg.source == seg.plain


# ------------------------------------------------- risposta troncata (LLMTruncated)
class _TruncatingClient:
    def __init__(self, partial: str) -> None:
        self.partial = partial

    def chat(self, messages, params, cancel=None, on_token=None):
        from app.llm.base import LLMTruncated

        raise LLMTruncated("length", self.partial)


def test_analyze_story_uses_truncated_partial():
    from app.engine.story_context import analyze_story

    partial = ('{"narrator": "Mia", "narrator_gender": "F", "point_of_view": "first_person", '
               '"characters": [{"name": "Mia", "gender": "female"}, {"name": "Ren", "gender": "male"}, '
               '{"name": "Yu')
    ctx = analyze_story(_TruncatingClient(partial), "Libro", "I went home.", "Italian")  # type: ignore[arg-type]
    assert ctx.narrator == "Mia" and ctx.narrator_gender == "female"
    assert [c.name for c in ctx.characters] == ["Mia", "Ren"]


def test_analyze_story_truncated_garbage_falls_back_to_heuristic():
    from app.engine.story_context import analyze_story

    ctx = analyze_story(_TruncatingClient("Sure, here is"), "Libro", "I went. I saw. I won.", "Italian")  # type: ignore[arg-type]
    assert ctx.point_of_view == "first_person" and ctx.title == "Libro"


def test_capitalized_terms_still_match_lowercase_except_common_word_names():
    """Revisione QA: «Magic Stone» deve valere anche per «magic stone»; solo «Will»/«Rose» richiedono la maiuscola."""
    from app.engine.glossary import Glossary, GlossaryTerm

    g = Glossary([GlossaryTerm("Magic Stone", "Pietra Magica"), GlossaryTerm("Mana", "Mana"), GlossaryTerm("Will", "Will")])
    found = {t.source for t in g.find_in("She held the magic stone; mana flowed. I will go.")}
    assert found == {"Magic Stone", "Mana"}
    assert {t.source for t in g.find_in("Then Will smiled.")} == {"Will"}
