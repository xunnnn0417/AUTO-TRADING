"""Keep otherwise-silent errors: pythonw has no console for Qt slot tracebacks.

Only local diagnostics are written (beside the other LAB diagnostics); nothing
is uploaded and no trading state is changed.
"""
from __future__ import annotations

import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

LOG_NAME = "unhandled-errors.log"
STALL_LOG_NAME = "gui-stall.log"
STALL_SECONDS = 2.0     # the window has not answered for this long
MAX_BYTES = 512 * 1024
# Only the real app (main.py) enables file output; offline tests that hit a
# recovery path must not write into the user's application-data folder.
_enabled = False


def log_path() -> Path:
    from .config import APP_DIR
    return Path(APP_DIR) / "diagnostics" / LOG_NAME


def record(context: str, exc_type=None, exc=None, tb=None, *, path: Path | None = None) -> None:
    """Append one traceback; never raises (it runs inside error handling)."""
    if path is None and not _enabled:
        return
    try:
        if exc_type is None:
            exc_type, exc, tb = sys.exc_info()
        target = path or log_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.stat().st_size > MAX_BYTES:
            target.replace(target.with_name(target.name + ".1"))
        text = "".join(traceback.format_exception(exc_type, exc, tb)) if exc_type else "(no exception)\n"
        stamp = datetime.now().isoformat(timespec="seconds")
        with target.open("a", encoding="utf-8") as handle:
            handle.write(f"[{stamp}] {context}\n{text}\n")
    except Exception:
        pass


def _append(target: Path, text: str) -> None:
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.stat().st_size > MAX_BYTES:
            target.replace(target.with_name(target.name + ".1"))
        with target.open("a", encoding="utf-8") as handle:
            handle.write(text)
    except Exception:
        pass


class StallWatch:
    """Writes down what the window was busy with whenever it stopped
    answering (a window that does not answer turns white in Windows).
    beat() runs in the GUI thread; check() in a thread of its own."""

    def __init__(self, path: Path, thread_id: int, clock=time.monotonic):
        self.path, self.thread_id, self.clock = path, thread_id, clock
        self.last = self.checked = clock()
        self.reported = None

    def beat(self) -> None:
        self.last = self.clock()

    def check(self) -> None:
        now = self.clock()
        asleep, self.checked = now - self.checked > 5.0, now
        if asleep:                       # the computer slept: not a stall
            self.last = now
        late = now - self.last
        if late >= STALL_SECONDS and self.reported is None:
            self.reported = self.last
            frame = sys._current_frames().get(self.thread_id)
            where = "".join(traceback.format_stack(frame)) if frame is not None else "(no stack)\n"
            _append(self.path, f"[{datetime.now().isoformat(timespec='seconds')}] window not answering for "
                               f"{late:.1f} s, busy with:\n{where}\n")
        elif self.reported is not None and late < STALL_SECONDS:
            _append(self.path, f"[{datetime.now().isoformat(timespec='seconds')}] answering again after "
                               f"{self.last - self.reported:.1f} s\n\n")
            self.reported = None


def watch_window(app) -> StallWatch:
    """Start StallWatch for the running Qt application (real app only)."""
    from PySide6.QtCore import QTimer
    watch = StallWatch(log_path().with_name(STALL_LOG_NAME), threading.get_ident())
    timer = QTimer(app)
    timer.timeout.connect(watch.beat)
    timer.start(250)

    def loop():
        while True:
            time.sleep(0.5)
            watch.check()
    threading.Thread(target=loop, name="window-stall-watch", daemon=True).start()
    app._stall_watch = watch
    return watch


def install() -> None:
    """Record uncaught errors from the GUI thread (incl. Qt slots) and workers."""
    global _enabled
    _enabled = True
    previous_hook = sys.excepthook

    def excepthook(exc_type, exc, tb):
        record("unhandled", exc_type, exc, tb)
        if sys.stderr is not None:
            previous_hook(exc_type, exc, tb)

    previous_thread_hook = threading.excepthook

    def thread_hook(args):
        name = getattr(args.thread, "name", "?")
        record(f"thread {name}", args.exc_type, args.exc_value, args.exc_traceback)
        if sys.stderr is not None:
            previous_thread_hook(args)

    sys.excepthook = excepthook
    threading.excepthook = thread_hook
