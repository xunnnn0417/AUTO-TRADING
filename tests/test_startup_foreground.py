"""Foreground requests use fake native calls; no real window is activated."""
import unittest
from unittest.mock import MagicMock, patch

import main


class StartupForegroundTests(unittest.TestCase):
    def test_open_requests_foreground_once_without_changing_window_flags(self):
        window = MagicMock()
        window.winId.return_value = 123
        with patch("trading_helper.platform_launch.bring_back", return_value=True) as bring_back:
            main.show_main_window(window)
        window.show.assert_called_once_with()
        window.raise_.assert_called_once_with()
        window.activateWindow.assert_called_once_with()
        bring_back.assert_called_once_with(123)
        window.setWindowFlag.assert_not_called()

    def test_runtime_handover_grants_only_the_launched_process(self):
        with patch.object(main.ctypes.windll, "user32") as api:
            main.allow_foreground(456)
            api.AllowSetForegroundWindow.assert_called_once_with(456)

    def test_invalid_or_denied_foreground_permission_does_not_break_startup(self):
        with patch.object(main.ctypes.windll, "user32") as api:
            for pid in (None, -1, 0, MagicMock()):
                main.allow_foreground(pid)
            api.AllowSetForegroundWindow.assert_not_called()
            api.AllowSetForegroundWindow.side_effect = OSError("denied")
            main.allow_foreground(456)
            window = MagicMock()
            window.winId.return_value = 123
            with patch("trading_helper.platform_launch.bring_back", return_value=False):
                main.show_main_window(window)
            window.show.assert_called_once()

    def test_existing_instance_targets_the_owned_modal_when_main_is_disabled(self):
        def pid(_hwnd, target):
            target._obj.value = 42
            return 10
        def path(_handle, _flags, buffer, _size):
            buffer.value = r"C:\runtime\pythonw.exe"
            return True
        with patch.object(main.ctypes.windll, "user32") as api, \
             patch.object(main.ctypes.windll, "kernel32") as kernel, \
             patch("trading_helper.platform_launch.bring_back", return_value=True) as bring_back:
            api.IsWindowVisible.return_value = True
            api.IsWindowEnabled.side_effect = lambda hwnd: hwnd == 200
            api.GetWindowTextW.side_effect = lambda _h, buf, _n: setattr(buf, "value", "對沖小幫手")
            api.GetClassNameW.side_effect = lambda _h, buf, _n: setattr(buf, "value", "Qt6101QWindowIcon")
            api.GetWindowThreadProcessId.side_effect = pid
            api.GetLastActivePopup.return_value = 200
            api.EnumWindows.side_effect = lambda callback, _arg: callback(100, 0)
            kernel.OpenProcess.return_value = 1
            kernel.QueryFullProcessImageNameW.side_effect = path
            self.assertTrue(main.focus_running_instance())
            bring_back.assert_called_once_with(200)
            api.ShowWindow.assert_called_once_with(200, 9)
