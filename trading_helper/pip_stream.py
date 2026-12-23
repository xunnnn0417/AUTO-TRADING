"""Live video of 目前持倉 for the phone's Picture-in-Picture (display only).

The phone page used to paint the PiP video itself; iOS freezes a background
page when the phone is locked, so the floating window went black / stopped.
Here the computer renders the same 目前持倉 picture and ffmpeg turns it into a
short-segment HLS live stream. The phone only plays it, so the numbers keep
coming from the computer even while the page is frozen.

ffmpeg runs only while a phone asks for the stream and stops a minute after
the last request - or half an hour while a phone's PiP is open (`hold`): a
locked phone or a PiP swiped aside stops asking for minutes, and a stream
restarted from segment 0 was one its player could not join again (2026-12-08,
frozen / black PiP). A restart also continues the segment numbers and the
time stamps, so the phone's player sees the same live stream moving on.
Without ffmpeg nothing changes: the phone keeps its old in-page video.
"""
from __future__ import annotations

import glob
import os
import queue
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time

WIDTH, HEIGHT, FPS = 720, 400, 2
IDLE_SECONDS = 60
HOLD_SECONDS = 30 * 60   # while a phone's PiP is open but its player went quiet
# Playlist window: room for the phone to play PIP_BEHIND (app.js) seconds
# behind the newest picture. 3 s was too thin: every network hiccup ran the
# player dry and iOS paused it (2026-12-14). The lock-screen ±15 s buttons
# snap back to the live edge on the phone (pipLiveEdge).
LIST_SEGMENTS = 8
KEEP_SECONDS = 30  # old files stay on disk so a resumed player still finds them
SEGMENT = re.compile(r"(live\.m3u8|seg\d{5,9}\.ts)")
NUMBER = re.compile(r"seg(\d+)\.ts")


def find_ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if path:
        return path
    base = os.environ.get("LOCALAPPDATA", "")
    hits = glob.glob(os.path.join(base, "Microsoft", "WinGet", "Packages", "*FFmpeg*",
                                  "**", "bin", "ffmpeg.exe"), recursive=True) if base else []
    return sorted(hits)[-1] if hits else ""


_JOB: list = []        # Windows job: its programs end together with LAB


def _end_with_lab(proc) -> None:
    """LAB killed or crashed: Windows ends ffmpeg too (its silent audio has no
    end, so each time one was left running for good)."""
    try:
        import win32job
        if not _JOB:
            job = win32job.CreateJobObject(None, "")
            kind = win32job.JobObjectExtendedLimitInformation
            limits = win32job.QueryInformationJobObject(job, kind)
            limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(job, kind, limits)
            _JOB.append(job)
        win32job.AssignProcessToJobObject(_JOB[0], int(proc._handle))
    except Exception:
        pass        # the stream works without it


class PipStream:
    """render() -> raw BGRA bytes of WIDTH x HEIGHT (called on the GUI thread)."""

    def __init__(self, render, ffmpeg: str | None = None):
        self.render = render
        self.ffmpeg = find_ffmpeg() if ffmpeg is None else ffmpeg
        self.token = secrets.token_hex(16)
        self.proc = None
        self.dir = ""
        self.frames: queue.Queue = queue.Queue(maxsize=2)
        self.last_request = 0.0
        self.last_fetch = 0.0   # last playlist request from the phone's player
        self.writer = None
        self.hold = False        # a phone's PiP is open: wait longer before stopping
        # Segment numbers and time stamps start from the wall clock, so after a
        # LAB restart they go on past the old stream's (same address, see
        # remote_ui) instead of back to 0, which a player cannot join again.
        now = time.time()
        self.sequence = int(now * 2) % 1_000_000_000   # >1 a second: always past the old run's
        self.offset = now % 36000   # restarts add to it; far below the 26 h MPEG-TS wrap
        self._started = 0.0
        self._last_tick = 0.0    # diagnostics: LAB too busy to draw the picture

    @property
    def available(self) -> bool:
        return bool(self.ffmpeg)

    @property
    def path(self) -> str:
        return f"/pip/live/{self.token}/live.m3u8" if self.available else ""

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def read(self, token: str, name: str) -> bytes | None:
        """Bytes of a playlist / segment for an HTTP request, or None."""
        if not self.available or token != self.token or not SEGMENT.fullmatch(name):
            return None
        now = time.monotonic()
        if name == "live.m3u8" and self.last_fetch and now - self.last_fetch > 5:
            # The phone's player stopped asking for a while (PiP paused / phone asleep).
            from . import pip_diag
            pip_diag.note("pip_stream_resumed", gap_seconds=round(now - self.last_fetch, 1))
        if name == "live.m3u8":
            self.last_fetch = now
        self.last_request = now
        if not self.running:
            self.start()
        try:
            with open(os.path.join(self.dir, name), "rb") as handle:
                return handle.read()
        except OSError:
            return None

    def starting(self, token: str, name: str) -> bool:
        """The playlist right after a start: ffmpeg has not written it yet, ask
        again shortly. (read() used to sleep here on the GUI thread: LAB and
        everything pressed on the phone stood still 2-5 s, 2026-12-22.)"""
        return (name == "live.m3u8" and token == self.token and self.running
                and time.monotonic() - self._started < 4)

    def start(self) -> None:
        self.stop()
        self.dir = tempfile.mkdtemp(prefix="pipstream-")
        command = [
            self.ffmpeg, "-hide_banner", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{WIDTH}x{HEIGHT}", "-r", str(FPS), "-i", "-",
            # Silent audio: iOS keeps an audible video playing while the phone is
            # locked; a video-only one is paused (frozen / black PiP).
            "-re", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
            "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "32k",
            "-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency", "-pix_fmt", "yuv420p",
            "-g", str(FPS), "-keyint_min", str(FPS), "-sc_threshold", "0",
            "-output_ts_offset", f"{self.offset:.3f}",
            "-f", "hls", "-hls_time", "1", "-hls_list_size", str(LIST_SEGMENTS), "-hls_delete_threshold", str(KEEP_SECONDS),
            "-start_number", str(self.sequence),
            "-hls_flags", "delete_segments+independent_segments+omit_endlist",
            "-hls_segment_filename", os.path.join(self.dir, "seg%05d.ts"),
            os.path.join(self.dir, "live.m3u8"),
        ]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, creationflags=flags)
        _end_with_lab(self.proc)
        self._started = time.monotonic()
        self._last_tick = 0.0
        self.frames = queue.Queue(maxsize=2)
        self.writer = threading.Thread(target=self._write, args=(self.proc, self.frames), daemon=True)
        self.writer.start()

    def _write(self, proc, frames) -> None:
        """Feed ffmpeg exactly FPS frames a second on its own clock, repeating
        the newest picture. The pictures are drawn on the GUI thread; when it
        is busy for a few seconds the video used to stop, the phone's player
        ran dry and reloaded the stream - the PiP went black for a moment.
        Now the picture only holds still and the video keeps flowing.

        The video clock must never fall behind the wall clock: the silent
        audio runs in real time (-re), and a video that lost a few seconds
        (this thread delayed, e.g. busy Python) stayed behind for good - the
        phone kept reaching the live edge, waited 6 s and reloaded (black
        flash), more often the longer it ran. Missed ticks are therefore made
        up at once with the newest picture (same picture, nothing visible)."""
        period = 1.0 / FPS
        started = time.monotonic()
        written = 0               # frames sent since start
        frame = None
        while proc.poll() is None:
            due = started + written * period
            try:
                item = frames.get(timeout=max(0.0, due - time.monotonic()))
                if item is None:
                    break
                frame = item
                continue          # a newer picture: still wait for the next tick
            except queue.Empty:
                pass
            if frame is None:
                started = time.monotonic()   # nothing drawn yet: the clock starts later
                time.sleep(period / 2)
                continue
            behind = int((time.monotonic() - started) / period) + 1 - written
            count = max(1, min(behind, FPS * 30))   # the rest next round, at once
            if behind > FPS:
                from . import pip_diag
                pip_diag.note("pip_writer_caught_up", seconds=round(behind / FPS, 1))
            try:
                for _ in range(count):
                    proc.stdin.write(frame)
                    written += 1
                proc.stdin.flush()
            except (OSError, ValueError):
                break

    def tick(self) -> None:
        """Called FPS times a second on the GUI thread."""
        if not self.running:
            return
        if time.monotonic() - self.last_request > (HOLD_SECONDS if self.hold else IDLE_SECONDS):
            from . import pip_diag
            pip_diag.note("pip_stream_stopped_idle", held=self.hold)
            self.stop()
            return
        now = time.monotonic()
        last, self._last_tick = self._last_tick, now
        if last and now - last > 2.0:
            # The video keeps flowing (same picture) but its numbers stood
            # still this long: LAB's window was busy. For 「子母畫面卡住」.
            from . import pip_diag
            pip_diag.note("pip_picture_held", seconds=round(now - last, 1))
        frame = self.render()
        if not frame:
            return
        try:
            self.frames.put_nowait(frame)
        except queue.Full:
            try:
                self.frames.get_nowait()   # drop the oldest; live view only
            except queue.Empty:
                pass
            try:
                self.frames.put_nowait(frame)
            except queue.Full:
                pass

    def _carry_on(self) -> None:
        """Where the next ffmpeg continues: after the last segment written and
        after the time this one ran (real time: the silent audio is -re)."""
        numbers = []
        try:
            numbers = [int(m.group(1)) for m in map(NUMBER.fullmatch, os.listdir(self.dir)) if m]
        except OSError:
            pass
        self.sequence = max([self.sequence, *(n + 1 for n in numbers)])
        if self._started:
            # +1 s: never overlap the last segment; well below the 26 h MPEG-TS wrap.
            self.offset = (self.offset + time.monotonic() - self._started + 1) % 72000
            self._started = 0.0

    def stop(self) -> None:
        """Ended at once: the silent audio has no end, so ffmpeg never ended by
        itself and every stop held LAB's window for the 2 s it was given."""
        proc, self.proc = self.proc, None
        if proc is not None:
            try:
                self.frames.put_nowait(None)
            except queue.Full:
                pass
            proc.kill()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            try:
                proc.stdin.close()      # after it ended: never waits for the writer
            except (OSError, ValueError):
                pass
            self._carry_on()
        if self.dir:
            shutil.rmtree(self.dir, ignore_errors=True)
            self.dir = ""
