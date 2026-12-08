# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""The painted parts of the Pinterest window's frame: buttons, the address pill, the page card.

They draw themselves with antialiasing instead of using style sheets, whose rounded corners
come out jagged on translucent fills.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QEnterEvent,
    QFocusEvent,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QRadialGradient,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QWidget,
)

from yamori.browser.policy import Purpose, classify
from yamori.ui import icons, motion
from yamori.ui.theme import TOKENS

CHROME: Final = "#17132f"
"""The frame's base color: a shade lighter and more violet than the page it holds."""
WINDOW_RADIUS: Final = 14.0
_GRIP: Final = 7
"""How close to the window's edge a press resizes instead of moving it."""
_HEIGHT: Final = 34
_ICON: Final = 16


def duration(milliseconds: int) -> int:
    """Animation time, or none at all when Yamori's animations are turned off."""
    return milliseconds if motion.enabled() else 0


def _color(value: str, alpha: float = 1.0) -> QColor:
    color = QColor(value)
    color.setAlphaF(alpha)
    return color


def _mix(a: str, b: str, amount: float) -> QColor:
    first, second = QColor(a), QColor(b)
    return QColor.fromRgbF(
        first.redF() + (second.redF() - first.redF()) * amount,
        first.greenF() + (second.greenF() - first.greenF()) * amount,
        first.blueF() + (second.blueF() - first.blueF()) * amount,
    )


class _Hover(QObject):
    """A 0 to 1 value that follows the pointer, eased, for hover fills."""

    def __init__(self, owner: QWidget, milliseconds: int = 140) -> None:
        super().__init__(owner)
        self._owner = owner
        self._milliseconds = milliseconds
        self.value = 0.0
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(milliseconds)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.valueChanged.connect(self._step)

    def _step(self, value: object) -> None:
        self.value = float(value) if isinstance(value, int | float) else self.value
        self._owner.update()

    def to(self, target: float) -> None:
        self.animation.stop()
        self.animation.setDuration(duration(self._milliseconds))
        if not self.animation.duration():
            self._step(target)
            return
        self.animation.setStartValue(self.value)
        self.animation.setEndValue(target)
        self.animation.start()


class ChromeButton(QAbstractButton):
    """A borderless button: an icon, maybe a label, and a soft fill on hover.

    `kind` is "quiet" (the default), "primary" (the window's main action) or "danger".
    """

    def __init__(
        self,
        icon_name: str,
        text: str = "",
        tooltip: str = "",
        kind: str = "quiet",
        *,
        wide: bool = False,
    ) -> None:
        super().__init__()
        self._icon_name = icon_name
        self._kind = kind
        self._wide = wide
        self._press = _Hover(self, 90)
        self._shimmer = QVariantAnimation(self)
        self._shimmer.setStartValue(0.0)
        self._shimmer.setEndValue(1.0)
        self._shimmer.setDuration(1600)
        self._shimmer.setLoopCount(-1)
        self._shimmer.valueChanged.connect(lambda _: self.update())
        if wide:
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._hover = _Hover(self)
        self.setText(text)
        self.setToolTip(tooltip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        font = QFont(self.font())
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.DemiBold)
        self.setFont(font)
        self.setFixedHeight(_HEIGHT)
        self._keyboard_focus = False

    def focusInEvent(self, event: QFocusEvent) -> None:
        # A ring only when reached with the keyboard, not on a click or when the window opens.
        self._keyboard_focus = event.reason() in (
            Qt.FocusReason.TabFocusReason,
            Qt.FocusReason.BacktabFocusReason,
        )
        super().focusInEvent(event)

    def focusOutEvent(self, event: QFocusEvent) -> None:
        self._keyboard_focus = False
        super().focusOutEvent(event)

    def set_busy(self, busy: bool) -> None:
        """A light sweeping across the button while its work runs."""
        if busy and motion.enabled():
            self._shimmer.start()
        else:
            self._shimmer.stop()
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._press.to(1.0)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._press.to(0.0)
        super().mouseReleaseEvent(event)

    def sizeHint(self) -> QSize:
        if not self.text():
            return QSize(_HEIGHT, _HEIGHT)
        text = QFontMetrics(self.font()).horizontalAdvance(self.text())
        return QSize(12 + _ICON + 7 + text + 15, _HEIGHT)

    def enterEvent(self, event: QEnterEvent) -> None:
        self._hover.to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hover.to(0.0)
        super().leaveEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.EnabledChange:
            self._hover.to(0.0)
        super().changeEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        t = TOKENS
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        # Labels fade out as the button narrows (the sidebar folding away), icon first.
        label = max(0.0, min(1.0, (rect.width() - (_ICON + 34)) / 70)) if self.text() else 0.0
        radius = 10.0 if self._wide or not label else rect.height() / 2
        squeeze = 1.0 - 0.045 * self._press.value
        painter.translate(rect.center())
        painter.scale(squeeze, squeeze)
        painter.translate(-rect.center())
        hover = self._hover.value if self.isEnabled() else 0.0
        pressed = self.isDown()
        enabled = self.isEnabled()
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)

        if self._kind == "primary" and enabled:
            fill = QLinearGradient(rect.topLeft(), rect.bottomRight())
            lift = 0.10 * hover - (0.08 if pressed else 0.0)
            fill.setColorAt(0, _mix(t.accent_from, "#ffffff", max(0.0, lift)))
            fill.setColorAt(1, _mix(t.accent_to, "#ffffff", max(0.0, lift)))
            painter.fillPath(path, fill)
            if self._shimmer.state() == QVariantAnimation.State.Running:
                at = float(self._shimmer.currentValue() or 0.0)
                center = rect.left() - rect.width() * 0.3 + rect.width() * 1.6 * at
                sweep = QLinearGradient(center - 50, 0, center + 50, 0)
                sweep.setColorAt(0.0, _color("#ffffff", 0.0))
                sweep.setColorAt(0.5, _color("#ffffff", 0.22))
                sweep.setColorAt(1.0, _color("#ffffff", 0.0))
                painter.fillPath(path, sweep)
            ink = _color(t.accent_ink)
        else:
            base = t.danger if self._kind == "danger" else "#ffffff"
            alpha = (0.13 if self._kind == "danger" else 0.07) * hover + (0.05 if pressed else 0)
            if self._kind == "primary":  # disabled main action: a calm outline of itself
                alpha = 0.05
            if alpha > 0:
                painter.fillPath(path, _color(base, alpha))
            if not enabled:
                ink = _color(t.faint)
            elif self._kind == "danger":
                ink = _mix(t.muted, t.danger, 0.55 + 0.45 * hover)
            else:
                ink = _mix(t.muted, t.text, hover)

        if self.hasFocus() and self._keyboard_focus:
            painter.setPen(QPen(_color(t.accent, 0.9), 1.5))
            painter.drawPath(path)

        icon = icons.pixmap(self._icon_name, ink.name(), _ICON)
        x = min(12.0, (rect.width() - _ICON) / 2) if self.text() else (rect.width() - _ICON) / 2
        y = (rect.height() - _ICON) / 2
        painter.drawPixmap(QRectF(x, y, _ICON, _ICON), icon, QRectF(icon.rect()))
        if label:
            ink.setAlphaF(ink.alphaF() * label)
            painter.setPen(ink)
            painter.setFont(self.font())
            text_rect = QRectF(x + _ICON + 7, 0, rect.width() - x - _ICON - 7, rect.height())
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter, self.text())


class AddressPill(QWidget):
    """The address: the site in bold and the rest dimmed, editable on click.

    A small label after it names why the window may load the site when that isn't the
    window's own site (a sign-in page), or warns when it may not.
    """

    navigate = Signal(str)

    def __init__(
        self,
        editable: bool,
        rules: Callable[[str], Purpose | None] = classify,
        own: frozenset[Purpose] = frozenset({Purpose.PINTEREST}),
    ) -> None:
        super().__init__()
        self._editable = editable
        self._rules = rules
        self._own = own
        self._hover = _Hover(self)
        self._purpose: Purpose | None = None
        self._blocked = False
        self.setFixedHeight(_HEIGHT)
        self.setCursor(Qt.CursorShape.IBeamCursor if editable else Qt.CursorShape.ArrowCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(36, 0, 14, 0)
        row.setSpacing(8)
        self._shown = QLabel()
        self._shown.setTextFormat(Qt.TextFormat.RichText)
        self._shown.setStyleSheet("background: transparent; font-size: 13px;")
        self._shown.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        # A long address is cut off, never allowed to widen the window.
        self._shown.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._shown.setMinimumWidth(40)
        row.addWidget(self._shown, 1)
        self._field = QLineEdit()
        self._field.setFrame(False)
        self._field.setStyleSheet(
            "QLineEdit { background: transparent; border: none; padding: 0; font-size: 13px;"
            f" color: {TOKENS.text}; selection-background-color: {TOKENS.accent_soft}; }}"
        )
        self._field.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._field.hide()
        self._field.returnPressed.connect(self._submit)
        self._field.installEventFilter(self)
        row.addWidget(self._field, 1)
        self._why = QLabel()
        self._why.setStyleSheet(
            f"background: transparent; color: {TOKENS.muted}; font-size: 12px; font-weight: 600;"
        )
        row.addWidget(self._why)

    def show_url(self, url: QUrl) -> None:
        text = url.toString()
        self._purpose = self._rules(text)
        self._blocked = self._purpose is None
        host = url.host()
        rest = text.split(host, 1)[1] if host and host in text else ""
        if rest == "/":
            rest = ""
        if host.startswith("www."):
            host = host[4:]
        dim = TOKENS.faint if self._purpose else TOKENS.danger
        self._shown.setText(
            f'<span style="color:{TOKENS.text}; font-weight:600;">{_escape(host)}</span>'
            f'<span style="color:{dim};">{_escape(rest)}</span>'
        )
        self._shown.setToolTip(text)
        self._field.setText(text)
        if self._purpose is None:
            self._why.setText("Blocked site")
            self._why.setStyleSheet(
                f"background: transparent; color: {TOKENS.danger}; font-size: 12px;"
                " font-weight: 600;"
            )
        else:
            self._why.setText("" if self._purpose in self._own else str(self._purpose))
            self._why.setStyleSheet(
                f"background: transparent; color: {TOKENS.muted}; font-size: 12px;"
                " font-weight: 600;"
            )
        self.setToolTip(
            f"Connected securely to {url.host()}" if self._purpose else "This site is blocked"
        )
        self.update()

    def _edit(self) -> None:
        if not self._editable:
            return
        self._shown.hide()
        self._why.hide()
        self._field.show()
        self._field.setFocus()
        self._field.selectAll()
        self.update()

    def _leave_edit(self) -> None:
        self._field.hide()
        self._shown.show()
        self._why.show()
        self.update()

    def _submit(self) -> None:
        text = self._field.text().strip()
        if not text.startswith("https://"):
            text = f"https://{text}"
        self._field.clearFocus()
        self.navigate.emit(text)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._field:
            if event.type() == QEvent.Type.FocusOut and isinstance(event, QFocusEvent):
                self._leave_edit()
            elif event.type() == QEvent.Type.KeyPress and self._field.isVisible():
                key = getattr(event, "key", lambda: None)()
                if key == Qt.Key.Key_Escape:
                    self._field.clearFocus()
                    return True
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._edit()
        super().mousePressEvent(event)

    def enterEvent(self, event: QEnterEvent) -> None:
        self._hover.to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hover.to(0.0)
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        t = TOKENS
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        editing = self._field.isVisible()
        painter.fillPath(path, _color("#000000", 0.28 + (0.08 if editing else 0.0)))
        painter.fillPath(path, _color("#ffffff", 0.035 + 0.03 * self._hover.value))
        if editing:
            painter.setPen(QPen(_color(t.accent, 0.85), 1.5))
            painter.drawPath(path.translated(0, 0))
        safe = not self._blocked
        icon = icons.pixmap("shield" if safe else "ban", t.success if safe else t.danger, 15)
        painter.drawPixmap(QRectF(14, (rect.height() - 15) / 2, 15, 15), icon, QRectF(icon.rect()))


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class PageCorners(QWidget):
    """Rounds the corners of the page below it by painting the window's backdrop over them."""

    RADIUS: Final = 10.0

    def __init__(self, host: QWidget, backdrop: Callable[[QPainter, QWidget], None]) -> None:
        super().__init__(host)
        self._backdrop = backdrop
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        host.installEventFilter(self)
        self.setGeometry(host.rect())
        self.raise_()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize and isinstance(event, QResizeEvent):
            self.setGeometry(0, 0, event.size().width(), event.size().height())
            self.raise_()
        return super().eventFilter(watched, event)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        inner = QPainterPath()
        inner.addRoundedRect(rect, self.RADIUS, self.RADIUS)
        outer = QPainterPath()
        outer.addRect(rect)
        painter.save()
        painter.setClipPath(outer.subtracted(inner))
        self._backdrop(painter, self)
        painter.restore()
        painter.setPen(QPen(_color("#ffffff", 0.08), 1.0))
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), self.RADIUS, self.RADIUS)


class WindowFrame(QWidget):
    """The window's own frame: a rounded, softly lit backdrop that moves and resizes it.

    The window has no title bar of its own. A press on any free part of the frame moves the
    window, a press near its edge resizes it, and a double click maximizes it.
    """

    def __init__(self) -> None:
        super().__init__()
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

    def _maximized(self) -> bool:
        window = self.window()
        return window.isMaximized() or window.isFullScreen()

    def radius(self) -> float:
        return 0.0 if self._maximized() else WINDOW_RADIUS

    def paint_backdrop(self, painter: QPainter, target: QWidget) -> None:
        """Paint the backdrop as it lies under `target`, a widget inside this frame."""
        offset = target.mapTo(self, QPoint(0, 0))
        painter.save()
        painter.translate(-offset.x(), -offset.y())
        rect = QRectF(self.rect())
        base = QLinearGradient(rect.topLeft(), rect.bottomRight())
        base.setColorAt(0.0, QColor("#211845"))
        base.setColorAt(0.55, QColor(CHROME))
        base.setColorAt(1.0, QColor("#120f28"))
        painter.fillRect(rect, base)
        glow = QRadialGradient(QPointF(rect.left() + 60, rect.top() + 40), 420)
        glow.setColorAt(0.0, _color(TOKENS.accent_mid, 0.26))
        glow.setColorAt(1.0, _color(TOKENS.accent_mid, 0.0))
        painter.fillRect(rect, glow)
        painter.restore()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        radius = self.radius()
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        painter.setClipPath(path)
        self.paint_backdrop(painter, self)
        painter.setClipping(False)
        if radius:
            painter.setPen(QPen(_color("#ffffff", 0.09), 1.0))
            painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

    def _edges(self, position: QPoint) -> Qt.Edge:
        edges = Qt.Edge(0)
        if self._maximized():
            return edges
        if position.x() <= _GRIP:
            edges |= Qt.Edge.LeftEdge
        if position.x() >= self.width() - _GRIP:
            edges |= Qt.Edge.RightEdge
        if position.y() <= _GRIP:
            edges |= Qt.Edge.TopEdge
        if position.y() >= self.height() - _GRIP:
            edges |= Qt.Edge.BottomEdge
        return edges

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        edges = self._edges(event.position().toPoint())
        left_or_right = bool(edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge))
        top_or_bottom = bool(edges & (Qt.Edge.TopEdge | Qt.Edge.BottomEdge))
        if left_or_right and top_or_bottom:
            falling = edges in (
                Qt.Edge.LeftEdge | Qt.Edge.TopEdge,
                Qt.Edge.RightEdge | Qt.Edge.BottomEdge,
            )
            shape = Qt.CursorShape.SizeFDiagCursor if falling else Qt.CursorShape.SizeBDiagCursor
            self.setCursor(shape)
        elif left_or_right:
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        elif top_or_bottom:
            self.setCursor(Qt.CursorShape.SizeVerCursor)
        else:
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        handle = self.window().windowHandle()
        if event.button() != Qt.MouseButton.LeftButton or handle is None:
            super().mousePressEvent(event)
            return
        edges = self._edges(self.mapFromGlobal(event.globalPosition().toPoint()))
        if edges:
            handle.startSystemResize(edges)
        else:
            handle.startSystemMove()
        event.accept()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            toggle_maximized(self.window())
            event.accept()


def toggle_maximized(window: QWidget) -> None:
    if window.isMaximized():
        window.showNormal()
    else:
        window.showMaximized()


class WindowButton(QAbstractButton):
    """Minimize, maximize or close, drawn as small glyphs that light up on hover."""

    def __init__(self, role: str, tooltip: str) -> None:
        super().__init__()
        self._role = role
        self._hover = _Hover(self)
        self.setToolTip(tooltip)
        self.setFixedSize(26, 26)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def enterEvent(self, event: QEnterEvent) -> None:
        self._hover.to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hover.to(0.0)
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        hover = self._hover.value
        closing = self._role == "close"
        fill = _color(TOKENS.danger if closing else "#ffffff", (0.85 if closing else 0.10) * hover)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_color("#ffffff", 0.06))
        painter.drawEllipse(rect.adjusted(3, 3, -3, -3))
        painter.setBrush(fill)
        painter.drawEllipse(rect.adjusted(3, 3, -3, -3))
        ink = _mix(TOKENS.muted, "#ffffff" if closing else TOKENS.text, hover)
        pen = QPen(ink, 1.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        c = rect.center()
        s = 3.6
        if self._role == "minimize":
            painter.drawLine(QPointF(c.x() - s, c.y()), QPointF(c.x() + s, c.y()))
        elif self._role == "maximize":
            painter.drawRoundedRect(QRectF(c.x() - s, c.y() - s, 2 * s, 2 * s), 1.5, 1.5)
        else:
            painter.drawLine(QPointF(c.x() - s, c.y() - s), QPointF(c.x() + s, c.y() + s))
            painter.drawLine(QPointF(c.x() - s, c.y() + s), QPointF(c.x() + s, c.y() - s))


class Sidebar(QWidget):
    """The column of controls. Docked, it sits on the frame; in compact mode it floats over
    the page as a panel of its own, sliding in from the left edge when wanted.
    """

    def __init__(self, frame: WindowFrame, width: int) -> None:
        super().__init__()
        self._frame = frame
        self.floating = False
        # The controls keep their full width; when the column narrows they slide out to the
        # left instead of being squeezed.
        self.content = QWidget(self)
        self.content.setFixedWidth(width)

    SHADOW: Final = 30
    """Room on the right of the floating panel for the shadow it casts onto the page."""

    def set_floating(self, floating: bool) -> None:
        self.floating = floating
        self._place_content()
        self.update()

    def panel_width(self) -> int:
        return self.width() - (self.SHADOW if self.floating else 0)

    def _place_content(self) -> None:
        width = self.content.width()
        self.content.setGeometry(self.panel_width() - width, 0, width, self.height())

    def resizeEvent(self, event: QResizeEvent) -> None:
        self._place_content()
        super().resizeEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        if not self.floating:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(0, 0, self.panel_width(), self.height())
        # A soft shadow falling to the right onto the page, drawn here because the page is
        # composited apart from the widgets and would cover a shadow effect.
        for step in range(self.SHADOW, 0, -3):
            spread = rect.adjusted(-2, 4, step * 0.6, -4)
            fade = (1 - step / self.SHADOW) ** 2
            shade = QPainterPath()
            shade.addRoundedRect(
                spread, PageCorners.RADIUS + step / 3, PageCorners.RADIUS + step / 3
            )
            painter.fillPath(shade, _color("#000000", 0.13 * fade + 0.02))
        # The same corners as the page card it covers, so nothing shows through at them.
        path = QPainterPath()
        path.addRoundedRect(rect, PageCorners.RADIUS, PageCorners.RADIUS)
        surface = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        surface.setColorAt(0.0, QColor("#251c4b"))
        surface.setColorAt(1.0, QColor("#1a1536"))
        painter.fillPath(path, surface)
        glow = QRadialGradient(QPointF(rect.left() + 40, rect.top() + 30), 260)
        glow.setColorAt(0.0, _color(TOKENS.accent_mid, 0.18))
        glow.setColorAt(1.0, _color(TOKENS.accent_mid, 0.0))
        painter.fillPath(path, glow)
        painter.setPen(QPen(_color("#ffffff", 0.11), 1.0))
        painter.drawRoundedRect(
            rect.adjusted(0.5, 0.5, -0.5, -0.5), PageCorners.RADIUS, PageCorners.RADIUS
        )


class StatusPill(QWidget):
    """What the window is doing, floating over the page's lower edge; gone when idle."""

    LINGER_MS: Final = 6000

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._message = ""
        self._progress = ""
        self._last = ""
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.LINGER_MS)
        self._timer.timeout.connect(self._expire)
        font = QFont(self.font())
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.Medium)
        self.setFont(font)
        host.installEventFilter(self)
        self._shown = _Hover(self, 220)
        self._shown.animation.finished.connect(self._settled)
        self._shown.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.hide()

    def say(self, text: str) -> None:
        self._message = text
        self._timer.start()
        self._refresh()

    def progress(self, text: str) -> None:
        self._progress = text
        self._refresh()

    def _expire(self) -> None:
        self._message = ""
        self._refresh()

    def _text(self) -> str:
        text = self._progress or self._message
        if text:
            self._last = text  # still shown while it fades out
        return text

    def _refresh(self) -> None:
        if self._text():
            self._place()
            self.raise_()
            if not self.isVisible():
                self.show()
            self._shown.to(1.0)
            self.update()
        elif self.isVisible():
            self._shown.to(0.0)

    def _settled(self) -> None:
        if not self._text() and self._shown.value <= 0.01:
            self.hide()

    def _place(self) -> None:
        host = self.parentWidget()
        if host is None:
            return
        metrics = QFontMetrics(self.font())
        width = min(metrics.horizontalAdvance(self._text() or self._last) + 32, host.width() - 32)
        self.setGeometry(16, host.height() - 16 - 30, max(width, 40), 30)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize and self.isVisible():
            self._place()
        return super().eventFilter(watched, event)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        shown = self._shown.value
        if shown <= 0.0 and not self._text():
            return
        painter.setOpacity(shown)
        painter.translate(0, (1.0 - shown) * 8)  # rises into place
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(_color("#ffffff", 0.08), 1.0))
        painter.setBrush(_color(CHROME, 0.94))
        painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        painter.setPen(QColor(TOKENS.text_soft))
        painter.setFont(self.font())
        metrics = QFontMetrics(self.font())
        text = metrics.elidedText(
            self._text() or self._last, Qt.TextElideMode.ElideRight, int(rect.width()) - 28
        )
        painter.drawText(rect.adjusted(14, 0, -14, 0), Qt.AlignmentFlag.AlignVCenter, text)
