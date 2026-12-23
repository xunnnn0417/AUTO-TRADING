"""Phone PiP keeps updating (2026-12-14): a pause from a network hiccup no
longer mutes it, each phone page keeps its own 「PiP open」, the automatic
open asks for one tap, and the stream address survives a LAB restart."""
from collections import deque
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

from trading_helper.remote_control import MobileServer, RemoteStore
from trading_helper.remote_mobile import ASSETS, JS


class PauseKeepsTheSoundTests(unittest.TestCase):
    """Runs the phone's own 「waiting」 / 「pause」 handlers."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.engine = QJSEngine()
        script = ASSETS["/app.js"][1]
        handlers = script[script.index('v.addEventListener("waiting",'):script.index("try{if(navigator.mediaSession){")]
        result = self.engine.evaluate('''
            var now = 100000, notes = [], plays = 0, refuse = false, yieldSetting = true;
            Date.now = () => now;
            var v = {muted: false, readyState: 4, on: {},
                     addEventListener(name, f) { this.on[name] = f; },
                     play() { plays++; return {catch(f) { if (refuse) f(); }}; }};
            var pip = {video: v};
            function pipActive() { return true; }
            function pipNote(reason) { notes.push(reason); }
            function pipAutoMute() { return yieldSetting; }
            function pipMeta() {}
            function pipResume() {}
            function setTimeout() {}
        ''' + handlers)
        self.assertFalse(result.isError(), result.toString())

    def run_js(self, code):
        result = self.engine.evaluate(code)
        self.assertFalse(result.isError(), result.toString())
        return result

    def test_a_pause_right_after_the_video_ran_dry_plays_on_with_the_sound(self):
        self.run_js('v.on.waiting(); now += 3000; v.on.pause();')
        self.assertFalse(self.run_js('v.muted').toBool())
        self.assertEqual(self.run_js('plays').toInt(), 1)
        self.assertEqual(self.run_js('notes.join()').toString(), "waiting,paused_stall")

    def test_a_pause_with_nothing_buffered_is_the_network_too(self):
        self.run_js('v.readyState = 2; v.on.pause();')
        self.assertFalse(self.run_js('v.muted').toBool())

    def test_another_apps_sound_still_gets_the_sound(self):
        self.run_js('v.on.waiting(); now += 60000; v.on.pause();')
        self.assertTrue(self.run_js('v.muted').toBool())
        self.assertTrue(self.run_js('pip.autoMuted').toBool())
        self.assertEqual(self.run_js('notes.join()').toString(), "waiting,paused")

    def test_when_ios_will_not_play_on_the_sound_is_given_away(self):
        self.run_js('refuse = true; v.on.waiting(); v.on.pause();')
        self.assertTrue(self.run_js('v.muted').toBool())
        self.assertEqual(self.run_js('notes.join()').toString(), "waiting,paused_stall,paused")


class AutomaticOpenTests(unittest.TestCase):
    def test_the_automatic_open_asks_for_one_tap_to_keep_updating_when_locked(self):
        start = JS.index("pip.autoTried=true")
        opened = JS[start:JS.index("return ok;}", start)]
        self.assertIn("pip.autoMuted=true", opened)
        self.assertIn("點一下畫面，鎖定時也會繼續更新", opened)
        self.assertIn("if(v.muted&&pipKeep())", opened)

    def test_each_page_names_itself_when_it_reports_its_pip(self):
        self.assertIn('{type:"pip_silent",on,active,page:pip.page}', JS)
        self.assertIn("page:Math.random().toString(36).slice(2,10)", JS)


class PipOpenPerPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = RemoteStore(Path(self.temp.name) / "remote.db")
        self.server = MobileServer(self.store, ASSETS)
        self.store.authorized = lambda _device: True

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def phone(self):
        sock = type("Socket", (), {"_mobile_messages": deque(maxlen=31), "close": MagicMock()})()
        self.server.sockets[sock] = "device"
        return sock

    def report(self, sock, page, active, silent=False):
        payload = dict(type="pip_silent", on=silent, active=active, page=page)
        with patch("trading_helper.pip_diag.note"):
            self.server._message(sock, json.dumps(payload))

    def test_an_old_tab_saying_not_open_does_not_cancel_the_open_pip(self):
        pip_page, old_tab = self.phone(), self.phone()
        self.report(pip_page, "pippage1", True, silent=True)
        self.report(old_tab, "oldtab22", False)
        self.assertTrue(self.server.pip_active)
        self.assertTrue(self.server.pip_silent)
        self.report(pip_page, "pippage1", False)
        self.assertFalse(self.server.pip_active)
        self.assertFalse(self.server.pip_silent)

    def test_a_locked_phone_still_counts_for_half_an_hour(self):
        pip_page, other = self.phone(), self.phone()
        self.report(pip_page, "pippage1", True)
        self.server.sockets.pop(pip_page)
        self.server._pip_gone(pip_page)
        self.report(other, "control9", False)
        self.assertTrue(self.server.pip_active)
        later = time.monotonic() + MobileServer.PIP_PAGE_SECONDS + 1
        with patch("trading_helper.remote_control.time.monotonic", return_value=later):
            self.report(other, "control9", False)
        self.assertFalse(self.server.pip_active)

    def test_a_page_from_before_page_ids_is_kept_per_connection(self):
        first, second = self.phone(), self.phone()
        with patch("trading_helper.pip_diag.note"):
            self.server._message(first, json.dumps(dict(type="pip_silent", on=False, active=True)))
            self.server._message(second, json.dumps(dict(type="pip_silent", on=False, active=False)))
        self.assertTrue(self.server.pip_active)


class SameStreamAddressTests(unittest.TestCase):
    def test_a_lab_restart_keeps_the_stream_address(self):
        from trading_helper.pip_stream import PipStream
        from trading_helper.remote_ui import keep_pip_address
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        made = []
        for _ in range(2):                      # two LAB starts, one phone-remote store
            store = RemoteStore(Path(temp.name) / "mobile-remote.sqlite3")
            stream = PipStream(lambda: b"", ffmpeg="ffmpeg")
            keep_pip_address(store, stream)
            made.append(stream.token)
            store.db.close()
        self.assertRegex(made[0], r"^[a-f0-9]{32}$")
        self.assertEqual(made[0], made[1])
        self.assertEqual(stream.path, f"/pip/live/{made[0]}/live.m3u8")

    def test_a_damaged_saved_address_is_replaced(self):
        from trading_helper.pip_stream import PipStream
        from trading_helper.remote_ui import keep_pip_address
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = RemoteStore(Path(temp.name) / "mobile-remote.sqlite3")
        self.addCleanup(store.db.close)
        store.set_setting("pip_stream_token", "../not-a-token")
        stream = PipStream(lambda: b"", ffmpeg="ffmpeg")
        keep_pip_address(store, stream)
        self.assertRegex(stream.token, r"^[a-f0-9]{32}$")
        self.assertEqual(store.setting("pip_stream_token"), stream.token)


if __name__ == "__main__":
    unittest.main()
