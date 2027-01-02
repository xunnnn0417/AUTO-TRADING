"""The picture while LAB starts: one line that splits in two (使用者 2027-01-01).

Building the window keeps the window thread busy for about two seconds, so a
Qt window could not move. Everything is painted beforehand; a thread of its
own puts the pictures on a plain Windows layered window, which never takes the
focus, a click or a place in the taskbar. Whatever goes wrong here: LAB simply
starts without it.
"""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

WIDE, HIGH = 320, 230
DRAWING = (20, 22)                      # where the 280 x 118 drawing begins
LINE = ((4, 62), (128, 62), (150, 40))
UP = ((150, 40), (172, 58), (262, 12))
DOWN = ((150, 40), (176, 78), (198, 64), (262, 104))
UP_TIP = ((248, 9), (264, 11), (257, 25))
DOWN_TIP = ((255, 90), (264, 105), (248, 106))
TRACK, FIRST, WIN, LOSS = "#232a42", "#7fe0de", "#36d3d0", "#e5506e"
BACK, EDGE = "#0c101f", "#262a3d"
SPLIT = .6                              # so far it is one line, then two
# what is said, how far the line goes meanwhile, in how many seconds
STEPS = (("載入程式…", .36, .5), ("讀取方案…", .6, .45), ("準備畫面…", .9, 1.1), ("好了", 1.0, .15))
FRAME = 1 / 50
FADE_SECONDS, STAY_SECONDS, LONGEST_SECONDS = .18, .12, 30.0


def _paint(scale: float):
    """Window thread: the quiet picture of every step, and the lit drawing in
    three parts (the one line, the two, their tips); in real pixels."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF

    def page():
        image = QImage(round(WIDE * scale), round(HIGH * scale), QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.scale(scale, scale)
        return image, painter

    def stroke(painter, points, color):
        painter.setPen(QPen(QColor(color), 4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPolyline(QPolygonF([QPointF(x + DRAWING[0], y + DRAWING[1]) for x, y in points]))

    quiet = []
    for words, _far, _seconds in STEPS:
        image, painter = page()
        painter.setPen(QPen(QColor(EDGE), 1))
        painter.setBrush(QColor(BACK))
        painter.drawRoundedRect(QRectF(.5, .5, WIDE - 1, HIGH - 1), 14, 14)
        for points in (LINE, UP, DOWN):
            stroke(painter, points, TRACK)
        font = QFont(["Segoe UI", "Microsoft JhengHei UI"])
        for text, top, size, weight, color in (("對沖小幫手", 152, 17, QFont.DemiBold, "#eceaf2"),
                                               (words, 183, 12, QFont.Normal, "#9a95aa")):
            font.setPixelSize(size)
            font.setWeight(weight)
            painter.setFont(font)
            painter.setPen(QColor(color))
            painter.drawText(QRectF(0, top, WIDE, 24), Qt.AlignCenter, text)
        painter.end()
        quiet.append(image)
    lit = []
    for parts in (((LINE, FIRST),), ((UP, WIN), (DOWN, LOSS)), ((UP_TIP, WIN), (DOWN_TIP, LOSS))):
        image, painter = page()
        for points, color in parts:
            stroke(painter, points, color)
        painter.end()
        lit.append(image)
    return quiet, lit


class StartPicture:
    def __init__(self, area, scale: float):
        """area: (x, y, width, height) of the screen in real pixels."""
        self._quiet, self._lit = _paint(scale)
        self.wide, self.high = self._quiet[0].width(), self._quiet[0].height()
        self.place = (area[0] + (area[2] - self.wide) // 2, area[1] + (area[3] - self.high) // 2)
        self.scale = scale
        self.step, self.shown = 0, 0
        self._at = self._from = 0.0
        self._since = time.monotonic()
        self._over = threading.Event()
        self._gone = threading.Event()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name="start-picture", daemon=True)

    # -- window thread: only ever leaves a note ----------------------------------
    def start(self) -> None:
        self._thread.start()

    def say(self, step: int) -> None:
        with self._lock:
            self._from, self._since = self.far(), time.monotonic()
            self.step = step

    def done(self) -> None:
        """The window is there: to the end of the line, and away."""
        self.say(len(STEPS) - 1)
        self._over.set()

    def far(self) -> float:
        _words, far, seconds = STEPS[self.step]
        part = min(1.0, (time.monotonic() - self._since) / seconds)
        return self._from + (far - self._from) * part

    # -- its own thread ------------------------------------------------------------
    def frame(self, far: float, step: int):
        """The quiet picture with the drawing lit up to here (left to right)."""
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QImage, QPainter
        out = QImage(self._quiet[step])
        painter = QPainter(out)

        def lay(layer, begin, end, strength=1.0):
            left, right = (round((DRAWING[0] + at) * self.scale) for at in (begin, end))
            painter.setOpacity(strength)
            painter.drawImage(QRect(left, 0, right - left, self.high), layer, QRect(left, 0, right - left, self.high))

        lay(self._lit[0], -4, -4 + 156 * min(1.0, far / SPLIT))
        if far > SPLIT:
            part = (far - SPLIT) / (1 - SPLIT)
            lay(self._lit[1], 147, 147 + 120 * part)
            if part > .93:
                lay(self._lit[2], 240, 280, (part - .93) / .07)
        painter.end()
        return out

    def _run(self) -> None:
        window = None
        try:
            window = _Window(self.place, self.wide, self.high)
            began, last = time.monotonic(), None
            ended = None
            while True:
                now = time.monotonic()
                with self._lock:
                    far, step = self.far(), self.step
                if self._over.is_set() and far >= 1.0 and ended is None:
                    ended = now + STAY_SECONDS
                light = 1.0 if ended is None else 1.0 - max(0.0, now - ended) / FADE_SECONDS
                if light <= 0 or now - began > LONGEST_SECONDS:
                    return
                # It does not come up slowly: loading the program can hold this
                # thread for half a second, and it would stay that faint so long.
                key = (round(far, 3), step, round(light, 2))
                if key != last:
                    window.show(self.frame(far, step), light)
                    last = key
                window.answer()
                time.sleep(FRAME)
        except Exception:
            from . import crash_log
            crash_log.record("start picture")
        finally:
            if window is not None:
                window.close()
            self._gone.set()


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("op", ctypes.c_byte), ("flags", ctypes.c_byte), ("alpha", ctypes.c_ubyte), ("format", ctypes.c_byte)]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("width", wintypes.LONG), ("height", wintypes.LONG),
                ("planes", wintypes.WORD), ("bits", wintypes.WORD), ("compression", wintypes.DWORD),
                ("image", wintypes.DWORD), ("x", wintypes.LONG), ("y", wintypes.LONG),
                ("used", wintypes.DWORD), ("important", wintypes.DWORD)]


class _Window:
    """A click-through layered window that belongs to the thread that made it."""

    def __init__(self, place, wide, high):
        # Own copies of the libraries: the types set here are nobody else's.
        self.user, self.gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
        user, gdi = self.user, self.gdi
        user.CreateWindowExW.restype = wintypes.HWND
        user.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                         ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                         wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
        user.GetDC.restype, user.GetDC.argtypes = wintypes.HDC, [wintypes.HWND]
        user.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        user.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user.DestroyWindow.argtypes = [wintypes.HWND]
        user.UpdateLayeredWindow.argtypes = [
            wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(wintypes.SIZE),
            wintypes.HDC, ctypes.POINTER(wintypes.POINT), wintypes.DWORD, ctypes.POINTER(_BLENDFUNCTION), wintypes.DWORD]
        user.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
        user.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        gdi.CreateCompatibleDC.restype, gdi.CreateCompatibleDC.argtypes = wintypes.HDC, [wintypes.HDC]
        gdi.CreateDIBSection.restype = wintypes.HBITMAP
        gdi.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.POINTER(_BITMAPINFOHEADER), wintypes.UINT,
                                         ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
        gdi.SelectObject.restype, gdi.SelectObject.argtypes = wintypes.HGDIOBJ, [wintypes.HDC, wintypes.HGDIOBJ]
        gdi.DeleteObject.argtypes, gdi.DeleteDC.argtypes = [wintypes.HGDIOBJ], [wintypes.HDC]
        self.place, self.size = wintypes.POINT(*place), wintypes.SIZE(wide, high)
        self.dc = self.bitmap = self.old = None
        # LAYERED | TRANSPARENT | NOACTIVATE | TOOLWINDOW | TOPMOST, a WS_POPUP
        self.handle = user.CreateWindowExW(0x080800A8, "Static", "", 0x80000000, place[0], place[1], wide, high,
                                           None, None, None, None)
        if not self.handle:
            raise OSError("no window")
        header = _BITMAPINFOHEADER(ctypes.sizeof(_BITMAPINFOHEADER), wide, -high, 1, 32, 0, 0, 0, 0, 0, 0)
        self.bits = ctypes.c_void_p()
        self.dc = gdi.CreateCompatibleDC(None)
        self.bitmap = gdi.CreateDIBSection(self.dc, ctypes.byref(header), 0, ctypes.byref(self.bits), None, 0)
        if not self.bitmap or not self.bits:
            self.close()
            raise OSError("no picture")
        self.old = gdi.SelectObject(self.dc, self.bitmap)
        self.visible = False

    def show(self, image, light: float) -> None:
        ctypes.memmove(self.bits, bytes(image.constBits()), image.sizeInBytes())
        blend = _BLENDFUNCTION(0, 0, max(0, min(255, round(light * 255))), 1)
        begin = wintypes.POINT(0, 0)
        self.user.UpdateLayeredWindow(self.handle, None, ctypes.byref(self.place), ctypes.byref(self.size),
                                      self.dc, ctypes.byref(begin), 0, ctypes.byref(blend), 2)
        if not self.visible:
            self.visible = True
            self.user.ShowWindow(self.handle, 8)    # SHOWNA: the focus stays where it is

    def answer(self) -> None:
        message = wintypes.MSG()
        while self.user.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
            self.user.DispatchMessageW(ctypes.byref(message))

    def close(self) -> None:
        if self.old:
            self.gdi.SelectObject(self.dc, self.old)
        if self.bitmap:
            self.gdi.DeleteObject(self.bitmap)
        if self.dc:
            self.gdi.DeleteDC(self.dc)
        if self.handle:
            self.user.DestroyWindow(self.handle)
        self.handle = self.dc = self.bitmap = self.old = None


def _wanted() -> bool:
    """「動畫」 in 顯示設定, and Windows' own setting for animations."""
    import json
    from .config import PROFILES_PATH
    try:
        if json.loads(PROFILES_PATH.read_text(encoding="utf-8"))["shared"]["motion"] is False:
            return False
    except (OSError, ValueError, KeyError, TypeError):
        pass                            # the first start: as chosen from the start
    shown = wintypes.BOOL(1)
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(shown), 0)   # SPI_GETCLIENTAREAANIMATION
    return bool(shown.value)


_NOW: list = [None]


def begin() -> None:
    """Window thread, as soon as Qt is there."""
    try:
        from PySide6.QtCore import QTimer
        from PySide6.QtGui import QGuiApplication
        if QGuiApplication.platformName() == "offscreen" or not _wanted():
            return
        screen = QGuiApplication.primaryScreen()
        ratio, where, size = screen.devicePixelRatio(), screen.geometry().topLeft(), screen.size()
        _NOW[0] = StartPicture((where.x(), where.y(), round(size.width() * ratio), round(size.height() * ratio)), ratio)
        _NOW[0].start()
        # Runs as soon as anything waits for the user - also a question that is
        # asked before the window is there: never covered by this picture.
        QTimer.singleShot(0, QGuiApplication.instance(), done)
    except Exception:
        from . import crash_log
        crash_log.record("start picture")


def step(number: int) -> None:
    if _NOW[0] is not None:
        _NOW[0].say(number)


def done() -> None:
    """The window is there (or asks something)."""
    picture, _NOW[0] = _NOW[0], None
    if picture is not None:
        picture.done()
