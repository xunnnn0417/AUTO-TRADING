"""A program run as administrator in front: Windows refuses the plain switch
and the shared-input one. 休市平倉 tried 29 times in vain (2026-12-29)."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from trading_helper import windows
from trading_helper.windows import AutomationError, WindowController, WindowInfo

PLATFORM, ADMIN, ITS_BOX, OWN = 123, 5, 124, 900
PIDS = {PLATFORM: 700, ITS_BOX: 700, ADMIN: 901, OWN: 1}


class FakeWindows:
    """Windows as measured on 2026-12-29: with an administrator program in
    front only a window that is being un-minimized gets the front, and the
    program that has the front may pass it on."""

    def __init__(self):
        self.front, self.locked = ADMIN, False
        self.own_gets_front = self.passed_on = self.created = True
        self.calls, self.alive = [], set()

    def GetForegroundWindow(self): return self.front
    def IsIconic(self, _h): return False
    def GetWindowThreadProcessId(self, handle, pid):
        if pid is not None:
            pid._obj.value = PIDS.get(int(handle), 0)
        return PIDS.get(int(handle), 0) + 1
    def AttachThreadInput(self, *_a): return 0          # access denied
    def BringWindowToTop(self, _h): return 0
    def SetForegroundWindow(self, handle):
        self.calls.append(("front", handle))
        if self.front == OWN and self.passed_on:
            self.front = handle
            return 1
        return 0
    def OpenInputDesktop(self, *_a): return 0 if self.locked else 1
    def CloseDesktop(self, _h): return 1
    def CreateWindowExW(self, *_a):
        if not self.created:
            return 0
        self.alive.add(OWN)
        return OWN
    def DestroyWindow(self, handle):
        self.alive.discard(handle)
        return 1
    def ShowWindow(self, handle, how):
        self.calls.append(("show", handle, how))
        if how == 9 and self.own_gets_front:
            self.front = handle
        return 1

    def shown(self):
        return [call[1:] for call in self.calls if call[0] == "show"]


class AdminProgramInFrontTests(unittest.TestCase):
    def setUp(self):
        self.stopped = False
        self.api, self.notes = FakeWindows(), []
        self.controller = WindowController(SimpleNamespace(guard=self._guard))
        self.window = WindowInfo(PLATFORM, "platform", 10, 20, 800, 600)
        self.controller._refresh = lambda _handle: self.window
        self.controller.window_program = lambda _handle: "helper.exe"

    def _guard(self):
        if self.stopped:
            raise AutomationError("緊急停止")

    def focus(self):
        with patch.object(windows, "user32", self.api), \
             patch.object(windows, "note_window_touch", self.notes.append):
            return self.controller._focus_now(self.window)

    def refused(self, words="無法取得焦點"):
        with self.assertRaisesRegex(AutomationError, words):
            self.focus()
        self.assertEqual(self.api.alive, set())      # nothing of LAB's stays behind

    def test_the_platform_gets_to_the_front_and_is_never_folded_away(self):
        self.assertEqual(self.focus(), self.window)
        self.assertEqual(self.api.front, PLATFORM)
        self.assertEqual(self.api.shown(), [(OWN, 7), (OWN, 9)])
        self.assertEqual(self.api.alive, set())
        self.assertIn("helper.exe", self.notes[0])

    def test_nobody_in_front_is_helped_as_well(self):
        self.api.front = 0
        self.focus()
        self.assertEqual(self.api.front, PLATFORM)

    def test_an_ordinary_program_in_front_needs_none_of_it(self):
        def allowed(handle):
            self.api.front = handle
            return 1
        self.api.SetForegroundWindow = allowed
        self.focus()
        self.assertEqual((self.api.shown(), self.notes), ([], []))

    def test_its_own_box_in_front_is_left_alone(self):
        self.api.front = ITS_BOX
        self.refused()
        self.assertEqual(self.api.shown(), [])

    def test_a_locked_screen_is_left_alone(self):
        self.api.locked = True
        self.refused("鎖定或休眠")
        self.assertEqual(self.api.shown(), [])

    def test_still_refused_stops_with_the_same_words_and_a_note_who_was_in_front(self):
        for name in ("own_gets_front", "passed_on", "created"):
            with self.subTest(name):
                self.api, self.notes = FakeWindows(), []
                setattr(self.api, name, False)
                self.refused(r"已停止。請先將平台切到前景再試。$")
                self.assertIn("helper.exe", self.notes[0])

    def test_a_stop_is_obeyed_and_leaves_nothing_behind(self):
        real = self.api.ShowWindow

        def stop_meanwhile(handle, how):
            self.stopped = True
            self.api.own_gets_front = False
            return real(handle, how)
        self.api.ShowWindow = stop_meanwhile
        self.refused("緊急停止")
        self.assertNotEqual(self.api.front, PLATFORM)


if __name__ == "__main__":
    unittest.main()
