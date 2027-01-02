from __future__ import annotations

import ctypes
import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from ctypes import wintypes
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Callable

from .uia_inventory import (
    fresh_controls, INPUT_TYPES, ACCOUNT_ID, ACCOUNT_DETAILS_ID,
    QUANTITY_UNIT_ID, SPINNER_ID, SYMBOL_DESCRIPTION_ID,
)
from .phase_timing_report import timed_phase
from .products import gold_code, gold_name


def note_window_touch(text: str) -> None:
    """Diagnostics: each time a background read (not a button the user
    pressed) un-minimizes a platform window or switches its tab, with why.
    Kept in the user's app data; tests stub it."""
    try:
        import traceback
        from .config import APP_DIR
        callers = " < ".join(frame.name for frame in traceback.extract_stack(limit=8)[-7:-1])
        with open(APP_DIR / "diagnostics" / "platform-window-touch.log", "a", encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%m-%d %H:%M:%S')} {text}｜{callers}" + chr(10))
    except Exception:
        pass


user32 = ctypes.windll.user32
# Order-form fields may need a moment to appear in UIA after a checkbox or
# while cTrader rebuilds its order panel after a new SL / TP (seen > 1.2 s).
UIA_FIELD_SETTLE_SECONDS = 3.0
# cTrader main window: 「cTrader 5.10.22 …」, or 「Lark 考試 - cTrader 5.10.22」
# when opened with a profile shortcut. The version number keeps dialogs
# such as 「Modify order or position - cTrader」 out.
# A broker's own cTrader puts its name in front: 「IC Markets cTrader 5.12」
# (GooeyTrade's has its own rule below).
_CTRADER_BROKER = r"(?:(?!GooeyTrade\b|About\b|關於|关于|Welcome\b)[^\s:|-][^:|-]{0,30}\s)?"
_PLAIN_CTRADER_TITLE = r"^(?:cTrader\s+\d+(?:\.\d+)+(?:\s*[-|].*)?|.+?\s+-\s+cTrader\s+\d+(?:\.\d+)+)$"
CTRADER_MAIN_TITLE = (rf"^(?:{_CTRADER_BROKER}cTrader\s+\d+(?:\.\d+)+(?:\s*[-|].*)?"
                      rf"|.+?\s+-\s+{_CTRADER_BROKER}cTrader\s+\d+(?:\.\d+)+)$")
GOOEY_MAIN_TITLE = (r"^(?:GooeyTrade(?:\s|$)"
                    r"|.+?\s+-\s+GooeyTrade(?:\s+cTrader)?\s+\d+(?:\.\d+)+$)")
gdi32 = ctypes.windll.gdi32
# 「12345678 - Broker-Live 3: Demo Account - Hedge - [XAUUSD,M5]」: the login
# and the server (which may hold spaces) of an MT5 main window.
_MT5_TITLE_ACCOUNT = re.compile(r"\b(\d{5,})\s*-\s*([^:\[]*?[^:\[\s])\s*(?=:|\[|\s-\s|$)")


def mt5_title_account(title) -> tuple[str, str] | None:
    found = _MT5_TITLE_ACCOUNT.search(str(title or ""))
    return (found.group(1), found.group(2)) if found else None


# 「持倉: #1111111111 buy 0.01 XAUUSD …」: MT5's window to change a position.
MT5_POSITION_WINDOW = re.compile(r"^(?:持倉|持仓|position)\s*[:：]\s*#?(\d{5,})\b", re.IGNORECASE)


def mt5_title_code(title) -> str:
    """The product code of an MT5 order window (「訂單: XAUUSD+, Gold …」) or
    a chart (「XAUUSD+,M5」)."""
    text = re.sub(r"^\s*(?:Order|訂單|订单)\s*[:：]\s*", "", str(title or ""), flags=re.IGNORECASE)
    return re.split(r"[,，]", text, maxsplit=1)[0].strip()


def mt5_title_is_gold(title) -> bool:
    """Gold by its code (「XAUUSDm,M5」, 「GOLD#」). GOLD is also a mining
    company's share: an order window's 「GOLD, Barrick Gold Corporation」 is
    not, 「GOLD, Gold vs US Dollar」 is."""
    text = str(title or "")
    code = mt5_title_code(text)
    if not gold_code(code):
        return False
    if code.upper().startswith("XAUUSD"):
        return True
    order = re.match(r"^\s*(?:Order|訂單|订单)\s*[:：]", text, re.IGNORECASE)
    says = re.split(r"[,，]", text, maxsplit=1)[1:]
    if not order and (not says or re.fullmatch(r"\s*(?:M\d+|H\d+|D1|W1|MN1?|Daily|Weekly|Monthly)\s*", says[0], re.IGNORECASE)):
        return True                     # a chart: only its code is written
    return bool(says) and (gold_name(says[0]) or says[0].strip().casefold() == "gold")


def windows_scale(handle, default: float = 1.0) -> float:
    """Windows' display scaling where this window is (125 % = 1.25)."""
    try:
        dpi = int(user32.GetDpiForWindow(int(handle)))
    except (AttributeError, OSError, TypeError, ValueError, ctypes.ArgumentError):
        dpi = 0
    return dpi / 96 if dpi > 0 else default


def mouse_keys():
    """pyautogui, for every click and key press - always through here.
    Its own stop, 「the mouse is in a corner of the screen」, is off: it cannot
    tell a mouse that was simply left there (LAB used from the phone,
    2026-12-31; a close before the market break with nobody at the computer)
    from somebody who wants to stop. Esc, right-click and the phone's stop
    are how LAB is stopped (EmergencyController)."""
    import pyautogui
    pyautogui.FAILSAFE = False
    return pyautogui


def screen_photo(left: int, top: int, width: int, height: int):
    """(left, top, picture) of that part of the screen, on any monitor.
    pyautogui only photographs the main one: a platform on another monitor
    was read from the wrong picture (another program's numbers even)."""
    pyautogui = mouse_keys()
    main_width, main_height, x, y, all_width, all_height = (
        user32.GetSystemMetrics(i) for i in (0, 1, 76, 77, 78, 79))
    inside = left >= 0 and top >= 0 and left + width <= main_width and top + height <= main_height
    if inside or (all_width, all_height) == (main_width, main_height):
        left, top = max(0, left), max(0, top)
        return left, top, pyautogui.screenshot(region=(left, top, width, height))
    from PIL import ImageGrab
    left = max(x, min(left, x + all_width - width))
    top = max(y, min(top, y + all_height - height))
    return left, top, ImageGrab.grab(
        bbox=(left, top, left + width, top + height), all_screens=True).convert("RGB")


SW_RESTORE = 9
SW_MAXIMIZE = 3
GA_ROOT = 2
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_POPUP = 0x80000000
LWA_COLORKEY = 0x00000001
# As pointers: a plain -1 / -2 reaches 64-bit Windows as 0xFFFFFFFF, which it
# answers with 「invalid window handle」 (1400) and does nothing. Until
# 2026-12-22 no platform was ever really put on top: cTrader coming up again
# over MT5's order window left an entry with only 場內 (twice).
HWND_TOPMOST = wintypes.HWND(-1)
SW_SHOWNOACTIVATE = 4
WM_PAINT = 0x000F
WM_DESTROY = 0x0002
PS_SOLID = 0
INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
VK_LSHIFT = 0xA0
VK_LMENU = 0xA4
VK_RIGHT = 0x27
HWND_NOTOPMOST = wintypes.HWND(-2)
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
SWP_KEEP_PLACE = 0x0001 | 0x0002 | 0x0010   # no size, no move, no activation
SWP_ASYNCWINDOWPOS = 0x4000   # do not wait for the window's own program
WINDOW_ANSWER_MS = 300        # a program busy longer than this is not waited for

# The platform LAB operates stays above every other window during that one
# operation (2026-12-15): an always-on-top window (the Jarvis card) sat on
# the order box and LAB had to stop without clicking. Given back right after,
# also when the operation fails or is stopped.
_ON_TOP: ContextVar = ContextVar("platforms_on_top", default=None)
# LAB's own operation hint (「按 ESC 或右鍵取消」, the countdowns) stays above
# the platform it puts on top: native handles, set once by the main window.
KEEP_ABOVE_PLATFORM: list = []


def _on_top_file():
    from .config import APP_DIR
    return APP_DIR / "diagnostics" / "platforms-on-top.json"


def _window_pid_of(handle: int) -> int:
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(int(handle), ctypes.byref(pid))
    return int(pid.value)


# Every window LAB put on top and has not yet SEEN given back: handle -> its
# program. Windows now and then says a window was given back and leaves it on
# top, and a busy program does it later: such a window stays listed (also on
# disk), is asked again, and the next operation knows that LAB put it there.
_OURS: dict = {}
_OPERATIONS: list = []        # the running operations' _Held
_OURS_LOCK = threading.RLock()
_GIVING_BACK = {"on": False, "until": 0.0}      # the background thread
GIVE_BACK_SECONDS = 120.0


def _remember_on_top() -> None:
    """On disk while held: LAB closing in the middle of an operation must not
    leave a platform above everything (release_left_on_top at next start)."""
    try:
        import json
        path = _on_top_file()
        ours = [[handle, pid] for handle, pid in _OURS.items()]
        if ours:
            path.write_text(json.dumps(ours), encoding="utf-8")
        else:
            path.unlink(missing_ok=True)
    except Exception:
        pass


def _is_topmost(handle: int) -> bool:
    try:
        return bool(user32.GetWindowLongW(int(handle), GWL_EXSTYLE) & WS_EX_TOPMOST)
    except Exception:
        return False


class _Held(dict):
    """Windows one operation put on top: handle -> its program (0: it was on
    top before LAB, left that way). 「now」: the one being operated."""
    now = 0


def _answers(handle: int) -> bool:
    """Its program is handling messages right now. Placing a window waits for
    that program, so a busy one is asked without waiting instead."""
    try:
        reply = ctypes.c_size_t()
        return bool(user32.SendMessageTimeoutW(
            int(handle), 0, 0, 0, 0x0002, WINDOW_ANSWER_MS, ctypes.byref(reply)))   # SMTO_ABORTIFHUNG
    except Exception:
        return False


def _place(handle: int, where, wait: bool = True) -> bool:
    """True: done now. False: its program does it when it gets to it."""
    now = wait and _answers(handle)
    user32.SetWindowPos(int(handle), where, 0, 0, 0, 0,
                        SWP_KEEP_PLACE if now else SWP_KEEP_PLACE | SWP_ASYNCWINDOWPOS)
    return now


def window_at(x: int, y: int) -> int:
    """The top-level window a click at (x, y) reaches (0: unknown)."""
    try:
        hit = int(user32.WindowFromPoint(wintypes.POINT(int(x), int(y))) or 0)
        return int(user32.GetAncestor(hit, GA_ROOT) or hit) if hit else 0
    except Exception:
        return 0


def hold_on_top(handle, again: bool = False) -> None:
    """Inside platforms_on_top(): the platform window LAB operates goes above
    every other window, and the OTHER platform is given back at that moment:
    two platforms on top at once could still cover each other. again: it is
    the one already, but something came up over it. No activation, size or
    position change. Outside platforms_on_top(): nothing."""
    held = _ON_TOP.get()
    if held is None or not handle:
        return
    handle = int(handle)
    if held.now == handle and not again:
        return
    pid = _window_pid_of(handle)
    if handle not in held:
        with _OURS_LOCK:
            # Already above all by the user's own choice: leave it that way after.
            theirs = _is_topmost(handle) and _OURS.get(handle) != (pid or -1)
            held[handle] = 0 if theirs else (pid or -1)
            if not theirs:
                _OURS[handle] = held[handle]
                _remember_on_top()
    held.now = handle
    for other, owner in held.items():
        if other != handle and owner and owner != pid:
            _place(other, HWND_NOTOPMOST, wait=False)
    for _ in range(10):
        # Windows now and then answers yes and does nothing (measured: while
        # other programs change the order too): seen, then asked again.
        if not _place(handle, HWND_TOPMOST) or _is_topmost(handle):
            break
        time.sleep(0.01)
    for own in KEEP_ABOVE_PLATFORM:
        if user32.IsWindowVisible(own):
            # LAB's own window thread may be busy: never wait for it here.
            _place(own, HWND_TOPMOST, wait=False)


def _unused() -> list:
    """Windows of ours that no running operation is using (it gives its own
    back at its end). Call with _OURS_LOCK."""
    return [handle for handle in _OURS if not any(held.get(handle) for held in _OPERATIONS)]


def _let_go(first: bool = False, again=()) -> set:
    """Ask for every unused window of ours (first) or only for those in again,
    and forget the ones seen given back (or closed). Returns those whose
    program answers and that are on top all the same: again next time. A busy
    program has the request waiting already. Never waits longer than _answers()."""
    with _OURS_LOCK:
        asked = _unused()
        for handle in asked:
            if user32.IsWindow(handle) and (first or handle in again):
                if not first and not _OPERATIONS:
                    # Asked the same way again it often stays; on top once more
                    # and then given back is what Windows follows. Never while
                    # LAB operates: it would come over the other platform.
                    _place(handle, HWND_TOPMOST, wait=False)
                _place(handle, HWND_NOTOPMOST, wait=False)
    answered = {handle for handle in asked if user32.IsWindow(handle) and _answers(handle)}
    refused = {handle for handle in answered if _is_topmost(handle)}
    closed = {handle for handle in asked if not user32.IsWindow(handle)}
    with _OURS_LOCK:
        for handle in ((answered - refused) | closed) & set(_unused()):
            del _OURS[handle]
        _remember_on_top()
    return refused


def _give_back() -> None:
    refused = _let_go(first=True)
    with _OURS_LOCK:
        if not _unused():
            return
        _GIVING_BACK["until"] = time.monotonic() + GIVE_BACK_SECONDS
        if _GIVING_BACK["on"]:
            return
        _GIVING_BACK["on"] = True
    threading.Thread(target=_give_back_later, args=(refused,), name="platforms-give-back", daemon=True).start()


def _give_back_later(refused: set) -> None:
    """Not seen given back at once: looked after here, nothing waits for it.
    Still not after all that: the next operation or the next start does it."""
    gap = 0.03
    while True:
        time.sleep(gap)
        gap = min(gap * 2, 1.0)
        try:
            refused = _let_go(again=refused)
        except Exception:
            pass
        with _OURS_LOCK:
            if not _unused() or time.monotonic() > _GIVING_BACK["until"]:
                _GIVING_BACK["on"] = False
                return


@contextmanager
def platforms_on_top():
    """One LAB operation on the platforms (entry, SL/TP sync, closing): each
    platform window it brings forward stays on top until the operation ends."""
    if _ON_TOP.get() is not None:
        yield
        return
    held = _Held()
    token = _ON_TOP.set(held)
    with _OURS_LOCK:
        _OPERATIONS.append(held)
    try:
        yield
    finally:
        _ON_TOP.reset(token)
        with _OURS_LOCK:
            _OPERATIONS[:] = [other for other in _OPERATIONS if other is not held]
        if any(held.values()):
            _give_back()


BUSY_SECONDS = 15     # operation-busy.json: valid this long after each renewal
BUSY_RENEW = 5        # renewed this often while LAB operates the platforms
_BUSY_LOCK = threading.Lock()
_BUSY = {"count": 0, "what": "", "stop": None}


def _busy_file():
    from .config import APP_DIR
    return APP_DIR / "operation-busy.json"


def _write_busy() -> None:
    try:
        import json
        import os
        path = _busy_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(json.dumps({"until": round(time.time() + BUSY_SECONDS, 1), "by": "LAB",
                                    "what": _BUSY["what"], "pid": os.getpid()},
                                   ensure_ascii=False), encoding="utf-8")
        os.replace(temp, path)
    except Exception:
        pass


@contextmanager
def operation_busy(what: str = ""):
    """While LAB operates the platforms (entry with its countdown, SL/TP
    sync, closing): operation-busy.json in LAB's own folder says so, so other
    programs on this computer - the Jarvis card (使用者 2026-12-16) - keep
    out of the boxes LAB clicks. Renewed every BUSY_RENEW s with 「until」
    BUSY_SECONDS ahead; removed when the last operation ends. LAB closing
    mid-way leaves a file that expires by itself."""
    with _BUSY_LOCK:
        _BUSY["count"] += 1
        first = _BUSY["count"] == 1
        if first:
            _BUSY["what"] = str(what or "")
            stop = _BUSY["stop"] = threading.Event()
            _write_busy()

            def renew() -> None:
                while not stop.wait(BUSY_RENEW):
                    with _BUSY_LOCK:
                        if stop.is_set():
                            return
                        _write_busy()

            threading.Thread(target=renew, name="operation-busy", daemon=True).start()
    try:
        yield
    finally:
        with _BUSY_LOCK:
            _BUSY["count"] -= 1
            if _BUSY["count"] <= 0:
                _BUSY["count"] = 0
                if _BUSY["stop"] is not None:
                    _BUSY["stop"].set()
                    _BUSY["stop"] = None
                try:
                    _busy_file().unlink(missing_ok=True)
                except Exception:
                    pass


def operating() -> bool:
    """LAB is operating a platform right now (operation_busy)."""
    return _BUSY["count"] > 0


def release_left_on_top() -> None:
    """At start-up: give back what an operation cut short by LAB closing left
    on top. Only windows LAB put there (same window, same program)."""
    try:
        import json
        path = _on_top_file()
        if not path.exists():
            return
        left = json.loads(path.read_text(encoding="utf-8"))
        with _OURS_LOCK:
            _OURS.update({int(handle): int(pid) for handle, pid in left
                          if user32.IsWindow(int(handle)) and _is_topmost(int(handle))
                          and _window_pid_of(int(handle)) == int(pid)})
            _remember_on_top()
        if _OURS:
            _give_back()
    except Exception:
        pass


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hdc", wintypes.HDC),
        ("fErase", wintypes.BOOL),
        ("rcPaint", wintypes.RECT),
        ("fRestore", wintypes.BOOL),
        ("fIncUpdate", wintypes.BOOL),
        ("rgbReserved", ctypes.c_byte * 32),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", wintypes.WPARAM),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", wintypes.WPARAM),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class INPUTUNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("data",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("data", INPUTUNION),
    ]


WPARAM_T = ctypes.c_size_t
LPARAM_T = ctypes.c_ssize_t
LRESULT_T = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(
    LRESULT_T,
    wintypes.HWND,
    wintypes.UINT,
    WPARAM_T,
    LPARAM_T,
)
user32.DefWindowProcW.argtypes = [
    wintypes.HWND,
    wintypes.UINT,
    WPARAM_T,
    LPARAM_T,
]
user32.DefWindowProcW.restype = LRESULT_T


class WNDCLASS(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class AutomationError(RuntimeError):
    pass


class CalibrationMismatchError(AutomationError):
    """Stored screen coordinates are not valid for the current window."""


class EmergencyStopped(AutomationError):
    pass


# Said wherever a chart is missing: who never used MT5 does not know the list.
MT5_OPEN_CHART = ("在 MT5 按 Ctrl+M 叫出「市場報價」（商品清單），用滑鼠把商品拖到中間的圖表區放開就會打開；"
                  "清單裡找不到，就在清單上按右鍵選「顯示全部」（Show All）。")


def _part_missing(exc: Exception) -> str:
    """The package brings every part itself: one is gone, or Windows N has no
    media parts (cv2 needs them). It said 「請先執行 install.bat」, which the
    package does not have."""
    return (f"小幫手的檔案不完整，缺少「{getattr(exc, 'name', None) or exc}」。"
            "請重新下載完整包、解壓縮後再開，設定和校準都會留著。"
            "Windows 是 N 版的話，先到「設定 → 系統 → 選用功能」加裝「媒體功能套件」，再重新開機。")


def _extract_decimal_candidates(texts: list[str]) -> list[Decimal]:
    ranked: list[tuple[int, Decimal]] = []
    for text in texts:
        normalized = (
            str(text)
            .replace(" ", "")
            .replace(",", "")
            .replace("O", "0")
            .replace("o", "0")
        )
        for match in re.finditer(
            r"(?<!\d)(\d{1,7}\.\d{1,6})(?!\d)", normalized
        ):
            token = match.group(1)
            try:
                value = Decimal(token)
            except InvalidOperation:
                continue
            digit_count = sum(char.isdigit() for char in token)
            ranked.append((digit_count, value))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [value for _, value in ranked]


def _nearest_ocr_number(
    candidates: list[tuple[Decimal, float, float]],
    target_x: float,
    target_y: float,
    expected: Decimal,
    *,
    max_distance: float = 55.0,
) -> Decimal:
    """Choose the numeric OCR box nearest a calibrated screen point."""
    ranked = [
        (
            abs(center_x - target_x) + abs(center_y - target_y),
            abs(value - expected),
            value,
        )
        for value, center_x, center_y in candidates
    ]
    ranked = [item for item in ranked if item[0] <= max_distance]
    if not ranked:
        raise AutomationError(
            "手數校準位置附近找不到可辨識的數字；"
            "不會把旁邊的損益或價格當成手數。"
        )
    return min(ranked, key=lambda item: (item[0], item[1]))[2]


def _alt_shift_right_events() -> list[tuple[int, int]]:
    return [
        (VK_LMENU, 0),
        (VK_LSHIFT, 0),
        (VK_RIGHT, KEYEVENTF_EXTENDEDKEY),
        (VK_RIGHT, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP),
        (VK_LSHIFT, KEYEVENTF_KEYUP),
        (VK_LMENU, KEYEVENTF_KEYUP),
    ]


@dataclass(frozen=True)
class WindowInfo:
    handle: int
    title: str
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top


def same_symbol_code(text, code) -> bool:
    """A product menu row (or its picture read as text) names this code:
    case, spaces and a trailing broker mark ignored; O/I read as 0/1."""
    def plain(value):
        value = re.sub(r"\s+", "", str(value or "")).upper().rstrip(".+-_")
        return value.translate(str.maketrans("OI", "01"))
    return bool(code) and plain(text) == plain(code)


class EmergencyController:
    def __init__(self, callback: Callable[[], None]):
        self.event = threading.Event()
        self.callback = callback
        # 開始進場 (the first order click) until the operation ends: Esc,
        # right-click and the phone's stop no longer stop it half way.
        self.committed = False
        self.on_commit: list = []
        self._commit_lock = threading.Lock()
        self._running = True
        self._thread = threading.Thread(target=self._poll_escape, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        with self._commit_lock:
            if self.committed:
                return
            first = not self.event.is_set()
            self.event.set()
        if first:
            self.callback()

    def commit(self) -> None:
        """Right before an order click: a stop pressed before this still
        stops (nothing sent); from here on the entry is always finished."""
        with self._commit_lock:
            if self.event.is_set():
                raise EmergencyStopped("緊急停止目前生效中。")
            first, self.committed = not self.committed, True
        if first:
            for callback in list(self.on_commit):
                try:
                    callback()
                except Exception:
                    pass        # display / input filter only: never in the order's way

    def release(self) -> None:
        """The operation is over (done or failed): stopping works again."""
        with self._commit_lock:
            self.committed = False

    def reset(self) -> None:
        self.event.clear()

    def guard(self) -> None:
        if self.event.is_set():
            raise EmergencyStopped("緊急停止目前生效中。")

    def close(self) -> None:
        self._running = False

    def _poll_escape(self) -> None:
        was_down = False
        while self._running:
            down = bool(user32.GetAsyncKeyState(0x1B) & 0x8000)
            if down and not was_down:
                self.stop()
            was_down = down
            time.sleep(0.025)


_DISPLAY_ACCOUNT_CACHE: dict[int, tuple[float, str]] = {}
# How long an account label seen on a cTrader window may PICK that window
# among several (the account is then read fresh on that window before
# anything is typed or clicked). A window that switched account since shows
# the new one on that fresh read, which is also remembered here.
ACCOUNT_HINT_SECONDS = 600.0
# 改 SL／TP 視窗: how often a price that did not land is typed again before
# giving up. Nothing is sent until it reads back right.
MODIFY_RETYPES = 2


def note_display_account(handle, value) -> None:
    """Remember the account label just read on this window (any read)."""
    try:
        if value and re.fullmatch(r"\d{5,}", str(value)):
            _DISPLAY_ACCOUNT_CACHE[int(handle)] = (time.monotonic(), str(value))
    except (TypeError, ValueError):
        pass


def _hinted_window(matches, account):
    """The one window last seen showing `account` while every other window
    was last seen showing another account (all within ACCOUNT_HINT_SECONDS);
    None when any window is unknown or more than one showed it."""
    now = time.monotonic()
    def last(window):
        entry = _DISPLAY_ACCOUNT_CACHE.get(int(window.handle))
        return entry[1] if entry and 0 <= now - entry[0] <= ACCOUNT_HINT_SECONDS else None
    seen = [(window, last(window)) for window in matches]
    hits = [window for window, value in seen if value == account]
    if len(hits) != 1 or any(value is None for _, value in seen):
        return None
    return hits[0]


def recent_display_account(handle, max_age: float = 60.0):
    """The account label read on this window lately, None when unknown / old."""
    try:
        at, value = _DISPLAY_ACCOUNT_CACHE[int(handle)]
    except (KeyError, TypeError, ValueError):
        return None
    return value if 0 <= time.monotonic() - at <= max_age else None


def _display_ctrader_account(window, full_read) -> str:
    """Account label for read-only display/calibration lookups.

    Native FindFirst (~0.1 s) and a 30 s per-window memo, so showing or
    capturing a cTrader field no longer pauses ~1.5 s each time. Trading
    paths keep the strict full read (read_ctrader_account)."""
    now = time.monotonic()
    cached = _DISPLAY_ACCOUNT_CACHE.get(int(window.handle))
    if cached and now - cached[0] < 30:
        return cached[1]
    try:
        from pywinauto.uia_defines import IUIA
        uia = IUIA()
        root = uia.iuia.ElementFromHandle(window.handle)
        condition = uia.iuia.CreatePropertyCondition(uia.UIA_dll.UIA_AutomationIdPropertyId, ACCOUNT_ID)
        element = root.FindFirst(uia.tree_scope["descendants"], condition)
        value = str(element.CurrentName or "").strip() if element else ""
    except Exception:
        value = ""
    if not re.fullmatch(r"\d{5,}", value):
        return full_read(window)  # strict fallback; not memoised
    _DISPLAY_ACCOUNT_CACHE[int(window.handle)] = (now, value)
    return value


def _native_names_by_automation_id(handle: int, automation_id: str) -> list[str]:
    """Names of every element under a window with this AutomationId."""
    from pywinauto.uia_defines import IUIA
    uia = IUIA()
    root = uia.iuia.ElementFromHandle(handle)
    condition = uia.iuia.CreatePropertyCondition(uia.UIA_dll.UIA_AutomationIdPropertyId, automation_id)
    found = root.FindAll(uia.tree_scope["descendants"], condition)
    return [str(found.GetElement(i).CurrentName or "").strip() for i in range(found.Length)]


def _join_thousand_groups(result) -> list[str]:
    """MT5 writes prices with a space between thousands (「1 646.42」) and
    OCR can return that as two pieces, 「1」 and 「646.42」. Join a 1-3 digit
    piece with the 「ddd.dd」 piece right after it on the same line.
    Returns only the joined numbers (tried first); nothing is guessed."""
    pieces = []
    for item in result or []:
        try:
            box, text = item[0], str(item[1]).strip()
            xs = [float(point[0]) for point in box]
            ys = [float(point[1]) for point in box]
            pieces.append((min(xs), max(xs), (min(ys) + max(ys)) / 2, max(ys) - min(ys), text))
        except (TypeError, ValueError, IndexError):
            continue
    pieces.sort()
    joined = []
    for (l1, r1, y1, h1, t1), (l2, _r2, y2, h2, t2) in zip(pieces, pieces[1:]):
        same_line = abs(y1 - y2) <= max(h1, h2) / 2
        # OCR boxes of the two pieces may overlap a little (seen: 35 px).
        close = l2 > l1 and l2 - r1 <= max(h1, h2) * 1.5
        if (same_line and close and re.fullmatch(r"\d{1,3}", t1)
                and re.fullmatch(r"\d{3}(?:[.,]\d+)?", t2)):
            joined.append(t1 + t2)
    return joined


def _shrunk_spinner(boxes, x, y, point, *, taken=None):
    """The cTrader number box a calibrated point belongs to when the box is
    now too narrow to reach it, as {rect: control} (none or one).

    Since 5.12.11 the Take profit boxes are only as wide as their number:
    「76」 ends at +21 px, the spot calibrated on a longer number was at +31
    (2026-12-30: every fill stopped with 「找到 0 個」). They start at the
    same place whatever they show, so that is what has to agree. A spot
    picked by hand is wherever the mouse was: the nearest box to its left
    within the spinner itself, only when the boxes that are other fields are
    known (taken) - never one of those."""
    scanned = point.get("bounds_source") == "auto_scan" and point.get("bounds_width")
    if not scanned and taken is None:
        return {}
    row = {}
    for ctrl, rect in boxes:
        left, top, right, bottom = rect
        if any(left < c and a < right and top < d and b < bottom for a, b, c, d in taken or ()):
            continue
        if (right+4 < x and top-4 <= y <= bottom+4 and
                str(getattr(ctrl.element_info, "automation_id", "")) == SPINNER_ID):
            row.setdefault(rect, ctrl)
    if not row:
        return {}
    rect = max(row, key=lambda box: box[2])
    if x-rect[2] > 5*(rect[3]-rect[1]):
        return {}
    if scanned and abs(rect[0]-(x-point["bounds_width"]/2)) > 6:
        return {}
    return {rect: row[rect]}


class WindowController:
    _ocr_engine = None
    _ocr_lock = threading.Lock()

    def __init__(self, emergency: EmergencyController):
        self.emergency = emergency
        self._broker_session = ContextVar("broker_window_session", default=None)
        # (window, x, y) of a calibrated box -> where that box really is, when
        # it was read too narrow to reach the spot (see _shrunk_spinner).
        self._shrunk_boxes: dict[tuple[int, int, int], tuple[int, int]] = {}

    @contextmanager
    def broker_window_session(self):
        """Pin HWND/PID only for one operation; never cache account/field values."""
        if self._broker_session.get() is not None:
            yield
            return
        token = self._broker_session.set({})
        try:
            yield
        finally:
            self._broker_session.reset(token)

    @staticmethod
    def _window_pid(handle: int) -> int:
        from .ui_inspector import process_id_for_window
        return process_id_for_window(handle)

    def bound_broker_identity(self, window: WindowInfo):
        session = self._broker_session.get()
        return next((identity for identity in (session or {}).values()
                     if identity[0] == window.handle), None)

    def read_ctrader_account(self, window: WindowInfo) -> str:
        """Read the exact native account label without focusing any candidate."""
        self.emergency.guard()
        try:
            return self._inspect_ctrader_account(window)
        except Exception:
            self.emergency.guard()
            raise

    @staticmethod
    def _inspect_ctrader_account(window: WindowInfo) -> str:
        """Native text inspection only, including while actions are stopped."""
        from pywinauto import Desktop
        try:
            # UIA's native FindAll by AutomationId: ~0.1 s instead of ~1.5 s
            # for walking cTrader's whole WPF tree in Python (that walk made
            # every cTrader preview/capture pause before anything appeared).
            values = _native_names_by_automation_id(window.handle, ACCOUNT_ID)
        except Exception:
            values = None
        if values is None:
            try:
                nodes = fresh_controls(Desktop(backend="uia").window(handle=window.handle),
                                       ("Text",), text_ids=(ACCOUNT_ID,), text_names=())
            except Exception as exc:
                raise AutomationError("平台帳號讀取失敗，請展開平台視窗後再試。") from exc
            values = [str(node.window_text()).strip() for node in nodes
                      if str(node.element_info.automation_id) == ACCOUNT_ID]
        if len(values) != 1 or not re.fullmatch(r"\d{5,}", values[0]):
            raise AutomationError("平台帳號無法唯一辨識，請展開平台視窗後再試。")
        return values[0]

    def list_windows(self) -> list[WindowInfo]:
        windows: list[WindowInfo] = []
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def callback(handle: int, _: int) -> bool:
            if not user32.IsWindowVisible(handle):
                return True
            length = user32.GetWindowTextLengthW(handle)
            if not length:
                return True
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(handle, buffer, length + 1)
            rect = wintypes.RECT()
            if user32.GetWindowRect(handle, ctypes.byref(rect)):
                windows.append(
                    WindowInfo(
                        handle,
                        buffer.value,
                        rect.left,
                        rect.top,
                        rect.right,
                        rect.bottom,
                    )
                )
            return True

        user32.EnumWindows(callback_type(callback), 0)
        return windows

    def find_calibrated_main(
        self, title_pattern: str, point: dict, platform: str = "cTrader", *,
        expected_account: str = "", known_account=None,
    ) -> WindowInfo:
        """Identify one native broker MAIN HWND, never a same-title dialog.

        Shared by fill, independent SL/TP sync and Demo submit/reconciliation.
        Window identity and saved click-coordinate validity are separate.
        Multiple cTrader mains use read-only native account labels to select
        the bound account; order and position state is never changed here.
        """
        self.emergency.guard()
        width = int(point.get("window_width", 0))
        height = int(point.get("window_height", 0))
        if width <= 0 or height <= 0:
            raise CalibrationMismatchError(
                f"{platform} 缺少主視窗校準尺寸，禁止操作未知視窗。"
            )
        window = self.find_broker_main(title_pattern, platform=platform,
                                       expected_account=expected_account,
                                       known_account=known_account)
        if user32.IsIconic(window.handle):
            self.emergency.guard()
            user32.ShowWindow(window.handle, SW_RESTORE)
            deadline = time.monotonic() + 0.5
            while user32.IsIconic(window.handle):
                self.emergency.guard()
                if time.monotonic() >= deadline:
                    raise AutomationError("平台視窗尚未還原，請展開後再試。")
                time.sleep(0.015)
            window = self._refresh(window.handle)
        main_title = self._broker_main_title(platform, title_pattern)
        return self._maximize_and_recheck_main(
            window, title_pattern, main_title, width, height, platform
        )

    def _is_broker_main(self, window: WindowInfo, main_title: str) -> bool:
        """A title with a broker's name in front of cTrader (「IC Markets
        cTrader 5.12」) counts only on a window of cTrader itself: a web page
        「New cTrader 5.12 - YouTube」 made the real one ambiguous."""
        title = str(window.title or "")
        if not re.match(main_title, title, re.IGNORECASE):
            return False
        if main_title != CTRADER_MAIN_TITLE:
            return True
        program = self.window_program(window.handle)
        if re.match(_PLAIN_CTRADER_TITLE, title, re.IGNORECASE):
            return program not in ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe",
                                   "vivaldi.exe", "arc.exe", "iexplore.exe")
        return ("ctrader" in program
                and not re.search(r"\b(?:what|new|about|update|release|install|setup)", title, re.IGNORECASE))

    @staticmethod
    def _broker_main_title(platform: str, title_pattern: str) -> str:
        # Legacy GooeyTrade settings are migrated into the current cTrader
        # profile, so callers can pass platform="cTrader" while the saved
        # title binding still identifies a GooeyTrade main window.
        is_gooey_title = (
            str(platform).strip().casefold() == "gooeytrade"
            or "gooeytrade" in str(title_pattern).casefold()
        )
        if is_gooey_title:
            return GOOEY_MAIN_TITLE
        elif "MT5" in platform.upper():
            # MT5's terminal caption starts with the account number; its
            # order/modify dialogs do not. Keep those modal windows out even
            # when a user's saved title rule is broad.
            return r"^\s*\d+\s*[-–]"
        else:
            return CTRADER_MAIN_TITLE

    def find_broker_main(self, title_pattern: str, *, platform: str,
                         expected_account: str = "", known_account=None) -> WindowInfo:
        self.emergency.guard()
        return self._resolve_broker_main(title_pattern, platform=platform,
                                         expected_account=expected_account, inspection=False,
                                         known_account=known_account)

    def find_broker_main_for_display(self, title_pattern: str, *, platform: str,
                                     expected_account: str = "") -> WindowInfo:
        """Locate saved markers without focusing, clicking, or resetting stop."""
        return self._resolve_broker_main(title_pattern, platform=platform,
                                         expected_account=expected_account, inspection=True)

    def _resolve_broker_main(self, title_pattern: str, *, platform: str,
                             expected_account: str, inspection: bool,
                             known_account=None) -> WindowInfo:
        guard = (lambda: None) if inspection else self.emergency.guard
        account_reader = (
            (lambda window: _display_ctrader_account(window, self._inspect_ctrader_account))
            if inspection else self.read_ctrader_account)
        candidates = self.find_all(title_pattern)
        main_title = self._broker_main_title(platform, title_pattern)
        matches = [
            window for window in candidates
            if self._is_broker_main(window, main_title)
        ]
        account = str(expected_account or "").strip()
        key = (platform, title_pattern, account)
        session = None if inspection else self._broker_session.get()
        bound = session.get(key) if session is not None else None
        if bound is not None:
            selected = next((win for win in matches if win.handle == bound[0]), None)
            if selected is None or self._window_pid(selected.handle) != bound[1]:
                raise AutomationError("操作中的平台視窗已關閉或程序改變，已停止。請重新操作。")
            return selected
        if account and "MT5" in platform.upper():
            matches = [win for win in matches
                       if re.match(r"^\s*" + re.escape(account) + r"\s*[-–]", win.title)]
        elif account and (inspection or len(matches) > 1):
            # known_account (the fill's first check only): accounts seen on
            # these windows lately pick the bound one without re-reading each
            # window in the background (3-8 s each); the fill checks the
            # account again, fresh and in front, before typing. Not every
            # window known, or not exactly one match: read them all as before.
            seen = ({win.handle: known_account(win.handle) for win in matches}
                    if known_account is not None and not inspection else {})
            picked = [win for win in matches if seen.get(win.handle) == account]
            # Several cTrader windows: the one seen with this account lately
            # is read first (one fresh read instead of one per window, each
            # 1-3 s on a background cTrader holding a position).
            hinted = None if inspection or (seen and all(seen.values()) and len(picked) == 1) \
                else _hinted_window(matches, account)
            hint_ok = False
            if hinted is not None:
                guard()
                try:
                    observed = account_reader(hinted)
                except Exception:
                    observed = None
                note_display_account(hinted.handle, observed)
                hint_ok = observed == account
            if seen and all(seen.values()) and len(picked) == 1:
                matches = picked
            elif hint_ok:
                matches = [hinted]
            else:
                selected = []
                for candidate in matches:
                    guard()
                    try:
                        observed = account_reader(candidate)
                    except Exception as exc:
                        guard()
                        raise AutomationError(
                            f"有一個 {platform} 的帳號讀取不到：可能還沒登入，或視窗縮得太小。"
                            f"請把它登入、放大（用不到的 {platform} 關掉也可以），再試一次。") from exc
                    if not inspection:
                        note_display_account(candidate.handle, observed)
                    if observed == account:
                        selected.append(candidate)
                matches = selected
        if len(matches) != 1:
            if account:
                raise AutomationError(
                    f"{platform} 綁定帳號對應 {len(matches)} 個主視窗。"
                    "請確認帳號已登入，並關閉同帳號的重複視窗後再試。"
                )
            raise AutomationError(
                f"{platform} 視窗標題符合 {len(candidates)} 個，"
                f"但可辨識的主交易視窗有 {len(matches)} 個。"
                "請確認真正主視窗可見並重新綁定；不操作。"
            )
        chosen = matches[0]
        if not inspection:
            from .platform_launch import as_admin_text, opened_as_admin
            if opened_as_admin(self._window_pid(chosen.handle)):
                raise AutomationError(as_admin_text(platform))
        if session is not None:
            pid = self._window_pid(chosen.handle)
            if not pid:
                raise AutomationError("無法確認平台視窗程序，已停止。")
            session[key] = (chosen.handle, pid)
        from .fast_cores import platform_window
        platform_window(chosen.handle)
        return chosen

    def _maximize_and_recheck_main(
        self,
        window: WindowInfo,
        title_pattern: str,
        main_title: str,
        calibrated_width: int,
        calibrated_height: int,
        platform: str,
    ) -> WindowInfo:
        """Maximize a uniquely identified undersized main window, then recheck.

        Never changes a window when identity is ambiguous. Existing calibrated
        click coordinates remain usable only if the maximized client frame
        returns to the exact saved dimensions; otherwise the caller fails closed.
        """
        def matches_calibration(candidate: WindowInfo) -> bool:
            return (
                abs(candidate.width - calibrated_width) <= 2
                and abs(candidate.height - calibrated_height) <= 2
            )

        if matches_calibration(window):
            return window

        # Auto-maximize only when the unique main window is smaller than the
        # saved full-screen calibration. A larger/different-resolution window
        # cannot be repaired safely by maximizing it again.
        needs_maximize = (
            window.width < calibrated_width - 2
            or window.height < calibrated_height - 2
        )
        if not needs_maximize or self._is_maximized(window.handle):
            self._raise_size_mismatch(window, {
                "window_width": calibrated_width,
                "window_height": calibrated_height,
            })

        self.emergency.guard()
        self._maximize_window(window.handle)
        deadline = time.monotonic() + 1.5
        latest = window
        while time.monotonic() < deadline:
            self.emergency.guard()
            try:
                candidates = self.find_all(title_pattern)
            except AutomationError:
                candidates = []
            fresh = [
                candidate for candidate in candidates
                if self._is_broker_main(candidate, main_title)
            ]
            selected = next((candidate for candidate in fresh
                             if candidate.handle == window.handle), None)
            if selected is not None:
                latest = selected
                if matches_calibration(latest):
                    return latest
            else:
                raise AutomationError(f"{platform} 最大化後目標視窗已關閉，已停止操作。")
            time.sleep(0.025)

        self._raise_size_mismatch(latest, {
            "window_width": calibrated_width,
            "window_height": calibrated_height,
        })

    @staticmethod
    def is_minimized(handle: int) -> bool:
        return bool(user32.IsIconic(handle))

    def show_for_reading(self, window: WindowInfo) -> WindowInfo:
        """Un-minimize a platform window for a read-only look, WITHOUT
        taking the foreground; no key or click. Undo with minimize_quietly."""
        note_window_touch(f"還原縮小的平台視窗來唯讀（{window.handle}）")
        user32.ShowWindow(window.handle, SW_SHOWNOACTIVATE)
        # Restored windows land on top of the others, which looks like
        # cTrader jumped to the front: put it under every window at once
        # (its lists are still readable there). No activation.
        self.send_to_back(window.handle)
        deadline = time.monotonic() + 1.0
        while user32.IsIconic(window.handle):
            if time.monotonic() >= deadline:
                raise AutomationError("cTrader 縮小中，還原視窗沒有成功，無法讀取持倉。")
            time.sleep(0.015)
        time.sleep(0.4)  # let the restored list draw before it is read
        return self._refresh(window.handle)

    @staticmethod
    def send_to_back(handle: int) -> None:
        # HWND_BOTTOM; SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
        user32.SetWindowPos(handle, 1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)

    @staticmethod
    def minimize_quietly(handle: int) -> None:
        user32.ShowWindow(handle, 7)  # SW_SHOWMINNOACTIVE: back as it was

    @staticmethod
    def _is_maximized(handle: int) -> bool:
        return bool(user32.IsZoomed(handle))

    @staticmethod
    def _maximize_window(handle: int) -> None:
        user32.ShowWindow(handle, SW_MAXIMIZE)

    def find(self, title_pattern: str) -> WindowInfo:
        if not title_pattern.strip():
            raise AutomationError("視窗標題規則不可空白。")
        try:
            pattern = re.compile(title_pattern, re.IGNORECASE)
        except re.error as exc:
            raise AutomationError(f"視窗標題規則無效：{exc}") from exc
        matches = [window for window in self.list_windows() if pattern.search(window.title)]
        if not matches:
            raise AutomationError(f"找不到符合規則的可見視窗：{title_pattern}")
        return matches[0]

    def find_all(self, title_pattern: str) -> list[WindowInfo]:
        if not title_pattern.strip():
            raise AutomationError("Window title pattern is empty.")
        try:
            pattern = re.compile(title_pattern, re.IGNORECASE)
        except re.error as exc:
            raise AutomationError(f"Invalid window title pattern: {exc}") from exc
        matches = [
            window for window in self.list_windows() if pattern.search(window.title)
        ]
        if not matches:
            raise AutomationError(f"No visible window matched: {title_pattern}")
        return matches

    def try_find(self, title_pattern: str) -> WindowInfo | None:
        try:
            return self.find(title_pattern)
        except AutomationError:
            return None

    def active_window(self) -> WindowInfo:
        handle = user32.GetForegroundWindow()
        for window in self.list_windows():
            if window.handle == handle:
                return window
        raise AutomationError("無法辨識目前作用中的視窗。")

    def foreground_top_level_window(self) -> WindowInfo:
        """Visible foreground owner window, independent of mouse location.

        Used for explicit window binding only. Do not silently choose the
        first Z-order window when the foreground is unrecognised.
        """
        handle = user32.GetForegroundWindow()
        if not handle:
            raise AutomationError("目前沒有可辨識的前景視窗，請切換到交易平台再試。")
        root_handle = user32.GetAncestor(handle, GA_ROOT) or handle
        for window in self.list_windows():
            if window.handle == root_handle:
                return window
        raise AutomationError("無法辨識最前景視窗，請將交易平台切到最上層再試。")

    def window_at_cursor(self) -> WindowInfo:
        point = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(point))
        handle = user32.WindowFromPoint(point)
        root_handle = user32.GetAncestor(handle, GA_ROOT)
        for window in self.list_windows():
            if window.handle == root_handle:
                return window
        raise AutomationError("無法辨識滑鼠游標下方的視窗。")

    def focus(self, window: WindowInfo) -> WindowInfo:
        focused = self._focus_now(window)
        hold_on_top(focused.handle)   # only during an operation: platforms_on_top()
        return focused

    def _focus_now(self, window: WindowInfo) -> WindowInfo:
        self.emergency.guard()
        minimized=bool(user32.IsIconic(window.handle))
        # Most fill/verify operations target one already-active window.
        # Keep the exact refresh and calibration-size checks, but do not
        # wait 200ms after every field if the correct HWND is foreground.
        if not minimized and user32.GetForegroundWindow()==window.handle:
            return self._refresh(window.handle)
        if minimized:
            user32.ShowWindow(window.handle, SW_RESTORE)
        for attempt in range(2):
            with timed_phase('平台焦點重試' if attempt else '平台焦點切換'):
                self.emergency.guard()
                if attempt:
                    self._refresh(window.handle)  # Stop if the target disappeared.
                    # Windows refuses the switch while another program has the
                    # user's last input (e.g. started from the phone): share
                    # that program's input state for this one call, like
                    # bring_back. No key or click is simulated.
                    self._foreground_with_attached_input(window.handle)
                else:
                    user32.SetForegroundWindow(window.handle)
                # No fixed wait after success. A delayed/denied switch gets
                # one bounded retry, without clicking or simulating any key.
                deadline=time.monotonic()+0.22
                while user32.GetForegroundWindow()!=window.handle:
                    self.emergency.guard()
                    if time.monotonic()>=deadline:
                        break
                    time.sleep(0.015)
                else:
                    return self._refresh(window.handle)
        # Tell a locked / sleeping screen apart from an ordinary refusal.
        if not self._interactive_desktop():
            raise AutomationError("電腦目前是鎖定或休眠畫面，無法把平台切到前景，已停止。")
        front = int(user32.GetForegroundWindow() or 0)
        front = self.window_program(front) if front else ""
        if self._front_through_own_window(window.handle):
            note_window_touch(f"「{front}」在最前面不讓切換，借小幫手的小視窗切過去了（{window.handle}）")
            return self._refresh(window.handle)
        note_window_touch(f"「{front}」在最前面不讓切換，平台切不過去（{window.handle}）")
        raise AutomationError(
            "平台視窗重試後仍無法取得焦點，已停止。請先將平台切到前景再試。"
        )

    def _front_through_own_window(self, handle: int) -> bool:
        """The last way to the front. With a program run as administrator in
        front (also one without a window to see, like the PC maker's own
        helpers) Windows refuses both ways above, and 休市平倉 tried 29 times
        in vain (2026-12-29). A window that is being un-minimized still gets
        the front: LAB does that with a tiny one of its own, outside the
        screen, and may then pass the front on. The platform is only asked to
        come forward, as before. No key, no click."""
        front = int(user32.GetForegroundWindow() or 0)
        if front and _window_pid_of(front) == _window_pid_of(handle):
            return False        # its own order or confirm box is open

        def in_front(wanted, seconds) -> bool:
            deadline = time.monotonic() + seconds
            while int(user32.GetForegroundWindow() or 0) != wanted:
                self.emergency.guard()
                if time.monotonic() >= deadline:
                    return False
                time.sleep(0.015)
            return True

        with timed_phase('平台借小幫手切換'):
            self.emergency.guard()
            own = int(user32.CreateWindowExW(
                WS_EX_TOOLWINDOW, "Static", None, WS_POPUP | 0x10000000,    # WS_VISIBLE
                -32000, -32000, 1, 1, None, None, None, None) or 0)
            if not own:
                return False
            try:
                user32.ShowWindow(own, 7)       # SW_SHOWMINNOACTIVE
                user32.ShowWindow(own, SW_RESTORE)
                user32.SetForegroundWindow(own)
                if not in_front(own, 0.22):
                    return False
                user32.SetForegroundWindow(handle)
                return in_front(handle, 0.5)
            finally:
                user32.DestroyWindow(own)

    @staticmethod
    def _foreground_with_attached_input(handle) -> None:
        front = user32.GetForegroundWindow()
        me = ctypes.windll.kernel32.GetCurrentThreadId()
        other = int(user32.GetWindowThreadProcessId(front, None) or 0) if front else 0
        attached = bool(other and other != me and user32.AttachThreadInput(me, other, True))
        try:
            user32.BringWindowToTop(handle)
            user32.SetForegroundWindow(handle)
        finally:
            if attached:
                user32.AttachThreadInput(me, other, False)

    @staticmethod
    def _interactive_desktop() -> bool:
        try:
            handle = user32.OpenInputDesktop(0, False, 0x100)
        except Exception:
            return True
        if not handle:
            return False
        user32.CloseDesktop(handle)
        return True

    def cursor_position(self) -> tuple[int, int]:
        point = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(point))
        return point.x, point.y

    def relative_point(self, window: WindowInfo, x: int, y: int) -> dict[str, float]:
        if window.width <= 0 or window.height <= 0:
            raise AutomationError("目標視窗的尺寸無效。")
        return {
            "x": round((x - window.left) / window.width, 6),
            "y": round((y - window.top) / window.height, 6),
            "x_px": x - window.left,
            "y_px": y - window.top,
            "window_width": window.width,
            "window_height": window.height,
        }

    def screen_point(self, window: WindowInfo, point: dict[str, float]) -> tuple[int, int]:
        calibrated_width = int(point.get("window_width", 0))
        calibrated_height = int(point.get("window_height", 0))
        same_size = (
            calibrated_width > 0
            and calibrated_height > 0
            and abs(window.width - calibrated_width) <= 2
            and abs(window.height - calibrated_height) <= 2
            and "x_px" in point
            and "y_px" in point
        )
        if same_size:
            x = window.left + int(point["x_px"])
            y = window.top + int(point["y_px"])
        else:
            self._raise_size_mismatch(window, point)
        return x, y

    def screen_point_for_display(
        self, window: WindowInfo, point: dict[str, float]
    ) -> tuple[int, int]:
        try:
            return self.screen_point(window, point)
        except AutomationError:
            if "x" not in point or "y" not in point:
                raise
            x = window.left + round(float(point["x"]) * window.width)
            y = window.top + round(float(point["y"]) * window.height)
            return x, y

    def read_fill_snapshot(
        self,
        window: WindowInfo,
        points: dict[str, dict[str, float]],
        *,
        ctrader: bool = False,
        _controls=None,
    ) -> dict[str, object]:
        """One FRESH UIA inventory to verify every input on the same window.

        Safe speed optimization: enumerate controls ONCE per verification
        round, not once per field / direction / checkbox. Values and toggle
        states are always fetched fresh. Never click, submit, type or reuse
        a previous round's values.
        """
        self.emergency.guard()
        from pywinauto import Desktop
        focused = self.focus(window)
        target_points = {
            name: points[name]
            for name in ("lot_input", "sl_input", "tp_input")
        }
        if ctrader:
            target_points.update({
                name: points[name] for name in (
                    "buy_button","sell_button","sl_checkbox","tp_checkbox"
                )
            })
        coords={}
        for key,point in target_points.items():
            self.emergency.guard()
            self._validate_calibrated_window(focused,point)
            coords[key]=self.screen_point(focused,point)
        def query():
            root=Desktop(backend="uia").window(handle=focused.handle)
            if ctrader:
                # Also the account line ("$ 48 894.19 · 1:30"): its currency
                # and balance tell which row under SL is the money row. And
                # the panel's product name / quantity unit: whose form this is.
                return fresh_controls(
                    root, INPUT_TYPES+("Text",),
                    text_ids=(ACCOUNT_DETAILS_ID,SYMBOL_DESCRIPTION_ID,QUANTITY_UNIT_ID),
                    text_names=(),
                )
            return fresh_controls(root, INPUT_TYPES)
        try:
            # Final cTrader pre-click may already have a freshly captured
            # single-window UIA tree. Reuse that SAME inventory for account,
            # instrument, fields and button; never reuse a previous order.
            controls=_controls if _controls is not None else query()
        except Exception as exc:
            raise AutomationError(
                f"無法一次讀取交易視窗欄位清單：{exc}"
            ) from exc
        self.emergency.guard()
        panel_texts=[]
        def index_controls(control_list):
            indexed={"Edit":[],"Spinner":[],"RadioButton":[],"CheckBox":[],
                     "Text":[]}
            panel_texts.clear()
            for ctrl in control_list:
                try:
                    kind=str(ctrl.element_info.control_type)
                    if kind not in indexed:
                        continue
                    if kind=="Text":
                        panel_texts.append(ctrl)
                    if kind=="Text" and str(getattr(
                        ctrl.element_info,"automation_id","")
                    )!=ACCOUNT_DETAILS_ID:
                        continue
                    if not ctrl.is_visible() or not ctrl.is_enabled():
                        continue
                    box=ctrl.rectangle()
                    rect=(box.left,box.top,box.right,box.bottom)
                    indexed[kind].append((ctrl,rect))
                except Exception:
                    continue
            return indexed

        types=index_controls(controls)
        refreshed=False

        def boxes_at(key: str):
            x,y=coords[key]
            boxes=types["Edit"]+types["Spinner"]
            unique={}
            for ctrl,rect in boxes:
                a,b,c,d=rect
                if a-4<=x<=c+4 and b-4<=y<=d+4:
                    unique.setdefault(rect,ctrl)
            if ctrader:
                found={} if unique else _shrunk_spinner(
                    boxes,x,y,target_points[key],taken=set(matched_rects.values()))
                self._note_shrunk_box(focused,x,y,found)
                unique=unique or found
            return unique

        def matching_edit(key: str):
            nonlocal types,refreshed
            unique=boxes_at(key)
            # A platform can briefly expose an incomplete UIA tree while its
            # order panel is updating (e.g. the SL / TP box is still turning
            # on right after its checkbox). Re-read for up to ~1.2 s, READ-
            # ONLY; a genuinely missing or ambiguous target still fails closed.
            deadline=time.monotonic()+UIA_FIELD_SETTLE_SECONDS
            while len(unique)==0 and _controls is None and time.monotonic()<deadline:
                refreshed=True
                self.emergency.guard()
                time.sleep(0.15)
                try:
                    refreshed_controls=query()
                except Exception as exc:
                    raise AutomationError(
                        f"{key} UIA 重讀失敗，已停止：{exc}"
                    ) from exc
                types=index_controls(refreshed_controls)
                unique=boxes_at(key)
            if len(unique)!=1:
                raise AutomationError(
                    f"{key} 沒有唯一可讀欄位（找到 {len(unique)} 個），"
                    "為安全起見不會盲目重填。"
                )
            rect,ctrl=next(iter(unique.items()))
            matched_rects[key]=rect
            return ctrl

        matched_rects={}
        values={}
        for key in ("lot_input","sl_input","tp_input"):
            self.emergency.guard()
            ctrl=matching_edit(key)
            try:
                text=str(ctrl.get_value()).strip()
            except Exception as exc:
                raise AutomationError(
                    f"{key} 不支援 UIA ValuePattern 讀回：{exc}"
                ) from exc
            if not text:
                raise AutomationError(f"{key} UIA 讀回空白，已停止。")
            values[key]=text
        result={"values":values, "direction":None, "checks":{}}
        if not ctrader:
            return result

        selected={}
        for side,key in (("BUY","buy_button"),("SELL","sell_button")):
            x,y=coords[key]
            matches=[]
            for ctrl,(l,t,r,b) in types["RadioButton"]:
                if l<=x<=r and t<=y<=b:
                    matches.append(ctrl)
            if len(matches)!=1:
                raise AutomationError(
                    f"cTrader {side} 找不到唯一方向按鈕（{len(matches)} 個）。"
                )
            try:
                selected[side]=bool(matches[0].is_selected())
            except Exception as exc:
                raise AutomationError(
                    f"cTrader {side} 方向狀態讀取失敗：{exc}"
                ) from exc
        if selected["BUY"]==selected["SELL"]:
            raise AutomationError(
                "cTrader 買賣方向沒有唯一選擇，已停止填寫。"
            )
        result["direction"]="BUY" if selected["BUY"] else "SELL"
        states={}
        for key,terms in (
            ("sl_checkbox",("stop loss","stoploss","止損","止损")),
            ("tp_checkbox",("take profit","takeprofit","止盈"))
        ):
            x,y=coords[key]
            matches=[]
            for ctrl,(l,t,r,b) in types["CheckBox"]:
                try:
                    name=(ctrl.window_text() or "").casefold().replace("-"," ")
                    if not any(term in name for term in terms):
                        continue
                    cx=(l+r)//2
                    cy=(t+b)//2
                    if abs(cx-x)<=42 and abs(cy-y)<=42:
                        matches.append(ctrl)
                except Exception:
                    continue
            if len(matches)!=1:
                raise AutomationError(
                    f"cTrader {key} 找不到唯一勾選框（{len(matches)} 個）。"
                )
            try:
                toggle=int(matches[0].get_toggle_state())
            except Exception as exc:
                raise AutomationError(
                    f"cTrader {key} 勾選狀態讀取失敗：{exc}"
                ) from exc
            if toggle not in (0,1):
                raise AutomationError(
                    f"cTrader {key} 勾選狀態不確定（{toggle}）。"
                )
            states[key]=bool(toggle)
        result["checks"]=states
        result["risk_rows"]=self._ctrader_risk_rows(types,matched_rects)
        result["account_text"]=self._ctrader_account_text(types)
        result["panel_texts"]=panel_texts
        return result

    def _note_shrunk_box(self, window, x, y, found) -> None:
        """Type into the box itself next time, not beside it."""
        self._shrunk_boxes.pop((window.handle,x,y),None)
        for left,top,right,bottom in found:
            self._shrunk_boxes[(window.handle,x,y)]=((left+right)//2,(top+bottom)//2)

    @staticmethod
    def _ctrader_risk_rows(types, matched_rects):
        """READ-ONLY: the three boxes cTrader shows under the SL / TP pips
        box once it is ticked - price, % and money (top to bottom).

        None when they cannot be told apart for sure (an older layout,
        another row count, a value that cannot be read): the caller then
        falls back to the old behavior, never guesses.
        """
        rows={}
        for side,key in (("sl","sl_input"),("tp","tp_input")):
            rect=matched_rects.get(key)
            if rect is None:
                return None
            left,top,right,bottom=rect
            height=max(bottom-top,1)
            below={}
            for ctrl,(a,b,c,d) in types["Edit"]+types["Spinner"]:
                if (a,b,c,d)==rect:
                    continue
                # Same column (the % / money boxes are a bit narrower and
                # start a few pixels right), stacked right under this box.
                if left-8<=a<=right and top+height//2<b<=top+6*height:
                    below.setdefault(b,[]).append(ctrl)
            if len(below)!=3 or any(len(found)!=1 for found in below.values()):
                return None
            texts=[]
            for row_top in sorted(below):
                try:
                    text=str(below[row_top][0].get_value()).strip()
                except Exception:
                    return None
                if not text:
                    return None
                texts.append(text)
            rows[side+"_price"],rows[side+"_percent"],rows[side+"_money"]=texts
        return rows

    @staticmethod
    def _ctrader_account_text(types):
        """The account line's text (currency, balance, leverage), else None."""
        found=[]
        for ctrl,_rect in types.get("Text",[]):
            try:
                text=str(ctrl.window_text() or "").strip()
            except Exception:
                continue
            if text:
                found.append(text)
        return found[0] if len(found)==1 else None

    def read_edit_value(
        self,
        window: WindowInfo,
        point: dict[str, float],
    ) -> str:
        """Read a calibrated editable cell using native UIA ValuePattern.

        Do not click or use the clipboard (Ctrl+C from a misfocused window
        might copy unrelated text). Require exactly one matching UIA Edit
        or Spinner at the calibrated point. Failure is explicitly UNVERIFIED,
        never treated as a mismatch that would trigger blind rewrites.
        """
        self.emergency.guard()
        from pywinauto import Desktop

        focused = self.focus(window)
        self._validate_calibrated_window(focused, point)
        x,y=self.screen_point(focused,point)
        root=Desktop(backend="uia").window(handle=focused.handle)
        hits,boxes=[],[]
        try:
            controls=root.descendants()
        except Exception as exc:
            raise AutomationError(f"UIA 無法列舉交易欄位：{exc}") from exc
        for ctrl in controls:
            try:
                info=ctrl.element_info
                if str(info.control_type) not in ("Edit","Spinner"):
                    continue
                if not ctrl.is_visible() or not ctrl.is_enabled():
                    continue
                rect=ctrl.rectangle()
                boxes.append((ctrl,(rect.left,rect.top,rect.right,rect.bottom)))
                if not (
                    rect.left-4 <= x <= rect.right+4
                    and rect.top-4 <= y <= rect.bottom+4
                ):
                    continue
                cx=(rect.left+rect.right)/2
                cy=(rect.top+rect.bottom)/2
                score=abs(cx-x)+abs(cy-y)
                hits.append((score,ctrl,(rect.left,rect.top,rect.right,rect.bottom)))
            except Exception:
                continue
        # Ignore equivalent nested Edit/Spinner geometry, but fail if
        # two DISTINCT editable controls cover the calibration point.
        by_rect={}
        for score,ctrl,rect in hits:
            if rect not in by_rect or score < by_rect[rect][0]:
                by_rect[rect]=(score,ctrl)
        if not by_rect:
            shrunk=_shrunk_spinner(boxes,x,y,point)
            self._note_shrunk_box(focused,x,y,shrunk)
            by_rect={rect:(0,ctrl) for rect,ctrl in shrunk.items()}
        if len(by_rect) != 1:
            raise AutomationError(
                "無法從校準點唯一定位可讀取的輸入欄位"
                f"（找到 {len(by_rect)} 個）。請重新校準；不會盲目重填。"
            )
        ctrl=next(iter(by_rect.values()))[1]
        try:
            value=str(ctrl.get_value()).strip()
        except Exception as exc:
            raise AutomationError(
                f"輸入欄位不支援可靠讀回（UIA ValuePattern）：{exc}。"
                "已停止，不會盲目重填。"
            ) from exc
        if not value:
            raise AutomationError("輸入欄位讀回空白，狀態不明，已停止。")
        return value

    def read_ctrader_direction(
        self,
        window: WindowInfo,
        points: dict[str, dict[str, float]],
    ) -> str:
        """Only claim BUY/SELL when exactly one of two UIA radios is selected."""
        from pywinauto import Desktop
        self.emergency.guard()
        focused=self.focus(window)
        root=Desktop(backend="uia").window(handle=focused.handle)
        try:
            radios=root.descendants(control_type="RadioButton")
        except Exception as exc:
            raise AutomationError(f"讀取 cTrader 多空方向失敗：{exc}") from exc
        selected={}
        for side,key in (("BUY","buy_button"),("SELL","sell_button")):
            if key not in points:
                raise AutomationError(f"缺少 cTrader {key} 校準")
            point=points[key]
            self._validate_calibrated_window(focused,point)
            x,y=self.screen_point(focused,point)
            hits=[]
            for radio in radios:
                try:
                    rr=radio.rectangle()
                    if (rr.left<=x<=rr.right and rr.top<=y<=rr.bottom
                            and radio.is_visible()):
                        hits.append(radio)
                except Exception:
                    continue
            if len(hits)!=1:
                raise AutomationError(
                    f"cTrader {side} 方向鈕無法唯一辨識（{len(hits)} 個），"
                    "已停止，不會把點擊視作方向確認。"
                )
            try:
                selected[side]=bool(hits[0].is_selected())
            except Exception as exc:
                raise AutomationError(f"cTrader {side} 方向狀態讀取失敗：{exc}") from exc
        if selected["BUY"] == selected["SELL"]:
            raise AutomationError("cTrader 買賣方向未呈現唯一已選狀態，已停止填寫。")
        return "BUY" if selected["BUY"] else "SELL"

    def read_ctrader_checkbox_checked(
        self, window: WindowInfo, point: dict[str,float], checkbox_key: str
    ) -> bool:
        """Read-only verified UIA checkbox status after entry values change."""
        from pywinauto import Desktop
        self.emergency.guard()
        focused=self.focus(window)
        self._validate_calibrated_window(focused,point)
        x,y=self.screen_point(focused,point)
        root=Desktop(backend="uia").window(handle=focused.handle)
        try:
            all_checks=root.descendants(control_type="CheckBox")
        except Exception as exc:
            raise AutomationError(f"cTrader {checkbox_key} 狀態讀取失敗：{exc}") from exc
        matches=[]
        for ctrl in all_checks:
            try:
                name=(ctrl.window_text() or "").casefold().replace("-"," ")
                label_match=(
                    any(t in name for t in ("stop loss","stoploss","止損","止损"))
                    if checkbox_key=="sl_checkbox"
                    else any(t in name for t in ("take profit","takeprofit","止盈"))
                )
                if not label_match:
                    continue
                rr=ctrl.rectangle()
                cx=(rr.left+rr.right)//2
                cy=(rr.top+rr.bottom)//2
                if abs(cx-x)<=42 and abs(cy-y)<=42 and ctrl.is_visible():
                    matches.append(ctrl)
            except Exception:
                continue
        if len(matches)!=1:
            raise AutomationError(
                f"cTrader {checkbox_key} 讀回找不到唯一勾選框，已停止填寫。"
            )
        try:
            state=int(matches[0].get_toggle_state())
        except Exception as exc:
            raise AutomationError(f"cTrader {checkbox_key} 勾選狀態不明：{exc}") from exc
        if state not in (0,1):
            raise AutomationError(f"cTrader {checkbox_key} 狀態不確定：{state}")
        return bool(state)

    def click_and_type(
        self,
        window: WindowInfo,
        point: dict[str, float],
        text: str,
    ) -> None:
        self.emergency.guard()
        try:
            pyautogui = mouse_keys()
            import pyperclip
        except ImportError as exc:
            raise AutomationError(_part_missing(exc)) from exc
        pyautogui.PAUSE = 0.08
        focused = self.focus(window)
        self._validate_calibrated_window(focused, point)
        x, y = self.screen_point(focused, point)
        x, y = self._shrunk_boxes.get((focused.handle, x, y), (x, y))
        self._wait_point_clear(focused, x, y)
        self.emergency.guard()
        pyautogui.click(x, y)
        self.emergency.guard()
        pyautogui.hotkey("ctrl", "a")
        self.emergency.guard()
        pyperclip.copy(str(text))
        pyautogui.hotkey("ctrl", "v")

    def ctrader_order_panel_to_top(
        self, window: WindowInfo, point: dict[str, float]
    ) -> bool:
        """cTrader's right-hand order panel scrolls (mouse wheel, or cTrader
        bringing a box into view). Every calibrated point in it assumes the
        top, so a scrolled panel would click the wrong boxes - and the open
        product's name slides out of the place it is checked.

        One UIA hit-test at this calibrated point (no tree search), up to the
        scroll area it sits in, and back to the top. True when it had to
        scroll. No cTrader scroll area under the point (another window on
        top, an older layout, UIA unavailable): False, the old behavior
        stays. Raises when the panel will not go back to the top.
        """
        self.emergency.guard()
        try:
            from pywinauto.controls.uiawrapper import UIAWrapper
            from pywinauto.uia_element_info import UIAElementInfo
            focused = self.focus(window)
            x, y = self.screen_point(focused, point)
            node = UIAWrapper(UIAElementInfo.from_point(x, y))
            if node.element_info.process_id != self._window_pid(focused.handle):
                return False
            scroll = None
            for _ in range(40):
                if node is None or node.element_info.handle == focused.handle:
                    break
                try:
                    pattern = node.iface_scroll
                    if pattern.CurrentVerticallyScrollable:
                        scroll = pattern
                        break
                except Exception:
                    pass
                node = node.parent()
            if scroll is None or scroll.CurrentVerticalScrollPercent <= 0.01:
                return False
        except AutomationError:
            raise
        except Exception:
            return False
        self.emergency.guard()
        stuck = AutomationError(
            "cTrader 右邊下單面板被往下捲了，自動捲不回最上面；已停止，未送單。"
            "請把下單面板捲回最上面再試。"
        )
        try:
            scroll.SetScrollPercent(-1, 0)  # -1: leave the horizontal as is
            deadline = time.monotonic() + 1.0
            while scroll.CurrentVerticalScrollPercent > 0.01:
                self.emergency.guard()
                if time.monotonic() >= deadline:
                    raise stuck
                time.sleep(0.03)
        except AutomationError:
            raise
        except Exception as exc:
            raise stuck from exc
        time.sleep(0.1)  # let cTrader redraw before the next calibrated click
        return True

    # -- Product switching (按「填入兩邊」 when the platform shows another product)
    def _mt5_mdi_client(self, main_handle: int) -> int:
        found = []

        def visit(handle, _param):
            buffer = ctypes.create_unicode_buffer(32)
            user32.GetClassNameW(handle, buffer, 32)
            if buffer.value == "MDIClient":
                found.append(int(handle))
                return False
            return True

        callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(visit)
        user32.EnumChildWindows(main_handle, callback, 0)
        return found[0] if found else 0

    @staticmethod
    def _send_message(handle: int, message: int, wparam: int = 0, lparam: int = 0) -> int:
        result = ctypes.c_size_t(0)
        ok = user32.SendMessageTimeoutW(
            wintypes.HWND(handle), message, wintypes.WPARAM(wparam), wintypes.LPARAM(lparam),
            0x0002, 2000, ctypes.byref(result))          # SMTO_ABORTIFHUNG, 2 s
        return int(result.value) if ok else 0

    @staticmethod
    def _title(handle: int) -> str:
        length = user32.GetWindowTextLengthW(handle)
        buffer = ctypes.create_unicode_buffer(max(1, length + 1))
        user32.GetWindowTextW(handle, buffer, length + 1)
        return buffer.value

    def mt5_charts(self, main: WindowInfo) -> list[tuple[int, str]] | None:
        """(handle, symbol) of every chart in MT5, read only. A chart is a
        child window titled like 「JP225,H1」 / 「XAUUSD+,M5」. None: this MT5
        has no chart area LAB can read (left as before)."""
        mdi = self._mt5_mdi_client(main.handle)
        if not mdi:
            return None
        charts = []
        child = user32.GetWindow(mdi, 5)                 # GW_CHILD
        while child:
            title = self._title(child)
            if "," in title:
                charts.append((int(child), title.split(",", 1)[0].strip().upper()))
            child = user32.GetWindow(child, 2)           # GW_HWNDNEXT
        return charts

    @staticmethod
    def mt5_new_chart_items(main_handle: int) -> list[tuple[int, str]]:
        """(menu command, product) of MT5's 文件 → 新圖 (File → New Chart),
        read only: every product of this account, the ones in 市場報價 first.
        Found by its place and numbers (40000-44999), not by its words."""
        user32.GetMenu.restype = user32.GetSubMenu.restype = wintypes.HMENU
        user32.GetSubMenu.argtypes = [wintypes.HMENU, ctypes.c_int]
        user32.GetMenuItemCount.argtypes = [wintypes.HMENU]
        user32.GetMenuItemID.argtypes = [wintypes.HMENU, ctypes.c_int]

        def leaves(menu, depth):
            for place in range(user32.GetMenuItemCount(menu)):
                below = user32.GetSubMenu(menu, place)
                if below:
                    if depth:
                        yield from leaves(below, depth - 1)
                    continue
                command = user32.GetMenuItemID(menu, place)
                if 40000 <= command < 45000:
                    text = ctypes.create_unicode_buffer(128)
                    user32.GetMenuStringW(wintypes.HMENU(menu), place, text, 128, 0x400)
                    yield command, text.value.split("\t", 1)[0].replace("&&", "&").strip()

        bar = user32.GetMenu(wintypes.HWND(main_handle))
        for place in range(2 if bar else 0):
            name = ctypes.create_unicode_buffer(64)
            user32.GetMenuStringW(wintypes.HMENU(bar), place, name, 64, 0x400)
            if not name.value.strip():
                continue               # a maximised chart puts its own menu (no words) first
            file_menu = user32.GetSubMenu(bar, place)
            new_chart = user32.GetSubMenu(file_menu, 0) if file_menu else None
            return list(dict.fromkeys(leaves(new_chart, 5))) if new_chart else []
        return []

    def mt5_front_chart(self, main: WindowInfo) -> str:
        """The product of the chart in front, "" when it cannot be told."""
        mdi = self._mt5_mdi_client(main.handle)
        active = self._send_message(mdi, 0x0229) if mdi else 0          # WM_MDIGETACTIVE
        return next((symbol for handle, symbol in self.mt5_charts(main) or [] if active and handle == active), "")

    @staticmethod
    def _only_code(codes, matches: Callable[[str], bool]) -> str:
        """The one code of these LAB may take for the product by itself. Two
        that could be meant (XAUUSD and XAUUSD+), or only a future of it: ""
        - the user opens the chart of the one to be traded."""
        rank = getattr(matches, "rank", lambda _symbol: 0)
        ordinary = getattr(matches, "ordinary", lambda _symbol: True)
        found = {str(code).upper(): code for code in codes if matches(code) and ordinary(code)}
        named = [code for code in found.values() if rank(code) < 2] or list(found.values())
        return named[0] if len(named) == 1 else ""

    def _mt5_open_chart(self, main: WindowInfo, matches: Callable[[str], bool]) -> str:
        """MT5 has no chart of this product: open one the way 文件 → 新圖 does
        (that menu command, no click; a chart sends nothing). "" when MT5 does
        not list the product (or several that could be meant) or no chart came up."""
        items = self.mt5_new_chart_items(main.handle)
        code = self._only_code([name for _command, name in items], matches)
        if not code:
            return ""
        command = next(number for number, name in items if name == code)
        before = {handle for handle, _symbol in self.mt5_charts(main) or []}
        self.emergency.guard()
        user32.PostMessageW(main.handle, 0x0111, command, 0)         # WM_COMMAND
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            self.emergency.guard()
            for handle, symbol in self.mt5_charts(main) or []:
                if handle not in before and symbol == code.upper():
                    return symbol
            time.sleep(0.05)
        return ""

    def mt5_show_chart(self, main: WindowInfo, matches: Callable[[str], bool],
                       missing: str) -> str:
        """New order opens on the chart in front: bring this product's chart
        to the front with a window message (no click, MT5 need not be in
        front). "" when it already was; the chart's product when switched.
        No chart for it: one is opened; when that fails, stop with `missing`."""
        mdi = self._mt5_mdi_client(main.handle)
        if not mdi:
            return ""
        # The usual code first; another one (GOLD) only without a chart of it.
        rank = getattr(matches, "rank", lambda _symbol: 0)
        charts = self.mt5_charts(main) or []
        opened = ""
        if not any(matches(symbol) for _handle, symbol in charts):
            opened = self._mt5_open_chart(main, matches)
            if not opened:
                if charts:
                    raise AutomationError(missing)
                return ""      # no chart LAB can read: left as before
            charts = self.mt5_charts(main) or []
        active = self._send_message(mdi, 0x0229)          # WM_MDIGETACTIVE
        hits = sorted(((handle, symbol) for handle, symbol in charts if matches(symbol)),
                      key=lambda hit: rank(hit[1]))
        if not hits:
            raise AutomationError(missing)     # closed again in this very moment
        if active and any(handle == active and rank(symbol) == rank(hits[0][1]) for handle, symbol in hits):
            return opened
        target, symbol = hits[0]
        self.emergency.guard()
        self._send_message(mdi, 0x0222, target)           # WM_MDIACTIVATE
        deadline = time.monotonic() + 1.5
        while self._send_message(mdi, 0x0229) != target:
            self.emergency.guard()
            if time.monotonic() >= deadline:
                raise AutomationError(
                    f"MT5 切到 {symbol} 圖表沒有成功，已停止，沒有開新訂單；"
                    f"請在 MT5 手動點一下 {symbol} 圖表再試。")
            time.sleep(0.05)
        return symbol

    def mt5_pick_order_symbol(self, handle: int, matches: Callable[[str], bool], chart: str = "") -> str:
        """New Order came up on another product (MT5's own setting 「交易品種」
        is not 「自動」): choose this product in that window's own list, the
        way a user does. Nothing is sent; the caller reads the title again.
        chart: the product's chart in front - then exactly its code is taken.
        "" when no list there names the product, or several could be meant."""
        lists = []

        def visit(child, _param):
            name = ctypes.create_unicode_buffer(32)
            user32.GetClassNameW(child, name, 32)
            if name.value == "ComboBox" and user32.IsWindowVisible(child):
                lists.append(int(child))
            return True

        callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(visit)
        user32.EnumChildWindows(handle, callback, 0)
        hits = []
        for box in lists:
            count = self._send_message(box, 0x0146)                               # CB_GETCOUNT
            for index in range(count if count <= 5000 else 0):
                length = self._send_message(box, 0x0149, index)                   # CB_GETLBTEXTLEN
                if not 0 < length < 200:
                    continue
                text = ctypes.create_unicode_buffer(length + 2)
                self._send_message(box, 0x0148, index, ctypes.addressof(text))    # CB_GETLBTEXT
                code = re.split(r"[,，]", text.value, maxsplit=1)[0].strip()
                if code and matches(code):
                    hits.append((box, index, code))
        wanted = chart.upper() if chart and matches(chart) else self._only_code([hit[2] for hit in hits], matches).upper()
        found = next((hit for hit in hits if hit[2].upper() == wanted), None)
        if found is None:
            return ""
        box, index, code = found
        self.emergency.guard()
        self._send_message(box, 0x014E, index)                                    # CB_SETCURSEL
        parent, control = user32.GetParent(box), user32.GetDlgCtrlID(box) & 0xFFFF
        for notice in (9, 1):                                 # CBN_SELENDOK, CBN_SELCHANGE
            self._send_message(parent, 0x0111, control | (notice << 16), box)
        return code

    def mt5_close_left(self, main: WindowInfo, keep: str = "", orders: bool = False) -> list[str]:
        """Close windows of this MT5 that were left open and lock everything
        behind them: 「持倉: #… buy …」 (修改持倉), with orders also 「訂單:」.
        Like their X: nothing is changed or sent. keep: a position whose
        window may stay. Returns the closed ones' titles."""
        from .demo_broker_port import DemoUiBrokerPort
        closed = []
        for window in self.list_windows():
            title = str(window.title or "")
            found = MT5_POSITION_WINDOW.match(title)
            if window.handle == main.handle or not (
                    found and found.group(1) != str(keep or "")
                    or orders and re.match(r"^(?:Order|訂單|订单)\s*[:：]", title, re.IGNORECASE)):
                continue
            if not DemoUiBrokerPort._mt5_owned_order_dialog(main.handle, window.handle):
                continue
            self.close_dialog(window.handle, "修改持倉視窗" if found else "新訂單視窗", "這一步沒有做")
            closed.append(title)
        return closed

    def close_dialog(self, handle: int, what: str = "別的商品的訂單視窗", undone: str = "沒有下單") -> None:
        """Close an MT5 order window that shows another product, like its X:
        nothing is sent. Waits until it is gone."""
        user32.PostMessageW(handle, 0x0010, 0, 0)          # WM_CLOSE
        deadline = time.monotonic() + 2.0
        again = time.monotonic() + 0.7
        while user32.IsWindow(handle) and user32.IsWindowVisible(handle):
            self.emergency.guard()
            if time.monotonic() >= deadline:
                raise AutomationError(
                    f"MT5 有一個{what}關不掉，已停止，{undone}；請先手動關掉它再試。")
            if time.monotonic() >= again:       # MT5 ignores the X while it is busy
                again += 0.7
                user32.PostMessageW(handle, 0x0010, 0, 0)
            time.sleep(0.05)

    def close_left_dialog(self, handle: int, timeout: float = 1.5) -> bool:
        """Close a finished order's window that MT5 left open, like its X.
        Never raises: the order it belongs to is already filled. MT5 ignores
        the X while it still works on the order, so it is asked again."""
        deadline = time.monotonic() + timeout
        while user32.IsWindow(handle) and user32.IsWindowVisible(handle):
            if time.monotonic() >= deadline:
                return False
            user32.PostMessageW(handle, 0x0010, 0, 0)      # WM_CLOSE
            time.sleep(0.1)
        return True

    CTRADER_SYMBOL_BUTTON = "SymbolSelectorControlButton_AId"
    CTRADER_SYMBOL_SEARCH = "SymbolSelectorTextBox_AId"
    CTRADER_SYMBOL_RESULT = "LightSymbolName_AId"

    @staticmethod
    def _uia_find(root, automation_id: str) -> list:
        from pywinauto.controls.uiawrapper import UIAWrapper
        from pywinauto.uia_defines import IUIA
        from pywinauto.uia_element_info import elements_from_uia_array
        client = IUIA()
        condition = client.iuia.CreatePropertyCondition(
            client.UIA_dll.UIA_AutomationIdPropertyId, automation_id)
        pointers = root.element_info.element.FindAll(client.tree_scope['descendants'], condition)
        return [UIAWrapper(info) for info in elements_from_uia_array(pointers)]

    def _ctrader_symbol_button(self, focused: WindowInfo, near=None):
        """The order panel's product menu button - never the one on the chart
        (the chart has one-click buy / sell). `near`: the panel's product
        name box; its ancestors hold the button, a much smaller search."""
        from pywinauto import Desktop
        roots = []
        node = near
        for _ in range(8):
            if node is None:
                break
            try:
                node = node.parent()
                rect = node.rectangle()
                if near is not None and rect.top < near.rectangle().top - 70:
                    roots.append(node)
                    break
            except Exception:
                break
        roots.append(Desktop(backend="uia").window(handle=focused.handle).wrapper_object())
        middle = (focused.left + focused.right) / 2
        for root in roots:
            buttons = []
            for button in self._uia_find(root, self.CTRADER_SYMBOL_BUTTON):
                try:
                    rect = button.rectangle()
                    if rect.left > middle and button.is_visible():
                        buttons.append(button)
                except Exception:
                    continue
            if len(buttons) == 1:
                return buttons[0]
        return None

    def ctrader_pick_symbol(self, window: WindowInfo, codes: list[str], near=None, like=None) -> str:
        """Order panel's product menu -> search box -> the result named like
        one of `codes` (tried in order), else the first one that is like()
        the product (US100.cash), else - when the rows cannot be read, or
        without like() - the first. Returns the code typed, "" when nothing
        could be picked. Only the panel changes; the caller checks
        the product's full name before anything is typed - that decides."""
        pyautogui = mouse_keys()
        from pywinauto.controls.uiawrapper import UIAWrapper
        from pywinauto.uia_element_info import UIAElementInfo
        self.emergency.guard()
        focused = self.focus(window)
        button = self._ctrader_symbol_button(focused, near)
        if button is None:
            return ""
        rect = button.rectangle()
        x, y = (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2

        def search_box(wait: float = 2.0):
            deadline = time.monotonic() + wait
            while True:
                self.emergency.guard()
                # The menu opens right under the button: its search box first.
                for dy in (89, 79, 99):
                    try:
                        node = UIAElementInfo.from_point(rect.left + 60, rect.top + dy)
                        for _ in range(3):
                            if node is None:
                                break
                            if node.automation_id == self.CTRADER_SYMBOL_SEARCH:
                                return UIAWrapper(node)
                            node = node.parent
                    except Exception:
                        pass
                if time.monotonic() >= deadline:
                    return None
                time.sleep(0.1)

        def close_menu():
            # ESC does not close this menu (seen 2026-12-10); its own button
            # toggles it shut. Nothing is chosen. Best effort.
            try:
                if search_box(0) is not None:
                    self._wait_point_clear(focused, x, y)
                    pyautogui.click(x, y)
                    time.sleep(0.4)
            except Exception:
                pass

        try:
            picked = self._ctrader_pick_from_menu(focused, codes, x, y, search_box, like)
        except BaseException:
            close_menu()            # stopped half way: never leave it open
            raise
        if not picked:
            close_menu()
        return picked

    def _ctrader_pick_from_menu(self, focused, codes, x, y, search_box, like=None) -> str:
        pyautogui = mouse_keys()
        box = None
        for code in codes:
            self.emergency.guard()
            if box is not None:
                box = search_box(0)          # still open after the last code?
            if box is None:
                self._wait_point_clear(focused, x, y)
                pyautogui.click(x, y)
                box = search_box()
                if box is None:
                    return ""
            box.iface_value.SetValue(code)
            # The menu itself (its own small part of the tree, never the whole
            # cTrader window - a slow search).
            menu = box
            for _ in range(8):
                parent = menu.parent()
                if parent is None or parent.rectangle().width() >= 600:
                    break
                menu = parent
            box_rect = box.rectangle()
            exact, rows = None, False
            settle = time.monotonic() + 0.45      # the list follows the typing
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                self.emergency.guard()
                time.sleep(0.15)
                try:
                    results = [item for item in self._uia_find(menu, self.CTRADER_SYMBOL_RESULT)
                               if self._row_in_sight(item, menu)]
                except Exception:
                    results = []
                exact = next((item for item in results
                              if same_symbol_code(item.window_text(), code)), None)
                if exact is not None:
                    break
                # This cTrader draws its rows without UIA (seen 2026-12-10):
                # the menu grows over the first row when something is listed,
                # and does not when nothing is (IC: GER40).
                rows = self._menu_has_rows(menu, box_rect)
                if rows and time.monotonic() >= settle:
                    written = [item for item in results if str(item.window_text() or "").strip()]
                    if like is not None and written:
                        # The best one, not the first (US100.cash before
                        # US100.x); only other products or futures: next code.
                        best = max(written, key=lambda item: like(item.window_text()))
                        exact = best if like(best.window_text()) else None
                        rows = exact is not None
                    break
            if exact is not None:
                exact.click_input()
            elif rows:
                # The first row; the product's full name is checked after
                # (wrong -> stop, nothing typed or sent).
                self._wait_point_clear(focused, box_rect.left + 26, box_rect.top + 60)
                pyautogui.click(box_rect.left + 26, box_rect.top + 60)
            else:
                continue            # nothing listed for this code: the next one
            time.sleep(0.6)
            closed_by = time.monotonic() + 1.5
            while search_box(0) is not None and time.monotonic() < closed_by:
                time.sleep(0.15)       # a slow computer
            if search_box(0) is None:  # the menu closed: a product was chosen
                return code
        return ""

    @staticmethod
    def _row_in_sight(item, menu) -> bool:
        """A row further down a long list is not under the mouse: a click
        there lands on the order panel below the menu."""
        try:
            row, shown = item.rectangle(), menu.rectangle()
            return shown.top <= (row.top + row.bottom) // 2 < shown.bottom
        except Exception:
            return True

    @staticmethod
    def _menu_has_rows(menu, box_rect) -> bool:
        """The product menu reaches down over its first result row (where
        LAB would click). Seen on the IC demo 2026-12-10: nothing listed ->
        the menu ends 32 px under the box, above that row (the order panel's
        Market / Limit tabs are there); one row -> 74 px."""
        try:
            rect = menu.rectangle()
            x, y = box_rect.left + 26, box_rect.top + 60
            return rect.left <= x < rect.right and rect.top <= y <= rect.bottom - 8
        except Exception:
            return False

    # Something on top of the box LAB is about to click: a Windows / LINE
    # notification, a cTrader tooltip left by the mouse on an (i), another
    # program. The click would land on it (a notification even opens its app).
    COVER_WAIT_SECONDS = 5.0
    # 平倉 waits longer: giving up leaves a position open, and a Windows
    # notification (nothing can be put above it) goes away by itself.
    CLOSE_COVER_SECONDS = 15.0
    # This click's own limit (submit_once); None: COVER_WAIT_SECONDS, and once
    # an order was sent CLOSE_COVER_SECONDS: giving up then leaves one side
    # alone, or both without their SL／TP.
    cover_seconds = None
    cover_told = None       # told(name / "") for the clicks that bring none
    # On a busy computer the look itself took up to 50 ms: what it says is then
    # already old. 平倉 clicks only right after a quick one.
    QUICK_LOOK_SECONDS = 0.005
    _COVER_LABELS = {"shellexperiencehost.exe": "Windows 通知",
                     "line.exe": "LINE", "linelauncher.exe": "LINE"}

    def _wait_point_clear(self, focused: WindowInfo, x: int, y: int, *, inside=None,
                          seconds=None, what: str = "下單格子", told=None, quick: bool = False,
                          park: bool = True) -> bool:
        """Before every calibrated click: what is at (x, y) must be the
        platform. Its own windows (MT5 order window, a dropdown) are meant to
        be there; only its tooltip is in the way. Anything covering it: move
        the mouse off (a tooltip closes, a hovered notification stops being
        held open) and wait; still covered after COVER_WAIT_SECONDS: stop
        without clicking. inside: the platform's menu / question the point is
        in (0: not there any more); it must still be open. told(name / ""):
        waiting because of name / over. quick: the last look must have been a
        quick one (at most 5 more looks), and another window of the platform
        itself lying there goes below (not refused: the button may be in it).
        park=False: leave the mouse where it is (an open menu). True: something was in the way for a
        while (what was read before may have changed)."""
        try:
            if not user32.IsWindow(focused.handle):
                return False
            own = self._window_pid(focused.handle)
        except Exception:
            return False
        limit = seconds if seconds is not None else self.cover_seconds
        if limit is None:
            limit = (self.CLOSE_COVER_SECONDS if getattr(self.emergency, "committed", False) is True
                     else self.COVER_WAIT_SECONDS)
        told = told or self.cover_told
        target = focused.handle if inside is None else inside
        deadline = time.monotonic() + limit
        parked, slow, lifted = False, 0, False
        while True:
            began = time.perf_counter()
            if inside is not None and not (inside and user32.IsWindowVisible(inside)):
                note_window_touch(f"{what}所在的選單或確認視窗已經關掉，這一下沒有點")
                raise AutomationError("平台的選單或確認視窗在按下去之前就關掉了；已停止，這一下沒有點。")
            cover = self._cover_at(x, y, target, own)
            if cover and _ON_TOP.get() is not None:
                # Something came up over the platform since (an always-on-top
                # window, the other platform answering late): on top again at
                # every look, not only once - it may come up again.
                hold_on_top(target, again=True)
                cover = self._cover_at(x, y, target, own)
            if (not cover and quick and not lifted and _ON_TOP.get() is not None
                    and window_at(x, y) not in (0, target)):
                lifted = True
                hold_on_top(target, again=True)
                continue
            if (not cover and quick and slow < 5
                    and time.perf_counter() - began > self.QUICK_LOOK_SECONDS):
                slow += 1
                continue
            if not cover:
                if parked:
                    note_window_touch(f"{what}被擋住，移開滑鼠後已清空（{self._cover_name(parked)}）")
                    if told is not None:
                        told("")
                return bool(parked)
            self.emergency.guard()
            if not parked:
                if park:
                    self._park_mouse(focused)
                parked = cover
                if told is not None:
                    told(self._cover_name(cover))
            if time.monotonic() >= deadline:
                name = self._cover_name(cover)
                note_window_touch(
                    f"{what}被「{name}」擋住 {limit:.0f} 秒，已停止"
                    f"（平台置頂 {_is_topmost(target)}、對方置頂 {_is_topmost(cover)}）")
                raise AutomationError(
                    f"交易平台要點的位置被「{name}」擋住，等了 {limit:.0f} 秒還在；"
                    "已停止，這一下沒有點。請把它關掉或移開再試。"
                )
            time.sleep(0.1)

    def row_point_now(self, window: WindowInfo, point: dict[str, float], row: int = 0, rect=None, otherwise=True):
        """The calibrated place in the position list, moved to where that cell
        is now: the list was dragged higher, or a column moved. The very same
        point when it still is on that line at the cell (or the one beside it:
        SL and TP open the same window), or the list cannot be read.
        rect: the cell, when it was read already (cTrader); else MT5's.
        otherwise False: None instead of the calibrated point when that is not
        known to be on that line (another position is there)."""
        fallback = point if otherwise else None
        try:
            import win32gui
            from .position_calibration import mt5_row_rect
            if win32gui.IsIconic(window.handle):
                return fallback
            left, top, right, bottom = rect or mt5_row_rect(window.handle, row)
            origin = win32gui.GetWindowRect(window.handle)
            x, y = origin[0] + int(point["x_px"]), origin[1] + int(point["y_px"])
            beside = 0 if rect else right - left    # cTrader: it is the TP cell; past it the list may end
            if left - beside <= x < right + beside and top <= y < bottom:
                return point
            if not (origin[0] <= left < right <= origin[2] and origin[1] <= top < bottom <= origin[3]):
                return fallback
            x, y = (left + right) // 2 - origin[0], (top + bottom) // 2 - origin[1]
            return dict(point, x_px=x, y_px=y, x=x / max(1, origin[2] - origin[0]), y=y / max(1, origin[3] - origin[1]))
        except EmergencyStopped:
            raise
        except Exception:
            return fallback

    def calibrated_place(self, window: WindowInfo, point: dict[str, float]):
        """(focused window, x, y) of a calibrated point, checked like a click
        there would be, without one."""
        focused = self.focus(window)
        self._validate_calibrated_window(focused, point)
        return (focused, *self.screen_point(focused, point))

    def close_click_guard(self, told=None):
        """The same look for the clicks of one side's 平倉 (their places are
        read from the platform, not calibrated): clear(window, x, y, inside,
        menu) before each. CLOSE_COVER_SECONDS is for the whole side together."""
        over = [0.0]

        def clear(window: WindowInfo, x: int, y: int, inside=None, menu: bool = False) -> bool:
            began = time.monotonic()
            try:
                return self._wait_point_clear(window, x, y, inside=inside, what="平倉按鈕", told=told, quick=True,
                                              park=not menu,
                                              seconds=max(1.0, self.CLOSE_COVER_SECONDS - over[0]))
            finally:
                over[0] += time.monotonic() - began
        return clear

    def _cover_at(self, x: int, y: int, handle: int, own: int) -> int:
        """Top-level window a click at (x, y) would reach, when it is not the
        platform's; 0 when the click would land on the platform. Click-through
        windows (LAB's 快訊 and hints) are skipped by Windows itself."""
        try:
            hit = int(user32.WindowFromPoint(wintypes.POINT(int(x), int(y))) or 0)
            root = int(user32.GetAncestor(hit, GA_ROOT) or hit) if hit else 0
            if not root or root == handle:
                return 0
            if self._window_pid(root) == own:
                return root if (self._is_platform_notice(root)
                                or self._is_tooltip(root, x, y)) else 0
            return root
        except Exception:
            return 0

    @staticmethod
    def _is_platform_notice(root: int) -> bool:
        """cTrader shows its own notices in a window of their own over the
        right edge of the screen - where its order panel and Place order are
        (seen 2026-12-22). A click on one never reaches the button."""
        try:
            buffer = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(root, buffer, 256)
            return "Popup Notifications" in buffer.value
        except Exception:
            return False

    @staticmethod
    def _is_tooltip(root: int, x: int, y: int) -> bool:
        buffer = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(root, buffer, 64)
        if buffer.value.casefold() == "tooltips_class32":   # MT5 (native Windows)
            return True
        try:   # cTrader (WPF): the popup's UIA element says ToolTip
            from pywinauto.uia_element_info import UIAElementInfo
            node = UIAElementInfo.from_point(int(x), int(y))
            for _ in range(4):
                if node is None:
                    break
                if node.control_type == "ToolTip":
                    return True
                node = node.parent
        except Exception:
            pass
        return False

    def _cover_name(self, root: int) -> str:
        if self._is_platform_notice(root):
            return "cTrader 通知"
        length = user32.GetWindowTextLengthW(root)
        buffer = ctypes.create_unicode_buffer(max(1, length + 1))
        user32.GetWindowTextW(root, buffer, length + 1)
        title = buffer.value.strip()
        exe = self.window_program(root)
        return self._COVER_LABELS.get(exe) or title or exe or "其他視窗"

    def window_program(self, root: int) -> str:
        """The file name of the program a window belongs to; "" unknown."""
        exe = ""
        try:
            import os
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, self._window_pid(root))
            if handle:
                try:
                    size = wintypes.DWORD(520)
                    path = ctypes.create_unicode_buffer(520)
                    if kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
                        exe = os.path.basename(path.value).casefold()
                finally:
                    kernel32.CloseHandle(handle)
        except Exception:
            pass
        return exe

    def _park_mouse(self, focused: WindowInfo) -> None:
        """Mouse to the middle of the platform's title bar: nothing there
        opens a tooltip, and it leaves whatever it was resting on."""
        try:
            pyautogui = mouse_keys()
            pyautogui.moveTo((focused.left + focused.right) // 2, focused.top + 8)
        except Exception:
            pass

    def click(self, window: WindowInfo, point: dict[str, float]) -> None:
        self.emergency.guard()
        try:
            pyautogui = mouse_keys()
        except ImportError as exc:
            raise AutomationError(_part_missing(exc)) from exc
        focused = self.focus(window)
        self._validate_calibrated_window(focused, point)
        x, y = self.screen_point(focused, point)
        self._wait_point_clear(focused, x, y)
        self.emergency.guard()
        pyautogui.click(x, y)

    def right_click(self, window: WindowInfo, point: dict[str, float]) -> None:
        """Open a context menu only after normal focus and geometry checks."""
        pyautogui = mouse_keys()
        self.emergency.guard()
        focused = self.focus(window)
        self._validate_calibrated_window(focused, point)
        x, y = self.screen_point(focused, point)
        self._wait_point_clear(focused, x, y)
        self.emergency.guard()
        pyautogui.click(x, y, button='right')

    def double_click(
        self,
        window: WindowInfo,
        point: dict[str, float],
    ) -> None:
        self.emergency.guard()
        try:
            pyautogui = mouse_keys()
        except ImportError as exc:
            raise AutomationError(_part_missing(exc)) from exc
        focused = self.focus(window)
        self._validate_calibrated_window(focused, point)
        x, y = self.screen_point(focused, point)
        self._wait_point_clear(focused, x, y)
        self.emergency.guard()
        pyautogui.doubleClick(x, y, interval=0.16)
        time.sleep(0.2)

    def wait(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.emergency.guard()
            time.sleep(min(0.05, deadline - time.monotonic()))

    def point_window_exists(
        self,
        profile: dict,
        role: str,
        point: dict[str, float],
    ) -> bool:
        title_pattern = str(point.get("window_title", "")).strip()
        if not title_pattern:
            title_pattern = profile["window_title"][role]
        return self.try_find(title_pattern) is not None

    def wait_for_point_window(
        self,
        profile: dict,
        role: str,
        point: dict[str, float],
        timeout: float,
    ) -> WindowInfo:
        title_pattern = str(point.get("window_title", "")).strip()
        if not title_pattern:
            title_pattern = profile["window_title"][role]
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.emergency.guard()
            window = self.try_find(title_pattern)
            if window is not None:
                return window
            time.sleep(0.05)
        raise AutomationError("MT5 新訂單視窗未在期限內出現，已停止填入。")

    def wait_for_active_window_change(
        self,
        previous_window: WindowInfo,
        *,
        timeout: float,
    ) -> WindowInfo:
        deadline = time.monotonic() + timeout
        last_window = previous_window
        while time.monotonic() < deadline:
            self.emergency.guard()
            try:
                current = self.active_window()
            except AutomationError:
                time.sleep(0.05)
                continue
            last_window = current
            if current.handle != previous_window.handle:
                return current
            time.sleep(0.05)
        raise AutomationError(
            "MT5 持倉修改視窗已要求開啟，但沒有切換到新的視窗；"
            f"目前作用視窗：{last_window.title}"
        )

    def wait_for_broker_modify(self, main: WindowInfo, platform: str,
                               point: dict, *, timeout: float) -> WindowInfo:
        """Resolve one modify dialog of the bound process, regardless of focus."""
        from .position_calibration import select_modify_dialog
        self.emergency.guard()
        pid = self._window_pid(main.handle)
        if not pid:
            raise AutomationError("無法確認平台程序，已停止尋找修改視窗。")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.emergency.guard()
            self._refresh(main.handle)
            if self._window_pid(main.handle) != pid:
                raise AutomationError("平台程序已改變，已停止尋找修改視窗。")
            windows = self.list_windows()
            main_title = self._broker_main_title(platform, main.title)
            mains = [w for w in windows if self._window_pid(w.handle) == pid
                     and re.match(main_title, w.title, re.I)]
            related = [main]
            for candidate in windows:
                if candidate.handle == main.handle or self._window_pid(candidate.handle) != pid:
                    continue
                owner = self._window_owned_by(candidate.handle, main.handle)
                if owner is True or (owner is None and len(mains) == 1):
                    related.append(candidate)
            dialog = select_modify_dialog(main, related, platform, self._window_pid)
            if dialog is not None:
                self._validate_calibrated_window(dialog, point)
                return dialog
            time.sleep(0.025)
        raise AutomationError("找不到屬於已綁定平台的唯一修改視窗，已停止。")

    @staticmethod
    def _window_owned_by(handle: int, main_handle: int) -> bool | None:
        import win32gui
        import pywintypes
        try:
            owner = win32gui.GetWindow(handle, 4)
            if not owner:
                return None
            seen = set()
            while owner and owner not in seen:
                if owner == main_handle:
                    return True
                seen.add(owner)
                owner = win32gui.GetWindow(owner, 4)
        except pywintypes.error:
            # A disappearing candidate cannot authorize input or fallback.
            return False
        return False

    def wait_for_window_matching_point_size(
        self,
        point: dict[str, float],
        *,
        timeout: float,
        exclude_handles: set[int] | None = None,
    ) -> WindowInfo:
        required = {"window_width", "window_height"}
        if not required.issubset(point):
            raise AutomationError("校準資料缺少視窗尺寸，無法用尺寸尋找修改視窗。")
        calibrated_width = int(point.get("window_width", 0))
        calibrated_height = int(point.get("window_height", 0))
        if calibrated_width <= 0 or calibrated_height <= 0:
            raise AutomationError("校準視窗尺寸無效，無法用尺寸尋找修改視窗。")

        excluded = exclude_handles or set()
        deadline = time.monotonic() + timeout
        last_titles: list[str] = []
        while time.monotonic() < deadline:
            self.emergency.guard()
            candidates = [
                window
                for window in self.list_windows()
                if window.handle not in excluded
                and abs(window.width - calibrated_width) <= 2
                and abs(window.height - calibrated_height) <= 2
            ]
            if candidates:
                return candidates[0]
            last_titles = [window.title for window in self.list_windows()[:5]]
            time.sleep(0.05)

        raise AutomationError(
            "找不到尺寸符合校準資料的修改視窗；"
            f"校準尺寸：{calibrated_width}x{calibrated_height}；"
            f"目前前幾個視窗：{', '.join(last_titles)}"
        )

    def ensure_checkbox_checked(
        self,
        window: WindowInfo,
        point: dict[str, float],
    ) -> bool:
        self.emergency.guard()
        try:
            pyautogui = mouse_keys()
        except ImportError as exc:
            raise AutomationError(_part_missing(exc)) from exc
        focused = self.focus(window)
        self._validate_calibrated_window(focused, point)
        x, y = self.screen_point(focused, point)
        self._wait_point_clear(focused, x, y)
        self.emergency.guard()
        _, _, image = screen_photo(x - 7, y - 7, 15, 15)
        image = image.convert("L")
        bright_pixels = sum(pixel >= 150 for pixel in image.getdata())
        if bright_pixels >= 5:
            return False
        pyautogui.click(x, y)
        time.sleep(0.08)
        return True

    CHECKBOX_SETTLE_SECONDS = 1.5   # none found yet: read again (no click) this long

    def refresh_checkbox_checked(
        self,
        window: WindowInfo,
        point: dict[str, float],
        checkbox_key: str,
    ) -> int:
        """Restore the checked state using cTrader's REAL UIA ToggleState.

        * Unchecked -> click once, verify checked (1)
        * Checked -> click off, verify unchecked, click on, verify checked (2)

        The old "five bright pixels" test was fundamentally unreliable:
        an UNCHECKED cTrader box's white border passes that test. Use the
        unique nearby, semantically matching UIA CheckBox instead. When no
        reliable ToggleState is available, FAIL CLOSED rather than blindly
        clicking a live trading screen. Clicking the UIA control center also
        avoids a calibrated point on its bottom border.
        """
        if checkbox_key not in ("sl_checkbox", "tp_checkbox"):
            raise AutomationError(f"不支援的 cTrader 勾選框：{checkbox_key}")
        self.emergency.guard()
        try:
            pyautogui = mouse_keys()
            from pywinauto import Desktop
        except ImportError as exc:
            raise AutomationError("cTrader 勾選狀態讀取需要 pywinauto 與 pyautogui") from exc
        focused = self.focus(window)
        self._validate_calibrated_window(focused, point)
        target_x, target_y = self.screen_point(focused, point)
        label = "止損" if checkbox_key == "sl_checkbox" else "止盈"

        def scan():
            root = Desktop(backend="uia").window(handle=focused.handle)
            controls = root.descendants(control_type="CheckBox")
            matches, named, nearest = [], 0, None
            for ctrl in controls:
                name = (ctrl.window_text() or "").casefold().replace("-", " ")
                if checkbox_key == "sl_checkbox":
                    correct = ("stop loss" in name or "stoploss" in name
                               or "止損" in name or "止损" in name)
                else:
                    correct = ("take profit" in name or "takeprofit" in name
                               or "止盈" in name)
                if not correct:
                    continue
                named += 1
                rect = ctrl.rectangle()
                cx = (rect.left + rect.right) // 2
                cy = (rect.top + rect.bottom) // 2
                gap = max(abs(cx-target_x), abs(cy-target_y))
                nearest = gap if nearest is None else min(nearest, gap)
                # The existing calibrated point may be on the lower edge;
                # only accept a checkbox that is spatially very close.
                if gap > 42:
                    continue
                if not ctrl.is_enabled() or not ctrl.is_visible():
                    continue
                matches.append((ctrl, cx, cy))
            return matches, named, nearest

        def locate(settle=0.0):
            self.emergency.guard()
            try:
                deadline = time.monotonic() + settle
                matches, named, nearest = scan()
                while not matches and time.monotonic() < deadline:
                    # cTrader just brought to the front (e.g. started from
                    # the phone) can need a moment before UIA shows the box:
                    # READ again only - nothing is clicked until one is found.
                    time.sleep(0.15)
                    self.emergency.guard()
                    matches, named, nearest = scan()
                if len(matches) != 1:
                    seen = (f"畫面上有 {named} 個{label}勾選框，最近的離校準點 {nearest} px"
                            if named else f"畫面上讀不到{label}勾選框")
                    raise AutomationError(
                        f"cTrader {label}無法辨識唯一的勾選框（找到 {len(matches)} 個；{seen}）。"
                        "已停止填寫；請打開 cTrader 下單面板並重新校準。"
                    )
                ctrl, cx, cy = matches[0]
                toggle = int(ctrl.get_toggle_state())
                if toggle not in (0, 1):
                    raise AutomationError(
                        f"cTrader {label}勾選狀態不明（{toggle}），為避免誤切換已停止。"
                    )
                return ctrl, toggle, cx, cy
            except AutomationError:
                raise
            except Exception as exc:
                raise AutomationError(
                    f"無法可靠讀取 cTrader {label}勾選狀態，已停止填寫：{exc}"
                ) from exc

        # Reuse the SAME uniquely identified UIA checkbox between the
        # two clicks. The old flow re-enumerated all UIA checkboxes before
        # and after each click (5+ slow traversals per already-checked box).
        # A fast verified toggle isn't an unverified blind double-click.
        ctrl, current, x, y = locate(self.CHECKBOX_SETTLE_SECONDS)

        def wait_for(expected: int) -> None:
            nonlocal ctrl, x, y
            deadline = time.monotonic() + 1.2
            while True:
                self.emergency.guard()
                try:
                    observed = int(ctrl.get_toggle_state())
                except Exception:
                    # cTrader sometimes rebuilds a checkbox after toggling.
                    # Reacquire by its semantic label and calibrated location
                    # ONLY on a stale UIA element, not on every poll.
                    fresh, observed, fx, fy = locate()
                    if abs(fx - x) > 12 or abs(fy - y) > 12:
                        raise AutomationError(
                            f"cTrader {label}勾選框切換時移位，已停止。"
                        )
                    ctrl, x, y = fresh, fx, fy
                if observed not in (0, 1):
                    raise AutomationError(
                        f"cTrader {label}勾選狀態無法確定（{observed}）。"
                    )
                if observed == expected:
                    return
                if time.monotonic() >= deadline:
                    raise AutomationError(
                        f"cTrader {label}點擊後狀態未變成"
                        f"{'勾選' if expected else '未勾選'}；"
                        "已停止後續操作，請檢查校準位置。"
                    )
                time.sleep(0.025)

        def click_to(expected: int) -> None:
            nonlocal current
            if current == expected:
                raise AutomationError(
                    f"cTrader {label}狀態在操作期間變動，已取消以防誤按。"
                )
            self.emergency.guard()
            pyautogui.click(x, y)
            wait_for(expected)
            current = expected

        self._wait_point_clear(focused, x, y)
        if current:
            click_to(0)
            click_to(1)
            return 2
        click_to(1)
        return 1

    def hotkey(
        self,
        window: WindowInfo,
        *keys: str,
        interval: float = 0.04,
    ) -> None:
        self.emergency.guard()
        try:
            pyautogui = mouse_keys()
        except ImportError as exc:
            raise AutomationError(_part_missing(exc)) from exc
        self.focus(window)
        self.emergency.guard()
        if tuple(key.lower() for key in keys) == ("alt", "shift", "right"):
            self._send_alt_shift_right()
            time.sleep(0.12)
            return
        if not keys:
            return
        modifiers = keys[:-1]
        trigger = keys[-1]
        pressed: list[str] = []
        try:
            for key in modifiers:
                self.emergency.guard()
                pyautogui.keyDown(key)
                pressed.append(key)
            time.sleep(interval)
            self.emergency.guard()
            pyautogui.press(trigger)
        finally:
            for key in reversed(pressed):
                pyautogui.keyUp(key)
        time.sleep(0.12)

    def paste_text(self, window: WindowInfo, text: str) -> None:
        self.emergency.guard()
        try:
            pyautogui = mouse_keys()
            import pyperclip
        except ImportError as exc:
            raise AutomationError(_part_missing(exc)) from exc
        self.focus(window)
        self.emergency.guard()
        pyperclip.copy(str(text))
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.08)

    def press(self, window: WindowInfo, key: str) -> None:
        self.emergency.guard()
        try:
            pyautogui = mouse_keys()
        except ImportError as exc:
            raise AutomationError(_part_missing(exc)) from exc
        self.focus(window)
        self.emergency.guard()
        pyautogui.press(key)
        time.sleep(0.08)

    def _send_alt_shift_right(self) -> None:
        events = _alt_shift_right_events()
        inputs = (INPUT * len(events))(
            *[
                INPUT(
                    type=INPUT_KEYBOARD,
                    data=INPUTUNION(
                        ki=KEYBDINPUT(
                            wVk=virtual_key,
                            wScan=0,
                            dwFlags=flags,
                            time=0,
                            dwExtraInfo=0,
                        )
                    ),
                )
                for virtual_key, flags in events
            ]
        )
        sent = user32.SendInput(
            len(inputs),
            inputs,
            ctypes.sizeof(INPUT),
        )
        if sent != len(inputs):
            raise AutomationError(
                "Windows 未完整送出 Alt + Shift + → 快捷鍵。"
            )
        return True

    def show_marker(self, x: int, y: int, duration_ms: int = 2500) -> None:
        threading.Thread(
            target=self._show_native_marker,
            args=(x, y, duration_ms),
            daemon=True,
        ).start()

    def _show_native_marker(self, x: int, y: int, duration_ms: int) -> None:
        class_name = f"TradingHelperMarker_{threading.get_ident()}"
        def wndproc(hwnd, message, wparam, lparam):
            if message == WM_PAINT:
                paint = PAINTSTRUCT()
                hdc = user32.BeginPaint(hwnd, ctypes.byref(paint))
                pen = gdi32.CreatePen(PS_SOLID, 2, 0x000000FF)
                old_pen = gdi32.SelectObject(hdc, pen)
                old_brush = gdi32.SelectObject(hdc, gdi32.GetStockObject(5))
                gdi32.Ellipse(hdc, 3, 3, 15, 15)
                gdi32.SelectObject(hdc, old_brush)
                gdi32.SelectObject(hdc, old_pen)
                gdi32.DeleteObject(pen)
                user32.EndPaint(hwnd, ctypes.byref(paint))
                return 0
            if message == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, message, wparam, lparam)

        wndproc_ref = WNDPROC(wndproc)
        window_class = WNDCLASS()
        window_class.lpfnWndProc = wndproc_ref
        window_class.hInstance = ctypes.windll.kernel32.GetModuleHandleW(None)
        window_class.lpszClassName = class_name
        window_class.hCursor = user32.LoadCursorW(None, 32512)
        atom = user32.RegisterClassW(ctypes.byref(window_class))
        if not atom:
            return
        hwnd = user32.CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
            class_name,
            "",
            WS_POPUP,
            x - 9,
            y - 9,
            18,
            18,
            None,
            None,
            window_class.hInstance,
            None,
        )
        if not hwnd:
            user32.UnregisterClassW(class_name, window_class.hInstance)
            return
        user32.SetLayeredWindowAttributes(hwnd, 0x00000000, 255, LWA_COLORKEY)
        user32.SetWindowPos(hwnd, HWND_TOPMOST, x - 9, y - 9, 18, 18, 0x0010)
        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
        user32.UpdateWindow(hwnd)
        deadline = time.monotonic() + duration_ms / 1000
        message = wintypes.MSG()
        while time.monotonic() < deadline:
            while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                user32.TranslateMessage(ctypes.byref(message))
                user32.DispatchMessageW(ctypes.byref(message))
            time.sleep(0.01)
        user32.DestroyWindow(hwnd)
        user32.UnregisterClassW(class_name, window_class.hInstance)

    def read_number(self, window: WindowInfo, point: dict[str, float]) -> Decimal:
        self.emergency.guard()
        focused = self.focus(window)
        self._validate_calibrated_window(focused, point)
        x, y = self.screen_point(focused, point)
        # A calibrated box (e.g. MT5 Bid / Ask) is read almost whole: a little
        # inside its border, so wide prices are not cut and the 「/」 between
        # Bid and Ask stays out. Without a box: the old 150 px.
        first_width = 150
        try:
            if int(point.get("bounds_width", 0)) > 0:
                first_width = max(150, int(point["bounds_width"]) - 4)
        except (TypeError, ValueError):
            pass
        attempts = [
            (x, y, first_width, 70),
            (x, y + 22, 190, 100),
            (x, y + 35, 230, 125),
            (x + 35, y, 230, 95),
        ]
        last_error: AutomationError | None = None
        for target_x, target_y, width, height in attempts:
            try:
                return self._read_number_ocr(
                    target_x,
                    target_y,
                    width=width,
                    height=height,
                )
            except AutomationError as exc:
                last_error = exc
                continue
        if last_error is not None:
            raise last_error
        raise AutomationError(
            "無法從校準區域辨識價格。"
            "請把校準點放在成交價數字或懸浮觸發位置後重試。"
        )

    def see_quote(self, window: WindowInfo, point: dict[str, float]) -> None:
        """Is a price there? Only for pointing at the place: 「42650」 (US30,
        日經) has no decimals and counts too. Raises when there is none."""
        try:
            self.read_number(window, point)
            return
        except EmergencyStopped:
            raise
        except AutomationError:
            x, y = self.screen_point(window, point)
            width = max(150, int(point.get("bounds_width", 0) or 0) - 4)
            for text in self._read_text_candidates_ocr(x, y, width=width, height=70):
                if re.search(r"(?<![\d.,])(?:\d{1,3}(?:[ ,]\d{3})+|\d{4,7})(?![\d.,])", text):
                    return
            raise

    def read_number_candidates(
        self, window: WindowInfo, point: dict[str, float]
    ) -> list[Decimal]:
        """Collect nearby numeric candidates from one wide crop and variants."""
        self.emergency.guard()
        focused = self.focus(window)
        self._validate_calibrated_window(focused, point)
        x, y = self.screen_point(focused, point)
        # This rectangle covers the union of the four old overlapping crops.
        # One screenshot avoids repeating screen capture and OCR inference.
        return self._read_number_candidates_ocr(
            x + 18,y + 25,width=280,height=160,all_variants=True,
        )

    def read_account_number(
        self,
        window: WindowInfo,
        point: dict[str, float],
        *,
        expected_digits: str | None = None,
    ) -> str:
        self.emergency.guard()
        focused = self.focus(window)
        self._validate_calibrated_window(focused, point)
        x, y = self.screen_point(focused, point)
        expected = "".join(re.findall(r"\d+", str(expected_digits or "")))
        attempts = [
            (x, y, 190, 55),
            (x, y, 240, 70),
            (x, y, 300, 90),
        ]
        last_error: AutomationError | None = None
        best_candidate = ""
        for target_x, target_y, width, height in attempts:
            try:
                candidates = self._read_text_candidates_ocr(
                    target_x,
                    target_y,
                    width=width,
                    height=height,
                    expected_digits=expected or None,
                )
            except AutomationError as exc:
                last_error = exc
                continue
            digit_runs: list[str] = []
            for candidate in candidates:
                digit_runs.extend(re.findall(r"\d{3,}", candidate.replace(" ", "")))
            if expected:
                if expected in digit_runs:
                    return expected
                best_candidate = max(
                    [best_candidate, *digit_runs], key=len, default=""
                )
                continue
            if digit_runs:
                return max(digit_runs, key=len)
        if expected and best_candidate:
            return best_candidate
        if last_error:
            raise last_error
        raise AutomationError("無法從校準區域辨識帳號數字。")

    def read_number_near(
        self,
        window: WindowInfo,
        point: dict[str, float],
        expected: Decimal,
    ) -> Decimal:
        self.emergency.guard()
        focused = self.focus(window)
        self._validate_calibrated_window(focused, point)
        x, y = self.screen_point(focused, point)
        candidates = self._read_positioned_number_candidates_ocr(
            x,
            y + 10,
            width=160,
            height=80,
        )
        return _nearest_ocr_number(candidates, x, y, expected)

    def _read_positioned_number_candidates_ocr(
        self,
        target_x: int,
        target_y: int,
        *,
        width: int,
        height: int,
    ) -> list[tuple[Decimal, float, float]]:
        """Return OCR numbers with their screen-space centers preserved."""
        try:
            import cv2
            import numpy as np
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as exc:
            raise AutomationError(_part_missing(exc)) from exc

        self.emergency.guard()
        left, top, image = screen_photo(target_x - width // 2, target_y - height // 2, width, height)
        frame = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2BGR)
        frame = cv2.resize(frame, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        variants = [
            frame,
            cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR),
            cv2.cvtColor(
                cv2.threshold(
                    gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
                )[1],
                cv2.COLOR_GRAY2BGR,
            ),
        ]
        found: list[tuple[Decimal, float, float]] = []
        with WindowController._ocr_lock:
            if WindowController._ocr_engine is None:
                WindowController._ocr_engine = RapidOCR()
            for variant in variants:
                self.emergency.guard()
                result, _ = WindowController._ocr_engine(variant)
                if not result:
                    continue
                for item in result:
                    try:
                        box, raw_text = item[0], str(item[1])
                        xs = [float(point[0]) for point in box]
                        ys = [float(point[1]) for point in box]
                        center_x = left + (min(xs) + max(xs)) / 6.0
                        center_y = top + (min(ys) + max(ys)) / 6.0
                    except (IndexError, TypeError, ValueError):
                        continue
                    found.extend(
                        (value, center_x, center_y)
                        for value in _extract_decimal_candidates([raw_text])
                    )
        return found

    def read_hover_number(
        self, window: WindowInfo, point: dict[str, float]
    ) -> Decimal:
        self.emergency.guard()
        try:
            pyautogui = mouse_keys()
        except ImportError as exc:
            raise AutomationError(_part_missing(exc)) from exc
        focused = self.focus(window)
        self._validate_calibrated_window(focused, point)
        x, y = self.screen_point(focused, point)
        self._wait_point_clear(focused, x, y)
        pyautogui.moveTo(x, y, duration=0.08)
        time.sleep(0.55)
        self.emergency.guard()
        return self._read_number_ocr(x, y + 35, width=190, height=110)

    def warm_ocr(self) -> None:
        try:
            from rapidocr_onnxruntime import RapidOCR
            with WindowController._ocr_lock:
                if WindowController._ocr_engine is None:
                    WindowController._ocr_engine = RapidOCR()
        except Exception:
            return

    def _read_number_ocr(
        self,
        x: int,
        y: int,
        *,
        width: int = 150,
        height: int = 70,
    ) -> Decimal:
        return self._read_number_candidates_ocr(
            x,
            y,
            width=width,
            height=height,
        )[0]

    def _read_number_candidates_ocr(
        self,
        x: int,
        y: int,
        *,
        width: int = 150,
        height: int = 70,
        all_variants: bool = False,
    ) -> list[Decimal]:
        try:
            import cv2
            import numpy as np
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as exc:
            raise AutomationError(_part_missing(exc)) from exc

        self.emergency.guard()
        _, _, image = screen_photo(x - width // 2, y - height // 2, width, height)
        frame = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2BGR)
        frame = cv2.resize(frame, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        variants = [
            frame,
            cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR),
            cv2.cvtColor(
                cv2.threshold(
                    gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
                )[1],
                cv2.COLOR_GRAY2BGR,
            ),
        ]
        all_parsed: list[Decimal] = []
        with WindowController._ocr_lock:
            if WindowController._ocr_engine is None:
                WindowController._ocr_engine = RapidOCR()
            for variant in variants:
                self.emergency.guard()
                result, _ = WindowController._ocr_engine(variant)
                candidates = (
                    _join_thousand_groups(result)
                    + [str(item[1]) for item in result] if result else []
                )
                parsed = _extract_decimal_candidates(candidates)
                if parsed:
                    if not all_variants:
                        return parsed
                    all_parsed.extend(parsed)
        if all_parsed:
            return all_parsed
        raise AutomationError(
            "無法從校準區域辨識價格。"
            "請把校準點放在成交價數字或懸浮觸發位置後重試。"
        )

    def _read_text_candidates_ocr(
        self,
        x: int,
        y: int,
        *,
        width: int = 150,
        height: int = 70,
        expected_digits: str | None = None,
    ) -> list[str]:
        try:
            import cv2
            import numpy as np
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as exc:
            raise AutomationError(_part_missing(exc)) from exc

        self.emergency.guard()
        _, _, image = screen_photo(x - width // 2, y - height // 2, width, height)
        frame = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2BGR)
        frame = cv2.resize(frame, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        variants = [
            frame,
            cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR),
            cv2.cvtColor(
                cv2.threshold(
                    gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
                )[1],
                cv2.COLOR_GRAY2BGR,
            ),
        ]
        candidates: list[str] = []
        with WindowController._ocr_lock:
            if WindowController._ocr_engine is None:
                WindowController._ocr_engine = RapidOCR()
            for variant in variants:
                self.emergency.guard()
                result, _ = WindowController._ocr_engine(variant)
                if result:
                    variant_candidates = [str(item[1]) for item in result]
                    if expected_digits:
                        expected = "".join(
                            re.findall(r"\d+", str(expected_digits))
                        )
                        for candidate in variant_candidates:
                            digit_runs = re.findall(
                                r"\d{3,}", candidate.replace(" ", "")
                            )
                            if expected and expected in digit_runs:
                                return [expected]
                    candidates.extend(variant_candidates)
        if candidates:
            return candidates
        raise AutomationError("無法從校準區域辨識文字。")

    def _read_number_legacy(self, x: int, y: int) -> Decimal:
        candidates: list[str] = []

        try:
            from pywinauto import Desktop

            element = Desktop(backend="uia").from_point(x, y)
            candidates.extend(
                [
                    element.window_text(),
                    str(element.element_info.name or ""),
                    str(getattr(element.element_info, "rich_text", "") or ""),
                ]
            )
            try:
                candidates.append(str(element.get_value()))
            except Exception:
                pass
        except Exception:
            pass

        try:
            pyautogui = mouse_keys()
            import pyperclip

            self.emergency.guard()
            pyperclip.copy("")
            pyautogui.click(x, y)
            self.emergency.guard()
            pyautogui.hotkey("ctrl", "c")
            time.sleep(0.15)
            candidates.append(pyperclip.paste())
        except Exception:
            pass

        for candidate in candidates:
            match = re.search(r"(?<!\d)(\d[\d,]*\.?\d*)", str(candidate))
            if not match:
                continue
            try:
                return Decimal(match.group(1).replace(",", ""))
            except InvalidOperation:
                continue
        raise AutomationError(
            "無法讀取目前價格。請重新校準 MT5 的目前價格顯示位置。"
        )

    def _validate_calibrated_window(
        self, window: WindowInfo, point: dict[str, float]
    ) -> None:
        required = {"x_px", "y_px", "window_width", "window_height"}
        if not required.issubset(point):
            raise CalibrationMismatchError(
                "這個欄位使用舊版校準資料。請在目前視窗配置下重新校準。"
            )
        calibrated_width = int(point.get("window_width", 0))
        calibrated_height = int(point.get("window_height", 0))
        if (
            abs(window.width - calibrated_width) > 2
            or abs(window.height - calibrated_height) > 2
        ):
            self._raise_size_mismatch(window, point)

    def _raise_size_mismatch(
        self, window: WindowInfo, point: dict[str, float]
    ) -> None:
        calibrated_width = int(point.get("window_width", 0))
        calibrated_height = int(point.get("window_height", 0))
        raise CalibrationMismatchError(
            "平台視窗尺寸和校準時不同，為避免點錯位置已停止操作。\n"
            f"校準尺寸：{calibrated_width}×{calibrated_height}；"
            f"目前尺寸：{window.width}×{window.height}。\n"
            "重新綁定只會更新視窗名稱，不會更新欄位座標。"
            "請在目前尺寸下只重新校準這個欄位；其他黃框不用重做。"
        )

    def _refresh(self, handle: int) -> WindowInfo:
        for window in self.list_windows():
            if window.handle == handle:
                identity = self.bound_broker_identity(window)
                if identity is not None and self._window_pid(handle) != identity[1]:
                    raise AutomationError("操作中的平台視窗程序已改變，已停止。")
                return window
        raise AutomationError("自動操作期間目標視窗已關閉。")
