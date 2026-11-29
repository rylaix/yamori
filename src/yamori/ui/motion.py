# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Motion: transitions and small animations that make the interface feel alive.

Every animation in the app goes through this module, so a single switch (Settings >
Animations) turns all of it off. Durations are short (140-420 ms) with decelerating curves,
and nothing here ever delays input: transitions paint snapshots over a widget that has
already changed underneath, and the snapshot layer lets mouse events through.
"""

from __future__ import annotations

import logging
import math
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from PySide6.QtCore import (
    QCoreApplication,
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QHideEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPixmap,
    QShowEvent,
    QWheelEvent,
    QWindow,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractScrollArea,
    QCheckBox,
    QRadioButton,
    QScrollArea,
    QScrollBar,
    QStackedWidget,
    QWidget,
)

from yamori.ui.theme import TOKENS

log = logging.getLogger(__name__)
_TRACE_INPUT: Final = os.environ.get("YAMORI_TRACE_INPUT") == "1"

FAST: Final = 140
BASE: Final = 240
SLOW: Final = 420
TRANSITION: Final = 420  # long tail on purpose: OutQuint covers 90 % of the way in ~40 %

_state = {"enabled": True, "depth": 0}


def set_enabled(enabled: bool) -> None:
    _state["enabled"] = bool(enabled)


def enabled() -> bool:
    return bool(_state["enabled"])


def ms(duration: int) -> int:
    """`duration`, or 0 when motion is off (Qt animations then jump straight to the end)."""
    return duration if enabled() else 0


def eased(progress: float, curve: QEasingCurve.Type = QEasingCurve.Type.OutCubic) -> float:
    return QEasingCurve(curve).valueForProgress(min(max(progress, 0.0), 1.0))


def mix(a: str | QColor, b: str | QColor, amount: float) -> QColor:
    """Linear blend of two colors (amount 0 = a, 1 = b), alpha included."""
    first, second = QColor(a), QColor(b)
    t = min(max(amount, 0.0), 1.0)
    return QColor(
        round(first.red() + (second.red() - first.red()) * t),
        round(first.green() + (second.green() - first.green()) * t),
        round(first.blue() + (second.blue() - first.blue()) * t),
        round(first.alpha() + (second.alpha() - first.alpha()) * t),
    )


# -- transitions ---------------------------------------------------------------------------


class _TransitionCanvas(QWidget):
    """Paints the old and new look of `host` crossfading and sliding, then removes itself."""

    def __init__(self, host: QWidget, old: QPixmap, new: QPixmap, offset: QPoint) -> None:
        super().__init__(host)
        self._old, self._new, self._offset = old, new, QPointF(offset)
        self._t = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setGeometry(host.rect())
        self._animation = QVariantAnimation(self)
        self._animation.setStartValue(0.0)
        self._animation.setEndValue(1.0)
        self._animation.setDuration(TRANSITION)  # eased per channel in paintEvent
        self._animation.valueChanged.connect(self._advance)
        self._animation.finished.connect(self.dispose)
        self.raise_()
        self.show()
        self._animation.start()

    def _advance(self, value: float) -> None:
        self._t = float(value)
        self.update()

    def dispose(self) -> None:
        self._animation.stop()
        self.hide()
        self.deleteLater()

    def paintEvent(self, _: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(TOKENS.bg))
        t = self._t
        # The old view gets out of the way fast; the new one arrives with a long, soft
        # deceleration (most of the travel early, then a gentle settle), fading in slightly
        # ahead of its movement so it never looks like a sliding screenshot.
        leave = eased(t / 0.35, QEasingCurve.Type.OutQuad)
        travel = eased(t, QEasingCurve.Type.OutQuint)
        arrive = eased((t - 0.05) / 0.5, QEasingCurve.Type.OutCubic)
        painter.setOpacity(1.0 - leave)
        painter.drawPixmap(-self._offset * leave * 0.35, self._old)
        painter.setOpacity(arrive)
        painter.drawPixmap(self._offset * (1.0 - travel), self._new)


def _settle_layouts() -> None:
    for _ in range(2):  # nested layouts can need a second pass
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)


def transition(host: QWidget, change: Callable[[], None], offset: QPoint | None = None) -> None:
    """Apply `change` to `host` and animate between how it looked before and after."""
    if not enabled() or not host.isVisible() or host.width() < 2 or _state["depth"]:
        change()  # nested transitions collapse into the outermost one
        return
    for running in host.findChildren(
        _TransitionCanvas, options=Qt.FindChildOption.FindDirectChildrenOnly
    ):
        running.dispose()
    _state["depth"] += 1  # also covers the grabs: events they trigger must not nest
    try:
        old = host.grab()
        change()
        _settle_layouts()
        new = host.grab()
    finally:
        _state["depth"] -= 1
    _TransitionCanvas(host, old, new, offset or QPoint())


class AnimatedStack(QStackedWidget):
    """A QStackedWidget whose page changes slide and crossfade.

    The new page slides in from the side of the stack it comes from (left/right for
    horizontal stacks, above/below for vertical ones), crossfading with the old one.
    """

    def __init__(
        self,
        orientation: Qt.Orientation = Qt.Orientation.Horizontal,
        distance: int = 32,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._orientation = orientation
        self._distance = distance

    def setCurrentIndex(self, index: int) -> None:
        current = self.currentIndex()
        if index == current or index < 0:
            QStackedWidget.setCurrentIndex(self, index)
            return
        if self._orientation is Qt.Orientation.Horizontal:
            offset = QPoint(self._distance if index > current else -self._distance, 0)
        else:
            # Vertical stacks follow a vertical navigation: further down slides up into place.
            offset = QPoint(0, self._distance if index > current else -self._distance)
        transition(self, lambda: QStackedWidget.setCurrentIndex(self, index), offset)

    def setCurrentWidget(self, widget: QWidget) -> None:
        self.setCurrentIndex(self.indexOf(widget))


# -- spring physics ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SpringPreset:
    """Stiffness (how hard it pulls) and damping ratio (1 = no overshoot, < 1 = a little)."""

    stiffness: float
    damping_ratio: float


SNAPPY: Final = SpringPreset(560.0, 0.92)  # hover and selection: quick, no wobble
GLIDE: Final = SpringPreset(300.0, 0.78)  # indicators and toasts: settles with a soft overshoot
BOUNCY: Final = SpringPreset(340.0, 0.52)  # a star popping in
SCROLL: Final = SpringPreset(190.0, 1.0)  # wheel scrolling: critically damped, never overshoots


@dataclass(slots=True)
class Spring:
    """A damped spring. Unlike a fixed-length tween, changing the target mid-flight keeps the
    current velocity, which is what makes motion feel physical rather than scripted."""

    value: float
    target: float
    preset: SpringPreset = SNAPPY
    velocity: float = 0.0

    def step(self, dt: float) -> bool:
        """Advance by `dt` seconds; True once settled (snapped exactly onto the target)."""
        k = self.preset.stiffness
        c = 2.0 * self.preset.damping_ratio * math.sqrt(k)
        steps = max(1, math.ceil(dt * 240))  # sub-step for stability on slow frames
        h = dt / steps
        for _ in range(steps):
            force = -k * (self.value - self.target) - c * self.velocity
            self.velocity += force * h
            self.value += self.velocity * h
        scale = max(1.0, abs(self.target))
        if abs(self.value - self.target) < 1e-3 * scale and abs(self.velocity) < 1e-2 * scale:
            self.value, self.velocity = self.target, 0.0
            return True
        return False


class _Ticker(QObject):
    """One frame clock shared by every spring in the app, running only while one moves.

    Frames are paced by the window's own update requests, which on Wayland follow the
    compositor's frame callbacks: animation steps line up with what reaches the screen
    instead of drifting against it (the judder a free-running timer causes). A slower
    timer keeps things moving when no frames come, e.g. while the window is occluded.
    """

    def __init__(self) -> None:
        super().__init__()
        self._clients: dict[int, Callable[[float], bool]] = {}
        self._window: QWindow | None = None
        self._fallback = QTimer(self)
        self._fallback.setTimerType(Qt.TimerType.PreciseTimer)
        self._fallback.setInterval(16)
        self._fallback.timeout.connect(self._on_fallback)
        self._last = 0.0

    def attach(self, window: QWindow) -> None:
        """Pace frames by `window` (the main window, once it exists)."""
        if self._window is not None:
            self._window.removeEventFilter(self)
        self._window = window
        window.installEventFilter(self)

    def add(self, key: int, advance: Callable[[float], bool]) -> None:
        if not self._clients:
            self._last = time.monotonic()
        self._clients[key] = advance
        if not self._fallback.isActive():
            self._fallback.start()
            self._request_frame()

    def remove(self, key: int) -> None:
        self._clients.pop(key, None)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        frame = watched is self._window and event.type() == QEvent.Type.UpdateRequest
        if frame and self._clients:
            self._tick()
            self._request_frame()
        return False  # the window still handles its own update (that's what paints)

    def _request_frame(self) -> None:
        if self._window is not None and self._window.isExposed():
            self._window.requestUpdate()

    def _on_fallback(self) -> None:
        if time.monotonic() - self._last >= 0.014:  # no frame came: step anyway
            self._tick()
            self._request_frame()

    def _tick(self) -> None:
        now = time.monotonic()
        dt = min(now - self._last, 1 / 20)  # a stall must not fling things across the screen
        self._last = now
        if dt <= 0:
            return
        for key, advance in list(self._clients.items()):
            if advance(dt):
                self._clients.pop(key, None)
        if not self._clients:
            self._fallback.stop()


_ticker: _Ticker | None = None


def ticker() -> _Ticker:
    global _ticker
    if _ticker is None:
        _ticker = _Ticker()
    return _ticker


class SpringValue(QObject):
    """A single animated number driven by a spring; emits `changed` every frame it moves."""

    changed = Signal(float)

    def __init__(self, value: float, preset: SpringPreset, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._spring = Spring(value, value, preset)

    @property
    def value(self) -> float:
        return self._spring.value

    @property
    def target(self) -> float:
        return self._spring.target

    def set_target(self, target: float) -> None:
        self._spring.target = target
        if not enabled():
            self.jump(target)
            return
        ticker().add(id(self), self._advance)

    def jump(self, value: float) -> None:
        ticker().remove(id(self))
        self._spring.value = self._spring.target = value
        self._spring.velocity = 0.0
        self.changed.emit(value)

    def _advance(self, dt: float) -> bool:
        try:
            done = self._spring.step(dt)
            self.changed.emit(self._spring.value)
        except RuntimeError:  # the owner was deleted mid-flight
            return True
        return done


# -- inertial scrolling ----------------------------------------------------------------------

FRICTION_TAU: Final = 0.30  # seconds for momentum to fall to 37 %: iOS-like coasting
WHEEL_DISTANCE: Final = 120.0  # how far one wheel notch travels in total (impulse * tau)
RUBBER: Final = 0.42  # how stiff the edge feels when pulled past it
BOUNCE: Final = SpringPreset(420.0, 0.95)  # the edge springing back


def friction_tau(velocity: float) -> float:
    """Coasting time constant: unchanged for gentle scrolling, shorter for fast spins.

    With constant friction a 4,000 px/s spin coasts another ~1,200 px after the last
    notch, so the content trails the hand and feels laggy. Browsers and macOS stiffen the
    friction at speed; below 600 px/s (a single notch is 400) nothing changes.
    """
    return FRICTION_TAU / (1.0 + max(0.0, abs(velocity) - _KNEE) / _SOFTNESS)


_KNEE: Final = 600.0  # px/s where friction starts to stiffen
_SOFTNESS: Final = 2500.0


def coast_distance(speed: float) -> float:
    """How far content moving at `speed` (px/s) still travels before friction stops it.

    The integral of friction_tau over speed, in closed form.
    """
    speed = abs(speed)
    gentle = min(speed, _KNEE)
    fast = max(0.0, speed - _KNEE)
    return FRICTION_TAU * (gentle + _SOFTNESS * math.log1p(fast / _SOFTNESS))


def speed_for_distance(distance: float) -> float:
    """Inverse of coast_distance: the speed that coasts exactly `distance` px."""
    distance = abs(distance)
    if distance <= FRICTION_TAU * _KNEE:
        return distance / FRICTION_TAU
    return _KNEE + _SOFTNESS * math.expm1((distance / FRICTION_TAU - _KNEE) / _SOFTNESS)


def elastic(excess: float, limit: float) -> float:
    """Rubber-band curve: easy at first, ever harder the further it's pulled (like iOS)."""
    sign = 1.0 if excess >= 0 else -1.0
    x = abs(excess)
    return sign * (1.0 - 1.0 / (x * RUBBER / limit + 1.0)) * limit


class _Kinetics(QObject):
    """Momentum, friction and edge elasticity for one scroll bar.

    position is fractional (smooth), the scroll bar gets it rounded. Beyond either end the
    surplus becomes an elastic overscroll that the owning view paints as an offset.
    """

    def __init__(self, area: QAbstractScrollArea, bar: QScrollBar, vertical: bool) -> None:
        super().__init__(bar)
        self._area, self._bar, self._vertical = area, bar, vertical
        self._position = float(bar.value())
        self._velocity = 0.0  # px/s
        self._overscroll = Spring(0.0, 0.0, BOUNCE)
        self._dragging = False  # touchpad fingers down
        self._samples: list[tuple[float, float]] = []  # (time, delta) while dragging
        self._expected = bar.value()
        self._running = False
        bar.valueChanged.connect(self._on_external_change)

    # -- inputs ----------------------------------------------------------------------------

    def wheel(self, notches: float) -> None:
        self._sync()
        if _TRACE_INPUT:
            log.debug("kinetics: wheel %+.2f notches at %.0f px (running=%s, motion=%s)",
                      notches, self._position, self._running, enabled())  # fmt: skip
        # Each notch adds exactly WHEEL_DISTANCE to the distance still to travel (against the
        # direction of travel it subtracts, braking and then reversing). Friction stiffens at
        # speed, so fast spins cover the same ground sooner instead of trailing behind.
        remaining = math.copysign(coast_distance(self._velocity), self._velocity or 1.0)
        remaining += -notches * WHEEL_DISTANCE
        self._velocity = math.copysign(speed_for_distance(remaining), remaining)
        self._wake()

    def drag(self, pixels: float) -> None:
        """Fingers on the touchpad: content follows 1:1, elastically past the ends."""
        self._sync()
        self._dragging = True
        self._velocity = 0.0
        now = time.monotonic()
        self._samples = [(t, d) for t, d in self._samples if now - t < 0.12] + [(now, pixels)]
        raw = self._position - self._overscroll.value + pixels  # where it would be, unbounded
        self._settle_into_range(raw, released=False)

    def release(self) -> None:
        """Fingers lifted: keep the recent speed and let friction take it from there."""
        self._dragging = False
        if len(self._samples) >= 2:
            span = max(self._samples[-1][0] - self._samples[0][0], 1 / 120)
            self._velocity = sum(d for _, d in self._samples) / span  # same sign as the drag
        self._samples.clear()
        self._overscroll.target = 0.0
        self._wake()

    # -- physics -----------------------------------------------------------------------------

    @property
    def velocity(self) -> float:
        return self._velocity

    def _settle_into_range(self, raw: float, released: bool) -> None:
        low, high = float(self._bar.minimum()), float(self._bar.maximum())
        limit = max(60.0, self._extent() * 0.25)
        if raw < low:
            self._position, self._overscroll.value = low, elastic(raw - low, limit)
        elif raw > high:
            self._position, self._overscroll.value = high, elastic(raw - high, limit)
        else:
            self._position, self._overscroll.value = raw, 0.0
        self._overscroll.velocity = 0.0
        self._apply()

    def _advance(self, dt: float) -> bool:
        if self._dragging:
            self._running = False
            return True
        low, high = float(self._bar.minimum()), float(self._bar.maximum())
        moving = False
        if abs(self._velocity) > 4.0:
            # Move by the distance friction allows in this frame (remaining coast before minus
            # after) rather than velocity * dt, so a notch covers the same distance at any
            # frame rate, late frames included.
            direction = math.copysign(1.0, self._velocity)
            before = coast_distance(self._velocity)
            self._velocity *= math.exp(-dt / friction_tau(self._velocity))
            if abs(self._velocity) <= 4.0:  # finish where friction would have stopped it
                travelled, self._velocity = before, 0.0
            else:
                travelled = before - coast_distance(self._velocity)
            self._position += direction * travelled
            if not low <= self._position <= high:  # hit an edge mid-flight: bounce
                edge = low if self._position < low else high
                self._position = edge
                self._overscroll.velocity += self._velocity * 0.18
                self._velocity = 0.0
            moving = True
        else:
            self._velocity = 0.0
        self._overscroll.target = 0.0
        if not self._overscroll.step(dt):
            moving = True
        self._apply()
        if _TRACE_INPUT:
            log.debug("kinetics: frame dt=%.1f ms pos=%.1f vel=%.0f px/s bar=%d",
                      dt * 1000, self._position, self._velocity, self._bar.value())  # fmt: skip
        self._running = moving
        return not moving

    # -- plumbing ----------------------------------------------------------------------------

    def _extent(self) -> int:
        viewport = self._area.viewport()
        return viewport.height() if self._vertical else viewport.width()

    def _wake(self) -> None:
        if not enabled():
            self._position = min(max(self._position + self._velocity * FRICTION_TAU,
                                     self._bar.minimum()), self._bar.maximum())  # fmt: skip
            self._velocity = 0.0
            self._apply()
            return
        if not self._running:
            self._running = True
            ticker().add(id(self), self._advance)

    def _sync(self) -> None:
        if not self._running and not self._dragging:
            self._position = float(self._bar.value())

    def _apply(self) -> None:
        self._expected = round(self._position)
        self._bar.setValue(self._expected)
        if self._vertical:
            _paint_overscroll(self._area, -self._overscroll.value)

    def _on_external_change(self, value: int) -> None:
        if value != self._expected:  # dragged the scroll bar, keys, or code: stop coasting
            self._velocity = 0.0
            self._position = float(value)
            self._expected = value


def _paint_overscroll(area: QAbstractScrollArea, offset: float) -> None:
    """Show an elastic offset: scroll areas move their content, item views repaint with it."""
    pixels = round(offset)
    content = area.widget() if isinstance(area, QScrollArea) else None
    if content is not None:
        content.move(content.x(), -area.verticalScrollBar().value() + pixels)
    elif (area.property("overscroll") is not None or pixels) and area.property(
        "overscroll"
    ) != pixels:
        area.setProperty("overscroll", pixels)
        area.viewport().update()


def _is_touchpad(event: QWheelEvent, gesture_phases: frozenset[Qt.ScrollPhase]) -> bool:
    """Tell a finger gesture from a mouse wheel: by the scroll phase, not the device.

    On KDE Plasma under Wayland (Qt 6.12): mouse-wheel notches arrive from a
    device Qt labels "touchpad" (type TouchPad), but with NoScrollPhase and exact 120-unit
    angle deltas. Real finger scrolling comes with ScrollBegin/Update/End phases. Trusting
    the device label sent every notch down the 1:1 finger path: a 15 px hop, no glide.
    """
    return event.phase() in gesture_phases


class SmoothScroll(QObject):
    """Application-wide inertial scrolling for every scrollable area.

    Mouse wheels add momentum per notch; touchpads follow the fingers 1:1 and coast after
    release; both stretch elastically past the ends and spring back. Ctrl+wheel (zoom) is
    left alone.
    """

    _GESTURE: Final = frozenset(
        {Qt.ScrollPhase.ScrollBegin, Qt.ScrollPhase.ScrollUpdate, Qt.ScrollPhase.ScrollEnd}
    )

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() != QEvent.Type.Wheel or not isinstance(event, QWheelEvent):
            return False
        area = watched.parent() if isinstance(watched, QWidget) else None
        if not isinstance(area, QAbstractScrollArea) or watched is not area.viewport():
            if _TRACE_INPUT:
                log.debug(
                    "wheel: passed over by %s (not a scroll viewport)", type(watched).__name__
                )
            return False
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            return False
        touchpad = _is_touchpad(event, self._GESTURE)
        if _TRACE_INPUT:
            device = event.pointingDevice()
            log.debug(
                "wheel: device=%s type=%s phase=%s angle=%s pixels=%s -> %s",
                device.name() if device else None, device.type() if device else None,
                event.phase(), event.angleDelta(), event.pixelDelta(),
                "touchpad" if touchpad else "wheel",
            )  # fmt: skip
        angle, pixels = event.angleDelta(), event.pixelDelta()
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        horizontal = shift or (angle.y() == 0 and angle.x() != 0 and pixels.y() == 0)
        bar = area.horizontalScrollBar() if horizontal else area.verticalScrollBar()
        if bar is None or bar.maximum() <= bar.minimum():
            return False
        kinetics = bar.findChild(_Kinetics, options=Qt.FindChildOption.FindDirectChildrenOnly)
        kinetics = kinetics or _Kinetics(area, bar, vertical=not horizontal)
        if touchpad:
            if event.phase() == Qt.ScrollPhase.ScrollEnd:
                kinetics.release()
            else:
                step = (pixels.x() or pixels.y()) if horizontal else pixels.y()
                if step == 0:  # some drivers send angle deltas only: 120 = 3 lines of 40 px
                    step = round(((angle.x() or angle.y()) if horizontal else angle.y()) / 3)
                kinetics.drag(-float(step))
        else:
            raw = (angle.x() or angle.y()) if horizontal else angle.y()
            if raw == 0:
                return False
            kinetics.wheel(raw / 120)
        event.accept()
        return True


def install_smooth_scrolling(app: QCoreApplication) -> SmoothScroll:
    scroller = SmoothScroll(app)
    app.installEventFilter(scroller)
    return scroller


# -- per-row animation state for custom-painted item views -----------------------------------


@dataclass(slots=True)
class _Segment:
    start: float
    target: float
    began: float
    duration: float
    curve: QEasingCurve.Type

    def value(self, now: float) -> float:
        if self.duration <= 0:
            return self.target
        progress = (now - self.began) / self.duration
        return self.start + (self.target - self.start) * eased(progress, self.curve)

    def done(self, now: float) -> bool:
        return now - self.began >= self.duration


class RowMotion(QObject):
    """Animated values keyed by (channel, row key), driving repaints of an item view.

    Delegates call `follow()` while painting with the state they want (hovered or not,
    selected or not) and get back a spring-animated value, so sweeping the pointer across
    many tiles flows instead of restarting each fade. One-shot effects start with
    `spring()` (a tile appearing, a star popping) or `kick()` (a timed fade such as a glow).
    """

    def __init__(self, view: QAbstractItemView) -> None:
        super().__init__(view)
        self._view = view
        self._springs: dict[tuple[str, str], Spring] = {}
        self._segments: dict[tuple[str, str], _Segment] = {}
        self._delays: dict[tuple[str, str], float] = {}
        self._running = False

    def follow(self, channel: str, key: str, target: float, preset: SpringPreset = SNAPPY) -> float:
        spring = self._springs.get((channel, key))
        if spring is None:
            if target == 0.0:
                return 0.0
            spring = self._springs[(channel, key)] = Spring(0.0, 0.0, preset)
        if spring.target != target:
            spring.target = target
            if not enabled():
                spring.value, spring.velocity = target, 0.0
            else:
                self._wake()
        return spring.value

    def spring(
        self,
        channel: str,
        key: str,
        start: float,
        target: float,
        preset: SpringPreset = GLIDE,
        delay: float = 0.0,
    ) -> None:
        """Run a one-shot spring from `start` to `target`, optionally after `delay` seconds
        (held at `start` until then: that's how a cascade staggers its tiles)."""
        if not enabled():
            return
        self._springs[(channel, key)] = Spring(start, target, preset)
        if delay > 0:
            self._delays[(channel, key)] = time.monotonic() + delay
        self._wake()

    def set_target(
        self, channel: str, key: str, target: float, preset: SpringPreset = SNAPPY
    ) -> None:
        """Steer a value from outside painting (a press, for example)."""
        self.follow(channel, key, target, preset)
        self._view.viewport().update()

    def kick(
        self,
        channel: str,
        key: str,
        start: float,
        target: float,
        duration: int,
        curve: QEasingCurve.Type = QEasingCurve.Type.OutCubic,
    ) -> None:
        if not enabled():
            return
        self._segments[(channel, key)] = _Segment(
            start, target, time.monotonic(), duration / 1000, curve
        )
        self._wake()

    def value(self, channel: str, key: str, default: float) -> float:
        spring = self._springs.get((channel, key))
        if spring is not None:
            return spring.value
        segment = self._segments.get((channel, key))
        return default if segment is None else segment.value(time.monotonic())

    def _wake(self) -> None:
        if not self._running:
            self._running = True
            ticker().add(id(self), self._advance)

    def _advance(self, dt: float) -> bool:
        now = time.monotonic()
        moving = False
        for key, spring in list(self._springs.items()):
            if self._delays.get(key, 0.0) > now:
                moving = True  # waiting for its turn in a cascade
                continue
            self._delays.pop(key, None)
            if spring.step(dt):
                if spring.target == 0.0 or key[0] in _ONE_SHOT:
                    del self._springs[key]  # settled at rest: forget it
            else:
                moving = True
        for key, segment in list(self._segments.items()):
            if segment.done(now):
                del self._segments[key]
            else:
                moving = True
        try:
            self._view.viewport().update()
        except RuntimeError:  # view already deleted
            moving = False
        self._running = moving
        return not moving


_ONE_SHOT: Final = frozenset({"appear", "glow", "pop", "press", "thumb"})


# -- button feedback -------------------------------------------------------------------------


class _ButtonOverlay(QWidget):
    """Hover wash and click ripple painted over one button, clipped to its rounded shape."""

    _RIPPLE_MS: Final = 520

    def __init__(self, button: QAbstractButton, radius: float, ink: QColor) -> None:
        super().__init__(button)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._radius = radius
        self._ink = ink
        self._hover = 0.0
        self._ripples: list[tuple[QPointF, float]] = []
        self._fade = QVariantAnimation(self)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade.valueChanged.connect(self._set_hover)
        self._ticker = QTimer(self)
        self._ticker.setInterval(16)
        self._ticker.timeout.connect(self._tick)
        self.setGeometry(button.rect())
        self.show()

    def hover_to(self, target: float) -> None:
        self._fade.stop()
        self._fade.setDuration(ms(FAST + 40))
        self._fade.setStartValue(self._hover)
        self._fade.setEndValue(target)
        self._fade.start()

    def ripple(self, position: QPointF) -> None:
        self._ripples.append((position, time.monotonic()))
        self._ticker.start()

    def _set_hover(self, value: float) -> None:
        self._hover = float(value)
        self.update()

    def _tick(self) -> None:
        now = time.monotonic()
        self._ripples = [(p, t) for p, t in self._ripples if now - t < self._RIPPLE_MS / 1000]
        if not self._ripples:
            self._ticker.stop()
        self.update()

    def paintEvent(self, _: QPaintEvent) -> None:
        if self._hover <= 0.001 and not self._ripples:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), self._radius, self._radius)
        painter.setClipPath(clip)
        painter.setPen(Qt.PenStyle.NoPen)
        wash = QColor(self._ink)
        wash.setAlphaF(0.06 * self._hover)
        painter.fillPath(clip, wash)
        reach = math.hypot(self.width(), self.height())
        now = time.monotonic()
        for center, began in self._ripples:
            # A repaint can land after a ripple's end but before the ticker prunes it.
            progress = min((now - began) / (self._RIPPLE_MS / 1000), 1.0)
            if progress >= 1.0:
                continue
            ink = QColor(self._ink)
            ink.setAlphaF(0.22 * (1.0 - progress) ** 1.5)
            painter.setBrush(ink)
            radius = reach * eased(progress, QEasingCurve.Type.OutQuad)
            painter.drawEllipse(center, radius, radius)


class ButtonFeedback(QObject):
    """Application-wide: every push and tool button answers the pointer.

    Installed once on the QApplication; overlays are created lazily the first time a button
    is hovered, so idle buttons cost nothing.
    """

    _WATCHED: Final = frozenset(
        {QEvent.Type.Enter, QEvent.Type.Leave, QEvent.Type.MouseButtonPress, QEvent.Type.Resize}
    )
    _SKIPPED_VARIANTS: Final = frozenset({"link", "name", "handle"})

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() not in self._WATCHED or not isinstance(watched, QAbstractButton):
            return False
        if isinstance(watched, QCheckBox | QRadioButton) or not enabled():
            return False
        if watched.property("variant") in self._SKIPPED_VARIANTS:
            return False
        overlay = self._overlay(watched, create=event.type() != QEvent.Type.Resize)
        if overlay is None:
            return False
        match event.type():
            case QEvent.Type.Enter:
                overlay.hover_to(1.0)
            case QEvent.Type.Leave:
                overlay.hover_to(0.0)
            case QEvent.Type.MouseButtonPress if isinstance(event, QMouseEvent):
                overlay.ripple(event.position())
            case QEvent.Type.Resize:
                overlay.setGeometry(watched.rect())
        return False

    @staticmethod
    def _overlay(button: QAbstractButton, create: bool) -> _ButtonOverlay | None:
        existing = button.findChild(
            _ButtonOverlay, options=Qt.FindChildOption.FindDirectChildrenOnly
        )
        if existing is not None or not create:
            return existing
        parent = button.parentWidget()
        container = parent.objectName() if parent is not None else ""
        radius = {"NavRail": 14.0, "Segmented": 8.0}.get(container, 10.0)
        primary = button.property("variant") == "primary"
        ink = QColor(TOKENS.accent_ink if primary else TOKENS.text)
        return _ButtonOverlay(button, radius, ink)


def install_button_feedback(app: QCoreApplication) -> ButtonFeedback:
    feedback = ButtonFeedback(app)
    app.installEventFilter(feedback)
    return feedback


# -- small animated widgets ------------------------------------------------------------------


class Floating(QWidget):
    """Draws a pixmap that gently bobs up and down while visible (empty-state glyphs)."""

    def __init__(self, pixmap: QPixmap, amplitude: float = 3.5, parent: QWidget | None = None):
        super().__init__(parent)
        self._pixmap = pixmap
        self._amplitude = amplitude
        logical = pixmap.size() / pixmap.devicePixelRatio()
        self.setFixedSize(logical.width(), logical.height() + int(amplitude * 2) + 2)
        self._phase = 0.0
        self._animation = QVariantAnimation(self)
        self._animation.setStartValue(0.0)
        self._animation.setEndValue(1.0)
        self._animation.setDuration(3200)
        self._animation.setLoopCount(-1)
        self._animation.valueChanged.connect(self._advance)

    def _advance(self, value: float) -> None:
        self._phase = float(value)
        self.update()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if enabled():
            self._animation.start()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._animation.stop()

    def paintEvent(self, _: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        dy = self._amplitude + math.sin(self._phase * 2 * math.pi) * self._amplitude
        painter.drawPixmap(QPointF(0, dy), self._pixmap)


class SlidingIndicator(QWidget):
    """The highlight behind the selected navigation button or segment.

    Each edge rides its own spring, so the pill stretches a little toward where it's going
    and catches up behind, instead of translating rigidly.
    """

    def __init__(self, parent: QWidget, accent_bar: bool = True, radius: float = 12) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._accent_bar = accent_bar
        self._radius = radius if accent_bar else 8
        self._placed = False
        lead = SpringPreset(420.0, 0.8)
        trail = SpringPreset(260.0, 0.85)
        self._edges = {
            name: SpringValue(0.0, lead if name in {"top", "left"} else trail, self)
            for name in ("left", "top", "right", "bottom")
        }
        for value in self._edges.values():
            value.changed.connect(self._place)
        self.lower()

    def follow(self, target: QWidget, animate: bool = True) -> None:
        goal = target.geometry()
        moving_down = goal.top() > self.geometry().top() or goal.left() > self.geometry().left()
        # Whichever edge faces the direction of travel leads; the other trails.
        lead = SpringPreset(420.0, 0.8)
        trail = SpringPreset(260.0, 0.85)
        for name in ("left", "top"):
            self._edges[name]._spring.preset = trail if moving_down else lead
        for name in ("right", "bottom"):
            self._edges[name]._spring.preset = lead if moving_down else trail
        targets = {
            "left": float(goal.left()),
            "top": float(goal.top()),
            "right": float(goal.right() + 1),
            "bottom": float(goal.bottom() + 1),
        }
        for name, value in targets.items():
            if animate and self._placed and enabled():
                self._edges[name].set_target(value)
            else:
                self._edges[name].jump(value)
        self._placed = True
        self.lower()
        self.show()

    def _place(self, _: float = 0.0) -> None:
        e = {name: value.value for name, value in self._edges.items()}
        self.setGeometry(
            round(e["left"]), round(e["top"]),
            max(1, round(e["right"] - e["left"])), max(1, round(e["bottom"] - e["top"])),
        )  # fmt: skip

    def paintEvent(self, _: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(TOKENS.accent_soft if self._accent_bar else TOKENS.raised))
        painter.drawRoundedRect(self.rect(), self._radius, self._radius)
        if not self._accent_bar:
            return
        bar_height = self.height() * 0.42
        painter.setBrush(QColor(TOKENS.accent))
        painter.drawRoundedRect(
            QRect(0, round((self.height() - bar_height) / 2), 3, round(bar_height)), 1.5, 1.5
        )
