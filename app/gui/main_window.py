from __future__ import annotations

from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app import APP_NAME, AUTHOR, __version__
from app.gui.icon import app_icon
from app.gui.page_context import ContextPage
from app.gui.page_engine import EnginePage
from app.gui.page_glossary import GlossaryPage
from app.gui.page_models import ModelsPage
from app.gui.page_settings import LogPage, SettingsPage
from app.gui.page_translate import TranslatePage
from app.gui.state import AppState
from app.gui.widgets import label
from app.i18n import t

NAV = [
    ("translate", "📖", "Traduci"),
    ("models", "🧠", "Modelli"),
    ("engine", "⚙️", "Motore"),
    ("glossary", "📚", "Glossario"),
    ("context", "🎭", "Contesto storia"),
    ("settings", "🛠", "Impostazioni"),
    ("log", "📝", "Log"),
]

STATE_DOT = {"off": "#6b7385", "loading": "#f5a524", "ready": "#3ecf8e", "error": "#f0506e"}
STATE_TEXT = {"off": "Motore spento", "loading": "Caricamento…", "ready": "Motore pronto", "error": "Errore motore"}


class MainWindow(QMainWindow):
    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self.rebuilding = False
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.setWindowIcon(app_icon())
        self.resize(1320, 880)
        self.setMinimumSize(1060, 700)

        root = QWidget()
        root.setObjectName("Root")
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # --- barra laterale
        side = QFrame()
        side.setObjectName("Sidebar")
        side.setFixedWidth(236)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(14, 20, 14, 16)
        sv.setSpacing(4)
        brand = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(34, 34))
        brand.addWidget(logo)
        names = QVBoxLayout()
        names.setSpacing(0)
        title = QLabel("ShioriShift")
        title.setObjectName("AppTitle")
        version = QLabel(f"EPUB Translator · v{__version__}")
        version.setObjectName("AppVersion")
        names.addWidget(title)
        names.addWidget(version)
        brand.addLayout(names, 1)
        sv.addLayout(brand)
        sv.addSpacing(18)

        self.stack = QStackedWidget()
        self.pages = {
            "translate": TranslatePage(state),
            "models": ModelsPage(state),
            "engine": EnginePage(state),
            "glossary": GlossaryPage(state),
            "context": ContextPage(state),
            "settings": SettingsPage(state),
            "log": LogPage(state),
        }
        self.nav_group = QButtonGroup(self)
        self.nav_buttons: dict[str, QPushButton] = {}
        for key, icon, text in NAV:
            btn = QPushButton(f"{icon}   {t(text)}")
            btn.setProperty("nav", True)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, k=key: self.go(k))
            self.nav_group.addButton(btn)
            self.nav_buttons[key] = btn
            sv.addWidget(btn)
            self.stack.addWidget(self.pages[key])
        sv.addStretch(1)

        self.update_button = QPushButton()
        self.update_button.setProperty("variant", "primary")
        self.update_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_button.clicked.connect(lambda _=False: self.show_update())
        self.update_button.hide()
        sv.addWidget(self.update_button)
        sv.addSpacing(6)

        badge = QFrame()
        badge.setObjectName("EngineBadge")
        bv = QVBoxLayout(badge)
        bv.setContentsMargins(12, 10, 12, 10)
        bv.setSpacing(3)
        top = QHBoxLayout()
        self.dot = QLabel("●")
        self.engine_state = label(t("Motore spento"), "h3")
        top.addWidget(self.dot)
        top.addWidget(self.engine_state, 1)
        bv.addLayout(top)
        self.engine_detail = label("", "faint", wrap=True)
        bv.addWidget(self.engine_detail)
        sv.addWidget(badge)
        credit = label(f"by {AUTHOR}", "faint")
        credit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sv.addSpacing(6)
        sv.addWidget(credit)

        layout.addWidget(side)
        layout.addWidget(self.stack, 1)
        self.setCentralWidget(root)

        state.navigate.connect(self.go)
        state.engine_status.connect(self._engine_status)
        state.settings_changed.connect(self._refresh_badge)
        state.update_found.connect(self._update_found)
        self._update_found(state.update_info)  # finestra ricreata dopo il cambio lingua
        if not state.auto_update_checked:
            QTimer.singleShot(4000, state.auto_check_updates)  # dopo l'avvio, senza rallentarlo
        self._engine_status(state.engine_state, "")
        self.go("translate")
        if state.settings.window_geometry:
            self.restoreGeometry(QByteArray.fromBase64(state.settings.window_geometry.encode()))

    def go(self, key: str) -> None:
        if key in self.pages:
            self.stack.setCurrentWidget(self.pages[key])
            self.nav_buttons[key].setChecked(True)

    def current_page(self) -> str:
        for key, page in self.pages.items():
            if self.stack.currentWidget() is page:
                return key
        return "translate"

    def _update_found(self, info) -> None:  # noqa: ANN001
        if info is None:
            self.update_button.hide()
            return
        self.update_button.setText(t("⬆  Aggiornamento: v{version}", version=info.version))
        self.update_button.setToolTip(t("È disponibile {app} {version}", app=APP_NAME, version=info.version))
        self.update_button.show()

    def show_update(self, info=None) -> None:  # noqa: ANN001
        from app.gui.update_dialog import UpdateDialog

        info = info or self.state.update_info
        if info is not None:
            UpdateDialog(self.state, info, self).exec()

    def _refresh_badge(self) -> None:
        if self.state.engine_state in ("off", "error"):
            self.engine_detail.setText(self.state.engine_summary())

    def _engine_status(self, st: str, message: str) -> None:
        self.dot.setStyleSheet(f"color: {STATE_DOT.get(st, '#888')}; font-size: 11pt;")
        self.engine_state.setText(t(STATE_TEXT.get(st, st)))
        detail = message if st in ("loading", "error") and message else self.state.engine_summary()
        self.engine_detail.setText(detail[:140])
        self.engine_detail.setToolTip(message)

    def save_geometry(self) -> None:
        self.state.settings.window_geometry = bytes(self.saveGeometry().toBase64()).decode()
        self.state.settings_manager.save(self.state.settings)

    def closeEvent(self, event) -> None:  # noqa: N802, ANN001
        if self.rebuilding:  # sostituita da una nuova finestra (cambio lingua)
            event.accept()
            return
        if self.state.translating:
            answer = QMessageBox.question(
                self,
                t("Traduzione in corso"),
                t("C'è una traduzione in corso. Uscire comunque?\nIl lavoro fatto finora resta in memoria e potrai riprenderlo."),
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            page = self.pages["translate"]
            cancel = page.job.cancel_event if getattr(page, "job", None) else getattr(page, "_cancel", None)  # type: ignore[union-attr]
            if cancel is not None:
                cancel.set()
            # il worker finisce il segmento in corso e lo salva: si aspetta poco prima di chiudere SQLite
            from PySide6.QtCore import QThreadPool

            QThreadPool.globalInstance().waitForDone(5000)
        self.save_geometry()
        self.state.shutdown()
        event.accept()
