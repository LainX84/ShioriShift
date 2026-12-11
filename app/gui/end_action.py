"""Azione finale (chiudi il programma, spegni o sospendi il computer) con conto alla rovescia annullabile."""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QHBoxLayout, QVBoxLayout, QWidget

from app.gui.widgets import button, label
from app.i18n import t

log = logging.getLogger(__name__)

#: secondi di attesa prima di eseguire l'azione (più lunghi dove l'errore costa di più)
COUNTDOWN_SECONDS: dict[str, int] = {"close": 10, "shutdown": 60, "sleep": 60}
#: azioni che hanno un conto alla rovescia (cioè fanno qualcosa)
ACTIVE_ACTIONS = tuple(COUNTDOWN_SECONDS)


def countdown_for(action: str) -> int:
    return COUNTDOWN_SECONDS.get(action, 0)


def action_text(action: str, seconds: int) -> str:
    """Frase del conto alla rovescia (voce già tradotta)."""
    if action == "shutdown":
        return t("Il computer verrà spento tra {n} s.", n=seconds)
    if action == "sleep":
        return t("Il computer verrà sospeso tra {n} s.", n=seconds)
    return t("ShioriShift si chiuderà tra {n} s.", n=seconds)


class EndActionDialog(QDialog):
    """Conto alla rovescia: ``accepted`` quando scade (o con «Esegui ora»), ``rejected`` con «Annulla»/Esc."""

    def __init__(self, action: str, reason: str = "", seconds: int | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.action = action
        self.remaining = countdown_for(action) if seconds is None else max(0, int(seconds))
        self.setWindowTitle(t("Azione al termine"))
        self.setModal(True)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)
        if reason:
            lay.addWidget(label(reason, "h3", wrap=True))
        self.message = label("", "muted", wrap=True)
        lay.addWidget(self.message)
        lay.addWidget(label(t("Il lavoro svolto è salvato. Premi «Annulla» per non eseguire l'azione."), "faint", wrap=True))
        row = QHBoxLayout()
        row.addStretch(1)
        self.now_btn = button(t("Esegui ora"), None, self.accept)
        self.cancel_btn = button(t("Annulla"), "primary", self.reject)
        self.cancel_btn.setDefault(True)
        row.addWidget(self.now_btn)
        row.addWidget(self.cancel_btn)
        lay.addLayout(row)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.tick)
        self._refresh()

    def showEvent(self, event) -> None:  # noqa: N802, ANN001
        super().showEvent(event)
        if not self._timer.isActive():
            self._timer.start()

    def done(self, result: int) -> None:
        self._timer.stop()
        super().done(result)

    def tick(self) -> None:
        """Un secondo in meno; a zero esegue (accetta). Pubblico per i test."""
        self.remaining = max(0, self.remaining - 1)
        if self.remaining <= 0:
            self.accept()
            return
        self._refresh()

    def _refresh(self) -> None:
        self.message.setText(action_text(self.action, self.remaining))
