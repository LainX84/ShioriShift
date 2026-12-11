"""Lettore della parte già tradotta: mostra l'anteprima parziale (EPUB) capitolo per capitolo."""

from __future__ import annotations

import logging
from pathlib import Path
import posixpath
import threading
from urllib.parse import unquote

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from app.engine.preview import PreviewResult
from app.gui.widgets import button, label, run_task
from app.i18n import t

log = logging.getLogger(__name__)

MIN_FONT, MAX_FONT = 8, 32


def norm_href(href: str) -> str:
    """Forma confrontabile di un percorso interno all'EPUB (senza frammento, percent-encoding o «./»)."""
    path = unquote(href.split("#", 1)[0]).replace("\\", "/")
    return posixpath.normpath(path).lstrip("/")


def match_docs(chapters: list, docs: list) -> dict[str, tuple[int, int]]:
    """href del capitolo -> (tradotti, totali). Confronto normalizzato; se non basta, per nome del file
    (solo se il nome è univoco tra i documenti)."""
    by_norm = {norm_href(d.href): (d.translated, d.total) for d in docs}
    names: dict[str, list[tuple[int, int]]] = {}
    for d in docs:
        names.setdefault(posixpath.basename(norm_href(d.href)), []).append((d.translated, d.total))
    out: dict[str, tuple[int, int]] = {}
    for ch in chapters:
        key = norm_href(ch.href)
        if key in by_norm:
            out[ch.href] = by_norm[key]
            continue
        same = names.get(posixpath.basename(key), [])
        if len(same) == 1:
            out[ch.href] = same[0]
    return out


class ReaderDialog(QDialog):
    """Finestra non modale con l'elenco dei capitoli e il testo. «Aggiorna» chiede alla pagina di rigenerare."""

    refresh_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setModal(False)
        self.setWindowTitle(t("Lettura della parte tradotta"))
        self.resize(1100, 760)
        self._result: PreviewResult | None = None
        self._reader = None  # EpubReader
        self._counts: dict[str, tuple[int, int]] = {}
        self._token = 0
        self._lock = threading.Lock()  # EpubReader non è pensato per letture concorrenti
        self._keep_scroll: int | None = None
        self._busy = False
        self._font_size = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(8)
        self.summary = label("", "h3", wrap=True)
        root.addWidget(self.summary)
        self.notice = label(t("I paragrafi non ancora tradotti compaiono nella lingua originale."), "muted", wrap=True)
        root.addWidget(self.notice)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.chapters = QListWidget()
        self.chapters.setMinimumWidth(240)
        self.chapters.currentRowChanged.connect(self._on_row)
        split.addWidget(self.chapters)
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(8, 0, 0, 0)
        rv.setSpacing(6)
        self.chapter_info = label("", "faint", wrap=True)
        rv.addWidget(self.chapter_info)
        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.setOpenExternalLinks(False)
        rv.addWidget(self.view, 1)
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([280, 800])
        root.addWidget(split, 1)

        bar = QHBoxLayout()
        self.prev_btn = button(t("◀  Precedente"), None, lambda: self.step(-1))
        self.next_btn = button(t("Successivo  ▶"), None, lambda: self.step(1))
        self.smaller_btn = button(t("A−"), "ghost", lambda: self.zoom(-1), tooltip=t("Riduci il carattere"))
        self.bigger_btn = button(t("A+"), "ghost", lambda: self.zoom(1), tooltip=t("Ingrandisci il carattere"))
        self.refresh_btn = button(t("Aggiorna"), None, self.refresh_requested.emit,
                                  tooltip=t("Rigenera l'anteprima con il lavoro svolto finora, restando sul capitolo corrente."))
        self.open_btn = button(t("Apri con l'app predefinita"), "ghost", self.open_external)
        self.folder_btn = button(t("Mostra cartella"), "ghost", self.show_folder)
        for w in (self.prev_btn, self.next_btn, self.smaller_btn, self.bigger_btn):
            bar.addWidget(w)
        bar.addStretch(1)
        for w in (self.refresh_btn, self.open_btn, self.folder_btn):
            bar.addWidget(w)
        root.addLayout(bar)
        self._update_nav()

    # ------------------------------------------------------------- contenuto
    def set_preview(self, result: PreviewResult, title: str = "") -> None:
        """Carica una nuova anteprima mantenendo, se esiste ancora, il capitolo e la posizione di lettura."""
        from app.epub.reader import EpubReader

        keep_href = self.current_href()
        keep_scroll = self.view.verticalScrollBar().value() if keep_href else None
        self._result = result
        self.set_busy(False)
        head = t("Tradotti {done} paragrafi su {total}", done=result.translated, total=result.total)
        self.summary.setText(f"{title} · {head}" if title else head)
        self.setWindowTitle(t("Lettura della parte tradotta") + (f" — {title}" if title else ""))
        try:
            reader = EpubReader(result.path)
            chapters = reader.chapters()
        except Exception as exc:  # noqa: BLE001 - EPUB illeggibile: messaggio nel lettore, mai eccezioni
            log.warning("Anteprima non leggibile (%s): %s", result.path, exc)
            self._reader = None
            self.chapters.clear()
            self.view.setPlainText(t("Impossibile aprire l'anteprima: {exc}", exc=exc))
            self._update_nav()
            return
        self._reader = reader
        self._counts = match_docs(chapters, result.docs)
        self.chapters.blockSignals(True)
        self.chapters.clear()
        for ch in chapters:
            item = QListWidgetItem(self._chapter_label(ch.title, self._counts.get(ch.href)))
            item.setData(Qt.ItemDataRole.UserRole, ch.href)
            item.setToolTip(ch.href)
            self.chapters.addItem(item)
        row = next((i for i, ch in enumerate(chapters) if ch.href == keep_href), -1)
        if row < 0:
            row = next((i for i, ch in enumerate(chapters) if self._counts.get(ch.href, (0, 0))[0] > 0), 0)
            keep_scroll = None
        self.chapters.setCurrentRow(row if chapters else -1)
        self.chapters.blockSignals(False)
        self._keep_scroll = keep_scroll
        self._render_current()

    @staticmethod
    def _chapter_label(title: str, counts: tuple[int, int] | None) -> str:
        if counts is None or counts[1] <= 0:
            return title
        return f"{title}  ·  {counts[0]}/{counts[1]}"

    def current_href(self) -> str:
        item = self.chapters.currentItem()
        return str(item.data(Qt.ItemDataRole.UserRole)) if item is not None else ""

    def _on_row(self, _row: int) -> None:
        self._keep_scroll = None
        self._render_current()

    def _render_current(self) -> None:
        href = self.current_href()
        self._update_nav()
        counts = self._counts.get(href)
        if counts is None or counts[1] <= 0:
            self.chapter_info.setText("")
        elif counts[0] >= counts[1]:
            self.chapter_info.setText(t("Capitolo tradotto per intero ({done}/{total} paragrafi).", done=counts[0], total=counts[1]))
        elif counts[0] == 0:
            self.chapter_info.setText(t("Capitolo non ancora tradotto: il testo è in lingua originale."))
        else:
            self.chapter_info.setText(t("Capitolo tradotto in parte ({done}/{total} paragrafi): i restanti sono in lingua originale.",
                                        done=counts[0], total=counts[1]))
        if not href or self._reader is None:
            return
        self._token += 1
        token, reader = self._token, self._reader

        def work() -> tuple[int, str]:
            with self._lock:
                return token, reader.render(href)

        run_task(work, on_done=self._rendered, on_error=lambda msg: self._render_failed(token, msg))

    def _rendered(self, payload: object) -> None:
        token, html = payload  # type: ignore[misc]
        if token != self._token:
            return  # nel frattempo l'utente ha cambiato capitolo
        self.view.setHtml(html)
        bar = self.view.verticalScrollBar()
        bar.setValue(self._keep_scroll if self._keep_scroll is not None else 0)
        self._keep_scroll = None

    def _render_failed(self, token: int, message: str) -> None:
        if token == self._token:
            self.view.setPlainText(t("Impossibile mostrare il capitolo: {exc}", exc=message))

    # ------------------------------------------------------------ comandi
    def step(self, delta: int) -> None:
        row = self.chapters.currentRow() + delta
        if 0 <= row < self.chapters.count():
            self.chapters.setCurrentRow(row)

    def _update_nav(self) -> None:
        row, n = self.chapters.currentRow(), self.chapters.count()
        self.prev_btn.setEnabled(row > 0)
        self.next_btn.setEnabled(0 <= row < n - 1)

    def zoom(self, delta: int) -> None:
        font = self.view.font()
        size = font.pointSize() if font.pointSize() > 0 else 10
        font.setPointSize(max(MIN_FONT, min(MAX_FONT, size + delta)))
        self._font_size = font.pointSize()
        self.view.setFont(font)
        self.smaller_btn.setEnabled(self._font_size > MIN_FONT)
        self.bigger_btn.setEnabled(self._font_size < MAX_FONT)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.refresh_btn.setEnabled(not busy)
        self.refresh_btn.setText(t("Aggiornamento…") if busy else t("Aggiorna"))

    def show_error(self, message: str) -> None:
        self.set_busy(False)
        self.chapter_info.setText(t("Aggiornamento non riuscito: {exc}", exc=message))

    def open_external(self) -> None:
        if self._result is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._result.path)))

    def show_folder(self) -> None:
        if self._result is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self._result.path).parent)))
