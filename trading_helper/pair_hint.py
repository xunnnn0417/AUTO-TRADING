"""The strip at the top of the screen while LAB works in the platforms.

Usually one line of words. For an operation with two sides it also has two
lines (使用者 2027-01-01): 場內 comes from the left, 場外 from the right, and
they meet in the middle when both are in; 平倉 is the same the other way round.
A side that did not follow stays where it is and turns orange.

What is shown comes from fill_progress.pair(); nothing here knows a platform.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QLabel

from . import crash_log, motion
from .fill_progress import SIDES

WIDE, HIGH = 400, 46
EDGE, MIDDLE = 58, 9            # the lines: room for 場內／場外, and round the diamond
LINE_Y, SAY_TOP = 14, 21
TRACK, LIT, LATE = "#383350", motion.LIT, "#e4ac70"
NAME, NAME_IN = "#8f8b9e", "#ffffff"
FRAME_MS = 33                   # 30 pictures a second: the platforms come first
# How long a line takes to where it is now (ms).
FILLING_MS, FILLED_MS, IN_MS, OUT_MS, LOCK_MS, BLINK_MS, FADE_MS = 1500, 250, 220, 320, 180, 900, 170
GO = motion.bezier(.25, .6, .4, 1)


class _Moving:
    """One number on its way to another."""

    def __init__(self, value: float = 0.0):
        self.begin = self.end = value
        self.at, self.ms = 0.0, 0

    def go(self, value: float, ms: int) -> None:
        if value == self.end:
            return
        self.begin, self.end, self.at, self.ms = self.now(), value, time.monotonic(), ms

    def part(self) -> float:
        return 1.0 if self.ms <= 0 else min(1.0, (time.monotonic() - self.at) * 1000 / self.ms)

    def now(self) -> float:
        return self.begin + (self.end - self.begin) * GO.valueForProgress(self.part())


class OperationHint(QLabel):
    """A QLabel with the same words as ever; show_pair() adds the two lines."""

    def __init__(self, text: str = ""):
        super().__init__(text)
        # Click-through: a click LAB makes at the top of the platform goes to
        # the platform, never to this strip.
        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                            | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)      # round corners
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumHeight(32)
        self.setStyleSheet(
            "QLabel { background: transparent; color: white; padding: 6px 18px;"
            " border: 1px solid transparent; font-size: 12px; }")
        self.pair = None
        self._wide = 0
        self._lines = {role: _Moving() for role in SIDES}
        self._lock = self._blink = None     # when the diamond lit / the late side began to blink
        self._clock = QTimer(self)
        self._clock.setInterval(FRAME_MS)
        self._clock.timeout.connect(self._tick)
        self._leave = QTimer(self)
        self._leave.setSingleShot(True)
        self._leave.timeout.connect(self._fade)
        self._fading = None

    # -- what it shows ----------------------------------------------------------
    def show_pair(self, pair: dict | None, *, still: bool = False) -> None:
        """pair: fill_progress.pair(); None: only the words again. still: as it
        is now, without a movement."""
        before, self.pair = self.pair, pair
        if pair is None:
            self._clock.stop()
            self._wide = 0
            self.adjustSize()
            return
        fresh = before is None or before["id"] != pair["id"]
        still = still or not motion.enabled()
        if fresh:
            self._lock = self._blink = None
            self._wide = 0
            for role, line in self._lines.items():
                start = 1.0 if pair["kind"] == "close" else 0.0
                self._lines[role] = _Moving(start if role in pair["line"] else 0.0)
        for role, value in pair["line"].items():
            line = self._lines[role]
            ms = (OUT_MS if value < line.end else IN_MS if value == 1.0
                  else FILLED_MS if value == .4 else FILLING_MS)
            line.go(value, 0 if still else ms)
        now = time.monotonic()
        if not pair["lock"]:
            self._lock = None
        elif self._lock is None:
            self._lock = now - (1 if still else 0)
        if not pair["late"]:
            self._blink = None
        elif self._blink is None:
            self._blink = now - (1 if still else 0)
        if self._moves():
            self._clock.start()
        self.update()

    def linger(self, pair: dict, words: str, place, seconds: float) -> None:
        """The last picture of an operation that is over, for a moment."""
        self.show_pair(pair, still=True)
        self.setText(words)
        self.adjustSize()
        self.move(place.x() + (place.width() - self.width()) // 2, place.y() + 4)
        self._stop_fading()
        self.show()
        self.raise_()
        self._leave.start(round(seconds * 1000))

    def _fade(self) -> None:
        if not motion.enabled():
            self.hide()
            return
        self._fading = motion.start(self, FADE_MS, lambda at: self.setWindowOpacity(1.0 - at), done=self.hide)

    def _stop_fading(self) -> None:
        self._leave.stop()
        if self._fading is not None:
            self._fading.stop()
            self._fading = None
        self.setWindowOpacity(1.0)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._clock.stop()
        self._stop_fading()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.pair is not None and self._moves():
            self._clock.start()

    # -- how it moves -----------------------------------------------------------
    def _moves(self) -> bool:
        now = time.monotonic()
        return (any(line.part() < 1 for line in self._lines.values())
                or (self._lock is not None and (now - self._lock) * 1000 < LOCK_MS)
                or (self._blink is not None and (now - self._blink) * 1000 < BLINK_MS))

    def _tick(self) -> None:
        if not self._moves():
            self._clock.stop()
        self.update()

    # -- size and picture ---------------------------------------------------------
    def sizeHint(self) -> QSize:
        if self.pair is None:
            return super().sizeHint()
        # Only ever wider during one operation: it does not jump about.
        self._wide = max(self._wide, WIDE, self.fontMetrics().horizontalAdvance(self.text()) + 36)
        return QSize(self._wide, HIGH)

    minimumSizeHint = sizeHint

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(235, 232, 240, 90), 1))
        painter.setBrush(QColor(17, 17, 18, 245))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 5, 5)
        if self.pair is None:
            painter.end()
            super().paintEvent(event)
            return
        try:
            self._paint_pair(painter)
        except Exception:       # the words are what matters
            crash_log.record("operation strip")
            painter.setPen(QColor("#ffffff"))
            painter.drawText(self.rect(), Qt.AlignCenter, self.text())
        finally:
            painter.end()

    def _paint_pair(self, painter: QPainter) -> None:
        pair, late = self.pair, self.pair["late"]
        painter.setFont(self.font())
        both = len(pair["roles"]) == 2
        middle = self.width() / 2
        for role in pair["roles"]:
            left = role == "internal"
            painter.setPen(QColor(LATE if role == late else NAME_IN if pair["ok"][role] else NAME))
            painter.drawText(QRectF(16, 3, self.width() - 32, 20),
                             Qt.AlignVCenter | (Qt.AlignLeft if left else Qt.AlignRight), SIDES[role])
            outer = EDGE if left else self.width() - EDGE
            # One side only: its line has the whole width and nothing to meet.
            inner = (middle + (-MIDDLE if left else MIDDLE)) if both else self.width() - outer
            self._line(painter, outer, inner, 1.0, QColor(TRACK))
            color = QColor(LATE if role == late else LIT)
            if role == late:
                color.setAlphaF(self._late_light())
            self._line(painter, outer, inner, self._lines[role].now(), color)
        if both:
            self._diamond(painter, QPointF(middle, LINE_Y), pair["lock"])
        painter.setPen(QColor(LATE if late else "#ffffff"))
        painter.drawText(QRectF(0, SAY_TOP, self.width(), 20), Qt.AlignCenter, self.text())

    @staticmethod
    def _line(painter, outer: float, inner: float, part: float, color: QColor) -> None:
        if part <= 0:
            return
        end = outer + (inner - outer) * part
        painter.setPen(QPen(color, 2, Qt.SolidLine, Qt.FlatCap))
        painter.drawLine(QPointF(outer, LINE_Y), QPointF(end, LINE_Y))

    def _late_light(self) -> float:
        """Two blinks, then it stays."""
        part = min(1.0, (time.monotonic() - self._blink) * 1000 / BLINK_MS) if self._blink else 1.0
        return 1.0 - .65 * (1 - abs(1 - (part * 4) % 2)) if part < 1 else 1.0

    def _diamond(self, painter, place: QPointF, lit: bool) -> None:
        size = 1.0
        if lit and self._lock is not None:
            part = min(1.0, (time.monotonic() - self._lock) * 1000 / LOCK_MS)
            size = .5 + .75 * part / .6 if part < .6 else 1.25 - .25 * (part - .6) / .4
        painter.save()
        painter.translate(place)
        if lit:
            glow = QRadialGradient(QPointF(0, 0), 13)
            glow.setColorAt(.25, QColor(122, 95, 230, 190))
            glow.setColorAt(1, QColor(122, 95, 230, 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(QPointF(0, 0), 13, 13)
        painter.rotate(45)
        painter.scale(size, size)
        painter.setPen(QPen(QColor("#d3c8ff" if lit else "#6a628a"), 1.2))
        painter.setBrush(QColor("#7a5fe6") if lit else Qt.NoBrush)
        painter.drawRect(QRectF(-4.6, -4.6, 9.2, 9.2))
        painter.restore()
