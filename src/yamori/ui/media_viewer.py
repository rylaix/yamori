# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Lightbox for photos and an embedded player for videos/GIFs."""

from __future__ import annotations

import contextlib
from collections.abc import Sequence
from typing import Final

from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QRectF,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QKeyEvent, QPainter, QPaintEvent, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QSlider,
    QStackedLayout,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from yamori.domain.models import MediaKind
from yamori.ui import icons, motion
from yamori.ui.formatting import duration
from yamori.ui.images import Frames, decode, decode_frames
from yamori.ui.post_view import ViewerItem
from yamori.ui.theme import TOKENS
from yamori.ui.widgets import PlainLabel

_FULL_RES_LIMIT: Final = 4096
_ANIMATION_MAX_SIDE: Final = 1280
_ANIMATION_BUDGET: Final = 192 << 20
_LOOP_FOREVER: Final = -1  # QMediaPlayer.Loops.Infinite


def _tool(icon_name: str, tip: str) -> QToolButton:
    widget = QToolButton()
    widget.setIcon(icons.icon(icon_name, TOKENS.text, size=20))
    widget.setIconSize(QSize(20, 20))
    widget.setToolTip(tip)
    widget.setAutoRaise(True)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.setStyleSheet(
        "QToolButton { padding: 7px; border-radius: 9px; }"
        f"QToolButton:hover {{ background: {TOKENS.hover}; }}"
    )
    return widget


class _ImageStage(QWidget):
    """Photo display. Stepping through photos slides and crossfades; opening zooms in."""

    _TRAVEL: Final = 56.0

    def __init__(self) -> None:
        super().__init__()
        self._pixmap: QPixmap | None = None
        self._previous: QPixmap | None = None
        self._direction = 0
        self._t = 1.0
        self._animation = QVariantAnimation(self)
        self._animation.setStartValue(0.0)
        self._animation.setEndValue(1.0)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.valueChanged.connect(self._advance)

    def show_image(self, item: ViewerItem, direction: int = 0) -> None:
        image = decode(item.path, _FULL_RES_LIMIT)
        self._previous = self._pixmap if direction else None
        self._pixmap = QPixmap.fromImage(image) if image is not None else None
        self._direction = direction
        self._animation.stop()
        self._animation.setDuration(motion.ms(motion.SLOW if direction == 0 else motion.BASE + 60))
        self._t = 0.0 if motion.enabled() else 1.0
        self._animation.start()
        self.update()

    def _advance(self, value: float) -> None:
        self._t = float(value)
        if self._t >= 1.0:
            self._previous = None
        self.update()

    def _fit(self, pixmap: QPixmap) -> QRectF:
        logical = pixmap.size() / pixmap.devicePixelRatio()
        target = logical.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        if target.width() > logical.width():  # never upscale beyond 1:1
            target = logical
        x = (self.width() - target.width()) / 2
        y = (self.height() - target.height()) / 2
        return QRectF(x, y, target.width(), target.height())

    def paintEvent(self, _: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(TOKENS.stage))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        t = self._t
        if self._previous is not None and t < 1.0:
            painter.setOpacity(1.0 - t)
            frame = self._fit(self._previous).translated(-self._direction * self._TRAVEL * t, 0)
            painter.drawPixmap(frame, self._previous, QRectF(self._previous.rect()))
        painter.setOpacity(t)
        if self._pixmap is None:
            painter.setPen(QColor(TOKENS.muted))
            painter.drawText(
                self.rect(), Qt.AlignmentFlag.AlignCenter, "This image could not be decoded."
            )
            return
        frame = self._fit(self._pixmap)
        if self._direction:
            frame.translate(self._direction * self._TRAVEL * (1.0 - t), 0)
        else:  # first image: a gentle zoom from 96 % to full size
            scale = 0.96 + 0.04 * t
            center = frame.center()
            frame.setSize(frame.size() * scale)
            frame.moveCenter(center)
        painter.drawPixmap(frame, self._pixmap, QRectF(self._pixmap.rect()))


class _FrameSignals(QObject):
    done = Signal(int, object)  # request number, Frames | None


class _FrameJob(QRunnable):
    def __init__(self, number: int, item: ViewerItem, signals: _FrameSignals) -> None:
        super().__init__()
        self._number = number
        self._path = item.path
        self._signals = signals

    def run(self) -> None:
        frames = decode_frames(self._path, _ANIMATION_MAX_SIDE, _ANIMATION_BUDGET)
        with contextlib.suppress(RuntimeError):  # the viewer was closed while decoding
            self._signals.done.emit(self._number, frames)


class _AnimationStage(QWidget):
    """Plays animated images (X 'GIFs', stored as animated WebP) scaled to fit, looping.

    The parser process decodes every frame in the background; playback runs from memory.
    """

    def __init__(self) -> None:
        super().__init__()
        self._frames: tuple[QPixmap, ...] = ()
        self._delays: tuple[int, ...] = ()
        self._index = 0
        self._message = ""
        self._request = 0
        self._paused = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._advance)
        self._signals = _FrameSignals(self)
        self._signals.done.connect(self._on_decoded, Qt.ConnectionType.QueuedConnection)

    def play(self, item: ViewerItem) -> None:
        self.stop()
        self._message = "Loading…"
        QThreadPool.globalInstance().start(_FrameJob(self._request, item, self._signals))
        self.update()

    def stop(self) -> None:
        self._request += 1  # results of earlier requests are dropped
        self._timer.stop()
        self._frames, self._delays = (), ()
        self._index = 0
        self._paused = False
        self._message = ""
        self.update()

    def toggle(self) -> None:
        if not self._frames:
            return
        self._paused = not self._paused
        if self._paused:
            self._timer.stop()
        else:
            self._timer.start(self._delays[self._index])

    def _on_decoded(self, request: int, frames: Frames | None) -> None:
        if request != self._request:
            return
        if frames is None:
            self._message = "This animation could not be decoded."
            self.update()
            return
        self._message = ""
        self._frames = tuple(QPixmap.fromImage(image) for image in frames.images)
        self._delays = frames.delays
        self._index = 0
        if len(self._frames) > 1:
            self._timer.start(self._delays[0])
        self.update()

    def _advance(self) -> None:
        if not self._frames or self._paused:
            return
        self._index = (self._index + 1) % len(self._frames)
        self._timer.start(self._delays[self._index])
        self.update()

    def paintEvent(self, _: QPaintEvent) -> None:
        painter = QPainter(self)
        if not self._frames:
            if self._message:
                painter.setPen(QColor(TOKENS.muted))
                painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._message)
            return
        frame = self._frames[self._index]
        native = frame.size()
        target = native.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        if target.width() > native.width() * 2:  # modest upscaling for tiny GIFs only
            target = native * 2
        x = (self.width() - target.width()) / 2
        y = (self.height() - target.height()) / 2
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(
            QRectF(x, y, target.width(), target.height()), frame, QRectF(frame.rect())
        )


class _VideoStage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._audio = QAudioOutput(self)
        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(self._audio)
        self._video = QVideoWidget()
        self._player.setVideoOutput(self._video)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._video, 1)

        controls = QFrame()
        controls.setObjectName("ViewerBar")
        row = QHBoxLayout(controls)
        row.setContentsMargins(12, 6, 12, 6)
        self._toggle = _tool("pause", "Play / pause (Space)")
        self._toggle.clicked.connect(self.toggle)
        row.addWidget(self._toggle)
        self._slider = QSlider(Qt.Orientation.Horizontal)
        self._slider.sliderMoved.connect(self._player.setPosition)
        row.addWidget(self._slider, 1)
        self._clock = PlainLabel("0:00 / 0:00", "muted")
        row.addWidget(self._clock)
        self._mute = _tool("volume", "Mute (M)")
        self._mute.clicked.connect(self.toggle_mute)
        row.addWidget(self._mute)
        layout.addWidget(controls)

        self._player.positionChanged.connect(self._on_position)
        self._player.durationChanged.connect(lambda total: self._slider.setRange(0, total))
        self._player.playbackStateChanged.connect(self._on_state)
        self._player.errorOccurred.connect(lambda *_: self._clock.setText("Playback error"))

    def play(self, item: ViewerItem) -> None:
        looping = item.kind is MediaKind.GIF
        self._player.setLoops(_LOOP_FOREVER if looping else 1)
        self._audio.setMuted(looping)
        self._mute.setVisible(not looping)
        self._player.setSource(QUrl.fromLocalFile(str(item.path)))
        self._player.play()

    def stop(self) -> None:
        self._player.stop()
        self._player.setSource(QUrl())

    def toggle(self) -> None:
        if self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._player.pause()
        else:
            self._player.play()

    def toggle_mute(self) -> None:
        self._audio.setMuted(not self._audio.isMuted())
        self._mute.setIcon(
            icons.icon("mute" if self._audio.isMuted() else "volume", TOKENS.text, size=20)
        )

    def _on_position(self, position: int) -> None:
        if not self._slider.isSliderDown():
            self._slider.setValue(position)
        self._clock.setText(
            f"{duration(position) or '0:00'} / {duration(self._player.duration()) or '0:00'}"
        )

    def _on_state(self, state: QMediaPlayer.PlaybackState) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self._toggle.setIcon(icons.icon("pause" if playing else "play", TOKENS.text, size=20))


class MediaViewer(QDialog):
    def __init__(
        self, items: Sequence[ViewerItem], start: int, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._items = list(items)
        self._index = start
        self.setWindowTitle("Media")
        self.setObjectName("ViewerStage")
        screen = self.screen().availableGeometry()
        self.resize(int(screen.width() * 0.82), int(screen.height() * 0.86))

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._stack = QStackedLayout()
        self._image = _ImageStage()
        self._animation = _AnimationStage()
        self._video = _VideoStage()
        for stage in (self._image, self._animation, self._video):
            self._stack.addWidget(stage)
        root.addLayout(self._stack, 1)

        bar = QFrame()
        bar.setObjectName("ViewerBar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(14, 8, 14, 8)
        self._prev = _tool("chevron_left", "Previous (←)")
        self._prev.clicked.connect(lambda: self._step(-1))
        self._next = _tool("chevron_right", "Next (→)")
        self._next.clicked.connect(lambda: self._step(1))
        self._counter = PlainLabel("", "muted")
        self._alt = PlainLabel("", "faint")
        self._alt.setWordWrap(True)
        close = _tool("close", "Close (Esc)")
        close.clicked.connect(self.close)
        fullscreen = _tool("fullscreen", "Full screen (F)")
        fullscreen.clicked.connect(self._toggle_fullscreen)
        for widget in (self._prev, self._counter, self._next):
            row.addWidget(widget)
        row.addSpacing(12)
        row.addWidget(self._alt, 1)
        row.addWidget(fullscreen)
        row.addWidget(close)
        root.addWidget(bar)
        self._show_current()

    def _show_current(self, direction: int = 0) -> None:
        item = self._items[self._index]
        self._video.stop()
        self._animation.stop()
        if item.is_video_file:
            self._stack.setCurrentWidget(self._video)
            self._video.play(item)
        elif item.kind.is_motion:
            self._stack.setCurrentWidget(self._animation)
            self._animation.play(item)
        else:
            same_stage = self._stack.currentWidget() is self._image
            self._stack.setCurrentWidget(self._image)
            self._image.show_image(item, direction if same_stage else 0)
        many = len(self._items) > 1
        self._prev.setVisible(many)
        self._next.setVisible(many)
        self._counter.setText(f"{self._index + 1} / {len(self._items)}" if many else "")
        self._alt.setText(item.alt_text or "")

    def _step(self, delta: int) -> None:
        self._index = (self._index + delta) % len(self._items)
        self._show_current(1 if delta > 0 else -1)

    def _toggle_fullscreen(self) -> None:
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Left:
            self._step(-1)
        elif key == Qt.Key.Key_Right:
            self._step(1)
        elif key == Qt.Key.Key_Space and self._items[self._index].kind.is_motion:
            stage = self._video if self._items[self._index].is_video_file else self._animation
            stage.toggle()
        elif key == Qt.Key.Key_M:
            self._video.toggle_mute()
        elif key == Qt.Key.Key_F:
            self._toggle_fullscreen()
        else:
            super().keyPressEvent(event)

    def done(self, result: int) -> None:
        self._video.stop()
        self._animation.stop()
        super().done(result)
