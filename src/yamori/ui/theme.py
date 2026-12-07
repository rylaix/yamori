# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Design tokens and the application stylesheet: "Yozakura", the Rylaix universe look.

Yamori is a tool of the Rylaix universe (夜桜の宇宙, the night-sakura universe), so it wears
the universe's colours: a violet nebula over the void, star-white text, lilac for selection,
pink for what you love and cyan for what's still on its way. DM Sans carries the text,
JetBrains Mono the small machine-ish labels (counts, URLs, badges), and Japanese tags are
set in heavy Noto Sans CJK, as on rylaix.com. Saved images stay the brightest thing on screen.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from string import Template
from typing import Any, Final

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication, QMenu, QProxyStyle, QStyleFactory

FONT_DIR: Final = Path(__file__).with_name("fonts")
BODY_FAMILIES: Final = ("DM Sans", "Inter", "Noto Sans", "DejaVu Sans")
DISPLAY_FAMILIES: Final = ("DM Sans", "Inter Display", "Inter", "Noto Sans")
MONO_FAMILIES: Final = ("JetBrains Mono", "Hack", "DejaVu Sans Mono")
JP_FAMILIES: Final = ("Noto Sans CJK JP", "Noto Sans JP", "Noto Sans CJK SC", "sans-serif")


@dataclass(frozen=True, slots=True)
class Tokens:
    bg: str = "#0d0b1c"  # the void, lifted just enough for layered panels
    sunken: str = "#0a0916"
    surface: str = "#15122b"  # nebula
    raised: str = "#1e1a3a"
    hover: str = "#282350"
    border: str = "#29244a"
    border_strong: str = "#3d3568"
    text: str = "#f4f1ff"  # star
    text_soft: str = "#c6c1da"
    muted: str = "#a8a2c0"
    faint: str = "#6c6690"
    accent: str = "#a97cff"  # lilac: selection, focus, toggles
    accent_hover: str = "#c4a5ff"
    accent_ink: str = "#ffffff"  # text on the violet gradient
    accent_soft: str = "#2b2152"
    accent_from: str = "#7c4dea"  # the universe gradient (--grad)
    accent_mid: str = "#9b5de5"
    accent_to: str = "#b26ad8"
    favorite: str = "#ff5fa8"  # pink: things you love
    info: str = "#67e8f9"  # cyan: still on its way
    success: str = "#67e6a2"
    warning: str = "#ffd166"  # volt
    warning_soft: str = "#35301f"
    danger: str = "#ff6b8b"
    danger_soft: str = "#371631"
    danger_border: str = "#5f2442"
    stage: str = "#060710"  # media viewer: the true void


TOKENS: Final = Tokens()

_STYLESHEET: Final = Template("""
* { outline: 0; }
QMainWindow, QDialog { background: $bg; }
#Page {
    background: qradialgradient(cx: 0.92, cy: -0.05, radius: 0.85, fx: 0.92, fy: -0.05,
        stop: 0 #2a1f52, stop: 0.55 #141130, stop: 1 $bg);
}
QWidget { color: $text; font-size: 13px; }
QToolTip {
    background: $raised; color: $text; border: 1px solid $border_strong;
    padding: 6px 9px; border-radius: 9px;
}

#NavRail { background: $sunken; border-right: 1px solid $border; }
#NavRail QToolButton {
    background: transparent; border: none; border-radius: 14px;
    padding: 9px 2px 7px 2px; color: $muted; font-size: 11px; font-weight: 600;
}
#NavRail QToolButton:hover { color: $text; }
#NavRail QToolButton:checked, #NavRail QToolButton:checked:hover {
    background: transparent; color: $text;
}

QLabel[role="title"] { font-size: 28px; font-weight: 700; letter-spacing: -1px; }
QLabel[role="jp"] {
    font-family: "Noto Sans CJK JP", "Noto Sans JP"; font-size: 14px; font-weight: 900;
    color: $favorite;
}
QLabel[role="subtitle"] { font-size: 16px; font-weight: 700; letter-spacing: -0.2px; }
QLabel[role="muted"] { color: $muted; }
QLabel[role="mono"] {
    font-family: "JetBrains Mono", monospace; font-size: 12px; color: $muted;
}
QLabel[role="faint"] { color: $faint; font-size: 12px; }
QLabel[role="setting"] { font-size: 13.5px; font-weight: 600; }
QLabel[role="error"] { color: $danger; font-size: 12px; }
QLabel[role="name"] { font-size: 15px; font-weight: 700; }
QLabel[role="body"] { font-size: 15px; color: $text; }
QLabel[role="chip"] {
    background: rgba(20, 17, 40, 0.7); color: #e3d6ff; border: 1px solid rgba(205, 176, 255, 0.3);
    border-radius: 10px; padding: 2px 9px; font-family: "JetBrains Mono", monospace;
    font-size: 11px; font-weight: 500;
}
QLabel[role="chip-warning"] {
    background: $warning_soft; color: $warning; border-radius: 10px; padding: 2px 9px;
    font-family: "JetBrains Mono", monospace; font-size: 11px; font-weight: 500;
}
QLabel[role="bubble"] {
    background: rgba(20, 16, 42, 0.92); color: $text; border: 1px solid rgba(205, 176, 255, 0.28);
    border-radius: 16px; padding: 14px 18px; font-size: 14px;
}
#Bubble {
    background: rgba(20, 16, 42, 0.92); border: 1px solid rgba(205, 176, 255, 0.28);
    border-radius: 18px;
}
QLabel[role="nameplate"] {
    background: #fbeaf3; color: #d63a7f; border-radius: 12px; padding: 3px 14px;
    font-size: 14px; font-weight: 700;
}

QPushButton {
    background: $raised; border: 1px solid $border; border-radius: 11px;
    padding: 7px 14px; font-weight: 600; color: $text;
}
QPushButton:hover { background: $hover; border-color: $border_strong; }
QPushButton:pressed { background: $border; }
QPushButton:disabled { color: $faint; background: $surface; border-color: $border; }
QPushButton[variant="primary"] {
    background: qlineargradient(x1: 0, y1: 0, x2: 1, y2: 1,
        stop: 0 $accent_from, stop: 0.55 $accent_mid, stop: 1 $accent_to);
    border: 1px solid rgba(214, 173, 255, 0.45); color: $accent_ink; font-weight: 700;
}
QPushButton[variant="primary"]:hover {
    background: qlineargradient(x1: 0, y1: 0, x2: 1, y2: 1,
        stop: 0 #8d62f0, stop: 0.55 #ab72ec, stop: 1 #c27fe2);
}
QPushButton[variant="primary"]:disabled {
    background: $accent_soft; border-color: $accent_soft; color: $faint;
}
QPushButton[variant="danger"] {
    background: $danger_soft; border-color: $danger_border; color: $danger;
}
QPushButton[variant="danger"]:hover { background: #46193b; }
QPushButton[variant="ghost"] { background: transparent; border-color: transparent; color: $muted; }
QPushButton[variant="ghost"]:hover { background: $hover; color: $text; }
QPushButton[variant="ghost"]:disabled { background: transparent; color: $faint; }
QPushButton[variant="link"] {
    background: transparent; border: none; padding: 0; text-align: left; font-weight: 700;
}
QPushButton[variant="link"]:hover { color: $accent_hover; }
QPushButton[variant="name"] {
    background: transparent; border: none; padding: 0; text-align: left;
    font-size: 17px; font-weight: 700;
}
QPushButton[variant="name"]:hover { color: $accent_hover; }
QPushButton[variant="handle"] {
    background: transparent; border: none; padding: 0; text-align: left;
    color: $muted; font-family: "JetBrains Mono", monospace; font-size: 12px; font-weight: 400;
}
QPushButton[variant="handle"]:hover { color: $accent_hover; }
QPushButton::menu-indicator { subcontrol-position: right center; right: 8px; width: 8px; }

#Segmented {
    background: rgba(10, 9, 22, 0.75); border: 1px solid $border; border-radius: 12px;
}
#Segmented QPushButton {
    background: transparent; border: none; border-radius: 9px; padding: 5px 12px;
    color: $muted; font-weight: 600;
}
#Segmented QPushButton:hover { color: $text; background: transparent; }
#Segmented QPushButton:checked { color: $text; background: transparent; }

QLineEdit, QPlainTextEdit, QComboBox {
    background: rgba(10, 9, 22, 0.8); border: 1px solid $border; border-radius: 11px;
    padding: 7px 10px; selection-background-color: $accent_from; selection-color: #ffffff;
}
QLineEdit:hover, QComboBox:hover { border-color: $border_strong; }
QSpinBox, QDateEdit {
    background: $sunken; border: 1px solid $border; border-radius: 11px;
    padding: 0 10px; min-height: 32px; selection-background-color: $accent_from;
}
QSpinBox QLineEdit, QDateEdit QLineEdit {
    background: transparent; border: none; padding: 0 0 0 10px;
}
QSpinBox::up-button, QSpinBox::down-button { width: 0; border: none; }
QDateEdit::up-button, QDateEdit::down-button { width: 0; border: none; }
QDateEdit::drop-down { border: none; width: 22px; }
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDateEdit:focus, QComboBox:focus {
    border-color: $accent;
}
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView {
    background: $raised; border: 1px solid $border_strong; selection-background-color: $accent_soft;
    padding: 4px;
}
QCheckBox { spacing: 9px; }
QCheckBox::indicator {
    width: 17px; height: 17px; border-radius: 6px; border: 1px solid $border_strong;
    background: $sunken;
}
QCheckBox::indicator:hover { border-color: $accent; }
QCheckBox::indicator:checked { background: $accent; border-color: $accent; }

QListView#PostList { background: transparent; border: none; }
#Collections { background: rgba(10, 9, 22, 0.55); border-right: 1px solid $border; }
QListWidget#CollectionList { background: transparent; border: none; }
QMenu {
    background: $raised; border: 1px solid $border_strong; border-radius: 12px; padding: 6px;
}
QMenu::item { padding: 7px 26px 7px 12px; border-radius: 8px; }
QMenu::item:selected { background: $accent_soft; color: $text; }
QMenu::separator { height: 1px; background: $border; margin: 5px 8px; }
QMenu::icon { padding-left: 8px; }
QTableView {
    background: rgba(21, 18, 43, 0.86); border: 1px solid $border; border-radius: 16px;
    gridline-color: transparent; selection-background-color: $accent_soft;
    selection-color: $text; alternate-background-color: rgba(30, 26, 58, 0.55);
}
QTableView::item { padding: 6px 8px; border: none; }
QHeaderView::section {
    background: transparent; color: $muted; border: none; border-bottom: 1px solid $border;
    padding: 10px 8px; font-weight: 600; font-size: 12px;
}
QTableCornerButton::section { background: transparent; border: none; }

QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 3px 2px; }
QScrollBar::handle:vertical { background: $border_strong; border-radius: 3px; min-height: 36px; }
QScrollBar::handle:vertical:hover { background: $faint; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px 3px; }
QScrollBar::handle:horizontal { background: $border_strong; border-radius: 3px; min-width: 36px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }

QSplitter::handle { background: $border; }
QSplitter::handle:horizontal { width: 1px; }

QProgressBar {
    background: $raised; border: none; border-radius: 3px; max-height: 6px; min-height: 6px;
}
QProgressBar::chunk {
    border-radius: 3px;
    background: qlineargradient(x1: 0, y1: 0, x2: 1, y2: 0,
        stop: 0 $accent_from, stop: 1 $favorite);
}

QSlider::groove:horizontal { height: 4px; background: $border_strong; border-radius: 2px; }
QSlider::sub-page:horizontal { background: $accent; border-radius: 2px; }
QSlider::handle:horizontal {
    background: $text; width: 12px; height: 12px; margin: -4px 0; border-radius: 6px;
}

#Card {
    background: rgba(21, 18, 43, 0.86); border: 1px solid rgba(201, 185, 255, 0.15);
    border-radius: 20px;
}
#QuoteCard {
    background: rgba(10, 9, 22, 0.7); border: 1px solid $border; border-radius: 14px;
}
#ActionBar { background: transparent; border-bottom: 1px solid $border; }
#Panel {
    background: rgba(21, 18, 43, 0.86); border: 1px solid rgba(201, 185, 255, 0.15);
    border-radius: 18px;
}
#UpdateBanner {
    background: rgba(20, 16, 42, 0.94); border: 1px solid rgba(255, 95, 168, 0.38);
    border-radius: 18px; margin: 12px 18px 0 18px;
}
#Toast {
    background: rgba(30, 26, 58, 0.97); border: 1px solid rgba(205, 176, 255, 0.3);
    border-radius: 14px;
}
#DetailSheet { background: transparent; border-left: 1px solid $border; }
#Stepper { background: $sunken; border: 1px solid $border; border-radius: 11px; }
#Stepper QPushButton {
    background: transparent; border: none; border-radius: 8px; padding: 0;
    font-size: 16px; font-weight: 500; color: $text;
}
#Stepper QPushButton:hover { background: $hover; }
#Stepper QPushButton:disabled { color: $faint; background: transparent; }
#Stepper QLabel { font-family: "JetBrains Mono", monospace; font-weight: 700; }
#FindingBlocker { background: $danger_soft; border-radius: 10px; }
#FindingWarning { background: $warning_soft; border-radius: 10px; }
#FindingInfo { background: $accent_soft; border-radius: 10px; }
#UrlBox {
    background: $sunken; border: 1px solid $border; border-radius: 10px;
    font-family: "JetBrains Mono", monospace; font-size: 12px;
}
""")


def register_fonts() -> None:
    """Load the bundled DM Sans and JetBrains Mono (SIL Open Font License, see fonts/)."""
    for font_file in sorted(FONT_DIR.glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(font_file))


def display_font(point_size: float, weight: QFont.Weight = QFont.Weight.Bold) -> QFont:
    font = QFont()
    font.setFamilies(list(DISPLAY_FAMILIES))
    font.setPointSizeF(point_size)
    font.setWeight(weight)
    return font


def apply_theme(app: QApplication) -> None:
    app.setStyle(_Style(QStyleFactory.create("Fusion")))
    register_fonts()

    font = QFont()
    font.setFamilies(list(BODY_FAMILIES))
    font.setPointSizeF(10.0)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    app.setFont(font)

    palette = QPalette()
    roles = {
        QPalette.ColorRole.Window: TOKENS.bg,
        QPalette.ColorRole.WindowText: TOKENS.text,
        QPalette.ColorRole.Base: TOKENS.surface,
        QPalette.ColorRole.AlternateBase: TOKENS.raised,
        QPalette.ColorRole.Text: TOKENS.text,
        QPalette.ColorRole.Button: TOKENS.raised,
        QPalette.ColorRole.ButtonText: TOKENS.text,
        QPalette.ColorRole.Highlight: TOKENS.accent,
        QPalette.ColorRole.HighlightedText: TOKENS.accent_ink,
        QPalette.ColorRole.ToolTipBase: TOKENS.raised,
        QPalette.ColorRole.ToolTipText: TOKENS.text,
        QPalette.ColorRole.PlaceholderText: TOKENS.faint,
        QPalette.ColorRole.Link: TOKENS.accent,
    }
    for role, color in roles.items():
        palette.setColor(role, QColor(color))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(TOKENS.faint))
    palette.setColor(
        QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(TOKENS.faint)
    )
    app.setPalette(palette)
    app.setStyleSheet(_STYLESHEET.substitute(asdict(TOKENS)))


class _Style(QProxyStyle):
    """Fusion, with menus that show their rounded corners.

    The stylesheet rounds every menu, but a menu is a window of its own and the system fills
    that window edge to edge, so the corners came out square. A see-through window leaves only
    the rounded shape. It has to be set before the menu's window exists, which polishing is.
    """

    # Qt calls this for widgets, palettes and the application alike.
    def polish(self, target: Any) -> Any:
        if isinstance(target, QMenu) and not target.testAttribute(
            Qt.WidgetAttribute.WA_TranslucentBackground
        ):
            target.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            target.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint)
        return super().polish(target)
