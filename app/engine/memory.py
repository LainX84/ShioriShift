"""Memoria di traduzione (SQLite): evita di ritradurre e permette di riprendere un lavoro interrotto."""

from __future__ import annotations

import hashlib
from pathlib import Path
import sqlite3
import threading
import time

PROMPT_VERSION = "v2.0"
MANUAL = "manual"  # "modello" delle correzioni fatte a mano nell'editor
MARKER = "marker"  # "modello" delle righe di servizio del job (es. esito della revisione mirata): non sono traduzioni


class TranslationMemory:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS tm (key TEXT PRIMARY KEY, source TEXT, target TEXT, model TEXT, "
            "src_lang TEXT, tgt_lang TEXT, book TEXT, created REAL)"
        )
        self._conn.execute("CREATE INDEX IF NOT EXISTS tm_book ON tm(book)")
        self._conn.commit()

    @staticmethod
    def key(source: str, src_lang: str, tgt_lang: str, model: str, extra: str = "") -> str:
        raw = "\x1f".join([PROMPT_VERSION, src_lang, tgt_lang, model, extra, source])
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @staticmethod
    def manual_key(source: str, src_lang: str, tgt_lang: str, extra: str = "") -> str:
        """Chiave delle correzioni fatte a mano: indipendente da modello e qualità."""
        return TranslationMemory.key(source, src_lang, tgt_lang, MANUAL, extra)

    def get(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT target FROM tm WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def put(self, key: str, source: str, target: str, model: str, src_lang: str, tgt_lang: str, book: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO tm VALUES (?,?,?,?,?,?,?,?)",
                (key, source, target, model, src_lang, tgt_lang, book, time.time()),
            )
            self._conn.commit()

    def count_for_book(self, book: str) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) FROM tm WHERE book=? AND model!=?", (book, MARKER)).fetchone()[0])

    def rename_book(self, old: str, new: str) -> int:
        """Assegna a ``new`` le righe di ``old`` (passaggio alla chiave del libro con l'impronta). Righe spostate."""
        with self._lock:
            cur = self._conn.execute("UPDATE tm SET book=? WHERE book=?", (new, old))
            self._conn.commit()
            return cur.rowcount

    def clear_book(self, book: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM tm WHERE book=?", (book,))
            self._conn.commit()

    def clear(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM tm")
            self._conn.commit()
            self._conn.execute("VACUUM")

    def close(self) -> None:
        with self._lock:
            self._conn.close()
