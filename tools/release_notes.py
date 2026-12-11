"""Note di rilascio dal CHANGELOG: la sezione di una versione, in inglese e in italiano.

Uso:  python tools/release_notes.py 1.2.0 > release_notes.md
Il workflow di build le usa come testo della Release GitHub, che la finestra di aggiornamento del programma mostra.
Esce con codice 1 se la versione non c'è (meglio fermare il rilascio che pubblicare note vuote).
"""

from __future__ import annotations

from pathlib import Path
import re
import sys

CHANGELOG = Path(__file__).resolve().parents[1] / "CHANGELOG.md"


def sections(text: str, version: str) -> list[str]:
    """Il corpo di ogni sezione «### <version> — …» (una per lingua), senza il titolo."""
    out: list[str] = []
    head = re.compile(rf"^### {re.escape(version)}(?:\s|$).*$", re.MULTILINE)
    for m in head.finditer(text):
        rest = text[m.end():]
        stop = re.search(r"^(?:### |## |<a id=)", rest, re.MULTILINE)
        body = (rest[: stop.start()] if stop else rest).strip()
        if body:
            out.append(body)
    return out


def release_notes(text: str, version: str) -> str:
    parts = sections(text, version)
    if not parts:
        raise SystemExit(f"Versione {version} non trovata in CHANGELOG.md")
    titles = ["🇬🇧 English", "🇮🇹 Italiano"]
    blocks = [f"## {titles[i]}\n\n{body}" if i < len(titles) else body for i, body in enumerate(parts)]
    return "\n\n".join(blocks) + "\n"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Uso: python tools/release_notes.py <versione>")
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdout.write(release_notes(CHANGELOG.read_text(encoding="utf-8"), sys.argv[1].removeprefix("v")))
