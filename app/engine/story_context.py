"""Contesto della storia (narratore, genere dei personaggi, note) e analisi automatica."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import logging
from pathlib import Path
import re
from typing import Any

from app.llm.base import GenParams, LLMClient

log = logging.getLogger(__name__)

GENDERS = {"male": "M", "female": "F", "unknown": "?", "m": "M", "f": "F", "maschio": "M", "femmina": "F"}
_STOPWORDS = {"von", "van", "de", "di", "il", "la", "le", "el", "count", "lord", "lady", "sir", "king", "queen", "prince",
              "princess", "duke", "the", "of", "mr", "mrs", "miss", "dr", "san", "saint"}


@dataclass(slots=True)
class Character:
    name: str
    gender: str = "unknown"  # male | female | unknown
    aliases: list[str] = field(default_factory=list)
    note: str = ""
    source: str = ""  # vuoto = libro/utente; altrimenti fonte online (AniList, Fandom)


@dataclass(slots=True)
class StoryContext:
    title: str = ""
    narrator: str = ""
    narrator_gender: str = "unknown"
    point_of_view: str = "unknown"  # first_person | third_person | mixed | unknown
    characters: list[Character] = field(default_factory=list)
    terms: dict[str, str] = field(default_factory=dict)  # termini suggeriti (sorgente -> traduzione)
    style_notes: str = ""
    summary: str = ""
    # ricerca online (condivisa tra i volumi della serie)
    search_title: str = ""  # titolo da cercare se diverso da quello del libro
    wiki_url: str = ""  # wiki Fandom della serie (facoltativa: altrimenti viene cercata)
    web_sources: list[str] = field(default_factory=list)

    # -------------------------------------------------------------- serialize
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> StoryContext:
        chars = []
        for raw in data.get("characters", []) or []:
            if isinstance(raw, str):
                raw = {"name": raw}
            if not isinstance(raw, dict) or not str(raw.get("name", "")).strip():
                continue
            gender = str(raw.get("gender", "unknown")).strip().lower()
            gender = {"m": "male", "f": "female", "maschio": "male", "femmina": "female"}.get(gender, gender)
            chars.append(
                Character(
                    name=str(raw["name"]).strip(),
                    gender=gender if gender in ("male", "female") else "unknown",
                    aliases=[str(a).strip() for a in raw.get("aliases", []) or [] if str(a).strip()],
                    note=str(raw.get("note", "")),
                    source=str(raw.get("source", "")),
                )
            )
        # de-duplicazione (il vecchio formato ripeteva più volte gli stessi dati)
        unique: dict[str, Character] = {}
        for c in chars:
            unique.setdefault(c.name.casefold(), c)
        terms = data.get("terms") or data.get("glossary") or {}
        if not isinstance(terms, dict):
            terms = {}
        # nella v1 il "glossary" del contesto conteneva definizioni lunghe, non traduzioni: scartate
        terms = {str(k): str(v) for k, v in terms.items() if len(str(v)) <= 60}
        pov = str(data.get("point_of_view", "unknown"))
        return cls(
            title=str(data.get("title", "")),
            narrator=str(data.get("narrator", "") if data.get("narrator") not in (None, "unknown") else ""),
            narrator_gender=str(data.get("narrator_gender", "unknown")).lower(),
            point_of_view=pov if pov in ("first_person", "third_person", "mixed") else "unknown",
            characters=list(unique.values()),
            terms=terms,
            style_notes=str(data.get("style_notes", "")),
            summary=str(data.get("summary", "")),
            search_title=str(data.get("search_title", "")),
            wiki_url=str(data.get("wiki_url", "")),
            web_sources=[str(u) for u in data.get("web_sources", []) or [] if str(u).strip()],
        )

    @classmethod
    def load(cls, path: Path) -> StoryContext | None:
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls.from_dict(data) if isinstance(data, dict) else None
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("Contesto storia illeggibile %s: %s", path, exc)
            return None

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")

    @property
    def is_empty(self) -> bool:
        return not (self.narrator or self.characters or self.style_notes or self.point_of_view != "unknown")

    # ---------------------------------------------------------------- prompt
    def _name_index(self) -> dict[str, Character]:
        """Mappa nome/alias/nome proprio → personaggio, escludendo token ambigui."""
        index: dict[str, Character] = {}
        ambiguous: set[str] = set()
        for c in self.characters:
            keys = {c.name, *c.aliases}
            for part in re.split(r"[\s·]+", c.name):
                if len(part) > 2 and part.lower() not in _STOPWORDS:
                    keys.add(part)
            for k in keys:
                kf = k.casefold()
                if kf in index and index[kf] is not c and index[kf].gender != c.gender:
                    ambiguous.add(kf)
                index.setdefault(kf, c)
        for k in ambiguous:
            index.pop(k, None)
        return index

    def characters_in(self, text: str) -> list[Character]:
        index = self._name_index()
        found: list[Character] = []
        for key, char in index.items():
            if char in found:
                continue
            if re.search(rf"(?<!\w){re.escape(key)}(?!\w)", text, re.IGNORECASE):
                found.append(char)
        return found

    def render(self, text: str, target_language: str) -> str:
        lines: list[str] = []
        if self.title:
            lines.append(f"Book: {self.title}")
        if self.point_of_view == "first_person" and self.narrator:
            g = self.narrator_gender
            agreement = ""
            if g in ("male", "female"):
                agreement = f" The narrator is {g}: every first-person form (\"I\") must use {'masculine' if g == 'male' else 'feminine'} grammatical agreement in {target_language}."
            lines.append(f"Narration: first person, narrated by {self.narrator}.{agreement}")
        elif self.point_of_view == "third_person":
            lines.append("Narration: third person.")
        chars = self.characters_in(text)
        if chars:
            parts = []
            for c in chars[:20]:
                aka = f" (also: {', '.join(c.aliases)})" if c.aliases else ""
                gender = {"male": "male", "female": "female"}.get(c.gender, "gender unknown")
                note = f" – {c.note}" if c.note else ""
                parts.append(f"- {c.name}{aka}: {gender}{note}")
            lines.append("Characters in this passage (keep names unchanged, use correct gender agreement):")
            lines.extend(parts)
        if self.style_notes:
            lines.append(f"Style notes: {self.style_notes}")
        return "\n".join(lines)


# ------------------------------------------------------------------ analyzer
ANALYSIS_PROMPT = """You are an assistant that prepares a translation brief for a novel.
Read the excerpt and reply with ONLY a JSON object (no markdown) using this schema:
{
  "narrator": "name of the first-person narrator or empty string",
  "narrator_gender": "male|female|unknown",
  "point_of_view": "first_person|third_person|mixed",
  "characters": [{"name": "Full Name", "aliases": ["nickname"], "gender": "male|female|unknown"}],
  "terms": {"recurring invented/fantasy term in the source language": "suggested translation in TARGET_LANGUAGE"},
  "style_notes": "one or two sentences on tone and register",
  "summary": "two sentences summary"
}
Rules: list at most 25 important characters; infer gender only when clearly stated by pronouns or context;
for "terms" include at most 30 world-specific terms (magic, titles, places, organizations); do not include ordinary words."""


def _extract_json(text: str) -> dict[str, Any] | None:
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    chunk = text[start : end + 1]
    for candidate in (chunk, re.sub(r",\s*([}\]])", r"\1", chunk)):
        try:
            data = json.loads(candidate)
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            continue
    return None


REFERENCE_RULES = """
You also receive REFERENCE information gathered online (fan wikis, anime/manga databases). Use it to:
- spell character names and aliases exactly as the reference does and to fill in genders the excerpt leaves unclear;
- reuse the official TARGET_LANGUAGE names/titles when the reference gives them;
- suggest translations for the world-specific terms listed there that also appear in the excerpt.
The reference may cover later volumes: never list characters or terms that do not appear in the excerpt,
and when the excerpt clearly contradicts the reference, trust the excerpt."""


def analyze_story(client: LLMClient, title: str, sample_text: str, target_language: str,
                  reference: str = "") -> StoryContext:
    prompt = ANALYSIS_PROMPT.replace("TARGET_LANGUAGE", target_language)
    user = f"Title: {title}\n\n"
    if reference.strip():
        prompt += REFERENCE_RULES.replace("TARGET_LANGUAGE", target_language)
        user += f"REFERENCE (online, may contain later-volume information):\n{reference.strip()}\n\n"
    user += f"Excerpt:\n{sample_text}"
    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": user},
    ]
    raw = client.chat(messages, GenParams(temperature=0.1, max_tokens=2500))
    data = _extract_json(raw)
    if data is None:
        log.warning("Analisi storia: risposta non JSON, uso euristica")
        return heuristic_context(title, sample_text)
    ctx = StoryContext.from_dict(data)
    ctx.title = title
    return ctx


def heuristic_context(title: str, text: str) -> StoryContext:
    first = len(re.findall(r"\b(I|me|my|mine|myself)\b", text))
    third = len(re.findall(r"\b(he|she|his|her|him)\b", text, re.IGNORECASE))
    return StoryContext(title=title, point_of_view="first_person" if first > third else "third_person")
