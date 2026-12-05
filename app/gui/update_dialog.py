"""Finestra «È disponibile una nuova versione»: note della release e link per scaricarla."""

from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QHBoxLayout, QTextBrowser, QVBoxLayout, QWidget

from app import APP_NAME, __version__
from app.gui.state import AppState
from app.gui.widgets import button, human_size, label
from app.i18n import t
from app.updates import UpdateInfo, running_from_source


class UpdateDialog(QDialog):
    def __init__(self, state: AppState, info: UpdateInfo, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.state = state
        self.info = info
        self.setWindowTitle(t("Aggiornamento disponibile"))
        self.resize(640, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(10)
        root.addWidget(label(t("È disponibile {app} {version}", app=APP_NAME, version=info.version), "h2"))
        details = t("Versione in uso: {current}", current=__version__)
        if info.published:
            details += " · " + t("Pubblicata il {date}", date=info.published[:10])
        if info.prerelease:
            details += " · " + t("versione di anteprima")
        root.addWidget(label(details, "muted"))

        notes = QTextBrowser()
        notes.setOpenExternalLinks(True)
        notes.setMarkdown(info.notes.strip() or t("Nessuna nota per questa versione."))
        root.addWidget(notes, 1)

        if running_from_source():
            hint = t("Stai usando ShioriShift da sorgente: aggiorna con «git pull» nella cartella del programma "
                     "oppure scarica il nuovo archivio dalla pagina della release.")
        else:
            hint = t("Scarica il pacchetto, chiudi ShioriShift ed estrailo al posto della versione attuale: "
                     "le cartelle config, cache, LLM ed epub_context vanno conservate.")
        root.addWidget(label(hint, "faint", wrap=True))

        row = QHBoxLayout()
        row.addWidget(button(t("Ignora questa versione"), "ghost", self._skip,
                             tooltip=t("Non segnalare più questa versione; le successive sì.")))
        row.addStretch(1)
        row.addWidget(button(t("Chiudi"), None, self.reject))
        page = button(t("Pagina della release"), None if info.asset and not running_from_source() else "primary",
                      lambda: self._open(info.page_url))
        row.addWidget(page)
        if info.asset and not running_from_source():
            size = f" ({human_size(info.asset.size)})" if info.asset.size else ""
            row.addWidget(button(t("Scarica") + size, "primary", lambda: self._open(info.asset.url),
                                 tooltip=info.asset.name))
        root.addLayout(row)

    def _open(self, url: str) -> None:
        QDesktopServices.openUrl(QUrl(url))
        self.accept()

    def _skip(self) -> None:
        self.state.skip_update(self.info.version)
        self.reject()
