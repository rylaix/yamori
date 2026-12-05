# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""Media viewer: a dark layer over the main window that grows out of the clicked thumbnail.

Photos, animated GIFs and videos all draw on one canvas, so zooming, panning and the open and
close motion work the same for each. Arrow zones on the sides step through a post's files;
a click on the dark area or Esc closes it.
"""

from __future__ import annotations

import contextlib
from typing import Final

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRectF,
    QRunnable,
    QSize,
    QSizeF,
    Qt,
    QThreadPool,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QImage,
    QKeyEvent,
    QKeySequence,
    QLinearGradient,
    QMouseEvent,
    QNativeGestureEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPixmap,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from yamori.domain.models import MediaKind
from yamori.ui import icons, motion
from yamori.ui.clipboard import copy_media
from yamori.ui.formatting import duration
from yamori.ui.images import Frames, decode, decode_frames
from yamori.ui.post_view import ViewerItem, ViewerRequest
from yamori.ui.theme import TOKENS
from yamori.ui.widgets import PlainLabel

_FULL_RES_LIMIT: Final = 4096
_POSTER_LIMIT: Final = 2048
_ANIMATION_MAX_SIDE: Final = 1280
_ANIMATION_BUDGET: Final = 192 << 20
_LOOP_FOREVER: Final = -1  # QMediaPlayer.Loops.Infinite

_BACKDROP_ALPHA: Final = 0.93
_TOP: Final = 64  # room for the title bar
_BOTTOM: Final = 64  # room for the caption
_VIDEO_BAR: Final = 52
_SIDE: Final = 76  # arrow zones
_MAX_SCALE: Final = 8.0  # image pixels per screen pixel, at most
_ZOOM_STEP: Final = 1.25
_DRAG_SLOP: Final = 4
_TRAVEL: Final = 56.0
_WHEEL_NOTCH: Final = 120

_WHITE: Final = "#ffffff"


def _tool(icon_name: str, tip: str) -> QToolButton:
    widget = QToolButton()
    widget.setIcon(icons.icon(icon_name, _WHITE, size=20))
    widget.setIconSize(QSize(20, 20))
    widget.setToolTip(tip)
    widget.setAutoRaise(True)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    widget.setStyleSheet(
        "QToolButton { padding: 8px; border-radius: 10px; background: transparent; }"
        "QToolButton:hover { background: rgba(255, 255, 255, 0.12); }"
        "QToolButton:pressed { background: rgba(255, 255, 255, 0.2); }"
    )
    return widget


def _lerp(a: QRectF, b: QRectF, t: float) -> QRectF:
    return QRectF(
        a.x() + (b.x() - a.x()) * t,
        a.y() + (b.y() - a.y()) * t,
        a.width() + (b.width() - a.width()) * t,
        a.height() + (b.height() - a.height()) * t,
    )


def _covering(size: QSizeF, area: QRectF) -> QRectF:
    """`size` scaled to cover `area`, centred on it, the way thumbnails are cropped."""
    if size.isEmpty():
        return QRectF(area)
    scale = max(area.width() / size.width(), area.height() / size.height())
    covered = QRectF(0, 0, size.width() * scale, size.height() * scale)
    covered.moveCenter(area.center())
    return covered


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
        with contextlib.suppress(RuntimeError):  # the viewer went away while decoding
            self._signals.done.emit(self._number, frames)


class _VideoBar(QFrame):
    """Play/pause, position, time and mute for the video on the canvas."""

    def __init__(self, player: QMediaPlayer, audio: QAudioOutput) -> None:
        super().__init__()
        self.setObjectName("ViewerVideoBar")
        self.setStyleSheet(
            "#ViewerVideoBar { background: rgba(0, 0, 0, 0.55); border-radius: 14px; }"
        )
        self._player = player
        self._audio = audio
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 4, 12, 4)
        row.setSpacing(8)
        self._toggle = _tool("pause", "Play / pause (Space)")
        self._toggle.clicked.connect(self.toggle)
        row.addWidget(self._toggle)
        self._slider = QSlider(Qt.Orientation.Horizontal)
        self._slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._slider.sliderMoved.connect(player.setPosition)
        row.addWidget(self._slider, 1)
        self._clock = PlainLabel("0:00 / 0:00")
        self._clock.setStyleSheet(f"color: {_WHITE};")
        row.addWidget(self._clock)
        self._mute = _tool("volume", "Mute (M)")
        self._mute.clicked.connect(self.toggle_mute)
        row.addWidget(self._mute)
        player.positionChanged.connect(self._on_position)
        player.durationChanged.connect(lambda total: self._slider.setRange(0, total))
        player.playbackStateChanged.connect(self._on_state)
        player.errorOccurred.connect(lambda *_: self._clock.setText("Playback error"))

    def set_looping(self, looping: bool) -> None:
        self._mute.setVisible(not looping)

    def toggle(self) -> None:
        if self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._player.pause()
        else:
            self._player.play()

    def toggle_mute(self) -> None:
        self._audio.setMuted(not self._audio.isMuted())
        self._mute.setIcon(
            icons.icon("mute" if self._audio.isMuted() else "volume", _WHITE, size=20)
        )

    def _on_position(self, position: int) -> None:
        if not self._slider.isSliderDown():
            self._slider.setValue(position)
        self._clock.setText(
            f"{duration(position) or '0:00'} / {duration(self._player.duration()) or '0:00'}"
        )

    def _on_state(self, state: QMediaPlayer.PlaybackState) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self._toggle.setIcon(icons.icon("pause" if playing else "play", _WHITE, size=20))


class MediaViewer(QWidget):
    """Covers its parent while open; hidden otherwise. One instance is reused."""

    message = Signal(str)
    reveal_requested = Signal(str)  # post id

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.hide()
        host.installEventFilter(self)

        self._request: ViewerRequest | None = None
        self._items: list[ViewerItem] = []
        self._index = 0
        self._restore_focus: QWidget | None = None

        # What the canvas shows: a still picture, an animation frame or a video frame.
        self._picture: QPixmap | QImage | None = None
        self._native = QSizeF()
        self._message = ""
        self._upscale = 1.0  # how far the fitted picture may grow past its own size
        self._previous: QPixmap | QImage | None = None
        self._previous_rect = QRectF()
        self._direction = 0
        self._step_t = 1.0

        self._zoom = 1.0  # 1.0 is "fit to the window"
        self._pan = QPointF()
        self._press: QPointF | None = None
        self._dragging = False
        self._pan_start = QPointF()
        self._hover_side = 0
        self._zoom_goal = 1.0  # where a running zoom animation ends
        self._zoom_anchor = QPointF()  # the point that stays put while zooming

        self._open_t = 0.0
        self._closing = False
        self._origin_back = False

        self._open_animation = QVariantAnimation(self)
        self._open_animation.setStartValue(0.0)
        self._open_animation.setEndValue(1.0)
        self._open_animation.valueChanged.connect(self._on_open_value)
        self._open_animation.finished.connect(self._on_open_finished)
        self._step_animation = QVariantAnimation(self)
        self._step_animation.setStartValue(0.0)
        self._step_animation.setEndValue(1.0)
        self._step_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._step_animation.valueChanged.connect(self._on_step_value)
        self._zoom_animation = QVariantAnimation(self)
        self._zoom_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._zoom_animation.valueChanged.connect(lambda value: self._apply_zoom(float(value)))

        # Animated images: decoded off the UI thread by the parser process, played from memory.
        self._frames: tuple[QPixmap, ...] = ()
        self._delays: tuple[int, ...] = ()
        self._frame = 0
        self._frame_request = 0
        self._frame_paused = False
        self._frame_timer = QTimer(self)
        self._frame_timer.setSingleShot(True)
        self._frame_timer.timeout.connect(self._next_frame)
        self._frame_signals = _FrameSignals(self)
        self._frame_signals.done.connect(self._on_frames, Qt.ConnectionType.QueuedConnection)

        # Video: frames come through a sink and are painted like any other picture.
        self._audio = QAudioOutput(self)
        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(self._audio)
        self._sink = QVideoSink(self)
        self._player.setVideoSink(self._sink)
        self._sink.videoFrameChanged.connect(self._on_video_frame)

        self._build_chrome()

    # -- chrome ------------------------------------------------------------------------------

    def _build_chrome(self) -> None:
        self._top = QWidget(self)
        self._top.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        row = QHBoxLayout(self._top)
        row.setContentsMargins(20, 10, 14, 10)
        row.setSpacing(4)
        names = QVBoxLayout()
        names.setSpacing(0)
        self._title = QLabel()
        self._title.setTextFormat(Qt.TextFormat.PlainText)
        self._title.setStyleSheet(f"color: {_WHITE}; font-weight: 700;")
        self._subtitle = QLabel()
        self._subtitle.setTextFormat(Qt.TextFormat.PlainText)
        self._subtitle.setStyleSheet("color: rgba(255, 255, 255, 0.62);")
        names.addWidget(self._title)
        names.addWidget(self._subtitle)
        row.addLayout(names)
        row.addStretch(1)
        self._zoom_out = _tool("zoom_out", "Zoom out (-)")
        self._zoom_out.clicked.connect(lambda: self._zoom_by(1 / _ZOOM_STEP))
        self._zoom_in = _tool("zoom_in", "Zoom in (+)")
        self._zoom_in.clicked.connect(lambda: self._zoom_by(_ZOOM_STEP))
        copy = _tool("copy", "Copy (Ctrl+C)")
        copy.clicked.connect(self.copy_current)
        folder = _tool("folder", "Show in folder")
        folder.clicked.connect(self._reveal)
        close = _tool("close", "Close (Esc)")
        close.clicked.connect(self.close_viewer)
        for tool in (self._zoom_out, self._zoom_in, copy, folder, close):
            row.addWidget(tool)

        self._caption = QLabel(self)
        self._caption.setTextFormat(Qt.TextFormat.PlainText)
        self._caption.setWordWrap(True)
        self._caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._caption.setStyleSheet(
            "color: rgba(255, 255, 255, 0.86); background: rgba(0, 0, 0, 0.5);"
            "border-radius: 10px; padding: 6px 12px;"
        )

        self._video_bar = _VideoBar(self._player, self._audio)
        self._video_bar.setParent(self)
        self._chrome: tuple[QWidget, ...] = (self._top, self._caption, self._video_bar)
        for widget in self._chrome:
            widget.hide()

    def _show_chrome(self, visible: bool) -> None:
        item = self._current()
        self._top.setVisible(visible)
        self._caption.setVisible(visible and bool(item and item.alt_text))
        self._video_bar.setVisible(visible and item is not None and item.is_video_file)
        self._layout_chrome()

    def _layout_chrome(self) -> None:
        width, height = self.width(), self.height()
        self._top.setGeometry(0, 0, width, _TOP)
        bottom = height - 16
        if self._video_bar.isVisible():
            bar_width = min(width - 2 * _SIDE, 720)
            self._video_bar.setGeometry((width - bar_width) // 2, bottom - 44, bar_width, 44)
            bottom -= 44 + 8
        if self._caption.isVisible():
            caption_width = min(width - 2 * _SIDE, 680)
            self._caption.setFixedWidth(caption_width)
            caption_height = min(self._caption.heightForWidth(caption_width), height // 4)
            self._caption.setGeometry(
                (width - caption_width) // 2, bottom - caption_height, caption_width, caption_height
            )

    # -- opening and closing -----------------------------------------------------------------

    def open(self, request: ViewerRequest) -> None:
        if not request.items:
            return
        self._request = request
        self._items = list(request.items)
        self._index = max(0, min(request.start, len(self._items) - 1))
        self._closing = False
        self._restore_focus = self.window().focusWidget()
        host = self.parentWidget()
        if host is not None:
            self.setGeometry(host.rect())
        self._title.setText(request.title)
        self.show()
        self.raise_()
        self.setFocus(Qt.FocusReason.PopupFocusReason)
        self._show_current(0)
        self._show_chrome(False)
        self._open_animation.stop()
        self._open_animation.setDirection(QVariantAnimation.Direction.Forward)
        self._open_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._open_animation.setDuration(motion.ms(motion.BASE + 40))
        if motion.enabled():
            self._open_t = 0.0
            self._open_animation.start()
        else:
            self._open_t = 1.0
            self._on_open_finished()
        self.update()

    def close_viewer(self) -> None:
        if not self.isVisible() or self._closing:
            return
        self._closing = True
        self._show_chrome(False)
        self._stop_media(keep_picture=True)
        request = self._request
        self._origin_back = (
            request is not None
            and request.origin is not None
            and self._index == request.start
            and abs(self._zoom - 1.0) < 0.01
        )
        self._open_animation.stop()
        self._open_animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._open_animation.setDuration(motion.ms(motion.BASE))
        self._open_animation.setDirection(QVariantAnimation.Direction.Backward)
        if motion.enabled():
            self._open_animation.start()
        else:
            self._on_open_finished()

    def _on_open_value(self, value: object) -> None:
        self._open_t = float(value)  # type: ignore[arg-type]
        self.update()

    def _on_step_value(self, value: object) -> None:
        self._step_t = float(value)  # type: ignore[arg-type]
        if self._step_t >= 1.0:
            self._previous = None
        self.update()

    def _on_open_finished(self) -> None:
        if self._closing:
            self._finish_close()
            return
        self._open_t = 1.0
        self._show_chrome(True)
        self.update()

    def _finish_close(self) -> None:
        self._closing = False
        self._open_t = 0.0
        self._stop_media()
        self.hide()
        self._request = None
        self._items = []
        if self._restore_focus is not None:
            with contextlib.suppress(RuntimeError):  # the widget was deleted meanwhile
                self._restore_focus.setFocus(Qt.FocusReason.PopupFocusReason)
        self._restore_focus = None

    # -- media -------------------------------------------------------------------------------

    def _current(self) -> ViewerItem | None:
        return self._items[self._index] if self._items else None

    def _stop_media(self, keep_picture: bool = False) -> None:
        self._player.stop()
        self._player.setSource(QUrl())
        self._frame_request += 1  # animation frames still decoding are dropped
        self._frame_timer.stop()
        self._frames, self._delays = (), ()
        self._frame = 0
        self._frame_paused = False
        if not keep_picture:
            self._picture = None
            self._previous = None

    def _set_picture(self, picture: QPixmap | QImage | None, *, size: QSizeF | None = None) -> None:
        self._picture = picture
        if size is not None:
            self._native = size
        elif picture is not None:
            self._native = QSizeF(picture.size()) / picture.devicePixelRatio()
        else:
            self._native = QSizeF()

    def _show_current(self, direction: int) -> None:
        item = self._current()
        if item is None:
            return
        previous = self._picture if direction else None
        previous_rect = self._media_rect()
        self._stop_media()
        self._previous, self._previous_rect = previous, previous_rect
        self._zoom_animation.stop()
        self._zoom, self._zoom_goal, self._pan = 1.0, 1.0, QPointF()
        self._message = ""
        if item.is_video_file:
            self._upscale = 2.0
            self._show_poster(item)
            looping = item.kind is MediaKind.GIF
            self._player.setLoops(_LOOP_FOREVER if looping else 1)
            self._audio.setMuted(looping)
            self._video_bar.set_looping(looping)
            self._player.setSource(QUrl.fromLocalFile(str(item.path)))
            self._player.play()
        elif item.kind.is_motion:
            self._upscale = 2.0
            self._show_poster(item)
            QThreadPool.globalInstance().start(
                _FrameJob(self._frame_request, item, self._frame_signals)
            )
        else:
            self._upscale = 1.0
            image = decode(item.path, _FULL_RES_LIMIT)
            self._set_picture(QPixmap.fromImage(image) if image is not None else None)
            if image is None:
                self._message = "This image could not be decoded."
        self._direction = direction
        self._step_animation.stop()
        if direction and motion.enabled():
            self._step_t = 0.0
            self._step_animation.setDuration(motion.ms(motion.BASE + 60))
            self._step_animation.start()
        else:
            self._step_t = 1.0
            self._previous = None
        many = len(self._items) > 1
        parts = [self._request.subtitle if self._request else ""]
        if many:
            parts.append(f"{self._index + 1} of {len(self._items)}")
        self._subtitle.setText("  ·  ".join(p for p in parts if p))
        self._caption.setText(item.alt_text or "")
        if self._open_t >= 1.0 and not self._closing:
            self._show_chrome(True)
        self._update_zoom_buttons()
        self.update()

    def _show_poster(self, item: ViewerItem) -> None:
        poster = decode(item.poster, _POSTER_LIMIT) if item.poster is not None else None
        self._set_picture(QPixmap.fromImage(poster) if poster is not None else None)
        if poster is None:
            self._message = "Loading…"

    def _on_frames(self, request: int, frames: Frames | None) -> None:
        if request != self._frame_request:
            return
        if frames is None:
            if self._picture is None:
                self._message = "This animation could not be decoded."
            self.update()
            return
        self._message = ""
        self._frames = tuple(QPixmap.fromImage(image) for image in frames.images)
        self._delays = frames.delays
        self._frame = 0
        self._set_picture(self._frames[0])
        if len(self._frames) > 1:
            self._frame_timer.start(self._delays[0])
        self.update()

    def _next_frame(self) -> None:
        if not self._frames or self._frame_paused:
            return
        self._frame = (self._frame + 1) % len(self._frames)
        self._picture = self._frames[self._frame]
        self._frame_timer.start(self._delays[self._frame])
        self.update()

    def _on_video_frame(self, frame: QVideoFrame) -> None:
        if not self.isVisible() or self._closing:
            return
        image = frame.toImage()
        if image.isNull():
            return
        self._message = ""
        self._set_picture(image)
        self.update()

    def _toggle_playback(self) -> None:
        item = self._current()
        if item is None or not item.kind.is_motion:
            return
        if item.is_video_file:
            self._video_bar.toggle()
        elif self._frames:
            self._frame_paused = not self._frame_paused
            if self._frame_paused:
                self._frame_timer.stop()
            else:
                self._frame_timer.start(self._delays[self._frame])

    def _step(self, delta: int) -> None:
        if len(self._items) < 2 or self._closing:
            return
        self._index = (self._index + delta) % len(self._items)
        self._show_current(1 if delta > 0 else -1)

    def copy_current(self) -> None:
        item = self._current()
        if item is not None:
            self.message.emit(copy_media([item]))

    def _reveal(self) -> None:
        if self._request is not None:
            self.reveal_requested.emit(self._request.post_id)

    # -- geometry ----------------------------------------------------------------------------

    def _area(self) -> QRectF:
        bottom = _BOTTOM + (_VIDEO_BAR if self._video_bar.isVisible() else 0)
        side = _SIDE if len(self._items) > 1 else 24
        return QRectF(self.rect()).adjusted(side, _TOP, -side, -bottom)

    def _fit_scale(self) -> float:
        if self._native.isEmpty():
            return 1.0
        area = self._area()
        scale = min(area.width() / self._native.width(), area.height() / self._native.height())
        return max(0.01, min(scale, self._upscale))

    def _max_zoom(self) -> float:
        return max(2.0, _MAX_SCALE / self._fit_scale())

    def _media_rect(self) -> QRectF:
        scale = self._fit_scale() * self._zoom
        rect = QRectF(0, 0, self._native.width() * scale, self._native.height() * scale)
        rect.moveCenter(self._area().center() + self._pan)
        return rect

    def _clamp_pan(self) -> None:
        scale = self._fit_scale() * self._zoom
        spare_x = max(0.0, (self._native.width() * scale - self.width()) / 2 + 24)
        spare_y = max(0.0, (self._native.height() * scale - self.height()) / 2 + 24)
        if self._zoom <= 1.0:
            spare_x = spare_y = 0.0
        self._pan = QPointF(
            max(-spare_x, min(spare_x, self._pan.x())), max(-spare_y, min(spare_y, self._pan.y()))
        )

    def _zoom_to(self, zoom: float, anchor: QPointF | None = None) -> None:
        """Glide to `zoom`, keeping the picture point under `anchor` where it is."""
        if self._native.isEmpty():
            return
        self._zoom_goal = max(1.0, min(zoom, self._max_zoom()))
        self._zoom_anchor = self._area().center() if anchor is None else anchor
        self._zoom_animation.stop()
        if not motion.enabled():
            self._apply_zoom(self._zoom_goal)
            return
        self._zoom_animation.setDuration(motion.ms(motion.BASE - 40))
        self._zoom_animation.setStartValue(self._zoom)
        self._zoom_animation.setEndValue(self._zoom_goal)
        self._zoom_animation.start()

    def _apply_zoom(self, zoom: float) -> None:
        anchor = self._zoom_anchor
        center = self._area().center() + self._pan
        new_center = anchor - (anchor - center) * (zoom / self._zoom)
        self._zoom = zoom
        self._pan = new_center - self._area().center()
        self._clamp_pan()
        self._update_zoom_buttons()
        self._update_cursor(self.mapFromGlobal(self.cursor().pos()).toPointF())
        self.update()

    def _zoom_by(self, factor: float, anchor: QPointF | None = None) -> None:
        # Builds on the goal, so quick wheel turns add up instead of restarting from midway.
        self._zoom_to(self._zoom_goal * factor, anchor)

    def _toggle_zoom(self, anchor: QPointF) -> None:
        if self._zoom_goal > 1.01:
            self._zoom_to(1.0)
            return
        actual = 1.0 / self._fit_scale()  # one image pixel per screen pixel
        self._zoom_to(actual if actual > 1.5 else 2.5, anchor)

    def _update_zoom_buttons(self) -> None:
        self._zoom_out.setEnabled(self._zoom_goal > 1.01)
        self._zoom_in.setEnabled(self._zoom_goal < self._max_zoom() - 0.01)

    def _side_at(self, point: QPointF) -> int:
        if len(self._items) < 2 or self._zoom > 1.01:
            return 0
        if point.y() < _TOP:
            return 0
        if point.x() < _SIDE:
            return -1
        if point.x() > self.width() - _SIDE:
            return 1
        return 0

    def _update_cursor(self, point: QPointF) -> None:
        if self._dragging:
            shape = Qt.CursorShape.ClosedHandCursor
        elif self._side_at(point):
            shape = Qt.CursorShape.PointingHandCursor
        elif self._zoom > 1.01 and self._media_rect().contains(point):
            shape = Qt.CursorShape.OpenHandCursor
        else:
            shape = Qt.CursorShape.ArrowCursor
        self.setCursor(shape)

    # -- painting ----------------------------------------------------------------------------

    def paintEvent(self, _: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        t = self._open_t
        backdrop = QColor(TOKENS.stage)
        backdrop.setAlphaF(_BACKDROP_ALPHA * t)
        painter.fillRect(self.rect(), backdrop)
        if t > 0.6 and not self._closing:
            self._paint_top_shade(painter)

        if self._picture is None:
            if self._message and t >= 1.0:
                painter.setPen(QColor(255, 255, 255, 150))
                painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._message)
            return

        target = self._media_rect()
        request = self._request
        origin = None
        going_home = not self._closing or self._origin_back
        if request is not None and request.origin is not None and t < 1.0 and going_home:
            top_left = self.mapFromGlobal(request.origin.topLeft())
            origin = QRectF(QPointF(top_left), QSizeF(request.origin.size()))
        if origin is not None:
            # Grow out of the thumbnail: the crop opens up while the picture scales into place.
            clip = _lerp(origin, target, t)
            radius = 12 * (1 - t)
            path = QPainterPath()
            path.addRoundedRect(clip, radius, radius)
            painter.save()
            painter.setClipPath(path)
            self._draw(painter, _lerp(_covering(self._native, origin), target, t), self._picture)
            painter.restore()
        elif t < 1.0:
            scale = 0.92 + 0.08 * t
            frame = QRectF(target)
            frame.setSize(frame.size() * scale)
            frame.moveCenter(target.center())
            painter.setOpacity(t)
            self._draw(painter, frame, self._picture)
            painter.setOpacity(1.0)
        else:
            s = self._step_t
            if self._previous is not None and s < 1.0:
                painter.setOpacity(1.0 - s)
                self._draw(
                    painter,
                    self._previous_rect.translated(-self._direction * _TRAVEL * s, 0),
                    self._previous,
                )
                painter.setOpacity(s)
                target.translate(self._direction * _TRAVEL * (1.0 - s), 0)
            self._draw(painter, target, self._picture)
            painter.setOpacity(1.0)

        if t >= 1.0 and not self._closing and self._hover_side:
            self._paint_arrow(painter, self._hover_side)

    @staticmethod
    def _draw(painter: QPainter, rect: QRectF, picture: QPixmap | QImage) -> None:
        if isinstance(picture, QImage):
            painter.drawImage(rect, picture, QRectF(picture.rect()))
        else:
            painter.drawPixmap(rect, picture, QRectF(picture.rect()))

    def _paint_top_shade(self, painter: QPainter) -> None:
        shade = QLinearGradient(0, 0, 0, _TOP + 24)
        shade.setColorAt(0, QColor(0, 0, 0, 120))
        shade.setColorAt(1, QColor(0, 0, 0, 0))
        painter.fillRect(QRectF(0, 0, self.width(), _TOP + 24), shade)

    def _paint_arrow(self, painter: QPainter, side: int) -> None:
        zone = QRectF(0 if side < 0 else self.width() - _SIDE, _TOP, _SIDE, self.height() - _TOP)
        painter.fillRect(zone, QColor(255, 255, 255, 10))
        center = zone.center()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 140))
        painter.drawEllipse(center, 22, 22)
        glyph = icons.pixmap("chevron_left" if side < 0 else "chevron_right", _WHITE, 24)
        painter.drawPixmap(QPoint(round(center.x()) - 12, round(center.y()) - 12), glyph)

    # -- input -------------------------------------------------------------------------------

    def event(self, event: QEvent) -> bool:
        # While open, keys belong to the viewer: the window's shortcuts (Delete, Ctrl+V,
        # page switching) must not act on the library behind it.
        if event.type() == QEvent.Type.ShortcutOverride:
            event.accept()
            return True
        if (
            isinstance(event, QNativeGestureEvent)
            and event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture
        ):  # touchpad pinch
            self._zoom_by(1.0 + event.value(), event.position())
            return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if event.matches(QKeySequence.StandardKey.Copy):
            self.copy_current()
        elif key == Qt.Key.Key_Escape:
            if self._zoom_goal > 1.01:
                self._zoom_to(1.0)
            else:
                self.close_viewer()
        elif key == Qt.Key.Key_Left:
            self._step(-1)
        elif key == Qt.Key.Key_Right:
            self._step(1)
        elif key == Qt.Key.Key_Space:
            self._toggle_playback()
        elif key == Qt.Key.Key_M:
            self._video_bar.toggle_mute()
        elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self._zoom_by(_ZOOM_STEP)
        elif key == Qt.Key.Key_Minus:
            self._zoom_by(1 / _ZOOM_STEP)
        elif key == Qt.Key.Key_0:
            self._zoom_to(1.0)
        else:
            event.accept()  # nothing reaches the window behind

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._closing:
            return
        point = event.position()
        self._press = point
        self._dragging = False
        self._pan_start = QPointF(self._pan)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        point = event.position()
        press = self._press
        if press is not None and self._zoom > 1.01:
            if not self._dragging and (point - press).manhattanLength() > _DRAG_SLOP:
                self._dragging = self._media_rect().contains(press)
            if self._dragging:
                self._pan = self._pan_start + (point - press)
                self._clamp_pan()
                self.update()
        side = self._side_at(point)
        if side != self._hover_side:
            self._hover_side = side
            self.update()
        self._update_cursor(point)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        press, self._press = self._press, None
        if press is None:
            return
        if self._dragging:
            self._dragging = False
            self._update_cursor(event.position())
            return
        if (event.position() - press).manhattanLength() > _DRAG_SLOP:
            return
        if side := self._side_at(press):
            self._step(side)
        elif self._media_rect().contains(press):
            item = self._current()
            if item is not None and item.is_video_file:
                self._toggle_playback()
        else:
            self.close_viewer()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        point = event.position()
        if event.button() != Qt.MouseButton.LeftButton or self._side_at(point):
            return
        item = self._current()
        if self._media_rect().contains(point) and item is not None and not item.is_video_file:
            self._toggle_zoom(point)

    def leaveEvent(self, event: QEvent) -> None:
        if self._hover_side:
            self._hover_side = 0
            self.update()
        super().leaveEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y() or event.angleDelta().x()
        if not delta:
            return
        self._zoom_by(_ZOOM_STEP ** (delta / _WHEEL_NOTCH), event.position())

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        item = self._current()
        if item is None or self._closing:
            return
        noun = (
            "image"
            if item.kind is MediaKind.PHOTO
            else ("video" if item.kind is MediaKind.VIDEO else "GIF")
        )
        menu = QMenu(self)
        copy = menu.addAction(icons.icon("copy", TOKENS.text), f"Copy {noun}", self.copy_current)
        copy.setShortcut(QKeySequence.StandardKey.Copy)
        menu.addAction(icons.icon("folder", TOKENS.text), "Show in folder", self._reveal)
        menu.addSeparator()
        menu.addAction(icons.icon("close", TOKENS.text), "Close", self.close_viewer)
        menu.exec(event.globalPos())

    # -- host --------------------------------------------------------------------------------

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        host = self.parentWidget()
        if host is not None and watched is host and event.type() == QEvent.Type.Resize:
            self.setGeometry(host.rect())
        return False

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._clamp_pan()
        self._layout_chrome()
