"""A window that stays frozen: where in Windows it is stuck is written down."""
import ctypes
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from trading_helper import crash_log, stall_detail


class DetailTimingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path, self.now, self.asked = Path(folder.name) / "gui-stall.log", [100.0], []

    def watch(self, detail):
        return crash_log.StallWatch(self.path, threading.get_ident(), clock=lambda: self.now[0], detail=detail)

    def run_for(self, watch, seconds):
        for _ in range(int(seconds * 2)):
            self.now[0] += 0.5
            watch.check()
            if watch.detail_thread is not None:
                watch.detail_thread.join(5)

    def test_short_stall_has_no_detail(self):
        watch = self.watch(lambda ident: self.asked.append(ident) or "x\n")
        self.run_for(watch, 4.5)
        self.assertEqual(self.asked, [])

    def test_long_stall_is_looked_at_twice_and_the_next_one_again(self):
        watch = self.watch(lambda ident: self.asked.append(ident) or "  HERE\n")
        self.run_for(watch, 40)
        self.assertEqual(self.asked, [threading.get_ident()] * 2)
        watch.beat()
        watch.check()
        self.run_for(watch, 6)
        self.assertEqual(len(self.asked), 3)
        text = self.path.read_text(encoding="utf-8")
        self.assertEqual(text.count("still not answering"), 3)
        self.assertIn("HERE", text)
        self.assertIn("answering again after 40.0 s", text)

    def test_detail_that_fails_or_never_ends_does_not_stop_the_watch(self):
        def broken(_ident):
            raise ValueError("no")
        watch = self.watch(broken)
        self.run_for(watch, 6)
        self.assertIn("could not be read: ValueError", self.path.read_text(encoding="utf-8"))
        watch.beat()
        watch.check()
        release = threading.Event()
        watch.detail = lambda _ident: release.wait(30) and "" or ""
        for _ in range(40):
            self.now[0] += 0.5
            watch.check()
        watch.beat()
        watch.check()
        self.assertEqual(self.path.read_text(encoding="utf-8").count("answering again"), 2)
        release.set()
        watch.detail_thread.join(5)


class WhereItIsStuckTests(unittest.TestCase):
    def test_waiting_thread_names_the_windows_call_and_keeps_running(self):
        ended = []
        thread = threading.Thread(target=lambda: (ctypes.WinDLL("kernel32").Sleep(1500), ended.append(True)))
        thread.start()
        time.sleep(0.4)
        text = stall_detail.describe(thread.ident)
        thread.join(5)
        self.assertEqual(ended, [True])
        self.assertIn("DelayExecution", text)
        self.assertRegex(text, r"blocked for [01]\.\d s")
        self.assertIn("python%d%d.dll" % sys.version_info[:2], text)
        self.assertIn("RtlUserThreadStart", text)            # walked all the way to the start
        self.assertNotIn("could not be read", text)

    def test_working_thread_is_said_to_be_working(self):
        stop = threading.Event()

        def work():
            while not stop.is_set():
                sum(range(2000))
        thread = threading.Thread(target=work)
        thread.start()
        try:
            for _ in range(3):
                self.assertTrue(stall_detail.native_stack(thread.ident))
        finally:
            stop.set()
            thread.join(5)

    def test_thread_that_is_gone(self):
        self.assertIn("window thread", stall_detail.describe(0x7FFFFFF0))


if __name__ == "__main__":
    unittest.main()
