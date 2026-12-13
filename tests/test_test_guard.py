"""conftest.py safety net: real mouse / keyboard / window actions always fail."""
import ctypes
import sys
import unittest
from unittest.mock import patch

from conftest import BlockedRealAction


class TestGuardTests(unittest.TestCase):
    def test_pyautogui_actions_are_blocked(self):
        import pyautogui
        for name in ("click", "doubleClick", "press", "hotkey", "moveTo", "write"):
            with self.assertRaises(BlockedRealAction, msg=name):
                getattr(pyautogui, name)(1, 1)

    def test_a_test_may_still_use_its_own_fake(self):
        import pyautogui
        with patch.object(pyautogui, "click") as fake:
            pyautogui.click(1, 2)
        fake.assert_called_once_with(1, 2)
        with self.assertRaises(BlockedRealAction):   # guard is back afterwards
            pyautogui.click(1, 2)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_user32_input_is_blocked_on_every_handle(self):
        for user32 in (ctypes.windll.user32, ctypes.WinDLL("user32"),
                       ctypes.WinDLL("user32", use_last_error=True)):
            for name in ("SendInput", "mouse_event", "keybd_event", "SetCursorPos", "PostMessageW"):
                with self.assertRaises(BlockedRealAction, msg=name):
                    getattr(user32, name)(0)
        self.assertTrue(callable(ctypes.WinDLL("user32").GetForegroundWindow))  # reads still work

    def test_close_all_click_path_is_blocked(self):
        from trading_helper import close_both

        class Abort:
            def guard(self):
                pass
        import pyautogui
        # Precheck and the fresh read after focus must both reach the guarded click.
        states = iter([((100, 100, 200, 120), "Close 1")] * 2)
        with patch.object(close_both, "ctrader_close_all_state", side_effect=lambda w: next(states)):
            with self.assertRaises(BlockedRealAction):
                close_both.close_ctrader(type("C", (), {"focus": lambda self, m: m})(), "main", {},
                                         list, lambda h: 1, Abort(),
                                         lambda x, y: pyautogui.click(x, y))

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_pywinauto_actions_are_blocked_when_imported(self):
        try:
            from pywinauto.base_wrapper import BaseWrapper
            from pywinauto.controls.uia_controls import ButtonWrapper
            import pywinauto.keyboard as keyboard
            import pywinauto.mouse as mouse
        except Exception as exc:
            self.skipTest(f"pywinauto not available: {exc}")
        for func in (BaseWrapper.click_input, BaseWrapper.type_keys, ButtonWrapper.click,
                     ButtonWrapper.invoke, keyboard.send_keys, mouse.click):
            with self.assertRaises(BlockedRealAction):
                func(None)


if __name__ == "__main__":
    unittest.main()
