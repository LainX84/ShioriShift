"""Componenti grafici riutilizzabili."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from app.i18n import t
from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


def label(text: str = "", role: str | None = None, wrap: bool = False, selectable: bool = False) -> QLabel:
    lbl = QLabel(text)
    if role:
        lbl.setProperty("role", role)
    lbl.setWordWrap(wrap)
    if selectable:
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lbl


def pill(text: str, kind: str = "true") -> QLabel:
    lbl = QLabel(text)
    lbl.setProperty("pill", kind)
    lbl.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    return lbl


def button(text: str, variant: str | None = None, on_click: Callable[[], None] | None = None,
           size: str | None = None, tooltip: str = "") -> QPushButton:
    btn = QPushButton(text)
    if variant:
        btn.setProperty("variant", variant)
    if size:
        btn.setProperty("size", size)
    if tooltip:
        btn.setToolTip(tooltip)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    if on_click:
        btn.clicked.connect(lambda _=False: on_click())
    return btn


def restyle(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def separator() -> QFrame:
    line = QFrame()
    line.setObjectName("Separator")
    return line


class _ClickableHeader(QWidget):
    """Intestazione di una Card contraibile: un clic in qualsiasi punto apre/chiude la sezione."""

    clicked = Signal()

    def mousePressEvent(self, event) -> None:  # noqa: N802, ANN001
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class Card(QFrame):
    """Riquadro con titolo facoltativo.

    Con ``collapsible=True`` l'intestazione mostra una freccia e un clic sul titolo contrae/espande il contenuto
    (``add``/``add_layout`` finiscono in un contenitore che viene nascosto); ``collapsed_changed`` segnala il nuovo stato.
    """

    collapsed_changed = Signal(bool)

    def __init__(self, title: str = "", subtitle: str = "", object_name: str = "Card", parent: QWidget | None = None,
                 collapsible: bool = False, collapsed: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(20, 18, 20, 18)
        self.body.setSpacing(12)
        self.header: QHBoxLayout | None = None
        self.collapsible = bool(collapsible and title)
        self._collapsed = False
        self._arrow: QLabel | None = None
        self._subtitle: QLabel | None = None
        self._content_layout: QVBoxLayout = self.body
        if title:
            self.header = QHBoxLayout()
            self.header.setSpacing(10)
            if self.collapsible:
                self._arrow = label("▾", "h3")
                self._arrow.setFixedWidth(14)
                self.header.addWidget(self._arrow, 0, Qt.AlignmentFlag.AlignTop)
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(label(title, "h2"))
            if subtitle:
                self._subtitle = label(subtitle, "muted", wrap=True)
                col.addWidget(self._subtitle)
            self.header.addLayout(col, 1)
            if self.collapsible:
                head = _ClickableHeader()
                head.setCursor(Qt.CursorShape.PointingHandCursor)
                head.setToolTip(t("Clic per contrarre o espandere la sezione"))
                self.header.setContentsMargins(0, 0, 0, 0)
                head.setLayout(self.header)
                head.clicked.connect(self.toggle)
                self.body.addWidget(head)
                self._content = QWidget()
                self._content_layout = QVBoxLayout(self._content)
                self._content_layout.setContentsMargins(0, 0, 0, 0)
                self._content_layout.setSpacing(12)
                self.body.addWidget(self._content)
            else:
                self.body.addLayout(self.header)
        if self.collapsible and collapsed:
            self.set_collapsed(True)

    def add(self, widget: QWidget, stretch: int = 0) -> QWidget:
        self._content_layout.addWidget(widget, stretch)
        return widget

    def add_layout(self, layout) -> None:  # noqa: ANN001
        self._content_layout.addLayout(layout)

    def is_collapsed(self) -> bool:
        return self._collapsed

    def set_collapsed(self, collapsed: bool) -> None:
        if not self.collapsible or bool(collapsed) == self._collapsed:
            return
        self._collapsed = bool(collapsed)
        self._content.setVisible(not self._collapsed)
        if self._subtitle is not None:
            self._subtitle.setVisible(not self._collapsed)
        if self._arrow is not None:
            self._arrow.setText("▸" if self._collapsed else "▾")
        self.collapsed_changed.emit(self._collapsed)

    def toggle(self) -> None:
        self.set_collapsed(not self._collapsed)

    def add_header_widget(self, widget: QWidget) -> None:
        if self.header is not None:
            self.header.addWidget(widget, 0, Qt.AlignmentFlag.AlignTop)


class Banner(QFrame):
    def __init__(self, kind: str = "info", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Banner")
        self.setProperty("kind", kind)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        self.text = label("", wrap=True)
        lay.addWidget(self.text, 1)
        self.actions = QHBoxLayout()
        lay.addLayout(self.actions)
        self.hide()

    def show_message(self, text: str, kind: str = "info") -> None:
        self.setProperty("kind", kind)
        self.text.setText(text)
        restyle(self)
        self.show()

    def clear_actions(self) -> None:
        while self.actions.count():
            item = self.actions.takeAt(0)
            if item.widget():
                item.widget().deleteLater()


class StatTile(QWidget):
    def __init__(self, caption: str, value: str = "—", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(1)
        self.value = label(value, "stat")
        lay.addWidget(label(caption, "statlabel"))
        lay.addWidget(self.value)

    def set(self, value: str) -> None:
        self.value.setText(value)


class SegmentedControl(QWidget):
    changed = Signal(str)

    def __init__(self, options: dict[str, str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: dict[str, QPushButton] = {}
        keys = list(options)
        for i, key in enumerate(keys):
            btn = QPushButton(options[key])
            btn.setCheckable(True)
            btn.setProperty("segment", True)
            btn.setProperty("segpos", "first" if i == 0 else "last" if i == len(keys) - 1 else "mid")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, k=key: self.changed.emit(k))
            self.group.addButton(btn)
            self.buttons[key] = btn
            lay.addWidget(btn)
        lay.addStretch(1)

    def set_value(self, key: str) -> None:
        if key in self.buttons:
            self.buttons[key].setChecked(True)

    def value(self) -> str:
        for k, b in self.buttons.items():
            if b.isChecked():
                return k
        return next(iter(self.buttons))


class DropZone(QFrame):
    file_dropped = Signal(Path)
    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(190)
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setSpacing(6)
        icon = label("📖")
        icon.setStyleSheet("font-size: 34pt;")
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = label(t("Trascina qui un file EPUB"), "h2")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub = label(t("oppure fai clic per sceglierlo dal computer"), "muted")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(icon)
        lay.addWidget(title)
        lay.addWidget(sub)

    def mousePressEvent(self, event) -> None:  # noqa: N802, ANN001
        self.clicked.emit()
        super().mousePressEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        urls = event.mimeData().urls()
        if urls and urls[0].toLocalFile().lower().endswith(".epub"):
            event.acceptProposedAction()
            self.setProperty("hover", True)
            restyle(self)

    def dragLeaveEvent(self, event) -> None:  # noqa: N802, ANN001
        self.setProperty("hover", False)
        restyle(self)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        self.setProperty("hover", False)
        restyle(self)
        urls = event.mimeData().urls()
        if urls:
            self.file_dropped.emit(Path(urls[0].toLocalFile()))


class CoverLabel(QLabel):
    def __init__(self, width: int = 120, height: int = 176, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(width, height)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet("border-radius: 8px; background: rgba(127,127,127,0.12);")

    def set_image(self, data: bytes | None) -> None:
        if not data:
            self.setText("📘")
            self.setStyleSheet("border-radius: 8px; background: rgba(127,127,127,0.12); font-size: 32pt;")
            return
        pix = QPixmap()
        pix.loadFromData(data)
        if pix.isNull():
            self.set_image(None)
            return
        self.setPixmap(pix.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


def scroll_page(content: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(content)
    return area


class Page(QWidget):
    """Pagina con titolo, sottotitolo e contenuto scorrevole."""

    def __init__(self, title: str, subtitle: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        inner = QWidget()
        inner.setObjectName("Page")
        self.content = QVBoxLayout(inner)
        self.content.setContentsMargins(32, 28, 32, 28)
        self.content.setSpacing(16)
        head = QVBoxLayout()
        head.setSpacing(4)
        head.addWidget(label(title, "h1"))
        if subtitle:
            head.addWidget(label(subtitle, "muted", wrap=True))
        self.content.addLayout(head)
        outer.addWidget(scroll_page(inner))

    def add(self, widget: QWidget, stretch: int = 0) -> QWidget:
        self.content.addWidget(widget, stretch)
        return widget

    def finish(self) -> None:
        self.content.addStretch(1)


# ------------------------------------------------------------------ workers
class _Signals(QObject):
    progress = Signal(object)
    finished = Signal(object)
    failed = Signal(str)


class Task(QRunnable):
    """Esegue una funzione in un thread del pool. La funzione riceve ``report`` per il progresso."""

    def __init__(self, fn: Callable[..., object], *args: object, with_progress: bool = False, **kwargs: object) -> None:
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.with_progress = with_progress
        self.signals = _Signals()
        self.setAutoDelete(True)

    @Slot()
    def run(self) -> None:
        import logging
        import traceback

        try:
            if self.with_progress:
                result = self.fn(*self.args, report=self.signals.progress.emit, **self.kwargs)
            else:
                result = self.fn(*self.args, **self.kwargs)
        except Exception as exc:  # noqa: BLE001
            logging.getLogger("app.gui").error("Errore in attività: %s\n%s", exc, traceback.format_exc())
            self.signals.failed.emit(str(exc) or exc.__class__.__name__)
            return
        self.signals.finished.emit(result)


_ACTIVE: set[Task] = set()


def run_task(
    fn: Callable[..., object],
    *args: object,
    on_done: Callable[[object], None] | None = None,
    on_error: Callable[[str], None] | None = None,
    on_progress: Callable[[object], None] | None = None,
    **kwargs: object,
) -> Task:
    task = Task(fn, *args, with_progress=on_progress is not None, **kwargs)
    _ACTIVE.add(task)

    def cleanup(*_: object) -> None:
        _ACTIVE.discard(task)

    if on_progress:
        task.signals.progress.connect(on_progress)
    if on_done:
        task.signals.finished.connect(on_done)
    if on_error:
        task.signals.failed.connect(on_error)
    task.signals.finished.connect(cleanup)
    task.signals.failed.connect(cleanup)
    QThreadPool.globalInstance().start(task)
    return task


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit not in ("B", "KB") else f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def human_time(seconds: float) -> str:
    if seconds <= 0:
        return "—"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} h {m:02d} min"
    if m:
        return f"{m} min {s:02d} s"
    return f"{s} s"


def fmt_int(n: int) -> str:
    from app.i18n import current_language

    text = f"{int(n):,}"
    return text.replace(",", ".") if current_language() == "it" else text
