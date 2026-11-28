"""Avvio dell'applicazione: logging, lingua, tema (chiaro/scuro/sistema) e finestra principale."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
import sys

from app import APP_NAME, AUTHOR, __version__
from app.paths import logs_dir


def configure_logging(debug: bool = False) -> None:
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    fmt = logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    fh = RotatingFileHandler(logs_dir() / "shiorishift.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if sys.stderr is not None:  # con pythonw non esiste una console
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)
    for noisy in ("urllib3", "requests"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def resolve_theme(setting: str) -> str:
    """'system' → 'dark' o 'light' in base al tema del sistema operativo."""
    if setting in ("dark", "light"):
        return setting
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication

        scheme = QGuiApplication.styleHints().colorScheme()
        return "light" if scheme == Qt.ColorScheme.Light else "dark"
    except Exception:  # noqa: BLE001 - Qt < 6.5
        return "dark"


class Controller:
    """Tiene in vita lo stato e ricrea la finestra quando cambia la lingua."""

    def __init__(self, app) -> None:  # noqa: ANN001
        from app.gui.state import AppState

        self.app = app
        self.state = AppState()
        self.window = None
        self.state.language_changed.connect(self.rebuild)
        self.state.theme_changed.connect(self.apply_theme)
        try:
            app.styleHints().colorSchemeChanged.connect(lambda *_: self.apply_theme())
        except AttributeError:
            pass

    def apply_theme(self) -> None:
        from app.gui.theme import stylesheet

        self.app.setStyleSheet(stylesheet(resolve_theme(self.state.settings.theme)))

    def build(self, page: str = "translate") -> None:
        from app.gui.main_window import MainWindow
        from app.i18n import set_language

        set_language(self.state.settings.ui_language)
        old = self.window
        if old is not None:
            old.save_geometry()
        self.window = MainWindow(self.state)
        self.window.go(page)
        self.window.show()
        if old is not None:
            old.rebuilding = True
            old.close()
            old.deleteLater()

    def rebuild(self) -> None:
        page = self.window.current_page() if self.window else "settings"
        self.build(page)


def run() -> int:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication

    from app.gui.icon import app_icon

    if hasattr(Qt, "HighDpiScaleFactorRoundingPolicy"):
        QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    if sys.platform == "win32":  # icona corretta nella barra delle applicazioni
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"{AUTHOR}.ShioriShift")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName(APP_NAME)
    qt_app.setApplicationVersion(__version__)
    qt_app.setOrganizationName(AUTHOR)
    qt_app.setStyle("Fusion")
    qt_app.setWindowIcon(app_icon())
    qt_app.setFont(QFont("Segoe UI", 10))

    controller = Controller(qt_app)
    configure_logging(controller.state.settings.debug)
    logging.getLogger(__name__).info("%s %s avviato", APP_NAME, __version__)
    controller.apply_theme()
    controller.build()
    return qt_app.exec()
