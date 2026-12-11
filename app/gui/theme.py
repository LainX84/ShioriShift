"""Tema grafico (QSS) chiaro e scuro."""

from __future__ import annotations

from string import Template

PALETTES = {
    "dark": {
        "bg": "#0e1014",
        "sidebar": "#12151b",
        "surface": "#171a21",
        "card": "#1c2029",
        "card_hover": "#222734",
        "input": "#12151b",
        "border": "#2a303c",
        "border_strong": "#3a4252",
        "text": "#e8eaf0",
        "muted": "#9aa3b5",
        "faint": "#6b7385",
        "accent": "#7c6cff",
        "accent_hover": "#8f81ff",
        "accent_soft": "#2a2550",
        "accent_text": "#ffffff",
        "success": "#3ecf8e",
        "success_soft": "#163a2b",
        "warning": "#f5a524",
        "warning_soft": "#3d2e10",
        "danger": "#f0506e",
        "danger_soft": "#3d1620",
        "selection": "#3b3480",
    },
    "light": {
        "bg": "#f4f5f8",
        "sidebar": "#eceef3",
        "surface": "#ffffff",
        "card": "#ffffff",
        "card_hover": "#f7f7fb",
        "input": "#f7f8fa",
        "border": "#dfe2ea",
        "border_strong": "#c9cdd8",
        "text": "#1a1d24",
        "muted": "#5d6475",
        "faint": "#8a91a2",
        "accent": "#5b4be0",
        "accent_hover": "#4c3dd0",
        "accent_soft": "#e9e6ff",
        "accent_text": "#ffffff",
        "success": "#16a36a",
        "success_soft": "#ddf5ea",
        "warning": "#b7791f",
        "warning_soft": "#fdf1dc",
        "danger": "#d33b5a",
        "danger_soft": "#fbe3e8",
        "selection": "#d9d4ff",
    },
}

_QSS = Template(
    """
* { font-family: "Segoe UI Variable Text", "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif; font-size: 10pt; color: $text; }
QMainWindow, QWidget#Root { background: $bg; }
QWidget#Page, QScrollArea, QScrollArea > QWidget > QWidget { background: $bg; border: none; }
QToolTip { background: $card; color: $text; border: 1px solid $border_strong; padding: 6px 8px; border-radius: 6px; }

/* ---------- sidebar */
QFrame#Sidebar { background: $sidebar; border-right: 1px solid $border; }
QLabel#AppTitle { font-size: 13pt; font-weight: 700; }
QLabel#AppVersion { color: $faint; font-size: 8.5pt; }
QPushButton[nav="true"] {
    text-align: left; padding: 9px 14px; border: none; border-radius: 8px;
    background: transparent; color: $muted; font-weight: 600;
}
QPushButton[nav="true"]:hover { background: $card_hover; color: $text; }
QPushButton[nav="true"]:checked { background: $accent_soft; color: $text; }
QFrame#EngineBadge { background: $card; border: 1px solid $border; border-radius: 10px; }

/* ---------- typography */
QLabel[role="h1"] { font-size: 19pt; font-weight: 700; }
QLabel[role="h2"] { font-size: 12.5pt; font-weight: 650; }
QLabel[role="h3"] { font-size: 10.5pt; font-weight: 650; }
QLabel[role="muted"] { color: $muted; }
QLabel[role="faint"] { color: $faint; font-size: 9pt; }
QLabel[role="ok"] { color: $success; font-weight: 600; }
QLabel[role="stat"] { font-size: 15pt; font-weight: 700; }
QLabel[role="statlabel"] { color: $faint; font-size: 8.5pt; text-transform: uppercase; letter-spacing: 0.5px; }
QLabel[role="mono"] { font-family: "Cascadia Mono", Consolas, "DejaVu Sans Mono", monospace; font-size: 9pt; color: $muted; }

/* ---------- cards */
QFrame#Card { background: $card; border: 1px solid $border; border-radius: 14px; }
QFrame#SubCard { background: $surface; border: 1px solid $border; border-radius: 10px; }
QFrame#ModelCard { background: $card; border: 1px solid $border; border-radius: 14px; }
QFrame#ModelCard[recommended="true"] { border: 1px solid $accent; }
QFrame#DropZone { background: $surface; border: 2px dashed $border_strong; border-radius: 14px; }
QFrame#DropZone[hover="true"] { border-color: $accent; background: $accent_soft; }
QFrame#Banner { border-radius: 10px; padding: 4px; }
QFrame#Banner[kind="success"] { background: $success_soft; border: 1px solid $success; }
QFrame#Banner[kind="warning"] { background: $warning_soft; border: 1px solid $warning; }
QFrame#Banner[kind="danger"] { background: $danger_soft; border: 1px solid $danger; }
QFrame#Banner[kind="info"] { background: $accent_soft; border: 1px solid $accent; }
QFrame#Separator { background: $border; max-height: 1px; min-height: 1px; border: none; }

/* ---------- pills */
QLabel[pill="true"] { border-radius: 9px; padding: 2px 9px; font-size: 8.5pt; font-weight: 650; background: $surface; color: $muted; border: 1px solid $border; }
QLabel[pill="accent"] { border-radius: 9px; padding: 2px 9px; font-size: 8.5pt; font-weight: 650; background: $accent_soft; color: $accent_hover; border: 1px solid $accent; }
QLabel[pill="success"] { border-radius: 9px; padding: 2px 9px; font-size: 8.5pt; font-weight: 650; background: $success_soft; color: $success; border: 1px solid $success; }
QLabel[pill="warning"] { border-radius: 9px; padding: 2px 9px; font-size: 8.5pt; font-weight: 650; background: $warning_soft; color: $warning; border: 1px solid $warning; }
QLabel[pill="danger"] { border-radius: 9px; padding: 2px 9px; font-size: 8.5pt; font-weight: 650; background: $danger_soft; color: $danger; border: 1px solid $danger; }

/* ---------- buttons */
QPushButton {
    background: $surface; border: 1px solid $border_strong; border-radius: 8px;
    padding: 7px 14px; font-weight: 600;
}
QPushButton:hover { background: $card_hover; border-color: $accent; }
QPushButton:pressed { background: $accent_soft; }
QPushButton:disabled { color: $faint; border-color: $border; background: $surface; }
QPushButton[variant="primary"] { background: $accent; color: $accent_text; border: 1px solid $accent; }
QPushButton[variant="primary"]:hover { background: $accent_hover; }
QPushButton[variant="primary"]:disabled { background: $border; border-color: $border; color: $faint; }
QPushButton[variant="danger"] { color: $danger; border-color: $danger; background: transparent; }
QPushButton[variant="danger"]:hover { background: $danger_soft; }
QPushButton[variant="danger"]:disabled { color: $faint; border-color: $border; }
QPushButton[variant="ghost"] { background: transparent; border: none; color: $muted; padding: 6px 10px; }
QPushButton[variant="ghost"]:hover { color: $text; background: $card_hover; }
QPushButton[size="lg"] { padding: 11px 22px; font-size: 11pt; border-radius: 10px; }
QPushButton[segment="true"] { border-radius: 0; padding: 7px 16px; background: $input; }
QPushButton[segment="true"]:checked { background: $accent; color: $accent_text; border-color: $accent; }
QPushButton[segpos="first"] { border-top-left-radius: 8px; border-bottom-left-radius: 8px; }
QPushButton[segpos="last"] { border-top-right-radius: 8px; border-bottom-right-radius: 8px; }
QToolButton { background: transparent; border: none; border-radius: 6px; padding: 4px; }
QToolButton:hover { background: $card_hover; }

/* ---------- inputs */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit {
    background: $input; border: 1px solid $border; border-radius: 8px; padding: 6px 9px;
    selection-background-color: $selection;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus, QTextEdit:focus { border-color: $accent; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled { color: $faint; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView { background: $card; border: 1px solid $border_strong; selection-background-color: $accent_soft; outline: none; padding: 4px; }
QSpinBox, QDoubleSpinBox { padding: 4px 8px; }
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button { width: 16px; border: none; }
QCheckBox, QRadioButton { spacing: 8px; }
QCheckBox::indicator, QRadioButton::indicator { width: 16px; height: 16px; }
QCheckBox::indicator { border: 1px solid $border_strong; border-radius: 4px; background: $input; }
QCheckBox::indicator:checked { background: $accent; border-color: $accent; }
QRadioButton::indicator { border: 1px solid $border_strong; border-radius: 8px; background: $input; }
QRadioButton::indicator:checked { background: $accent; border: 1px solid $accent; border-radius: 8px; }

/* ---------- progress */
QProgressBar { background: $input; border: 1px solid $border; border-radius: 7px; height: 14px; text-align: center; font-size: 8.5pt; color: $muted; }
QProgressBar::chunk { background: $accent; border-radius: 6px; }
QProgressBar[thin="true"] { max-height: 6px; min-height: 6px; border: none; border-radius: 3px; }
QProgressBar[thin="true"]::chunk { border-radius: 3px; }

/* ---------- tables & lists */
QTableWidget, QTableView, QListWidget, QTreeWidget {
    background: $surface; border: 1px solid $border; border-radius: 10px; gridline-color: $border;
    selection-background-color: $accent_soft; selection-color: $text; alternate-background-color: $card;
}
QHeaderView::section { background: $card; color: $muted; border: none; border-bottom: 1px solid $border; padding: 7px 8px; font-weight: 650; }
QTableCornerButton::section { background: $card; border: none; }
QListWidget::item { padding: 6px; border-radius: 6px; }
QListWidget::item:selected { background: $accent_soft; }

/* ---------- scrollbars */
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: $border_strong; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: $faint; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: $border_strong; border-radius: 4px; min-width: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

QStatusBar { background: $sidebar; border-top: 1px solid $border; color: $muted; }
QStatusBar QLabel { color: $muted; font-size: 9pt; }
QSplitter::handle { background: $border; }
QMessageBox, QDialog { background: $surface; }
QMenu { background: $card; border: 1px solid $border_strong; padding: 4px; border-radius: 8px; }
QMenu::item { padding: 6px 18px; border-radius: 6px; }
QMenu::item:selected { background: $accent_soft; }
"""
)


def stylesheet(theme: str) -> str:
    return _QSS.substitute(PALETTES.get(theme, PALETTES["dark"]))


def color(theme: str, key: str) -> str:
    return PALETTES.get(theme, PALETTES["dark"])[key]
