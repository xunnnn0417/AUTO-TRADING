import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from trading_helper.pip_stream import HEIGHT, SEGMENT, WIDTH, PipStream, find_ffmpeg
from trading_helper.remote_control import MobileServer, RemoteStore
from trading_helper.remote_mobile import ASSETS, JS
import test_mobile_remote as phone_tests


class PipStreamTests(unittest.TestCase):
    def test_without_ffmpeg_nothing_is_offered(self):
        stream = PipStream(lambda: b"", ffmpeg="")
        self.assertEqual(stream.path, "")
        self.assertIsNone(stream.read(stream.token, "live.m3u8"))

    def test_only_its_own_token_and_file_names_are_served(self):
        stream = PipStream(lambda: b"", ffmpeg="ffmpeg")
        with patch.object(stream, "start") as start:
            self.assertIsNone(stream.read("0" * 32, "live.m3u8"))
            self.assertIsNone(stream.read(stream.token, "../secret.txt"))
            start.assert_not_called()
        self.assertEqual(stream.path, f"/pip/live/{stream.token}/live.m3u8")

    def test_stops_after_a_minute_without_requests(self):
        stream = PipStream(lambda: b"x", ffmpeg="ffmpeg")
        with patch.object(PipStream, "running", True), patch.object(stream, "stop") as stop:
            stream.last_request = time.monotonic() - 61
            stream.tick()
        stop.assert_called_once()

    def test_an_open_phone_pip_keeps_the_stream_for_half_an_hour(self):
        stream = PipStream(lambda: b"x", ffmpeg="ffmpeg")
        stream.hold = True
        with patch.object(PipStream, "running", True), patch.object(stream, "stop") as stop:
            stream.last_request = time.monotonic() - 61
            stream.tick()
            stop.assert_not_called()
            stream.last_request = time.monotonic() - 31 * 60
            stream.tick()
        stop.assert_called_once()

    def test_a_restart_continues_segment_numbers_and_time(self):
        """A player that slept must see the same live stream moving on, not
        one restarted from segment 0 at time 0 (frozen / black PiP)."""
        stream = PipStream(lambda: b"x", ffmpeg="ffmpeg")
        value = lambda command, name: command[command.index(name) + 1]
        with patch("trading_helper.pip_stream.subprocess.Popen") as popen,              patch("trading_helper.pip_stream.threading.Thread"):
            popen.return_value.poll.return_value = None
            stream.start()
            first = popen.call_args[0][0]
            number = int(value(first, "-start_number"))
            Path(stream.dir, f"seg{number + 41:05d}.ts").write_bytes(b"")
            Path(stream.dir, f"seg{number + 42:05d}.ts").write_bytes(b"")
            stream._started -= 30
            stream.stop()
            stream.start()
            second = popen.call_args[0][0]
            stream.stop()
        self.assertEqual(value(second, "-start_number"), str(number + 43))
        self.assertGreaterEqual(float(value(second, "-output_ts_offset")),
                                float(value(first, "-output_ts_offset")) + 31.0)
        self.assertTrue(SEGMENT.fullmatch("seg123456.ts"))   # past 99999 segments too

    def test_after_a_lab_restart_numbers_and_time_go_on_past_the_old_stream(self):
        """A new LAB (same stream address) starts from the wall clock: past
        everything the old one wrote, never back to segment 0 (2026-12-14)."""
        with patch("trading_helper.pip_stream.time.time", return_value=1_765_700_000.0):
            old = PipStream(lambda: b"x", ffmpeg="ffmpeg")
        written = old.sequence + 600            # ran ten minutes: at most one segment a second
        with patch("trading_helper.pip_stream.time.time", return_value=1_765_700_000.0 + 601):
            new = PipStream(lambda: b"x", ffmpeg="ffmpeg")
        self.assertGreater(new.sequence, written)
        self.assertGreaterEqual(new.offset, old.offset + 600)
        self.assertLess(new.offset, 36000)
        self.assertTrue(SEGMENT.fullmatch(f"seg{new.sequence:05d}.ts"))

    def test_the_playlist_leaves_the_phone_room_to_stay_behind_the_newest_picture(self):
        from trading_helper import pip_stream
        self.assertGreaterEqual(pip_stream.LIST_SEGMENTS, 6)
        self.assertIn("var PIP_BEHIND=4,PIP_LAG=6;", JS)

    def test_closing_pip_clears_the_lock_screen_line_and_unloads_the_video(self):
        self.assertIn("function pipRelease(v)", JS)
        self.assertIn("navigator.mediaSession.metadata=null", JS)
        self.assertIn("const pipLeft=()=>{v.muted=true;pipRelease(v);", JS)
        # The open page reloads it, muted, for the next PiP.
        self.assertIn("if(!v.dataset.hls&&state&&state.pip_stream)pipUseStream(v);", JS)

    def test_phone_prefers_the_computer_stream(self):
        self.assertIn("function pipUseStream(v)", JS)
        self.assertIn("v.src=url", JS)

    @unittest.skipUnless(find_ffmpeg(), "ffmpeg not installed")
    def test_real_ffmpeg_produces_a_live_playlist(self):
        stream = PipStream(lambda: b"\x20" * (WIDTH * HEIGHT * 4))
        stream.last_request = time.monotonic()
        stream.start()
        try:
            for _ in range(10):
                stream.tick()
                time.sleep(0.5)
            playlist = stream.read(stream.token, "live.m3u8")
            self.assertIn(b"#EXTM3U", playlist)
            segment = [line for line in playlist.decode().splitlines() if line.endswith(".ts")][-1]
            self.assertTrue(stream.read(stream.token, segment))
        finally:
            folder = stream.dir
            began = time.monotonic()
            proc = stream.proc
            stream.stop()                       # LAB's window is not held up
            took = time.monotonic() - began
        self.assertLess(took, 0.5)
        self.assertIsNotNone(proc.poll())       # no ffmpeg left behind
        self.assertFalse(os.path.exists(folder))


class PipStreamNeverHoldsLabTests(unittest.TestCase):
    def test_the_first_playlist_request_does_not_wait(self):
        stream = PipStream(lambda: b"x", ffmpeg="ffmpeg")
        with patch("trading_helper.pip_stream.subprocess.Popen") as popen,\
                patch("trading_helper.pip_stream.threading.Thread"):
            popen.return_value.poll.return_value = None
            began = time.monotonic()
            self.assertIsNone(stream.read(stream.token, "live.m3u8"))
            self.assertLess(time.monotonic() - began, 0.5)
            self.assertTrue(stream.starting(stream.token, "live.m3u8"))
            self.assertFalse(stream.starting("0" * 32, "live.m3u8"))
            self.assertFalse(stream.starting(stream.token, "seg00001.ts"))
            stream._started -= 4
            self.assertFalse(stream.starting(stream.token, "live.m3u8"))
            stream.stop()


class PipStreamRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = RemoteStore(Path(self.temp.name) / "remote.db")
        self.server = MobileServer(self.store, ASSETS)
        self.server.start(port=0)

    def tearDown(self):
        self.server.stop()
        self.qtapp.processEvents()
        self.store.db.close()
        self.temp.cleanup()

    http = phone_tests.MobileTransportTests.http

    def test_stream_route_serves_playlist_with_media_types(self):
        class Fake:
            def read(self, token, name):
                return b"#EXTM3U" if token == "a" * 32 else None

            def starting(self, token, name):
                return False
        self.server.pip_stream = Fake()
        status, headers, body = self.http(path="/pip/live/" + "a" * 32 + "/live.m3u8")
        self.assertEqual((status, body), (200, b"#EXTM3U"))
        self.assertEqual(headers["Content-Type"], "application/vnd.apple.mpegurl")
        self.assertIn("media-src 'self'", headers["Content-Security-Policy"])
        self.assertEqual(self.http(path="/pip/live/" + "b" * 32 + "/live.m3u8")[0], 404)
        self.assertEqual(self.http(path="/pip/live/" + "a" * 32 + "/x.ts")[0], 404)

    def test_a_stream_still_starting_answers_as_soon_as_it_is_there(self):
        asked = []
        class Fake:
            def read(self, token, name):
                asked.append(name)
                return b"#EXTM3U" if len(asked) > 3 else None

            def starting(self, token, name):
                return True
        self.server.pip_stream = Fake()
        status, _headers, body = self.http(path="/pip/live/" + "a" * 32 + "/live.m3u8")
        self.assertEqual((status, body, len(asked)), (200, b"#EXTM3U", 4))

    def test_an_ffmpeg_that_ends_at_once_is_started_once_per_request(self):
        starts = []
        class Fake:
            running = False
            def read(self, token, name):
                starts.append(name)
                self.running = len(starts) == 1     # alive for the first look only
                return None

            def starting(self, token, name):
                was, self.running = self.running, False
                return was
        self.server.pip_stream = Fake()
        self.assertEqual(self.http(path="/pip/live/" + "a" * 32 + "/live.m3u8")[0], 404)
        self.assertEqual(len(starts), 1)

    def test_long_segment_names_reach_the_stream(self):
        """Segment numbers come from the wall clock now (up to 9 digits)."""
        class Fake:
            def read(self, token, name):
                return b"ts" if name == "seg530850000.ts" else None
        self.server.pip_stream = Fake()
        status, headers, body = self.http(path="/pip/live/" + "a" * 32 + "/seg530850000.ts")
        self.assertEqual((status, body), (200, b"ts"))
        self.assertEqual(headers["Content-Type"], "video/mp2t")


if __name__ == "__main__":
    unittest.main()
