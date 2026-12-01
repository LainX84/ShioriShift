"""Glossario: termini globali (config/glossary.json) e specifici del libro/serie."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import logging
from pathlib import Path
import re

log = logging.getLogger(__name__)


@dataclass(slots=True)
class GlossaryTerm:
    source: str
    target: str
    locked: bool = True
    note: str = ""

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
                unique[t.source.strip().casefold()] = GlossaryTerm(t.source.strip(), t.target.strip(), t.locked, t.note)
        self.terms = sorted(unique.values(), key=lambda t: t.source.casefold())
        self._patterns = []
        for t in sorted(self.terms, key=lambda t: len(t.source), reverse=True):
            # apostrofo dritto o curvo indifferente: "Witch's Broom" = "Witch’s Broom"
            words = r"\s+".join(re.sub(r"['’]", "['’]", re.escape(w)) for w in t.source.split())
            # parola intera, con eventuale plurale/genitivo inglese (mana != manage)
            pattern = re.compile(rf"(?<![\w-]){words}(?:s|es|'s|’s)?(?![\w-])", re.IGNORECASE)
            self._patterns.append((pattern, t))

    def merged(self, other: Glossary) -> Glossary:
        """Nuovo glossario dove i termini di ``other`` hanno la precedenza."""
        return Glossary([*self.terms, *other.terms])

    def find_in(self, text: str) -> list[GlossaryTerm]:
        found: list[GlossaryTerm] = []
        covered: list[tuple[int, int]] = []
        for pattern, term in self._patterns:
            for m in pattern.finditer(text):
                span = (m.start(), m.end())
                if any(s <= span[0] < e or s < span[1] <= e for s, e in covered):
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
        terms = sorted(f"{g.source.casefold()}={g.target}" for g in self.find_in(text) if g.locked)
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
    if term.keep_unchanged:
        words = r"\s+".join(re.escape(w) for w in target.split())
        return re.search(rf"(?<![\w-]){words}(?![\w-])", text) is not None
    words = re.findall(r"[^\W\d_]+", target)
    significant = [w for w in words if len(w) >= 4] or words
    for w in significant:
        stem = w if len(w) <= 3 else (w[:-1] if len(w) <= 5 else w[:-2])
        if not re.search(rf"(?<!\w){re.escape(stem)}", text):
            return False
    return True
