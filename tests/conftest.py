"""Safety net for EVERY test: no real mouse, keyboard or broker-window action.

Tests are offline. A test that forgets to replace a click / key press with a
fake must fail here with 「測試保護」 - never click a real cTrader / MT5
window (2026-11-27 a test pressed a real 全部平倉). A test may still put its
own fake in place (patch.object), which wins while the patch is active.
"""
from __future__ import annotations

import ctypes
import sys


class BlockedRealAction(RuntimeError):
    pass


def _blocked(name):
    def stub(*_args, **_kwargs):
        raise BlockedRealAction(f"測試保護：禁止真實操作 {name}（請在測試裡換成假的）")
    stub.__name__ = f"blocked_{name}"
    stub._test_guard = True
    return stub


# -- pyautogui: every mouse / keyboard action ---------------------------------
PYAUTOGUI_ACTIONS = (
    "click", "doubleClick", "tripleClick", "rightClick", "middleClick", "leftClick",
    "mouseDown", "mouseUp", "moveTo", "moveRel", "move", "dragTo", "dragRel", "drag",
    "scroll", "hscroll", "vscroll", "press", "keyDown", "keyUp", "hotkey",
    "typewrite", "write",
)
try:
    import pyautogui
    for _name in PYAUTOGUI_ACTIONS:
        if hasattr(pyautogui, _name):
            setattr(pyautogui, _name, _blocked(f"pyautogui.{_name}"))
except Exception:  # not installed: nothing to block
    pyautogui = None

# -- user32 input functions (any WinDLL("user32") / windll.user32) ------------
USER32_INPUT = ("SendInput", "mouse_event", "keybd_event", "SetCursorPos",
                "PostMessageW", "PostMessageA")
if sys.platform == "win32":
    _original_getattr = ctypes.CDLL.__getattr__
    _original_getitem = ctypes.CDLL.__getitem__

    def _is_user32(lib) -> bool:
        return "user32" in str(getattr(lib, "_name", "")).lower()

    def _guarded_getattr(self, name):
        if name in USER32_INPUT and _is_user32(self):
            stub = _blocked(f"user32.{name}")
            setattr(self, name, stub)
            return stub
        return _original_getattr(self, name)

    def _guarded_getitem(self, name):
        if name in USER32_INPUT and _is_user32(self):
            return _blocked(f"user32.{name}")
        return _original_getitem(self, name)

    ctypes.CDLL.__getattr__ = _guarded_getattr
    ctypes.CDLL.__getitem__ = _guarded_getitem
    for _name in USER32_INPUT:
        setattr(ctypes.windll.user32, _name, _blocked(f"user32.{_name}"))

# -- pywinauto: real clicks, typing and UIA actions on other windows ----------
PYWINAUTO_ACTIONS = {
    "pywinauto.base_wrapper.BaseWrapper": (
        "click_input", "double_click_input", "right_click_input", "press_mouse_input",
        "release_mouse_input", "drag_mouse_input", "wheel_mouse_input", "type_keys",
        "move_mouse_input"),
    "pywinauto.controls.uiawrapper.UIAWrapper": (
        "invoke", "select", "toggle", "set_value", "expand", "collapse"),
    "pywinauto.controls.uia_controls.ButtonWrapper": ("click", "toggle", "invoke"),
    "pywinauto.controls.uia_controls.EditWrapper": ("set_edit_text", "set_text", "set_value"),
}
_MOUSE = ("click", "double_click", "right_click", "press", "release", "move",
          "scroll", "wheel_click")


def _guard_module(module) -> None:
    """Block the actions of a pywinauto module once it is imported."""
    name = module.__name__
    for path, names in PYWINAUTO_ACTIONS.items():
        mod, cls = path.rsplit(".", 1)
        if mod != name or not hasattr(module, cls):
            continue
        klass = getattr(module, cls)
        for action in names:
            if action in vars(klass):
                setattr(klass, action, _blocked(f"{cls}.{action}"))
    if name == "pywinauto.mouse":
        for action in _MOUSE:
            if hasattr(module, action):
                setattr(module, action, _blocked(f"pywinauto.mouse.{action}"))
    if name == "pywinauto.keyboard":
        module.send_keys = _blocked("pywinauto.keyboard.send_keys")


_GUARDED = {path.rsplit(".", 1)[0] for path in PYWINAUTO_ACTIONS} | {
    "pywinauto.mouse", "pywinauto.keyboard"}


# pywinauto is imported lazily by the app (it starts COM): patch it the moment
# it loads instead of importing it here.
import importlib.abc  # noqa: E402


class _GuardFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname not in _GUARDED:
            return None
        for finder in sys.meta_path:
            if finder is self:
                continue
            spec = finder.find_spec(fullname, path, target) if hasattr(finder, "find_spec") else None
            if spec is not None and spec.loader is not None:
                exec_module = spec.loader.exec_module

                def guarded_exec(module, _exec=exec_module):
                    _exec(module)
                    _guard_module(module)
                spec.loader.exec_module = guarded_exec
                return spec
        return None


for _loaded in list(sys.modules.values()):
    if getattr(_loaded, "__name__", None) in _GUARDED:
        _guard_module(_loaded)
sys.meta_path.insert(0, _GuardFinder())


# -- the MT5 price-gap sampler starts a real (read-only) MT5 process: never in tests
class _NoSampler:
    def __init__(self, *_args, **_kwargs):
        self.rows, self.error = [], "測試中不讀 MT5"

    def stop(self):
        pass

    def nearest(self, *_args, **_kwargs):
        return None

    def around(self, *_args, **_kwargs):
        return []


try:
    import trading_helper.price_gap as _price_gap
    _price_gap.RealPriceGapSampler = _price_gap.PriceGapSampler
    _price_gap.PriceGapSampler = _NoSampler
    _price_gap.record = lambda *_a, **_k: None   # never write the user's app data
except Exception:
    pass

# -- diagnostics log lives in the user's app data: never written by tests
try:
    import trading_helper.pip_diag as _pip_diag
    _pip_diag.note = lambda *_a, **_k: None
except Exception:
    pass

# -- made-up window numbers must never reach a real program's settings
try:
    import trading_helper.fast_cores as _fast_cores
    _fast_cores.real_platform_window = _fast_cores.platform_window
    _fast_cores.platform_window = lambda *_a, **_k: None
except Exception:
    pass

# -- the operation timings live there too: test operations were mixed with the
#    user's real entries and closes in workflow_phase_timings.jsonl
try:
    import tempfile as _tempfile
    from pathlib import Path as _Path
    import trading_helper.gui as _gui
    _RealTimingStore, _user_data = _gui.LocalPhaseTimingStore, _Path(_gui.APP_DIR)
    _timing_dir = _Path(_tempfile.mkdtemp(prefix="lab-timings-test-"))
    _gui.LocalPhaseTimingStore = lambda path, *a, **k: _RealTimingStore(
        _timing_dir / _Path(path).name if _user_data in _Path(path).parents else path, *a, **k)
except Exception:
    pass

# -- MT5 quick-quote diagnostics also live in the user's app data
try:
    import trading_helper.automation as _automation
    _automation.note_quote_quick = lambda *_a, **_k: None
except Exception:
    pass

# -- 「今天的初始餘額」 asks with a modal box: offscreen nobody answers it and
#    the test hangs (seen at weekends). Tests that need it patch it themselves.
try:
    import trading_helper.gui as _gui
    _gui.TradingHelperApp._ask_overnight_day_start = lambda *_a, **_k: None
except Exception:
    pass

# -- 盈虧核對 (pnl-check.jsonl) lives in the user's app data too
try:
    import trading_helper.trade_pnl as _trade_pnl
    _trade_pnl.note_pnl_check = lambda *_a, **_k: None
except Exception:
    pass

# -- 選方案平倉 read times also live in the user's app data
try:
    import trading_helper.close_inventory as _close_inventory
    _close_inventory.note_read_time = lambda *_a, **_k: None
except Exception:
    pass

# -- which background read touched a platform window: user's app data too
try:
    import trading_helper.windows as _windows
    _windows.note_window_touch = lambda *_a, **_k: None
    # 「LAB 操作中」 (operation-busy.json) is read by other programs (the
    # Jarvis card): a test operation must not make them step aside.
    import tempfile as _tempfile
    from pathlib import Path as _Path
    _busy_dir = _Path(_tempfile.mkdtemp(prefix="lab-busy-test-"))
    _windows._busy_file = lambda: _busy_dir / "operation-busy.json"
except Exception:
    pass

# -- the made-up 方案 of the tests is one that has been set up: its windows
#    count as bound. (A first start is not: 填入 and 同步 then ask to bind
#    first - tests/test_setup_mistakes_20261226.py takes this away to see it.)
try:
    import trading_helper.config as _config
    for _platform in ("cTrader", "MT5"):
        _config.DEFAULT_CONFIG["platforms"][_platform]["window_bound"] = {"internal": True, "external": True}
except Exception:
    pass

# -- the full sync reads the real 場內 balance in parallel with the sheet:
#    tests turn it on themselves with a fake reader
try:
    import trading_helper.sheet_balance_sync as _sheet_balance_sync
    _sheet_balance_sync.SheetBalanceSync.PREFETCH = False
except Exception:
    pass

# -- all tests in ONE program (GitHub), hundreds of windows made and dropped:
#    1. A window given back with deleteLater() is really deleted after its test.
#       processEvents() alone never does it: each main window (~20 MB) stayed.
#    2. Python's automatic clean-up runs in whatever thread it is due in. In a
#       background thread (e.g. the one watching ESC) it deleted dropped windows
#       whose timers still ran; the next timer ended the whole program without a
#       word. Here it runs between tests, in the thread of the windows.
#    3. Should the program still end like that, the log says where.
#    (2026-12-28)
import faulthandler as _faulthandler  # noqa: E402
import gc as _gc  # noqa: E402
import unittest as _unittest  # noqa: E402

_original_run = _unittest.TestCase.run
_last_class = [None]
_gc.disable()
if "pytest" not in sys.modules:                 # pytest has its own
    _faulthandler.enable()


def _run_then_delete_windows(self, result=None):
    if type(self) is not _last_class[0] or _gc.get_count()[0] > 10_000:   # new objects since the last time
        _last_class[0] = type(self)
        _gc.collect()
    try:
        return _original_run(self, result)
    finally:
        core = sys.modules.get("PySide6.QtCore")
        app = core.QCoreApplication.instance() if core is not None else None
        if app is not None:
            app.sendPostedEvents(None, core.QEvent.Type.DeferredDelete)


_unittest.TestCase.run = _run_then_delete_windows
