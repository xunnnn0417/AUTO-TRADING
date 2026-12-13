"""Phone PiP: the 現價 label keeps its side near 進場, and the computer stream
keeps flowing while the GUI thread is busy. Offline only."""
import queue
import threading
import time
import unittest
import unittest.mock

from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

from trading_helper import pip_stream
from trading_helper.live_pnl_view import place_now_label
from trading_helper.remote_mobile import ASSETS

# 進場 label 100 wide at 100..200 (dot of entry at 150), 現價 label 90 wide.
ENTRY = dict(zero=150, entry_x=100, entry_w=100, now_w=90, lo=0, hi=400, gap=10)


def place(now, previous):
    e = ENTRY
    return place_now_label(e["zero"], now, e["entry_x"], e["entry_w"], e["now_w"],
                           e["lo"], e["hi"], e["gap"], previous)


class NowLabelSideTests(unittest.TestCase):
    def test_price_ticking_around_entry_keeps_the_label_still(self):
        x, side = place(160, None)
        self.assertEqual((x, side), (210, "right"))
        for now in (149, 140, 151, 120, 158, 101):          # wiggles under 進場
            self.assertEqual(place(now, side), (210, "right"), now)

    def test_label_changes_side_only_once_it_fits_on_the_other_side(self):
        for now in (99, 60, 46):                  # dot past 進場, label would still overlap
            self.assertEqual(place(now, "right"), (210, "right"), now)
        self.assertEqual(place(45, "right"), (0, "left"))       # fits freely on the left
        for now in (140, 160, 201, 254):
            self.assertEqual(place(now, "left"), (0, "left"), now)
        self.assertEqual(place(255, "left"), (210, "right"))    # fits freely on the right

    def test_away_from_entry_it_follows_the_dot(self):
        self.assertEqual(place(320, "left"), (275, "right"))

    def test_no_room_on_the_kept_side_uses_the_other(self):
        e = dict(ENTRY, hi=280)
        x, side = place_now_label(e["zero"], 160, e["entry_x"], e["entry_w"], e["now_w"],
                                  e["lo"], e["hi"], e["gap"], "right")
        self.assertEqual((x, side), (0, "left"))


class PhoneNowLabelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_phone_page_uses_the_same_rule(self):
        script = ASSETS['/app.js'][1]
        start = script.index('function lpNowPlace(')
        engine = QJSEngine()
        result = engine.evaluate(script[start:script.index('var pip={', start)])
        self.assertFalse(result.isError(), result.toString())
        for now, previous in ((160, None), (140, "right"), (99, "right"), (46, "right"),
                              (45, "right"), (160, "left"), (201, "left"), (254, "left"),
                              (255, "left"), (320, "left")):
            js = engine.evaluate(f'lpNowPlace(150,{now},100,100,90,0,400,10,{previous!r}'
                                 .replace("None", "null") + ')')
            self.assertEqual([js.property(0).toNumber(), js.property(1).toString()],
                             list(place(now, previous)), (now, previous))
        self.assertIn('lpNowPlace(zero,now,ex,ew,nw,0,W,10,lpPaint.side)', script)
        self.assertIn('lpNowPlace(z,nx,ex,ew,pw,L,L+w,6,pip.nowSide)', script)


class SteadyStreamTests(unittest.TestCase):
    def test_writer_repeats_the_last_picture_while_the_gui_is_busy(self):
        writes = []

        class Stdin:
            def write(self, frame):
                writes.append((time.monotonic(), frame))

            def flush(self):
                pass

        class Proc:
            stdin = Stdin()
            done = False

            def poll(self):
                return 0 if self.done else None

        proc, frames = Proc(), queue.Queue(maxsize=2)
        stream = pip_stream.PipStream(lambda: b"", ffmpeg="")
        writer = threading.Thread(target=stream._write, args=(proc, frames), daemon=True)
        writer.start()
        frames.put(b"A")                    # one picture, then the GUI "freezes"
        time.sleep(2.2)
        frames.put(b"B")
        time.sleep(0.8)
        frames.put(None)
        writer.join(2)
        proc.done = True
        self.assertFalse(writer.is_alive())
        pictures = [frame for _at, frame in writes]
        self.assertGreaterEqual(pictures.count(b"A"), 3)         # kept flowing, not stopped
        self.assertIn(b"B", pictures)
        seconds = writes[-1][0] - writes[0][0]
        self.assertLessEqual(len(writes), seconds * pip_stream.FPS + 2)   # paced, no burst

    def test_a_delayed_writer_makes_up_the_lost_time(self):
        """The silent audio runs in real time; the video must not fall behind
        it after the writer thread was held up (phone reloaded = black PiP)."""
        writes = []

        class Stdin:
            def write(self, frame):
                if not writes:
                    time.sleep(1.6)          # this thread held up once
                writes.append(frame)

            def flush(self):
                pass

        class Proc:
            stdin = Stdin()

            def poll(self):
                return None

        frames = queue.Queue(maxsize=2)
        stream = pip_stream.PipStream(lambda: b"", ffmpeg="")
        writer = threading.Thread(target=stream._write, args=(Proc(), frames), daemon=True)
        frames.put(b"A")
        started = time.monotonic()
        with unittest.mock.patch("trading_helper.pip_diag.note"):
            writer.start()
            time.sleep(2.6)
            elapsed = time.monotonic() - started
            frames.put(None)
            writer.join(2)
        self.assertFalse(writer.is_alive())
        expected = elapsed * pip_stream.FPS
        self.assertGreaterEqual(len(writes), expected - 1)    # caught up with the clock
        self.assertLessEqual(len(writes), expected + 2)        # and not ahead of it


if __name__ == "__main__":
    unittest.main()
