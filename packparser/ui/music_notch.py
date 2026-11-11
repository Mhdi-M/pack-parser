"""A small hidden extra: hold Ctrl and type M U S I C.

The song plays and a notch bar drops from the top of the window with the
title, a waveform-style scrubber (click or drag to seek) and an X to close.

Ctrl+M is also *Load MF4…*: when Ctrl+M is not followed by Ctrl+U within
:data:`SEQUENCE_TIMEOUT_MS`, the normal action runs, so the shortcut keeps
working.
"""

from __future__ import annotations

import math
import random
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

#: The song the sequence plays (a local file on this PC; it is not bundled).
SONG_PATH = Path(r"D:\01_Teriyaki_Boyz_Tokyo_Drift_Fast.mp3")
SEQUENCE = "music"
SEQUENCE_TIMEOUT_MS = 900

_KEYS = {getattr(Qt.Key, f"Key_{c.upper()}"): c for c in set(SEQUENCE)}


def _fmt_ms(ms: int) -> str:
    seconds = max(0, int(ms // 1000))
    return f"{seconds // 60}:{seconds % 60:02d}"


def _title_from_path(path: Path) -> str:
    stem = path.stem
    parts = stem.split("_")
    if parts and parts[0].isdigit():
        parts = parts[1:]
    words = " ".join(parts)
    if "Tokyo Drift" in words:
        return "Tokyo Drift  ·  Teriyaki Boyz"
    return words or stem


class WaveScrubber(QWidget):
    """Waveform-style seek bar: played bars glow, the rest stay dim."""

    seekRequested = Signal(float)  # 0..1

    BARS = 64

    def __init__(self, seed: int = 7, parent=None):
        super().__init__(parent)
        self.setMinimumSize(220, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.position = 0.0
        self.playing = False
        self.phase = 0.0
        rng = random.Random(seed)
        level = 0.5
        heights = []
        for i in range(self.BARS):
            level += rng.uniform(-0.22, 0.22)
            level = min(1.0, max(0.18, level))
            beat = 0.25 * (1 + math.sin(i * 0.9)) if i % 4 == 0 else 0.0
            heights.append(min(1.0, level * 0.8 + beat))
        self.heights = heights
        self._dragging = False

    def set_position(self, fraction: float) -> None:
        self.position = min(1.0, max(0.0, float(fraction)))
        self.update()

    def tick(self, playing: bool) -> None:
        self.playing = playing
        if playing:
            self.phase += 0.35
        self.update()

    def _fraction(self, x: float) -> float:
        return min(1.0, max(0.0, x / max(1.0, self.width())))

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self.set_position(self._fraction(event.position().x()))
            self.seekRequested.emit(self.position)

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._dragging:
            self.set_position(self._fraction(event.position().x()))
            self.seekRequested.emit(self.position)

    def mouseReleaseEvent(self, event):  # noqa: N802
        self._dragging = False

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        step = w / self.BARS
        bar = max(1.5, step * 0.55)
        mid = h / 2.0
        played = QLinearGradient(0, 0, w, 0)
        played.setColorAt(0.0, QColor("#ff5f6d"))
        played.setColorAt(0.5, QColor("#ffc371"))
        played.setColorAt(1.0, QColor("#7ee8fa"))
        head = self.position * w
        for i, base in enumerate(self.heights):
            x = i * step + (step - bar) / 2
            amp = base
            if self.playing:
                # a gentle live bounce so the bar feels like a level meter
                amp *= 0.78 + 0.22 * math.sin(self.phase + i * 0.7)
            bh = max(2.0, amp * (h - 4))
            rect = QRectF(x, mid - bh / 2, bar, bh)
            if x + bar / 2 <= head:
                p.setBrush(played)
            else:
                p.setBrush(QColor(255, 255, 255, 60))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(rect, bar / 2, bar / 2)
        p.setPen(QPen(QColor("#ffffff"), 1.4))
        p.drawLine(QPointF(head, 2), QPointF(head, h - 2))


class MusicNotch(QWidget):
    """The pill-shaped 'now playing' bar at the top centre of the window."""

    closed = Signal()

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setFixedSize(470, 64)
        self.title = _title_from_path(SONG_PATH)
        self.scrubber = WaveScrubber(seed=SONG_PATH.stat().st_size if SONG_PATH.exists() else 7,
                                     parent=self)
        self.scrubber.seekRequested.connect(self._seek)
        self._close_rect = QRectF()
        self.player = None
        self.audio = None
        self.message = ""
        self.timer = QTimer(self)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self._tick)
        self.hide()

    # -- playback -----------------------------------------------------------

    def play(self) -> None:
        if not SONG_PATH.exists():
            self.message = f"song not found: {SONG_PATH}"
            self._show()
            return
        if self.player is None:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

            self.player = QMediaPlayer(self)
            self.audio = QAudioOutput(self)
            self.audio.setVolume(0.8)
            self.player.setAudioOutput(self.audio)
            self.player.setSource(QUrl.fromLocalFile(str(SONG_PATH)))
            self.player.mediaStatusChanged.connect(self._status)
        self.message = ""
        self.player.setPosition(0)
        self.player.play()
        self._show()

    def stop(self) -> None:
        if self.player is not None:
            self.player.stop()
        self.timer.stop()
        self.hide()
        self.closed.emit()

    def is_playing(self) -> bool:
        if self.player is None:
            return False
        from PySide6.QtMultimedia import QMediaPlayer

        return self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def _status(self, status) -> None:
        from PySide6.QtMultimedia import QMediaPlayer

        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.stop()

    def _seek(self, fraction: float) -> None:
        if self.player is not None and self.player.duration() > 0:
            self.player.setPosition(int(fraction * self.player.duration()))

    def _tick(self) -> None:
        if self.player is not None and self.player.duration() > 0:
            self.scrubber.set_position(self.player.position() / self.player.duration())
        self.scrubber.tick(self.is_playing())
        self.update()

    # -- layout / painting --------------------------------------------------

    def _show(self) -> None:
        self.reposition()
        self.show()
        self.raise_()
        self.timer.start()

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        top = 0
        try:
            top = parent.menuBar().height() + 6
        except AttributeError:
            pass
        self.move(int((parent.width() - self.width()) / 2), top)
        self.scrubber.setGeometry(64, 30, self.width() - 64 - 98, 26)

    def mousePressEvent(self, event):  # noqa: N802
        if self._close_rect.contains(event.position()):
            self.stop()
            return
        if self.player is not None and QRectF(10, 10, 44, 44).contains(event.position()):
            if self.is_playing():
                self.player.pause()
            else:
                self.player.play()
            self.update()

    def paintEvent(self, _event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        path = QPainterPath()
        path.addRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), h / 2, h / 2)
        p.fillPath(path, QColor(8, 8, 10, 245))
        p.setPen(QPen(QColor(255, 255, 255, 30), 1))
        p.drawPath(path)

        # disc / play-pause button
        disc = QRectF(12, 10, 44, 44)
        grad = QLinearGradient(disc.topLeft(), disc.bottomRight())
        grad.setColorAt(0, QColor("#ff5f6d"))
        grad.setColorAt(1, QColor("#ffc371"))
        p.setBrush(grad)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(disc)
        p.setBrush(QColor("#0b0b0d"))
        if self.is_playing():
            p.drawRoundedRect(QRectF(27, 22, 5, 20), 1.5, 1.5)
            p.drawRoundedRect(QRectF(36, 22, 5, 20), 1.5, 1.5)
        else:
            tri = QPainterPath()
            tri.moveTo(29, 21)
            tri.lineTo(29, 43)
            tri.lineTo(45, 32)
            tri.closeSubpath()
            p.fillPath(tri, QColor("#0b0b0d"))

        font = QFont(self.font())
        font.setPointSizeF(9.0)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor("#ffffff"))
        title = self.message or ("♪  " + self.title)
        p.drawText(QRectF(64, 7, w - 64 - 98, 20),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)

        # time
        small = QFont(self.font())
        small.setPointSizeF(8.0)
        p.setFont(small)
        p.setPen(QColor(255, 255, 255, 170))
        if self.player is not None:
            text = f"{_fmt_ms(self.player.position())} / {_fmt_ms(self.player.duration())}"
            p.drawText(QRectF(w - 96, 30, 54, 26), Qt.AlignmentFlag.AlignCenter, text)

        # X
        self._close_rect = QRectF(w - 40, h / 2 - 13, 26, 26)
        p.setBrush(QColor(255, 255, 255, 28))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(self._close_rect)
        p.setPen(QPen(QColor("#ffffff"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        c = self._close_rect.center()
        p.drawLine(QPointF(c.x() - 5, c.y() - 5), QPointF(c.x() + 5, c.y() + 5))
        p.drawLine(QPointF(c.x() + 5, c.y() - 5), QPointF(c.x() - 5, c.y() + 5))


class MusicSequence(QObject):
    """Application-wide key filter for Ctrl + M U S I C."""

    triggered = Signal()

    def __init__(self, fallback_ctrl_m=None, parent=None):
        super().__init__(parent)
        self.buffer = ""
        self.fallback_ctrl_m = fallback_ctrl_m
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._timeout)

    def _timeout(self) -> None:
        pending, self.buffer = self.buffer, ""
        if pending == "m" and self.fallback_ctrl_m is not None:
            self.fallback_ctrl_m()  # a plain Ctrl+M: Load MF4…

    def eventFilter(self, obj, event):  # noqa: N802
        kind = event.type()
        if kind not in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            return False
        mods = event.modifiers()
        if not (mods & Qt.KeyboardModifier.ControlModifier) or (
            mods & (Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier)
        ):
            return False
        letter = _KEYS.get(event.key())
        if letter is None:
            return False
        expected = SEQUENCE[len(self.buffer)] if len(self.buffer) < len(SEQUENCE) else None
        if letter != expected:
            if self.buffer:
                pending, self.buffer = self.buffer, ""
                self.timer.stop()
                if pending == "m" and self.fallback_ctrl_m is not None:
                    self.fallback_ctrl_m()
            return False
        if kind == QEvent.Type.ShortcutOverride:
            # claim the key so the menu shortcut (Ctrl+M) does not fire now
            event.accept()
            return True
        if event.isAutoRepeat():
            return True
        self.buffer += letter
        if self.buffer == SEQUENCE:
            self.buffer = ""
            self.timer.stop()
            self.triggered.emit()
        else:
            self.timer.start(SEQUENCE_TIMEOUT_MS)
        return True
