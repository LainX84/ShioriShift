from __future__ import annotations

from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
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
from app.gui.page_models import ModelsPage, update_cache
from app.gui.page_monitor import MonitorPage
from app.gui.page_settings import LogPage, SettingsPage
from app.gui.page_translate import TranslatePage
from app.gui.state import AppState
from app.gui.widgets import label
from app.i18n import t

NAV = [
    ("translate", "📖", "Traduci"),
    ("models", "🧠", "Modelli"),
    ("engine", "⚙️", "Motore"),
    ("monitor", "📊", "Monitor"),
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
        self._close_wait = None  # finestra «Attendo la fine del lotto…» (chiusura con sospensione)
        self._close_forced = False
        self._close_timer = QTimer(self)
        self._close_timer.setInterval(250)
        self._close_timer.timeout.connect(self._poll_close_wait)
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
            "monitor": MonitorPage(state),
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
        # pallino sulla voce «Modelli» quando un controllo ha trovato aggiornamenti
        self.pages["models"].attention_changed.connect(self._models_attention)  # type: ignore[attr-defined]
        self._models_attention(update_cache(state).attention())
        # controllo automatico di modelli e motore: dopo l'avvio, in background, senza scaricare nulla
        self._auto_timer = QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.timeout.connect(self.pages["models"].auto_check_updates)  # type: ignore[attr-defined]
        self._auto_timer.start(8000)
        self.go("translate")
        if state.settings.window_geometry:
            self.restoreGeometry(QByteArray.fromBase64(state.settings.window_geometry.encode()))

    def go(self, key: str) -> None:
        if key not in self.pages:
            return
        current = self.current_page()
        if current == "context" and key != "context" and not self.pages["context"].confirm_leave():  # type: ignore[attr-defined]
            self.nav_buttons[current].setChecked(True)  # annullato: si resta sul contesto
            return
        self.stack.setCurrentWidget(self.pages[key])
        self.nav_buttons[key].setChecked(True)

    def current_page(self) -> str:
        for key, page in self.pages.items():
            if self.stack.currentWidget() is page:
                return key
        return "translate"

    def _models_attention(self, count: int) -> None:
        btn = self.nav_buttons["models"]
        icon, text = next((i, x) for k, i, x in NAV if k == "models")
        btn.setText(f"{icon}   {t(text)}" + ("   ●" if count else ""))
        btn.setToolTip(t("Aggiornamenti disponibili: {n}", n=count) if count else "")

    def _stop_monitor(self) -> None:
        page = self.pages.get("monitor")
        if page is not None:
            page.shutdown()  # type: ignore[attr-defined]
        self._auto_timer.stop()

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

    # ------------------------------------------------------------- chiusura
    def _ask_close_choice(self) -> str:
        """Chiusura con una traduzione in corso: "suspend", "now" o "cancel". Sostituibile nei test."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(t("Traduzione in corso"))
        box.setText(t("C'è una traduzione in corso. Come vuoi chiudere?"))
        box.setInformativeText(t("«Sospendi a fine lotto e chiudi» non perde nulla: il lotto in corso viene terminato, la sessione resta salvata "
                                 "e potrai riprendere alla prossima apertura. «Chiudi subito» scarta il lotto in corso "
                                 "(i segmenti già tradotti restano in memoria)."))
        suspend = box.addButton(t("Sospendi a fine lotto e chiudi"), QMessageBox.ButtonRole.AcceptRole)
        now = box.addButton(t("Chiudi subito"), QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(t("Annulla"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(suspend)
        box.setEscapeButton(cancel)
        box.exec()
        clicked = box.clickedButton()
        return "suspend" if clicked is suspend else "now" if clicked is now else "cancel"

    def _begin_close_wait(self) -> bool:
        """Chiede la sospensione a fine lotto e mostra l'attesa. False se non c'è un job da sospendere."""
        page = self.pages["translate"]
        if not page.request_stop_at_batch_end("close"):  # type: ignore[attr-defined]
            return False
        dlg = QDialog(self)
        dlg.setWindowTitle(t("Chiusura in corso"))
        dlg.setMinimumWidth(420)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)
        lay.addWidget(label(t("Attendo la fine del lotto in corso…"), "h3", wrap=True))
        lay.addWidget(label(t("La sessione verrà salvata e il programma si chiuderà da solo. Nulla va perso."), "muted", wrap=True))
        row = QHBoxLayout()
        row.addStretch(1)
        now_btn = QPushButton(t("Chiudi subito"))
        keep_btn = QPushButton(t("Annulla chiusura"))
        keep_btn.setDefault(True)
        now_btn.clicked.connect(self._close_wait_now)
        keep_btn.clicked.connect(self._close_wait_abort)
        dlg.rejected.connect(self._close_wait_abort)
        row.addWidget(now_btn)
        row.addWidget(keep_btn)
        lay.addLayout(row)
        self._close_wait = dlg
        self._close_timer.start()
        dlg.show()
        return True

    def _end_close_wait(self) -> None:
        self._close_timer.stop()
        dlg, self._close_wait = self._close_wait, None
        if dlg is not None:
            dlg.blockSignals(True)
            dlg.close()
            dlg.deleteLater()

    def _poll_close_wait(self) -> None:
        """Il job si è fermato (sospensione salvata): ora si può chiudere senza domande."""
        if self.state.translating:
            return
        self._end_close_wait()
        self.close()

    def _close_wait_now(self) -> None:
        self._end_close_wait()
        self._close_forced = True
        self.close()

    def _close_wait_abort(self) -> None:
        """L'utente rinuncia a chiudere: la traduzione prosegue."""
        if self._close_wait is None:
            return
        self._end_close_wait()
        self.pages["translate"].cancel_stop_at_batch_end()  # type: ignore[attr-defined]

    def _cancel_translation(self) -> None:
        page = self.pages["translate"]
        cancel = page.job.cancel_event if getattr(page, "job", None) else getattr(page, "_cancel", None)  # type: ignore[union-attr]
        if cancel is not None:
            cancel.set()
        # il worker finisce il segmento in corso e lo salva: si aspetta poco prima di chiudere SQLite
        from PySide6.QtCore import QThreadPool

        QThreadPool.globalInstance().waitForDone(5000)

    def closeEvent(self, event) -> None:  # noqa: N802, ANN001
        if self.rebuilding:  # sostituita da una nuova finestra (cambio lingua)
            self._stop_monitor()
            event.accept()
            return
        if self._close_wait is not None and not self._close_forced:  # già in attesa della fine del lotto
            self._close_wait.raise_()
            event.ignore()
            return
        if not self._close_forced and not self.pages["context"].confirm_leave():  # type: ignore[attr-defined]
            event.ignore()  # modifiche al contesto: l'utente ha scelto «Annulla»
            return
        if self.state.translating:
            choice = "now" if self._close_forced else self._ask_close_choice()
            if choice == "cancel":
                event.ignore()
                return
            if choice == "suspend" and self._begin_close_wait():
                event.ignore()  # la finestra si chiude da sola quando il job si è fermato
                return
            self._cancel_translation()
        self._stop_monitor()
        self.save_geometry()
        self.state.shutdown()
        event.accept()
