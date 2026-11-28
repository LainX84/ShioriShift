"""Glossario: termini globali (config/glossary.json) e specifici del libro/serie."""

from __future__ import annotations

from dataclasses import asdict, dataclass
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
            words = r"\s+".join(re.escape(w) for w in t.source.split())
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
