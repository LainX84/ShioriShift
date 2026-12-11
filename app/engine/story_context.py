"""Contesto della storia (narratore, genere dei personaggi, note) e analisi automatica."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import logging
from pathlib import Path
import re
from typing import Any

from app.engine.glossary import CJK_RE, is_ambiguous_occurrence, term_pattern
from app.llm.base import GenParams, LLMClient, LLMTruncated

log = logging.getLogger(__name__)

GENDERS = {"male": "M", "female": "F", "unknown": "?", "m": "M", "f": "F", "maschio": "M", "femmina": "F"}
# Valori di genere accettati (analisi del modello, file scritti a mano, wiki) → valore canonico
GENDER_MAP = {
    "male": "male", "m": "male", "man": "male", "boy": "male", "masculine": "male", "maschio": "male",
    "maschile": "male", "uomo": "male", "ragazzo": "male", "maschi": "male",
    "female": "female", "f": "female", "woman": "female", "girl": "female", "feminine": "female",
    "femmina": "female", "femminile": "female", "donna": "female", "ragazza": "female", "femmine": "female",
}


def normalize_gender(value: Any) -> str:
    """"F", "Female", "femmina"… → "female"; valori sconosciuti → "unknown"."""
    return GENDER_MAP.get(str(value or "").strip().strip(".").lower(), "unknown")

_STOPWORDS = {"von", "van", "de", "di", "il", "la", "le", "el", "count", "lord", "lady", "sir", "king", "queen", "prince",
              "princess", "duke", "the", "of", "mr", "mrs", "miss", "dr", "san", "saint"}


@dataclass(slots=True)
class Character:
    name: str
    gender: str = "unknown"  # male | female | unknown
    aliases: list[str] = field(default_factory=list)
    note: str = ""
    source: str = ""  # vuoto = libro/utente; altrimenti fonte online (AniList, Fandom)


# --------------------------------------------------------- narratore del capitolo
# Intestazioni che cambiano il punto di vista: «—Miyuki’s Perspective—», «(Ai’s POV)», «Side: Kondo»,
# «Kondo side», «School Rooftop (Miyuki’s Perspective)», «＜美雪視点＞», «〜美雪side〜».
_POV_STRIP = " \t—–―-~〜～*※•·=_[](){}<>＜＞【】〔〕「」『』《》〈〉\"“”'‘’:：|"
_POV_EN = re.compile(
    r"^(?:.*?\(\s*)?(?P<name>[^()]{1,60}?)\s*[’'`]\s*s?\s+(?:point\s+of\s+view|perspective|pov|side|view)\s*\)?$",
    re.IGNORECASE,
)
_POV_PREFIX = re.compile(r"^(?:pov|side|point\s+of\s+view|perspective)\s*[:：\-–—]\s*(?P<name>.{1,60})$", re.IGNORECASE)
_POV_SUFFIX = re.compile(r"^(?P<name>[^\s].{0,58}?)\s+(?:side|pov)$", re.IGNORECASE)
_POV_JA = re.compile(r"^(?P<name>[^\s].{0,30}?)\s*(?:視点|サイド|side|ｓｉｄｅ)$|^(?:side|サイド)\s*[:：]?\s*(?P<name2>.{1,30})$",
                     re.IGNORECASE)
_POV_MAX_LEN = 90


def pov_label(text: str) -> str | None:
    """Nome del narratore se il paragrafo è un'intestazione di cambio di punto di vista, altrimenti None.

    Vale solo per righe brevi che sono per intero un'intestazione: «It was Miyuki's perspective.» (frase con il
    punto) non conta."""
    raw = re.sub(r"\s+", " ", text or "").strip()
    if not raw or len(raw) > _POV_MAX_LEN or raw[-1:] in ".!?。！？":
        return None
    inner = raw.strip(_POV_STRIP)
    if not inner:
        return None
    for rx in (_POV_EN, _POV_PREFIX, _POV_SUFFIX, _POV_JA):
        m = rx.match(inner)
        if m:
            name = (m.groupdict().get("name") or m.groupdict().get("name2") or "").strip(_POV_STRIP)
            if not name or len(name.split()) > 8:
                continue
            # «Side: Kondo» / «Kondo side» senza il genitivo: solo nomi propri (parole con l'iniziale maiuscola),
            # altrimenti «I looked from her side» sembrerebbe un'intestazione
            if rx is not _POV_EN and not _looks_like_name(name):
                continue
            return name
    return None


def _looks_like_name(text: str) -> bool:
    words = text.split()
    if CJK_RE.search(text):
        return len(text) <= 20
    return 0 < len(words) <= 4 and all(w[:1].isupper() or w[:1].isdigit() for w in words)


# Ruoli che dicono il genere di un narratore non presente tra i personaggi («Kondo's Father», «Aida Mother»).
_ROLE_GENDER = {
    "father": "male", "dad": "male", "papa": "male", "brother": "male", "son": "male", "husband": "male",
    "boyfriend": "male", "grandfather": "male", "grandpa": "male", "uncle": "male", "nephew": "male", "man": "male",
    "boy": "male", "king": "male", "prince": "male", "duke": "male", "count": "male", "baron": "male", "lord": "male",
    "sir": "male", "mr": "male", "mister": "male", "gentleman": "male",
    "mother": "female", "mom": "female", "mum": "female", "mama": "female", "sister": "female", "daughter": "female",
    "wife": "female", "girlfriend": "female", "grandmother": "female", "grandma": "female", "aunt": "female",
    "niece": "female", "woman": "female", "girl": "female", "queen": "female", "princess": "female",
    "duchess": "female", "countess": "female", "baroness": "female", "lady": "female", "madam": "female",
    "mrs": "female", "ms": "female", "miss": "female",
}


def role_gender(label: str) -> str:
    """Genere detto da un ruolo nell'etichetta («Kondo's Father» → male); "unknown" se non ce n'è uno solo."""
    found = {_ROLE_GENDER[w] for w in re.findall(r"[a-z]+", label.casefold()) if w in _ROLE_GENDER}
    return found.pop() if len(found) == 1 else "unknown"


@dataclass(frozen=True, slots=True)
class PovNarrator:
    """Narratore di una parte del libro diverso dal narratore principale."""

    label: str  # come scritto nell'intestazione («Department Head Tachibana»)
    name: str  # personaggio riconosciuto («Tachibana») oppure l'etichetta
    gender: str = "unknown"  # male | female | unknown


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
    # onorifici giapponesi (-san, -kun, -senpai…): "keep" li mantiene, "adapt" li rende nella lingua d'arrivo
    honorifics: str = "keep"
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
            chars.append(
                Character(
                    name=str(raw["name"]).strip(),
                    gender=normalize_gender(raw.get("gender")),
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
            narrator_gender=normalize_gender(data.get("narrator_gender")),
            point_of_view=pov if pov in ("first_person", "third_person", "mixed") else "unknown",
            characters=list(unique.values()),
            terms=terms,
            style_notes=str(data.get("style_notes", "")),
            summary=str(data.get("summary", "")),
            honorifics="adapt" if str(data.get("honorifics", "keep")) == "adapt" else "keep",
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
    def _name_index(self) -> dict[str, tuple[str, Character]]:
        """Mappa nome/alias/nome proprio (casefold) → (grafia originale, personaggio), senza token ambigui."""
        index: dict[str, tuple[str, Character]] = {}
        ambiguous: set[str] = set()
        for c in self.characters:
            keys = {c.name, *c.aliases}
            for part in re.split(r"[\s·・]+", c.name):
                if (len(part) > 2 or CJK_RE.search(part) and len(part) >= 2) and part.lower() not in _STOPWORDS:
                    keys.add(part)
            for k in keys:
                k = k.strip()
                if not k:
                    continue
                kf = k.casefold()
                if kf in index and index[kf][1] is not c and index[kf][1].gender != c.gender:
                    ambiguous.add(kf)
                index.setdefault(kf, (k, c))
        for k in ambiguous:
            index.pop(k, None)
        return index

    def characters_in(self, text: str) -> list[Character]:
        """Personaggi nominati nel testo: stesse regole del glossario (CJK come sottostringa,
        iniziale maiuscola obbligatoria, onorifici col trattino, «Will»/«Rose» a inizio frase ignorati)."""
        found: list[Character] = []
        for key, char in self._name_index().values():
            if char in found:
                continue
            if any(not is_ambiguous_occurrence(key, text, m) for m in term_pattern(key).finditer(text)):
                found.append(char)
        return found

    def _character_for(self, name: str) -> Character | None:
        """Personaggio a cui si riferisce un nome (anche solo il nome proprio o un alias)."""
        index = self._name_index()
        hit = index.get(name.strip().casefold())
        if hit:
            return hit[1]
        parts = [p for p in re.split(r"[\s·・]+", name.strip()) if p and p.casefold() not in _STOPWORDS]
        for part in parts:
            hit = index.get(part.casefold())
            if hit:
                return hit[1]
        # nomi propri brevi («Ai»), esclusi dall'indice perché ambigui nel testo: in un'intestazione valgono
        # se corrispondono a una parola del nome di un solo personaggio
        for part in parts:
            if not part[:1].isupper() and not CJK_RE.search(part):
                continue
            owners = [c for c in self.characters
                      if part.casefold() in {w.casefold() for w in re.split(r"[\s·・]+", c.name)}]
            if len(owners) == 1:
                return owners[0]
        return None

    def resolve_pov(self, label: str) -> PovNarrator | None:
        """Narratore di un'intestazione di punto di vista; None se è il narratore principale.

        «Tachibana, Club President», «Department Head Tachibana», «A certain location (Ugaki)»: si prova
        l'etichetta intera, poi ogni pezzo separato da virgole, due punti o parentesi, poi parola per parola."""
        label = label.strip()
        # «From the Club President», «A certain Literature Club member»: conta il ruolo, non l'articolo
        core = re.sub(r"^(?:from\s+)?(?:a\s+certain\s+|the\s+|a\s+)?", "", label, flags=re.IGNORECASE).strip() or label
        pieces = [label, core, *(p.strip() for p in re.split(r"[,:：()（）・·]", label) if p.strip())]
        char: Character | None = None
        index = self._name_index()
        exact = index.get(label.casefold()) or index.get(core.casefold())
        role = role_gender(label)
        if exact is not None:
            char = exact[1]
        elif role != "unknown":
            # «Kondo's Father», «Aida Mother»: narra un parente, non il personaggio nominato
            return PovNarrator(label, label, role)
        else:
            for piece in pieces:
                char = self._character_for(piece)
                if char is not None:
                    break
        if char is not None and self.narrator:
            main = self._character_for(self.narrator)
            if char is main or char.name.casefold() == self.narrator.strip().casefold():
                return None
        elif char is None and self.narrator:
            main_names = {self.narrator.casefold(), *(p.casefold() for p in self.narrator.split())}
            if label.casefold() in main_names:
                return None
        if char is None:
            return PovNarrator(label, label, "unknown")
        gender = normalize_gender(char.gender)
        return PovNarrator(label, char.name, gender if gender != "unknown" else role)

    def render(self, text: str, target_language: str, pov: PovNarrator | None = None) -> str:
        lines: list[str] = []
        if self.title:
            lines.append(f"Book: {self.title}")
        if pov is not None:
            lines.append(pov_narration(pov, target_language, self.narrator))
        elif self.point_of_view == "first_person":
            g = normalize_gender(self.narrator_gender)
            agreement = ""
            if g in ("male", "female"):
                agreement = f" The narrator is {g}: every first-person form (\"I\") must use {'masculine' if g == 'male' else 'feminine'} grammatical agreement in {target_language}."
            by = f", narrated by {self.narrator}" if self.narrator else ""
            lines.append(f"Narration: first person{by}.{agreement}")
        elif self.point_of_view == "third_person":
            lines.append("Narration: third person.")
        chars = self.characters_in(text)
        if chars:
            parts = []
            for c in chars[:20]:
                aka = f" (also: {', '.join(c.aliases)})" if c.aliases else ""
                gender = {"male": "male", "female": "female"}.get(normalize_gender(c.gender), "gender unknown")
                note = f" – {c.note}" if c.note else ""
                parts.append(f"- {c.name}{aka}: {gender}{note}")
            if CJK_RE.search(text):
                lines.append("Characters in this passage (write names as listed here; names in Japanese script "
                             "are romanized with Hepburn; use correct gender agreement):")
            else:
                lines.append("Characters in this passage (keep names unchanged, use correct gender agreement):")
            lines.extend(parts)
        if self.style_notes:
            lines.append(f"Style notes: {self.style_notes}")
        return "\n".join(lines)


def pov_narration(pov: PovNarrator, target_language: str, main_narrator: str = "") -> str:
    """Riga del prompt per una parte narrata da un altro personaggio (cambio di punto di vista)."""
    who = pov.name if pov.name == pov.label else f"{pov.name} (\"{pov.label}\")"
    not_main = f", not by the main narrator {main_narrator}" if main_narrator else ""
    line = f"Narration: this part is told by {who}{not_main}; first-person sentences (\"I\") are {pov.name} speaking."
    if pov.gender in ("male", "female"):
        form = "masculine" if pov.gender == "male" else "feminine"
        return (f"{line} {pov.name} is {pov.gender}: every first-person form must use {form} grammatical "
                f"agreement in {target_language} (past participles, adjectives, nouns referring to the narrator).")
    return (f"{line} The narrator's gender is not given: work it out from the text (how others address them, "
            "pronouns, context) and do not assume the main narrator's gender.")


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


def _extract_truncated_json(text: str) -> dict[str, Any] | None:
    """JSON tagliato a metà: si torna all'ultimo elemento completo e si chiudono le parentesi aperte."""
    text = re.sub(r"^```(?:json)?", "", text.strip()).strip()
    start = text.find("{")
    if start == -1:
        return None
    text = text[start:]
    # possibili punti di taglio: dopo ogni chiusura di valore («}», «]», «"», cifra) seguita da virgola
    cuts = [m.start() for m in re.finditer(r'(?<=["}\]\d])\s*,', text)]
    for cut in reversed(cuts[-40:]):
        chunk = text[:cut]
        stack: list[str] = []
        in_str = esc = False
        for ch in chunk:
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch in "{[":
                stack.append("}" if ch == "{" else "]")
            elif ch in "}]" and stack:
                stack.pop()
        if in_str:
            continue
        try:
            data = json.loads(chunk + "".join(reversed(stack)))
        except json.JSONDecodeError:
            continue
        return data if isinstance(data, dict) else None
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
    try:
        raw = client.chat(messages, GenParams(temperature=0.1, max_tokens=2500))
    except LLMTruncated as exc:
        # risposta tagliata dal limite di token: si prova a recuperare il JSON parziale
        log.warning("Analisi storia: risposta troncata, provo a usare la parte ricevuta")
        raw = exc.partial
    data = _extract_json(raw) or _extract_truncated_json(raw)
    if data is None:
        log.warning("Analisi storia: risposta non JSON, uso euristica")
        return heuristic_context(title, sample_text)
    ctx = StoryContext.from_dict(data)
    ctx.title = title
    return ctx


# pronomi di prima persona giapponesi (私/僕/俺/あたし/わたし/ぼく/おれ) e di terza (彼/彼女)
_JA_FIRST = re.compile(r"私|僕|俺|あたし|わたし|ぼく|おれ")
_JA_THIRD = re.compile(r"彼女?")


def heuristic_context(title: str, text: str) -> StoryContext:
    first = len(re.findall(r"\b(I|me|my|mine|myself)\b", text)) + len(_JA_FIRST.findall(text))
    third = len(re.findall(r"\b(he|she|his|her|him)\b", text, re.IGNORECASE)) + len(_JA_THIRD.findall(text))
    return StoryContext(title=title, point_of_view="first_person" if first > third else "third_person")
