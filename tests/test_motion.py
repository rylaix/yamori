# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
from __future__ import annotations

import math
import os
import time
from collections.abc import Callable, Iterator

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QPoint, QPointF, Qt
from PySide6.QtGui import QInputDevice, QPointingDevice, QWheelEvent
from PySide6.QtWidgets import QApplication, QLabel, QListView, QScrollArea, QScrollBar, QWidget

from yamori.ui import motion


@pytest.fixture(scope="module")
def app() -> QApplication:
    instance = QApplication.instance() or QApplication([])
    assert isinstance(instance, QApplication)
    return instance


@pytest.fixture(autouse=True)
def _motion_on() -> Iterator[None]:
    motion.set_enabled(True)
    yield
    motion.set_enabled(True)


def _pump(seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        time.sleep(0.005)


def _pump_until(condition: Callable[[], bool], timeout: float = 3.0) -> None:
    end = time.monotonic() + timeout
    while not condition() and time.monotonic() < end:
        _pump(0.005)


def _settle(bar: QScrollBar, timeout: float = 6.0) -> None:
    """Run the event loop until the scroll position stops changing (a glide has ended).

    A fixed wait isn't enough on slow CI machines, where a glide can still be running.
    """
    end = time.monotonic() + timeout
    last, still_since = bar.value(), time.monotonic()
    while time.monotonic() < end:
        _pump(0.02)
        if bar.value() != last:
            last, still_since = bar.value(), time.monotonic()
        elif time.monotonic() - still_since >= 0.3:
            return


def test_mix_blends_colors() -> None:
    assert motion.mix("#000000", "#ffffff", 0.5).name() == "#808080"
    assert motion.mix("#102030", "#ffffff", 0.0).name() == "#102030"
    assert motion.mix("#102030", "#ffffff", 7).name() == "#ffffff"  # clamped


def test_disabled_motion_has_zero_durations() -> None:
    motion.set_enabled(False)
    assert motion.ms(motion.SLOW) == 0
    motion.set_enabled(True)
    assert motion.ms(motion.SLOW) == motion.SLOW


def test_transition_applies_change_and_cleans_up(app: QApplication) -> None:
    host = QWidget()
    host.resize(200, 120)
    label = QLabel("before", host)
    host.show()
    _pump(0.05)

    motion.transition(host, lambda: label.setText("after"), QPoint(20, 0))

    assert label.text() == "after"  # the real widget changes at once; only paint is animated
    assert host.findChildren(motion._TransitionCanvas)
    _pump((motion.TRANSITION + 150) / 1000)
    assert not [c for c in host.findChildren(motion._TransitionCanvas) if c.isVisible()]


def test_transition_without_motion_is_immediate(app: QApplication) -> None:
    motion.set_enabled(False)
    host = QWidget()
    host.resize(100, 100)
    host.show()
    changed: list[bool] = []
    motion.transition(host, lambda: changed.append(True))
    assert changed == [True]
    assert not host.findChildren(motion._TransitionCanvas)


def test_animated_stack_switches_pages(app: QApplication) -> None:
    stack = motion.AnimatedStack()
    first, second = QWidget(), QWidget()
    stack.addWidget(first)
    stack.addWidget(second)
    stack.resize(300, 200)
    stack.show()
    _pump(0.05)
    stack.setCurrentWidget(second)
    assert stack.currentWidget() is second
    stack.setCurrentIndex(0)
    assert stack.currentWidget() is first


def test_row_motion_follows_targets_and_settles(app: QApplication) -> None:
    view = QListView()
    rows = motion.RowMotion(view)
    assert rows.follow("hover", "1", 0.0) == 0.0  # nothing to animate
    assert rows.follow("hover", "1", 1.0) < 1.0
    _pump(0.6)
    assert rows.follow("hover", "1", 1.0) == pytest.approx(1.0)

    rows.spring("appear", "2", 0.0, 1.0)
    assert rows.value("appear", "2", 1.0) < 1.0
    _pump(1.0)
    assert rows.value("appear", "2", 1.0) == 1.0  # one-shot effects are forgotten when done


def test_spring_keeps_velocity_when_retargeted() -> None:
    spring = motion.Spring(0.0, 100.0, motion.GLIDE)
    for _ in range(6):
        spring.step(1 / 60)
    moving = spring.velocity
    assert moving > 0
    spring.target = 50.0  # retarget mid-flight: no restart from zero speed
    spring.step(1 / 240)
    assert spring.velocity > moving * 0.5


def test_spring_settles_exactly() -> None:
    spring = motion.Spring(0.0, 1.0, motion.SNAPPY)
    assert any(spring.step(1 / 60) for _ in range(120))
    assert (spring.value, spring.velocity) == (1.0, 0.0)


def _scroll_area(app: QApplication) -> tuple[QScrollArea, QScrollBar]:
    motion.install_smooth_scrolling(app)
    area = QScrollArea()
    inner = QWidget()
    inner.resize(300, 6000)
    area.setWidget(inner)
    area.resize(300, 300)
    area.show()
    _pump(0.05)
    bar = area.verticalScrollBar()
    assert bar is not None
    return area, bar


def _wheel(
    target: QWidget | None,
    angle: int,
    pixels: int,
    phase: Qt.ScrollPhase = Qt.ScrollPhase.NoScrollPhase,
    device: QPointingDevice | None = None,
) -> None:
    args = (
        QPointF(10, 10), QPointF(10, 10), QPoint(0, pixels), QPoint(0, angle),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, phase, False,
    )  # fmt: skip
    event = (
        QWheelEvent(*args)
        if device is None
        else QWheelEvent(*args, Qt.MouseEventSource.MouseEventNotSynthesized, device)
    )
    assert target is not None
    QApplication.sendEvent(target, event)


def test_wayland_mouse_wheel_glides_with_momentum(app: QApplication) -> None:
    # Wayland sends a pixel delta for ordinary mouse wheels too: this used to bypass
    # the smooth path entirely and fall back to Qt's stepping.
    area, bar = _scroll_area(app)
    _wheel(area.viewport(), angle=-120, pixels=-15)
    _pump_until(lambda: bar.value() > 0)
    assert 0 < bar.value() < motion.WHEEL_DISTANCE * 0.8  # moving, not jumped
    _settle(bar)
    assert abs(bar.value() - motion.WHEEL_DISTANCE) <= 4  # coasts to about one notch


def test_wheel_labelled_as_touchpad_still_glides(app: QApplication) -> None:
    # What KDE Plasma under Wayland sends for one mouse-wheel notch, taken from an input
    # trace: device type TouchPad, but no scroll phase and a whole 120-unit notch.
    area, bar = _scroll_area(app)
    labelled_touchpad = QPointingDevice(
        "touchpad", 3, QInputDevice.DeviceType.TouchPad,
        QPointingDevice.PointerType.Finger, QInputDevice.Capability.Scroll, 2, 0,
    )  # fmt: skip
    _wheel(area.viewport(), -120, -15, Qt.ScrollPhase.NoScrollPhase, labelled_touchpad)
    _settle(bar)
    assert abs(bar.value() - motion.WHEEL_DISTANCE) <= 4  # a full gliding notch, not 15 px


def test_quick_wheel_spins_build_momentum(app: QApplication) -> None:
    area, bar = _scroll_area(app)
    for _ in range(4):
        _wheel(area.viewport(), angle=-120, pixels=-15)
        _pump(0.02)
    _settle(bar)
    assert bar.value() >= 4 * motion.WHEEL_DISTANCE * 0.9


def test_touchpad_follows_fingers_then_coasts(app: QApplication) -> None:
    area, bar = _scroll_area(app)
    pad = QPointingDevice(
        "test touchpad", 1, QInputDevice.DeviceType.TouchPad,
        QPointingDevice.PointerType.Finger, QInputDevice.Capability.Scroll, 2, 0,
    )  # fmt: skip
    _wheel(area.viewport(), 0, 0, Qt.ScrollPhase.ScrollBegin, pad)
    for _ in range(6):
        _wheel(
            area.viewport(), angle=-30, pixels=-30, phase=Qt.ScrollPhase.ScrollUpdate, device=pad
        )
        _pump(0.016)
    assert bar.value() == 180  # 1:1 with the fingers
    _wheel(area.viewport(), 0, 0, Qt.ScrollPhase.ScrollEnd, pad)
    _settle(bar)
    assert bar.value() > 300  # kept going after the fingers lifted


def test_wheel_at_the_top_stretches_and_springs_back(app: QApplication) -> None:
    area, bar = _scroll_area(app)
    content = area.widget()
    assert content is not None
    _wheel(area.viewport(), angle=360, pixels=45)  # three notches up, already at the top
    _pump_until(lambda: content.y() > 0)
    assert bar.value() == 0
    assert content.y() > 0  # pulled down past the edge
    _pump(1.2)
    assert content.y() == 0  # and settled back


def test_elastic_curve_resists_more_the_further_it_goes() -> None:
    near = motion.elastic(20, 100)
    far = motion.elastic(400, 100)
    assert 0 < near < 20
    assert far < 100  # never beyond the limit
    assert motion.elastic(-20, 100) == -near


def test_fast_spins_stop_close_to_where_the_wheel_stopped(app: QApplication) -> None:
    area, bar = _scroll_area(app)
    for _ in range(10):  # a fast spin: a notch every 20 ms
        _wheel(area.viewport(), angle=-120, pixels=-15)
        _pump(0.02)
    _settle(bar)
    total = bar.value()
    assert abs(total - 10 * motion.WHEEL_DISTANCE) <= 0.1 * 10 * motion.WHEEL_DISTANCE

    # The same spin on the physics alone (no clock, so no flakiness on slow machines):
    # constant friction left about 1,050 of the 1,200 px to coast after the last notch.
    velocity = 0.0
    for _ in range(10):
        remaining = motion.coast_distance(velocity) + motion.WHEEL_DISTANCE
        velocity = motion.speed_for_distance(remaining)
        velocity *= math.exp(-0.02 / motion.friction_tau(velocity))
    assert 0 < motion.coast_distance(velocity) < 0.65 * 10 * motion.WHEEL_DISTANCE


def test_gentle_scrolling_keeps_its_friction() -> None:
    assert motion.friction_tau(400) == motion.FRICTION_TAU  # one notch: unchanged
    assert motion.friction_tau(4000) < motion.FRICTION_TAU / 2


def test_coast_distance_round_trips() -> None:
    for speed in (0.0, 300.0, 600.0, 2500.0, 9000.0):
        assert motion.speed_for_distance(motion.coast_distance(speed)) == pytest.approx(speed)
    assert motion.coast_distance(400) == pytest.approx(motion.WHEEL_DISTANCE)  # one notch
