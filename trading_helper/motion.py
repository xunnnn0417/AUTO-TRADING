"""Small one-shot movements of the screen (使用者 2027-01-01): which page the
tabs went to, that a button was pressed, that something did not finish, which
way the balance moved.

The work is always done first; a movement only shows how the screen got there.
It is paint on top: no control is moved, resized, disabled or delayed, and the
last picture is the one that was there without it. Where it is not to be seen
(顯示設定「動畫」 off, Windows 「動畫效果」 off, a hidden or minimised window, a
platform being operated) nothing here is even created.
"""
from __future__ import annotations

import ctypes
import math

from PySide6.QtCore import (
    QEasingCurve, QEvent, QObject, QPoint, QPointF, QRect, QRectF, QTimer, Qt, QVariantAnimation,
)
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QGraphicsEffect, QWidget

from . import crash_log

# How long (ms).
TAB_MS, PAGE_MS = 180, 130
PRESS_MS, RELEASE_MS, GLOW_MS = 80, 170, 320
TICK_MS, UNTICK_MS = 150, 90
NOTICE_MS, ALERT_DELAY_MS, ALERT_MS = 140, 120, 520
BALANCE_MS = 420

LIT, ALERT = "#9e87ff", "#ff6b74"
PRESSED_SIZE = 0.97
GLOW_ROOM = 4           # the ring round a pressed button grows by this
ALERT_SIZE = 1.7        # ... and the one round a notice's icon to this
# A notice starts at this opacity, never at 0: its words are there from the
# first picture, and Windows passes clicks through a fully clear window.
NOTICE_FROM = 0.3


def bezier(x1: float, y1: float, x2: float, y2: float) -> QEasingCurve:
    """CSS cubic-bezier()."""
    curve = QEasingCurve(QEasingCurve.BezierSpline)
    curve.addCubicBezierSegment(QPointF(x1, y1), QPointF(x2, y2), QPointF(1, 1))
    return curve


OUT = bezier(.1, .9, .2, 1)
PRESS = bezier(0, 0, .58, 1)
TICK = bezier(.3, .6, .3, 1)
BALANCE = QEasingCurve(QEasingCurve.OutCubic)       # 1 - (1 - t)^3

# -- when -----------------------------------------------------------------------
_ALLOWED = [True]       # 顯示設定「動畫」


def allow(on: bool) -> None:
    _ALLOWED[0] = bool(on)


def system_allows() -> bool:
    """Windows 「動畫效果」. Without a screen (offscreen) there is nobody to see it."""
    if QGuiApplication.platformName() == "offscreen":
        return False
    try:
        value = ctypes.c_int(1)
        # SPI_GETCLIENTAREAANIMATION
        if ctypes.WinDLL("user32").SystemParametersInfoW(0x1042, 0, ctypes.byref(value), 0):
            return bool(value.value)
    except (AttributeError, OSError):
        pass
    return True


def chosen() -> bool:
    """顯示設定「動畫」 alone: what the phone follows (it has its own system setting)."""
    return _ALLOWED[0]


def enabled() -> bool:
    return _ALLOWED[0] and system_allows()


def can_play(widget: QWidget) -> bool:
    """Only what can be seen now, and never while a platform is operated."""
    if not widget.isVisible() or widget.window().isMinimized() or not enabled():
        return False
    from .windows import operating
    return not operating()


def start(owner: QObject, ms: int, step, *, curve: QEasingCurve | None = None, done=None) -> QVariantAnimation:
    """step(0.0 .. 1.0) for ms, then done(). Goes away with its owner."""
    run = QVariantAnimation(owner)
    run.setStartValue(0.0)
    run.setEndValue(1.0)
    run.setDuration(ms)
    if curve is not None:
        run.setEasingCurve(curve)
    run.valueChanged.connect(step)
    if done is not None:
        run.finished.connect(done)
    run.start()
    return run


# -- paint on top ---------------------------------------------------------------
class _Cover(QWidget):
    """Paints over its parent for a moment. Never takes the mouse or the
    focus, and is gone as soon as the window is hidden."""

    def __init__(self, parent: QWidget, area: QRect):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.NoFocus)
        self.setGeometry(area)
        self.at = 0.0
        self.gone = False
        self._run = None

    def play(self, ms: int, curve: QEasingCurve | None = None) -> None:
        self.show()
        self.raise_()
        self._run = start(self, ms, self._step, curve=curve, done=self.drop)

    def _step(self, value: float) -> None:
        self.at = value
        self.update()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self.drop()

    def drop(self) -> None:
        if self.gone:
            return
        self.gone = True
        if self._run is not None:
            self._run.stop()
        self.hide()
        self.deleteLater()


def _covers(parent: QWidget, kind) -> list:
    return [child for child in parent.children() if isinstance(child, kind) and not child.gone]


class _OldPage(_Cover):
    def __init__(self, pages: QWidget, picture):
        super().__init__(pages, pages.rect())
        self.picture = picture

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setOpacity(1.0 - self.at)
        painter.drawPixmap(0, 0, self.picture)
        painter.end()


class _TabLine(_Cover):
    """The line under the chosen tab, on its way there. The real one (style
    sheet) is already in place; it is painted over until this one arrives."""

    def __init__(self, bar: QWidget, begin: int, button: QWidget):
        # The real line, row by row (with Windows at 125 % or 150 % its edges
        # are half lit), and the colour above it (lighter under the mouse).
        picture = bar.grab(QRect(button.x() + button.width() // 2, 0, 1, bar.height())).toImage()
        scale, bottom = picture.devicePixelRatio(), button.y() + button.height()
        above = max(0, round((bottom - 5) * scale))
        back = picture.pixelColor(0, above)
        rows = [(y / scale, picture.pixelColor(0, y))
                for y in range(above, min(picture.height(), math.ceil(bottom * scale)))
                if picture.pixelColor(0, y) != back]
        left, right = min(begin, button.x()), max(begin, button.x()) + button.width()
        super().__init__(bar, QRect(left - 1, bottom - 4, right - left + 2, 5))
        self.begin, self.end, self.wide = begin, button.x(), button.width()
        self.back, self.rows, self.row = back, rows, 1 / scale
        self.edge = .6 if scale % 1 else 0

    def left(self) -> float:
        return self.begin + (self.end - self.begin) * self.at

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.translate(-self.x(), -self.y())
        for y, color in self.rows:
            painter.fillRect(QRectF(self.end - self.edge, y, self.wide + 2 * self.edge, self.row), self.back)
            painter.fillRect(QRectF(self.left(), y, self.wide, self.row), color)
        painter.end()


def leave_page(pages: QWidget):
    """Before the page is changed: its picture, or None (nothing to play).
    Never raises: the page has yet to be changed."""
    try:
        if not can_play(pages):
            return None
        for cover in _covers(pages, _OldPage):
            cover.drop()
        return pages.grab()
    except Exception:
        crash_log.record("motion: leave a page")
        return None


def enter_page(pages: QWidget, picture, bar: QWidget, old: QWidget, new: QWidget) -> None:
    """The new page is there and works; the old one's picture fades over it."""
    if picture is None or not can_play(pages):
        return
    _OldPage(pages, picture).play(PAGE_MS)
    begin = old.x()
    for cover in _covers(bar, _TabLine):    # still on its way: go on from there
        begin = round(cover.left())
        cover.drop()
    _TabLine(bar, begin, new).play(TAB_MS, OUT)


class _Ring(_Cover):
    """One ring that grows and fades: grow px on every side."""

    def __init__(self, parent: QWidget, around: QRectF, radius: float, grow: float, color: str):
        room = grow + 3
        super().__init__(parent, around.adjusted(-room, -room, room, room).toAlignedRect())
        self.around, self.radius, self.grow, self.color = around, radius, grow, color

    def paintEvent(self, _event) -> None:
        grow = self.grow * self.at
        rect = self.around.adjusted(-grow, -grow, grow, grow)
        color = QColor(self.color)
        color.setAlphaF(.9 * (1.0 - self.at))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(-self.x(), -self.y())
        painter.setPen(QPen(color, 1.5 * rect.width() / self.around.width()))
        painter.drawRoundedRect(rect, self.radius + grow, self.radius + grow)
        painter.end()


# -- a pressed button -----------------------------------------------------------
class _Smaller(QGraphicsEffect):
    """Paints the button smaller; its real size and place stay."""
    size = 1.0

    def draw(self, painter) -> None:
        if self.size >= 1.0:
            self.drawSource(painter)
            return
        offset = QPoint()
        picture = self.sourcePixmap(Qt.LogicalCoordinates, offset, QGraphicsEffect.NoPad)
        middle = self.sourceBoundingRect().center()
        painter.save()
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.translate(middle)
        painter.scale(self.size, self.size)
        painter.translate(-middle)
        painter.drawPixmap(offset, picture)
        painter.restore()


class _Press(QObject):
    def __init__(self, button: QWidget):
        super().__init__(button)
        self.gone = self.let_go = self.lit = False
        self._effect = _Smaller()
        self._pressing = True
        self._run = start(self, PRESS_MS, self._down, curve=PRESS, done=self._is_down)
        # Last: an effect whose _Press failed would stay on the button.
        button.setGraphicsEffect(self._effect)
        button.installEventFilter(self)

    def _resize(self, size: float) -> None:
        if not self.gone:
            self._effect.size = size
            self._effect.update()

    def _down(self, value: float) -> None:
        self._resize(1.0 - (1.0 - PRESSED_SIZE) * value)

    def _up(self, value: float) -> None:
        self._resize(PRESSED_SIZE + (1.0 - PRESSED_SIZE) * value)

    def _is_down(self) -> None:
        self._pressing = False
        if self.let_go:
            self._rise()
            return
        # Held. Dragged off the button, or the release went to a window that
        # opened meanwhile: it comes up by itself.
        self._held = QTimer(self)
        self._held.setInterval(50)
        self._held.timeout.connect(self._still_down)
        self._held.start()

    def _still_down(self) -> None:
        if not self.parent().isDown():
            self.release(False)

    def release(self, lit: bool) -> None:
        if self.let_go or self.gone:
            return
        self.let_go, self.lit = True, lit
        if not self._pressing:
            self._held.stop()
            self._rise()

    def _rise(self) -> None:
        if self.gone:
            return
        self._run = start(self, RELEASE_MS, self._up, curve=OUT, done=self.drop)
        if self.lit:
            button = self.parent()
            window = button.window()
            around = QRectF(QRect(button.mapTo(window, QPoint(0, 0)), button.size()))
            _Ring(window, around.adjusted(-.75, -.75, .75, .75),
                  min(12, round(button.height() * .28)), GLOW_ROOM, LIT).play(GLOW_MS, OUT)

    def eventFilter(self, _watched, event) -> bool:
        if event.type() == QEvent.Hide:
            self.drop()
        return False

    def drop(self) -> None:
        if self.gone:
            return
        self.gone = True
        self._run.stop()
        self.parent().removeEventFilter(self)
        self.parent().setGraphicsEffect(None)
        self.deleteLater()


def _pressed(button: QWidget):
    return next((child for child in button.children()
                 if isinstance(child, _Press) and not child.gone), None)


def press(button: QWidget) -> None:
    """The left button went down on it. What it does is not touched."""
    if button.width() < 40 or button.height() < 24 or not button.isEnabled() or not can_play(button):
        return                                  # (3 % of a small icon is nothing)
    running = _pressed(button)
    if running is not None:
        if not running.let_go:
            return
        running.drop()
    if button.graphicsEffect() is None:
        pressed = _Press(button)
        if button.menu() is not None:
            pressed.release(True)               # its menu keeps the mouse now


def release(button: QWidget, inside: bool) -> None:
    running = _pressed(button)
    if running is not None:
        running.release(inside)


# -- a notice about something that did not finish ---------------------------------
def show_notice(box: QWidget, icon: QWidget | None) -> None:
    """The window fades in where it is; a ring leaves its icon (if any) once."""
    if not can_play(box):
        return

    def step(value: float) -> None:
        box.setWindowOpacity(NOTICE_FROM + (1.0 - NOTICE_FROM) * value)

    def ring() -> None:
        if not box._notice_ring or icon is None or not can_play(box) or not icon.isVisible():
            return
        around = QRectF(QRect(icon.mapTo(box, QPoint(0, 0)), icon.size()))
        _Ring(box, around.adjusted(.75, .75, -.75, -.75), around.width() / 2 - .75,
              around.width() * (ALERT_SIZE - 1) / 2, ALERT).play(ALERT_MS, OUT)

    try:
        box.setWindowOpacity(NOTICE_FROM)
        box._notice_ring = True
        box._notice_run = start(box, NOTICE_MS, step, curve=OUT, done=lambda: _solid(box))
        QTimer.singleShot(ALERT_DELAY_MS, box, ring)
    except Exception:                   # never left half clear
        crash_log.record("motion: fade in a notice")
        end_notice(box)
        box.setWindowOpacity(1.0)


def _solid(box: QWidget) -> None:
    run, box._notice_run = getattr(box, "_notice_run", None), None
    if run is not None:
        run.stop()
        run.deleteLater()               # (its calls hold the box)
        box.setWindowOpacity(1.0)


def end_notice(box: QWidget) -> None:
    """Hidden or closed on the way: shown again it is simply there."""
    box._notice_ring = False
    _solid(box)
