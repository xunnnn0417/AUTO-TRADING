"""LAB and the platforms stay off the slow cores. Real calls only touch this
test program; a platform's program is always a made-up number here."""
import ctypes
import inspect
import unittest
from ctypes import wintypes
from types import SimpleNamespace as NS
from unittest.mock import patch

import main
from trading_helper import fast_cores, ui_inspector

# conftest.py replaces it for every other test (not loaded by plain unittest).
REAL = getattr(fast_cores, "real_platform_window", fast_cores.platform_window)


def own_state(change=None):
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    call = kernel32.GetProcessInformation if change is None else kernel32.SetProcessInformation
    call.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    value = change or fast_cores._Throttling(1, 0, 0)
    assert call(kernel32.GetCurrentProcess(), 4, ctypes.byref(value), ctypes.sizeof(value))
    return value.control & 1, value.state & 1


class ThisProgramTests(unittest.TestCase):
    def test_windows_takes_the_request(self):
        before = own_state()
        self.addCleanup(lambda: own_state(fast_cores._Throttling(1, *before)))
        own_state(fast_cores._Throttling(1, 1, 1))          # as a program sent to the slow cores
        self.assertEqual(own_state(), (1, 1))
        self.assertTrue(fast_cores.this_program())
        self.assertEqual(own_state(), (1, 0))

    def test_an_older_windows_changes_nothing(self):
        for error in (AttributeError("SetProcessInformation"), OSError("refused")):
            with patch.object(fast_cores.ctypes, "WinDLL", side_effect=error):
                self.assertFalse(fast_cores.this_program())

    def test_a_refused_program_is_no_error(self):
        self.assertFalse(fast_cores._ask(0))                # Windows itself: never allowed

    def test_lab_asks_before_its_window_is_built(self):
        source = inspect.getsource(main.main)
        self.assertLess(source.index("fast_cores.this_program()"), source.index("TradingHelperApp()"))


class PlatformTests(unittest.TestCase):
    def setUp(self):
        self.asked = []
        self.pids = {11: 9001, 12: 9002}
        fast_cores._ASKED.clear()
        self.addCleanup(fast_cores._ASKED.clear)
        for target, name, fake in (
                (fast_cores, "_ask", lambda pid: self.asked.append(pid) or True),
                (fast_cores, "platform_window", REAL),
                (ui_inspector, "process_id_for_window", lambda handle: self.pids.get(handle, 0))):
            patcher = patch.object(target, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_once_per_platform_and_again_after_it_was_opened_anew(self):
        for _ in range(3):
            fast_cores.platform_window(11)
            fast_cores.platform_window(12)
        self.assertEqual(self.asked, [9001, 9002])
        self.pids[11] = 9003
        fast_cores.platform_window(11)
        self.assertEqual(self.asked, [9001, 9002, 9003])

    def test_no_window_or_an_error_never_reaches_the_entry(self):
        for handle in (None, "x", 99):
            fast_cores.platform_window(handle)
        self.assertEqual(self.asked, [])
        with patch.object(fast_cores, "_ask", side_effect=OSError("refused")):
            fast_cores.platform_window(11)

    def controller(self, *windows):
        from trading_helper.windows import WindowController, WindowInfo
        controller = WindowController(NS(guard=lambda: None))
        controller.find_all = lambda _pattern: [
            WindowInfo(handle, title, 0, 0, 100, 100) for handle, title in windows]
        return controller

    def test_every_way_to_find_a_platform_asks_for_it(self):
        both = self.controller((11, "A - cTrader 5.12.11"))
        both.find_broker_main("cTrader", platform="cTrader")
        self.assertEqual(self.asked, [9001])
        mt5 = self.controller((12, "1234567 - Broker-Demo"))
        found = mt5.find_broker_main_for_display("Broker", platform="MT5", expected_account="1234567")
        self.assertEqual((found.handle, self.asked), (12, [9001, 9002]))

    def test_a_window_that_is_not_the_one_platform_is_left_alone(self):
        from trading_helper.windows import AutomationError
        two = self.controller((11, "A - cTrader 5.12.11"), (12, "B - cTrader 5.12.11"))
        with self.assertRaises(AutomationError):
            two.find_broker_main("cTrader", platform="cTrader")
        self.assertEqual(self.asked, [])


if __name__ == "__main__":
    unittest.main()
