"""Glossario: termini globali (config/glossary.json) e specifici del libro/serie."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import logging
from pathlib import Path
import re

log = logging.getLogger(__name__)

# Caratteri CJK (kana, kanji, hangul, katakana a mezza larghezza): niente spazi tra le parole,
# quindi i termini si cercano come sottostringhe, senza confini di parola.
_CJK_CHARS = "\u3040-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af\uff66-\uff9f"
CJK_RE = re.compile(f"[{_CJK_CHARS}]")

# Onorifici giapponesi romanizzati che possono seguire un nome col trattino («Kirito-kun»).
HONORIFICS = (
    "oneesan", "oniisan", "neesan", "niisan", "senpai", "sensei", "chama", "chan", "sama", "dono",
    "nee", "nii", "san", "kun", "tan", "han", "shi",
)
HONORIFIC_RE = rf"(?:{'|'.join(HONORIFICS)})"
_HONORIFIC_SUFFIX = rf"(?=-{HONORIFIC_RE}(?![\w]))"

# Nomi propri che in inglese sono anche parole comuni («Will», «Rose», «Hope»…): a inizio frase
# l'iniziale maiuscola non dice nulla, quindi lì l'occorrenza non conta come nome.
COMMON_WORD_NAMES = frozenset(
    """will rose hope grace mark faith joy may june april august bill pat sue rob jack frank lily daisy ruby
    amber iris violet dawn eve summer autumn sky river hunter chase drew gene art ray rich sandy penny holly
    ivy jade crystal pearl star angel honey sunny rusty buck dean guy lance miles nick norm rocky grant
    hazel heather olive poppy sage cliff dale glen heath brook mercy charity patience prudence constance
    honor justice destiny harmony melody serenity trinity unity liberty bliss cherry ginger sterling ash
    birch rowan reed robin wren jay hawk wolf fox bear""".split()
)
_SENTENCE_END = ".!?…。！？"


def at_sentence_start(text: str, pos: int) -> bool:
    """La posizione ``pos`` è all'inizio di una frase (dopo virgolette, parentesi e trattini)."""
    before = re.sub(r"<[^>]+>", "", text[:pos]).rstrip(" \t\"“”‘'«»「」『』([—–-")
    return not before or before[-1] in _SENTENCE_END or before.endswith("\n")


def term_pattern(source: str, match_case: bool = False) -> re.Pattern[str]:
    """Espressione che trova ``source`` nel testo.

    * ``match_case``: maiuscole e minuscole devono essere identiche a ``source`` («Senior» come appellativo,
      ma non «my senior» o «a third-year senior»).

    * Termini con caratteri CJK: sottostringa, senza confini di parola (\\w comprende kanji e kana).
    * Altri termini: parola intera, con eventuale plurale/genitivo inglese (mana != manage) e
      onorifico col trattino («Kirito-kun»); gli spazi non scavalcano gli a capo, così nei lotti
      uniti con righe vuote un termine non viene trovato a cavallo di due segmenti.
    * Nomi che sono anche parole comuni («Will», «Rose»): l'iniziale deve essere maiuscola anche nel
      testo; tutti gli altri termini ignorano le maiuscole («Magic Stone» = «magic stone»).
    """
    source = source.strip()
    if CJK_RE.search(source):
        words = r"[^\S\n]*".join(re.escape(w) for w in source.split())
        return re.compile(words, re.IGNORECASE)
    # apostrofo dritto o curvo indifferente: "Witch's Broom" = "Witch’s Broom"
    words = r"[^\S\n]+".join(re.sub(r"['’]", "['’]", re.escape(w)) for w in source.split())
    first = source[0]
    # Solo i nomi che sono anche parole comuni («Will», «Rose», «Hope») richiedono la maiuscola nel testo:
    # per gli altri termini («Mana», «Magic Stone») si accetta anche il minuscolo, come prima.
    if match_case:
        body = words
        flags = 0
    elif first.isupper() and " " not in source and source.casefold() in COMMON_WORD_NAMES:
        head = re.escape(first)
        rest = words[len(head):]
        body = f"{head}(?i:{rest})" if rest else head
        flags = 0
    else:
        body = words
        flags = re.IGNORECASE
    # un onorifico usato come termine («senpai», «-san») si trova anche attaccato al nome
    if not first.isalnum():
        before = ""
    elif source.casefold().lstrip("-") in HONORIFICS:
        before = r"(?<!\w)"
    else:
        before = r"(?<![\w-])"
    suffix = r"(?i:s|es|'s|’s)?"
    return re.compile(rf"{before}{body}{suffix}(?:(?![\w-])|{_HONORIFIC_SUFFIX})", flags)


def is_ambiguous_occurrence(source: str, text: str, match: re.Match[str]) -> bool:
    """Occorrenza da ignorare: nome che è anche parola comune, a inizio frase o tutto maiuscolo."""
    word = source.strip()
    if " " in word or not word[:1].isupper() or word.casefold() not in COMMON_WORD_NAMES:
        return False
    found = match.group(0)
    if len(found) > 1 and found.isupper() and not word.isupper():
        return True  # «I WILL KILL YOU»: urlato, non il nome
    return at_sentence_start(text, match.start())


@dataclass(slots=True)
class GlossaryTerm:
    source: str
    target: str
    locked: bool = True
    note: str = ""
    match_case: bool = False  # maiuscole e minuscole identiche («Senior» sì, «senior» no)

    @property
    def keep_unchanged(self) -> bool:
        return self.source.strip() == self.target.strip()


class Glossary:
    def __init__(self, terms: list[GlossaryTerm] | None = None) -> None:
        self.terms: list[GlossaryTerm] = []
        self._patterns: list[tuple[re.Pattern[str], GlossaryTerm]] = []
        self.set_terms(terms or [])

    def set_terms(self, terms: list[GlossaryTerm]) -> None:
        unique: dict[str, GlossaryTerm] = {}
        for t in terms:
            if t.source.strip() and t.target.strip():
                src = t.source.strip()
                # con le maiuscole esatte «Senior» e «senior» sono due termini diversi
                key = src if t.match_case else src.casefold()
                unique[key] = GlossaryTerm(src, t.target.strip(), t.locked, t.note, t.match_case)
        self.terms = sorted(unique.values(), key=lambda t: (t.source.casefold(), t.source))
        # prima i termini più lunghi: «Mana Stone» copre il «Mana» contenuto; a parità di lunghezza prima quelli
        # con le maiuscole esatte, più specifici
        ordered = sorted(self.terms, key=lambda t: (len(t.source), t.match_case), reverse=True)
        self._patterns = [(term_pattern(t.source, t.match_case), t) for t in ordered]

    def merged(self, other: Glossary) -> Glossary:
        """Nuovo glossario dove i termini di ``other`` hanno la precedenza."""
        return Glossary([*self.terms, *other.terms])

    def find_in(self, text: str) -> list[GlossaryTerm]:
        """Termini presenti nel testo. Per i lotti, unire i segmenti con righe vuote ("\\n\\n"):
        i termini di più parole non vengono cercati a cavallo di un a capo."""
        found: list[GlossaryTerm] = []
        covered: list[tuple[int, int]] = []
        for pattern, term in self._patterns:
            for m in pattern.finditer(text):
                span = (m.start(), m.end())
                if any(s <= span[0] < e or s < span[1] <= e for s, e in covered):
                    continue
                if is_ambiguous_occurrence(term.source, text, m):
                    continue
                covered.append(span)
                if term not in found:
                    found.append(term)
                break
        return found

    def signature(self, text: str) -> str:
        """Impronta dei termini bloccati presenti nel testo (vuota se nessuno).

        Entra nella chiave della memoria di traduzione: se un termine cambia, vengono ritradotti
        solo i segmenti che lo contengono, gli altri restano in memoria."""
        terms = sorted(f"{g.source if g.match_case else g.source.casefold()}={g.target}"
                       for g in self.find_in(text) if g.locked)
        if not terms:
            return ""
        return hashlib.sha1("\n".join(terms).encode("utf-8")).hexdigest()[:10]

    def missing_in(self, source: str, translation: str) -> list[GlossaryTerm]:
        """Termini bloccati presenti nell'originale ma non resi come da glossario nella traduzione.

        Controllo tollerante: per le traduzioni basta la radice di ogni parola significativa
        (ammette genere e plurale: «Lama di Mana» → «Lame di Mana»); i termini da lasciare
        invariati devono comparire così come sono."""
        out = _norm(translation)
        missing: list[GlossaryTerm] = []
        for g in self.find_in(source):
            if g.locked and not _target_present(g, out):
                missing.append(g)
        return missing

    # ---------------------------------------------------------------- storage
    @classmethod
    def load(cls, path: Path) -> Glossary:
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("Glossario illeggibile %s: %s", path, exc)
            return cls()
        items = data.get("terms", []) if isinstance(data, dict) else data
        terms = []
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict):
                terms.append(
                    GlossaryTerm(
                        source=str(item.get("source", "")),
                        target=str(item.get("target", "")),
                        locked=bool(item.get("locked", True)),
                        note=str(item.get("note", item.get("description", ""))),
                        match_case=bool(item.get("match_case", False)),
                    )
                )
        return cls(terms)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps([asdict(t) for t in self.terms], indent=2, ensure_ascii=False), encoding="utf-8")

    def import_file(self, path: Path) -> int:
        """Importa JSON (lista o {terms: [...]}) oppure CSV/TSV a due colonne."""
        added: list[GlossaryTerm] = []
        if path.suffix.lower() == ".json":
            added = Glossary.load(path).terms
        else:
            import csv

            text = path.read_text(encoding="utf-8-sig")
            delim = "\t" if "\t" in text.splitlines()[0] else (";" if ";" in text.splitlines()[0] else ",")
            for row in csv.reader(text.splitlines(), delimiter=delim):
                if len(row) >= 2 and row[0].strip() and row[0].strip().lower() != "source":
                    added.append(GlossaryTerm(row[0], row[1], note=row[2] if len(row) > 2 else ""))
        self.set_terms([*self.terms, *added])
        return len(added)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("’", "'").casefold())


def _target_present(term: GlossaryTerm, text: str) -> bool:
    target = _norm(term.target)
    if CJK_RE.search(target):
        # lingue senza spazi: il termine deve comparire così com'è (spazi esclusi)
        return re.sub(r"\s+", "", target) in re.sub(r"\s+", "", text)
    if term.keep_unchanged:
        words = r"\s+".join(re.escape(w) for w in target.split())
        return re.search(rf"(?<![\w-]){words}(?![\w-])", text) is not None
    words = re.findall(r"[^\W\d_]+", target)
    significant = [w for w in words if len(w) >= 4] or words
    stems = [w if len(w) <= 3 else (w[:-1] if len(w) <= 5 else w[:-2]) for w in significant]
    # Le parole del termine devono stare in sequenza: fra una radice e l'altra solo la fine della
    # parola e al massimo due parolette di collegamento («Lame di Mana», «Scopa della Strega»).
    # Così «Accademia Aristocratica Reale» non vale come «Accademia Reale».
    gap = r"[^\W\d_]*(?:\W+[^\W\d_]{1,5}){0,2}\W+"
    pattern = gap.join(re.escape(s) for s in stems)
    return re.search(rf"(?<!\w){pattern}", text) is not None
