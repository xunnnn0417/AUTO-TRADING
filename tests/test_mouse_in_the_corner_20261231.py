"""The mouse left in a corner of the screen must not stop LAB (2026-12-31:
「填入兩邊」 from the phone failed twice, the mouse lay at the top right).
pyautogui's own check stays the real one here; only the mouse place is made up."""
import ast
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pyautogui

import trading_helper
from trading_helper import windows
from trading_helper.windows import EmergencyStopped, WindowController

PACKAGE = Path(trading_helper.__file__).parent
WINDOW = SimpleNamespace(handle=1, title="cTrader", left=0, top=0, right=1920, bottom=1080,
                         width=1920, height=1080)


class Emergency:
    """Only the stop flag (the real one starts a thread that reads the keyboard)."""
    committed = False

    def __init__(self):
        self.event = threading.Event()

    def guard(self):
        if self.event.is_set():
            raise EmergencyStopped("緊急停止目前生效中。")


class MouseInTheCorner(unittest.TestCase):
    def setUp(self):
        before = pyautogui.FAILSAFE, pyautogui.PAUSE
        self.addCleanup(lambda: (setattr(pyautogui, "FAILSAFE", before[0]), setattr(pyautogui, "PAUSE", before[1])))
        pyautogui.FAILSAFE = True            # how the package comes
        self.done = []

        def action(name):
            def run(*args, **kwargs):
                pyautogui.failSafeCheck()    # what every real action does first
                self.done.append((name, args))
            return run
        for name in ("click", "doubleClick", "press", "hotkey", "moveTo"):
            self.patch(patch.object(pyautogui, name, action(name)))
        self.patch(patch("pyperclip.copy", lambda text: None))
        self.emergency = Emergency()
        self.windows = WindowController(self.emergency)
        for name, value in dict(focus=lambda w: w, _validate_calibrated_window=lambda *a: None,
                                screen_point=lambda w, p: (500, 400),
                                _wait_point_clear=lambda *a, **k: False).items():
            self.patch(patch.object(self.windows, name, value))

    def patch(self, patcher):
        patcher.start()
        self.addCleanup(patcher.stop)

    def corners(self):
        self.assertGreaterEqual(len(pyautogui.FAILSAFE_POINTS), 4)
        for corner in pyautogui.FAILSAFE_POINTS:
            with self.subTest(corner=corner), patch.object(pyautogui, "position", lambda at=corner: at):
                pyautogui.FAILSAFE = True
                self.done.clear()
                yield

    def test_the_package_alone_would_stop(self):
        for _ in self.corners():
            with self.assertRaises(pyautogui.FailSafeException):
                pyautogui.click(1, 1)
            self.assertEqual(self.done, [])

    def test_every_action_goes_through(self):
        point = {"x": .5, "y": .5}
        actions = {
            "click": lambda: self.windows.click(WINDOW, point),
            "right": lambda: self.windows.right_click(WINDOW, point),
            "type": lambda: self.windows.click_and_type(WINDOW, point, "1"),
            "paste": lambda: self.windows.paste_text(WINDOW, "1"),
            "press": lambda: self.windows.press(WINDOW, "enter"),
        }
        for _ in self.corners():
            for name, act in actions.items():
                with self.subTest(action=name):
                    pyautogui.FAILSAFE = True
                    self.done.clear()
                    act()
                    self.assertTrue(self.done)

    def test_stopping_still_stops_before_anything_is_clicked(self):
        self.emergency.event.set()
        for _ in self.corners():
            for act in (lambda: self.windows.click(WINDOW, {}), lambda: self.windows.right_click(WINDOW, {}),
                        lambda: self.windows.click_and_type(WINDOW, {}, "1"),
                        lambda: self.windows.press(WINDOW, "enter")):
                with self.assertRaises(EmergencyStopped):
                    act()
            self.assertEqual(self.done, [])

    def test_nobody_takes_the_package_directly(self):
        """A new click written with a plain 「import pyautogui」 would bring it back."""
        found = []
        for path in [*PACKAGE.glob("*.py"), PACKAGE.parent / "main.py"]:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module or ""] if isinstance(node, ast.ImportFrom) else \
                    [t.attr for t in node.targets if isinstance(t, ast.Attribute)] if isinstance(node, ast.Assign) else []
                found += [(path.name, name) for name in names if name.split(".")[0] == "pyautogui" or name == "FAILSAFE"]
        self.assertEqual(sorted(found), [("windows.py", "FAILSAFE"), ("windows.py", "pyautogui")])   # mouse_keys() itself
        self.assertIs(windows.mouse_keys(), pyautogui)
        self.assertFalse(pyautogui.FAILSAFE)


if __name__ == "__main__":
    unittest.main()
