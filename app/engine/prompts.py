"""Costruzione dei prompt. Brevi e chiari: i modelli piccoli seguono meglio poche regole precise
che lunghe liste ripetitive (nella v1 il prompt superava i 2000 token con relazioni duplicate)."""

from __future__ import annotations

import re

from app.engine.glossary import GlossaryTerm

QUALITY_STYLE = {
    "fast": "Translate accurately and naturally.",
    "balanced": "Write natural, fluent prose with the quality of a published translation, while staying faithful to the source.",
    "quality": (
        "Write natural, idiomatic, publication-quality prose. Restructure sentences when the literal form would sound "
        "unnatural, but never change meaning, never omit details and never add content."
    ),
}

LANGUAGE_NOTES = {
    "Italian": (
        "Italian conventions: use correct gender and number agreement; render English dialogue naturally "
        "(keep the source quotation marks); translate honorifics and titles consistently; use 'tu'/'lei' "
        "consistently with the relationship between characters."
    ),
}


def system_prompt(
    source_language: str,
    target_language: str,
    quality: str,
    story_block: str,
    glossary_terms: list[GlossaryTerm],
    custom_instructions: str,
) -> str:
    parts = [
        f"You are an expert literary translator from {source_language} to {target_language}.",
        QUALITY_STYLE.get(quality, QUALITY_STYLE["balanced"]),
        "",
        "Format rules (mandatory):",
        '1. The input is a list of segments like <seg id="3">text</seg>. Return EVERY segment, with the same id, '
        "in the same order, each translated in full. Never merge, split, skip or reorder segments.",
        "2. Inline tags such as <t1>…</t1> and <x2/> mark formatting and must be kept: put each tag pair around the "
        "translated words that correspond to the original ones. Do not add, remove or renumber tags.",
        "3. Output only the translated segments. No comments, notes, explanations or translator remarks.",
        "4. Keep names of people and places as in the source unless the glossary says otherwise.",
        f"5. Every segment must be in {target_language}, including headings, captions and short lines.",
    ]
    note = LANGUAGE_NOTES.get(target_language)
    if note:
        parts += ["", note]
    if story_block:
        parts += ["", "Story context:", story_block]
    if glossary_terms:
        parts += ["", "Glossary (mandatory; adapt capitalization, gender and plural to the sentence):"]
        for t in glossary_terms:
            if t.keep_unchanged:
                parts.append(f"- {t.source} → keep as \"{t.source}\"")
            else:
                parts.append(f"- {t.source} → {t.target}")
    if custom_instructions.strip():
        parts += ["", "Additional instructions from the user:", custom_instructions.strip()]
    return "\n".join(parts)


def user_prompt(segments: list[tuple[int, str]], previous: list[str], target_language: str) -> str:
    out: list[str] = []
    if previous:
        out.append("Preceding text, already translated (context only, do NOT output it):")
        out.extend(f"> {p}" for p in previous)
        out.append("")
    out.append(f"Translate into {target_language}:")
    out.extend(f'<seg id="{i}">{text}</seg>' for i, text in segments)
    return "\n".join(out)


def review_system_prompt(source_language: str, target_language: str, story_block: str) -> str:
    parts = [
        f"You are a senior editor reviewing a {source_language} → {target_language} literary translation.",
        "For each segment you receive the source (<src id>) and the draft translation (<seg id>).",
        "Fix mistranslations, omissions, wrong gender/number agreement, unnatural phrasing and typos. "
        "If a draft is already good, return it unchanged.",
        'Return ONLY the corrected segments as <seg id="N">…</seg>, same ids and order, keeping every tag like <t1>…</t1> and <x2/>.',
    ]
    if story_block:
        parts += ["", "Story context:", story_block]
    return "\n".join(parts)


def review_user_prompt(items: list[tuple[int, str, str]]) -> str:
    lines = []
    for i, src, draft in items:
        lines.append(f'<src id="{i}">{src}</src>')
        lines.append(f'<seg id="{i}">{draft}</seg>')
    return "\n".join(lines)


_SEG_RE = re.compile(
    r"<seg\s+id\s*=\s*[\"']?(\d+)[\"']?\s*>(.*?)(?:<\s*/\s*seg\s*>|(?=<\s*/?\s*seg\b)|\Z)", re.DOTALL | re.IGNORECASE
)
# Chiusura </seg> rimasta a metà in fondo al segmento: "…</", "…</s", "…</se", "…</seg", "…<".
# Succede soprattutto dopo "…": alcuni tokenizer (es. Gemma) fondono "…</" in un solo token.
_PARTIAL_CLOSE_RE = re.compile(r"\s*<\s*/?\s*(?:s(?:e(?:g)?)?)?\s*$", re.IGNORECASE)


def clean_segment(value: str) -> str:
    """Toglie i resti del marcatore <seg> che il modello lascia attaccati al testo."""
    value = value.strip()
    prev = None
    while prev != value:
        prev = value
        value = _PARTIAL_CLOSE_RE.sub("", value).rstrip()
    return value


def parse_segments(text: str, expected_ids: list[int]) -> dict[int, str]:
    found: dict[int, str] = {}
    for m in _SEG_RE.finditer(text):
        idx = int(m.group(1))
        value = clean_segment(m.group(2))
        if idx in expected_ids and idx not in found and value:
            found[idx] = value
    if not found and len(expected_ids) == 1:
        cleaned = clean_segment(re.sub(r"</?seg[^>]*>", "", text))
        if cleaned:
            found[expected_ids[0]] = cleaned
    return found
