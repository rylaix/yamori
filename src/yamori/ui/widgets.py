# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Reusable building blocks."""

from __future__ import annotations

import random
from collections.abc import Sequence
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Final

from PySide6.QtCore import (
    QDate,
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QEnterEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QRadialGradient,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QBoxLayout,
    QButtonGroup,
    QComboBox,
    QDateEdit,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from yamori.ui import icons, motion
from yamori.ui.theme import TOKENS


class PlainLabel(QLabel):
    """A QLabel that can never interpret its text as markup.

    QLabel's default (Qt.AutoText) renders anything that looks like HTML. Untrusted strings
    such as display names, bios and error messages must only ever go through this class.
    """

    def __init__(
        self, text: str = "", role: str | None = None, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setText(text)
        if role:
            self.setProperty("role", role)


def button(
    text: str, icon_name: str | None = None, variant: str | None = None, tooltip: str | None = None
) -> QPushButton:
    widget = QPushButton(text)
    if variant:
        widget.setProperty("variant", variant)
    if icon_name:
        color = (
            TOKENS.accent_ink
            if variant == "primary"
            else (TOKENS.danger if variant == "danger" else TOKENS.text)
        )
        widget.setIcon(icons.icon(icon_name, color))
        widget.setIconSize(QSize(16, 16))
    if tooltip:
        widget.setToolTip(tooltip)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    return widget


def hline() -> QFrame:
    line = QFrame()
    line.setFixedHeight(1)
    line.setStyleSheet(f"background: {TOKENS.border};")
    return line


class SegmentedControl(QFrame):
    changed = Signal(str)

    def __init__(self, options: Sequence[tuple[str, str]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Segmented")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        for index, (key, label) in enumerate(options):
            option = QPushButton(label)
            option.setCheckable(True)
            option.setChecked(index == 0)
            option.setCursor(Qt.CursorShape.PointingHandCursor)
            option.setProperty("key", key)
            self._group.addButton(option)
            layout.addWidget(option)
        self._pill = motion.SlidingIndicator(self, accent_bar=False)
        self._group.buttonClicked.connect(self._on_clicked)

    def select(self, key: str) -> None:
        """Check the option with `key` without emitting `changed`."""
        for option in self._group.buttons():
            if option.property("key") == key:
                option.setChecked(True)
                self._pill.follow(option, animate=self.isVisible())
                return

    def current(self) -> str:
        checked = self._group.checkedButton()
        return str(checked.property("key")) if checked is not None else ""

    def _on_clicked(self, option: QAbstractButton) -> None:
        self._pill.follow(option)
        self.changed.emit(str(option.property("key")))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        QTimer.singleShot(0, self._place_pill)

    def _place_pill(self) -> None:
        checked = self._group.checkedButton()  # looked up now, not when scheduled
        if checked is not None:
            self._pill.follow(checked, animate=False)


class AvatarButton(QAbstractButton):
    """Circular avatar; clickable (opens the profile, after confirmation)."""

    def __init__(
        self, diameter: int, ring: str | None = None, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._diameter = diameter
        self._ring = ring
        self._pixmap: QPixmap | None = None
        self.setFixedSize(diameter, diameter)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_pixmap(self, pixmap: QPixmap) -> None:
        self._pixmap = pixmap
        self.update()

    def paintEvent(self, _: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._pixmap is not None:
            painter.drawPixmap(0, 0, self._pixmap)
        if self._ring:
            pen = QPen(QColor(self._ring), 4)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QRectF(2, 2, self._diameter - 4, self._diameter - 4))
        if self.underMouse():
            painter.setBrush(QColor(255, 255, 255, 28))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QRectF(0, 0, self._diameter, self._diameter))


ASSETS: Final = Path(__file__).with_name("assets")
_MOODS: Final = {
    "calm": "lunari-calm",
    "smug": "lunari-smug",
    "excited": "lunari-excited",
    "sad": "lunari-sad",
}


class LunariFace(QWidget):
    """Lunari's portrait in a glowing ring, the way she sits in the corner of rylaix.com."""

    def __init__(self, diameter: int = 96, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._diameter = diameter
        self._mood = ""
        self._face: QPixmap | None = None
        self.setFixedSize(diameter + 24, diameter + 24)
        self.set_mood("calm")

    def set_mood(self, mood: str) -> None:
        if mood == self._mood:
            return
        self._mood = mood
        path = ASSETS / "lunari" / f"{_MOODS.get(mood, 'lunari-calm')}.webp"
        source = QPixmap(str(path))
        self._face = None if source.isNull() else source
        self.update()

    def paintEvent(self, _: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        center = QRectF(self.rect()).center()
        # The halo must fade out inside the widget, or its edges show as a faint square.
        glow = QRadialGradient(center, min(self.width(), self.height()) / 2)
        glow.setColorAt(0.70, QColor(169, 124, 255, 90))
        glow.setColorAt(1.0, QColor(169, 124, 255, 0))
        painter.fillRect(self.rect(), glow)
        circle = QRectF(0, 0, self._diameter, self._diameter)
        circle.moveCenter(center)
        clip = QPainterPath()
        clip.addEllipse(circle)
        painter.save()
        painter.setClipPath(clip)
        painter.fillPath(clip, QColor(TOKENS.surface))
        if self._face is not None:
            side = min(self._face.width(), self._face.height())
            source = QRectF((self._face.width() - side) / 2, 0, side, side)
            painter.drawPixmap(circle, self._face, source)
        painter.restore()
        painter.setPen(QPen(QColor("#d6adff"), 1.6))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(circle)
        moon = QRectF(0, 0, 9, 9)  # the little pink moon of the universe mark
        moon.moveCenter(QPointF(circle.right() - 6, circle.top() + 8))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#ffc2e0"))
        painter.drawEllipse(moon)


class EmptyState(QWidget):
    """An empty view. With a mood, Lunari says it, MiSide-style: name plate and bubble."""

    def __init__(
        self,
        icon_name: str,
        title: str,
        body: str,
        action: QPushButton | None = None,
        mood: str | None = None,
    ) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.addStretch(1)
        self._face: LunariFace | None = None
        if mood is not None:
            self._face = LunariFace(92)
            self._face.set_mood(mood)
            layout.addWidget(self._face, alignment=Qt.AlignmentFlag.AlignHCenter)
            plate = PlainLabel("Lunari", "nameplate")
            layout.addWidget(plate, alignment=Qt.AlignmentFlag.AlignHCenter)
            layout.addSpacing(6)
            bubble = QFrame()
            bubble.setObjectName("Bubble")
            # A fixed width lets wrapped lines claim their height; a shrink-to-fit bubble
            # would clip the first line.
            bubble.setFixedWidth(380)
            inner = QVBoxLayout(bubble)
            inner.setContentsMargins(20, 14, 20, 16)
            inner.setSpacing(4)
            self._heading = PlainLabel(title, "subtitle")
            self._body = PlainLabel(body, "muted")
            for label in (self._heading, self._body):
                label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                label.setWordWrap(True)
                inner.addWidget(label)
            self._text_width = bubble.width() - 40
            self._fit_text()
            layout.addWidget(bubble, alignment=Qt.AlignmentFlag.AlignHCenter)
        else:
            glyph = motion.Floating(icons.pixmap(icon_name, TOKENS.faint, 44))
            layout.addWidget(glyph, alignment=Qt.AlignmentFlag.AlignHCenter)
            layout.addSpacing(10)
            self._heading = PlainLabel(title, "subtitle")
            self._heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(self._heading)
            self._body = PlainLabel(body, "muted")
            self._body.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._body.setWordWrap(True)
            self._body.setMaximumWidth(420)
            layout.addWidget(self._body, alignment=Qt.AlignmentFlag.AlignHCenter)
        if action is not None:
            layout.addSpacing(14)
            layout.addWidget(action, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(2)

    def set_text(self, title: str, body: str, mood: str | None = None) -> None:
        self._heading.setText(title)
        self._body.setText(body)
        self._body.setVisible(bool(body))
        self._fit_text()
        if mood is not None and self._face is not None:
            self._face.set_mood(mood)

    def _fit_text(self) -> None:
        # Wrapped labels in a fixed-width bubble don't claim their height on their own, so
        # each one gets the height its text needs at the bubble's width.
        if self._face is None:
            return
        for label in (self._heading, self._body):
            height = label.heightForWidth(self._text_width)
            if height > 0:
                label.setFixedHeight(height)


class UpdateBanner(QFrame):
    """Lunari's note that a new release is out, shown above the pages until dismissed."""

    open_requested = Signal(str)
    skip_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("UpdateBanner")
        self._version = ""
        self._url = ""
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 6, 12, 6)
        row.setSpacing(12)
        face = LunariFace(44)
        face.set_mood("excited")
        row.addWidget(face)
        text = QVBoxLayout()
        text.setSpacing(3)
        heading = QHBoxLayout()
        heading.setSpacing(10)
        heading.addWidget(PlainLabel("Lunari", "nameplate"))
        self._title = PlainLabel("", "subtitle")
        heading.addWidget(self._title)
        heading.addStretch(1)
        text.addLayout(heading)
        self._body = PlainLabel("", "muted")
        self._body.setWordWrap(True)
        text.addWidget(self._body)
        row.addLayout(text, 1)
        notes = button("What's new", "external", "primary")
        notes.clicked.connect(lambda: self.open_requested.emit(self._url))
        skip = button("Skip this version", None, "ghost")
        skip.clicked.connect(lambda: self.skip_requested.emit(self._version))
        later = button("", "close", "ghost", "Remind me next time")
        later.clicked.connect(self.hide)
        for widget in (notes, skip, later):
            row.addWidget(widget, alignment=Qt.AlignmentFlag.AlignVCenter)
        self.hide()

    def show_release(self, version: str, url: str, notes: str) -> None:
        self._version = version
        self._url = url
        self._title.setText(f"Yamori {version} is out")
        self._body.setText(
            notes or "A new version is waiting on GitHub. I'll keep watch while you update."
        )
        self.show()


class StarfieldRail(QFrame):
    """The navigation rail with a quiet night sky behind it, as on rylaix.com."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        rng = random.Random(7)  # noqa: S311 - decoration, not security: the same sky every time
        self._stars = [(rng.random(), rng.random(), rng.uniform(0.6, 1.6), rng.randint(40, 150))
                       for _ in range(46)]  # fmt: skip
        self._petals = [(0.22, 0.58, 28), (0.74, 0.81, -35), (0.5, 0.33, 12)]

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        width, height = self.width(), self.height()
        haze = QRadialGradient(QPointF(width * 0.5, height * 1.05), height * 0.55)
        haze.setColorAt(0, QColor(255, 95, 168, 38))
        haze.setColorAt(1, QColor(255, 95, 168, 0))
        painter.fillRect(self.rect(), haze)
        for x, y, size, alpha in self._stars:
            painter.setBrush(QColor(244, 241, 255, alpha))
            painter.drawEllipse(QPointF(x * width, y * height), size / 2, size / 2)
        for x, y, angle in self._petals:
            painter.save()
            painter.translate(x * width, y * height)
            painter.rotate(angle)
            petal = QPainterPath()
            petal.addRoundedRect(QRectF(-3.5, -2, 7, 4), 3, 1.5)
            painter.setOpacity(0.4)
            painter.fillPath(petal, QColor("#ff8cc4"))
            painter.restore()


_PROGRESS_MS: Final = 60_000


class ToastKind(StrEnum):
    INFO = "info"
    SUCCESS = "success"
    ERROR = "error"


class Toast(QFrame):
    """Transient, non-blocking notification anchored to the bottom of its parent."""

    _ACCENTS: Final = {
        ToastKind.INFO: TOKENS.accent,
        ToastKind.SUCCESS: TOKENS.success,
        ToastKind.ERROR: TOKENS.danger,
    }

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 16, 10)
        layout.setSpacing(10)
        self._bar = QFrame()
        self._bar.setFixedSize(4, 22)
        layout.addWidget(self._bar)
        self._label = PlainLabel()
        self._label.setWordWrap(True)
        self._label.setMaximumWidth(520)
        layout.addWidget(self._label)

        self._effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._effect)
        self._fade = QPropertyAnimation(self._effect, b"opacity", self)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._lift = motion.SpringValue(0.0, motion.GLIDE, self)  # offset below resting place
        self._lift.changed.connect(lambda _: self.move(self._lifted_position()))
        self._remaining = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._hide_animated)
        self.hide()

    def show_message(self, text: str, kind: ToastKind = ToastKind.INFO, msecs: int = 3800) -> None:
        self._label.setText(text)
        self._label.setMinimumWidth(min(self._label.fontMetrics().horizontalAdvance(text) + 8, 520))
        self._bar.setStyleSheet(f"background: {self._ACCENTS[kind]}; border-radius: 2px;")
        self.adjustSize()
        replacing = self.isVisible() and self._effect.opacity() > 0.5
        self.raise_()
        self.show()
        # Rise into place from just below on a spring; a toast replacing a visible one nudges.
        # The nudge starts from wherever the toast is, never further down, so quick
        # replacements can't add up and push it out of the window.
        if not replacing:
            self._effect.setOpacity(0.0)
        self._lift.jump(max(self._lift.value, 7.0) if replacing else 22.0)
        self._lift.set_target(0.0)
        self._animate(1.0)
        self._remaining = msecs
        self._timer.start(msecs)

    def show_progress(self, text: str) -> None:
        """Show a message that changes often, such as a percentage, without moving the toast.

        The first call rises in like any message; later ones only change the text. It stays up
        until a regular message replaces it.
        """
        if not (self.isVisible() and self._effect.opacity() > 0.5 and self._timer.isActive()):
            self.show_message(text, ToastKind.INFO, _PROGRESS_MS)
            return
        self._label.setText(text)
        width = self._label.fontMetrics().horizontalAdvance(text) + 8
        if width > self._label.minimumWidth():  # grow only, so the toast doesn't twitch
            self._label.setMinimumWidth(min(width, 520))
            self.adjustSize()
            self.reposition()
        self._remaining = _PROGRESS_MS
        self._timer.start(_PROGRESS_MS)

    def reposition(self) -> None:
        self.move(self._lifted_position())

    def _lifted_position(self) -> QPoint:
        return self._resting_position() + QPoint(0, round(self._lift.value))

    def _resting_position(self) -> QPoint:
        parent = self.parentWidget()
        if parent is None:
            return self.pos()
        return QPoint((parent.width() - self.width()) // 2, parent.height() - self.height() - 28)

    def enterEvent(self, event: QEnterEvent) -> None:
        # Hovering keeps the message up, so it can be read in full.
        super().enterEvent(event)
        if self._timer.isActive():
            self._remaining = self._timer.remainingTime()
            self._timer.stop()

    def leaveEvent(self, event: QEvent) -> None:
        super().leaveEvent(event)
        if self.isVisible() and self._effect.opacity() > 0.5 and not self._timer.isActive():
            self._timer.start(max(self._remaining, 1200))

    def mousePressEvent(self, _: QMouseEvent) -> None:
        self._hide_animated()

    def _hide_animated(self) -> None:
        self._timer.stop()
        self._animate(0.0)
        self._lift.set_target(12.0)
        QTimer.singleShot(self._fade.duration() + 20, self._hide_if_faded)

    def _hide_if_faded(self) -> None:
        if self._effect.opacity() < 0.05:
            self.hide()

    def _animate(self, target: float) -> None:
        self._fade.stop()
        self._fade.setDuration(motion.ms(motion.BASE if target > 0 else motion.FAST + 40))
        self._fade.setStartValue(self._effect.opacity())
        self._fade.setEndValue(target)
        self._fade.start()


def date_field(initial: QDate, *, enabled: bool = False) -> QDateEdit:
    """A date entry with a calendar popup, in the ISO form used throughout Yamori."""
    edit = QDateEdit(initial)
    edit.setDisplayFormat("yyyy-MM-dd")
    edit.setCalendarPopup(True)
    edit.setMaximumDate(QDate.currentDate().addDays(1))
    edit.setEnabled(enabled)
    edit.setMinimumWidth(130)
    edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return edit


def picked_day(edit: QDateEdit) -> date:
    value = edit.date()
    return date(value.year(), value.month(), value.day()) if value.isValid() else date.today()


def expanding() -> QWidget:
    spacer = QWidget()
    spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    return spacer


# -- settings controls ---------------------------------------------------------------------


class Switch(QAbstractButton):
    """An on/off switch: a track with a knob that springs across. Keyboard: Space toggles."""

    _W: Final = 40
    _H: Final = 22

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedSize(self._W, self._H)
        self._knob = motion.SpringValue(0.0, motion.GLIDE, self)
        self._knob.changed.connect(lambda _: self.update())
        self.toggled.connect(lambda on: self._knob.set_target(1.0 if on else 0.0))

    def set_checked_quietly(self, checked: bool) -> None:
        """Reflect a stored value without animating or emitting toggled."""
        self.blockSignals(True)
        self.setChecked(checked)
        self.blockSignals(False)
        self._knob.jump(1.0 if checked else 0.0)

    def sizeHint(self) -> QSize:
        return QSize(self._W, self._H)

    def paintEvent(self, _: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = min(max(self._knob.value, 0.0), 1.0)
        track = QRectF(0.5, 0.5, self._W - 1, self._H - 1)
        painter.setPen(QPen(motion.mix(TOKENS.border_strong, TOKENS.accent, t), 1))
        painter.setBrush(motion.mix(TOKENS.sunken, TOKENS.accent, t))
        painter.drawRoundedRect(track, self._H / 2, self._H / 2)
        diameter = self._H - 6
        x = 3 + (self._W - 6 - diameter) * self._knob.value
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(motion.mix(TOKENS.muted, TOKENS.accent_ink, t))
        painter.drawEllipse(QRectF(x, 3, diameter, diameter))
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(TOKENS.accent_hover), 1.5))
            painter.drawRoundedRect(track.adjusted(-0.5, -0.5, 0.5, 0.5), self._H / 2, self._H / 2)


class Stepper(QFrame):
    """A small integer control (minus, value, plus): clearer than a spin box with no arrows."""

    value_changed = Signal(int)

    def __init__(self, minimum: int, maximum: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Stepper")
        self._minimum, self._maximum, self._value = minimum, maximum, minimum
        row = QHBoxLayout(self)
        row.setContentsMargins(3, 3, 3, 3)
        row.setSpacing(0)
        self._less = QPushButton(chr(0x2212))  # a true minus sign, the width of "+"
        self._more = QPushButton("+")
        self._label = PlainLabel("")
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label.setMinimumWidth(36)
        for widget in (self._less, self._more):
            widget.setCursor(Qt.CursorShape.PointingHandCursor)
            widget.setFixedSize(30, 26)
        self._less.clicked.connect(lambda: self.set_value(self._value - 1, emit=True))
        self._more.clicked.connect(lambda: self.set_value(self._value + 1, emit=True))
        row.addWidget(self._less)
        row.addWidget(self._label)
        row.addWidget(self._more)

    def value(self) -> int:
        return self._value

    def set_value(self, value: int, emit: bool = False) -> None:
        value = min(max(value, self._minimum), self._maximum)
        changed = value != self._value
        self._value = value
        self._label.setText(str(value))
        self._less.setEnabled(value > self._minimum)
        self._more.setEnabled(value < self._maximum)
        if changed and emit:
            self.value_changed.emit(value)


class ChevronComboBox(QComboBox):
    """A combo box that looks like one: Fusion draws no arrow under our stylesheet."""

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        glyph = icons.pixmap("chevron_down", TOKENS.muted, 14)
        painter.drawPixmap(self.width() - 26, (self.height() - 14) // 2, glyph)


class SettingRow(QWidget):
    """Title and a short explanation on the left, the control on the right.

    When the row gets narrow, the control moves under the text instead of squeezing it.
    """

    _STACK_BELOW: Final = 560

    def __init__(self, title: str, detail: str, control: QWidget) -> None:
        super().__init__()
        self._layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._layout.setContentsMargins(0, 12, 0, 12)
        self._layout.setSpacing(20)
        text = QVBoxLayout()
        text.setSpacing(3)
        heading = PlainLabel(title, "setting")
        text.addWidget(heading)
        self.detail = PlainLabel(detail, "faint")
        self.detail.setWordWrap(True)
        self.detail.setVisible(bool(detail))
        text.addWidget(self.detail)
        self._layout.addLayout(text, 1)
        self._control = control
        self._layout.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        stacked = self.width() < self._STACK_BELOW
        direction = (
            QBoxLayout.Direction.TopToBottom if stacked else QBoxLayout.Direction.LeftToRight
        )
        if self._layout.direction() != direction:
            self._layout.setDirection(direction)
            self._layout.setSpacing(10 if stacked else 20)
            self._layout.setAlignment(
                self._control,
                Qt.AlignmentFlag.AlignLeft if stacked else Qt.AlignmentFlag.AlignVCenter,
            )
