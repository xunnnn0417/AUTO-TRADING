"""有持倉時 LAB 被關掉，就自動開回來 (使用者 2026-12-22).

2026-12-22 04:27 LAB was ended together with another program that had started
it, so the 05:43 休市平倉 never ran while both sides were still open.

Two halves, one file:
* RunState - inside LAB: writes down which 方案 hold a position and how LAB ended.
* run()    - the guard, a separate small process that LAB starts and keeps
             alive: LAB gone + a position held + not closed by the user
             -> open LAB again. It ends by itself when there is nothing left
             to guard; nothing is installed in Windows.

Neither half reads or touches a trading platform, and nothing here sends,
changes or closes an order: the guard only starts LAB, as its shortcut does.
Nothing here may name a file that only exists on the user's own computer.
Standard library only (the guard must start fast and never need Qt).
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

LAB_MUTEX = "Local\\HedgeAssistantTest"             # main.MUTEX_NAME
GUARD_MUTEX = "Local\\HedgeAssistantTestGuard"
STATE_NAME = "run-state.json"
REOPENED_NAME = "run-state-reopened.json"
LOG_NAME = "lab-guard.log"
STATE_SECONDS = 10          # LAB: how often the held 方案 are looked at
CHECK_SECONDS = 5           # guard: how often it looks whether LAB is there
KILLED_WAIT = 5             # gone without a word: open it at once
OUTSIDE_WAIT = 30           # closed from outside (a restart): its own start goes first
UPDATE_WAIT = 600           # LAB's own update replaces files, then starts LAB itself
START_WAIT = 90             # a start needs this long before it counts as failed
MAX_STARTS, STARTS_WINDOW = 3, 1800
GUARD_START_WAIT = 60       # LAB: a missing guard is started again at most this often
DONE_WAIT = 60              # guard: nothing to guard for this long -> it ends
# After an order was pressed 「沒有持倉」 is only believed once every read it can
# come from is newer than the order (position_status.KNOWN_SECONDS + a look).
AFTER_ORDER_WAIT = 200
SAVE_TRIES, SAVE_PAUSE = 20, 0.05
MAX_LOG_BYTES = 256 * 1024


def _read(path: Path) -> dict:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _write(path: Path, value: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


# ---- inside LAB ------------------------------------------------------------
class RunState:
    """run-state.json: {"pid", "exit", "at", "held": {方案: bool}}."""

    def __init__(self, app, path: Path):
        self.app, self.path = app, Path(path)
        # 持倉未確認 keeps the last sure answer, also from before a restart.
        held = _read(self.path).get("held")
        self.held = {str(k): v for k, v in held.items() if type(v) is bool} if isinstance(held, dict) else {}
        self.exit = "running"
        self._written = None
        self._order_at = None
        self._lock = threading.RLock()
        self.update()

    def update(self) -> None:
        """Every few seconds: only what LAB already knows, no platform read."""
        with self._lock:
            if self.exit != "running":
                return
            try:
                from .position_status import holding
                now = time.monotonic()
                if getattr(getattr(self.app, "emergency", None), "committed", False) is True:
                    self._order_at = now
                ordered = self._order_at is not None and now - self._order_at < AFTER_ORDER_WAIT
                names = list(self.app.profiles.names())
                rows = self.app.close_history.rows()
                for name in names:
                    try:
                        answer = holding(self.app, name, rows)
                    except Exception:
                        answer = None
                    if answer is True or (answer is False and not ordered):
                        self.held[name] = answer
                self.held = {name: value for name, value in self.held.items() if name in names}
            except Exception:
                pass                        # keep the last sure answer
            self._save()

    def order_pressed(self) -> None:
        """Right before the first order click (EmergencyController.on_commit): from
        here one side may be filled while nothing else knows it yet. Written by
        its own thread: never in the order's way."""
        if getattr(self.app, "_active_task_name", "") == "兩邊平倉":
            return
        threading.Thread(target=self._remember_order, args=(self.app.profiles.active_name,),
                         name="lab-guard-order", daemon=True).start()

    def _remember_order(self, name: str) -> None:
        with self._lock:
            if self.exit == "running":
                self._order_at = time.monotonic()
                self.held[name] = True
                self._save(SAVE_TRIES)

    def finish(self) -> None:
        """The main window closed: by the user, for an update, or from outside."""
        with self._lock:
            if self.exit == "running":
                self.exit = ("update" if getattr(self.app, "_allow_update_exit", False) is True
                             else "user" if getattr(self.app, "_user_closing", False) is True
                             else "outside")
                self._save(SAVE_TRIES)      # no later look would try again

    def _save(self, tries: int = 1) -> None:
        value = {"pid": os.getpid(), "exit": self.exit, "held": dict(self.held)}
        if value == self._written:
            return
        for left in range(tries, 0, -1):
            try:
                _write(self.path, dict(value, at=time.time()))
                self._written = value
                return
            except OSError:                 # e.g. a virus scan has the file open
                if left > 1:
                    time.sleep(SAVE_PAUSE)


def watch(app, folder: Path | None = None):
    """Started by main.py only (offline tests never write user data)."""
    try:
        from PySide6.QtCore import QTimer
        if folder is None:
            from .config import APP_DIR
            folder = APP_DIR
        # Kept on the window: Qt does not keep a plain Python object alive for
        # a connected method, the connections would silently be gone.
        state = app._lab_guard_state = RunState(app, Path(folder) / STATE_NAME)
        app.main_window_closed.connect(state.finish)
        app.emergency.on_commit.append(state.order_pressed)
        timer = QTimer(app)
        timer.setInterval(STATE_SECONDS * 1000)
        timer.timeout.connect(state.update)
        keeper = GuardKeeper(folder)
        timer.timeout.connect(keeper.tick)
        timer.start()
        state.keeper = keeper
        state.timer = timer
        # The phone connection needs some seconds after a start.
        QTimer.singleShot(15_000, app, lambda: announce(app, Path(folder)))
        return state
    except Exception:
        from . import crash_log
        crash_log.record("lab_guard.watch")
        return None


class GuardKeeper:
    """LAB's side of the guard: started when it is not there (never waits for
    it: Windows' own process service can take a moment)."""

    def __init__(self, folder: Path, *, running=None, starter=None, clock=time.monotonic):
        self.folder, self.clock = Path(folder), clock
        self.running = running or (lambda: mutex_held(GUARD_MUTEX))
        self.starter = starter or (lambda: threading.Thread(
            target=start_guard, args=(self.folder,), name="lab-guard-start", daemon=True).start())
        self.started = None

    def tick(self) -> None:
        now = self.clock()
        if self.started is not None and now - self.started < GUARD_START_WAIT:
            return
        try:
            if not self.running():
                self.started = now
                self.starter()
        except Exception:
            pass


def start_guard(folder: Path) -> None:
    root = Path(__file__).resolve().parent.parent
    try:
        launch(f'"{sys.executable}" -m trading_helper.lab_guard "{folder}"', root)
    except Exception as exc:
        note(folder, f"守門沒有啟動：{exc}")


def announce(app, folder: Path) -> None:
    """The guard opened LAB: say so on the computer and on the phone, once."""
    path = Path(folder) / REOPENED_NAME
    note = _read(path)
    if not note:
        return
    try:
        path.unlink()
    except OSError:
        return
    gone = note.get("gone")
    if not isinstance(gone, (int, float)) or not 0 <= time.time() - gone < 3600:
        return
    title = "LAB 剛才被關掉，已自動開回來"
    body = f"{datetime.fromtimestamp(gone):%H:%M} 被關掉時還有持倉：{'、'.join(note.get('held') or [])}"
    app._push_trade_message(title, body)
    app._flash_with_phone(title + "\n" + body, 8000, floating=True)


# ---- the guard -------------------------------------------------------------
def held_names(state: dict) -> list:
    held = state.get("held")
    return [str(name) for name, value in held.items() if value is True] if isinstance(held, dict) else []


def should_open(state: dict, gone_for: float, now: float, starts=()) -> bool:
    """LAB has been gone for `gone_for` seconds: open it again now?"""
    how = state.get("exit")
    if how not in ("running", "outside", "update") or not held_names(state):
        return False                        # closed by the user / nothing held / nothing known
    if gone_for < {"running": KILLED_WAIT, "outside": OUTSIDE_WAIT, "update": UPDATE_WAIT}[how]:
        return False
    recent = [at for at in starts if now - at < STARTS_WINDOW]
    return len(recent) < MAX_STARTS and (not recent or now - max(recent) >= START_WAIT)


def _kernel32():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenMutexW.restype = kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.OpenMutexW.argtypes = (ctypes.c_ulong, ctypes.c_int, ctypes.c_wchar_p)
    kernel.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    return kernel


def mutex_held(name: str = LAB_MUTEX) -> bool:
    """LAB (and the guard) hold one as long as they live; Windows drops it with
    them. Anything unexpected counts as running: never a second one."""
    kernel = _kernel32()
    handle = kernel.OpenMutexW(0x00100000, 0, name)     # SYNCHRONIZE
    if handle:
        kernel.CloseHandle(handle)
        return True
    return ctypes.get_last_error() != 2                 # ERROR_FILE_NOT_FOUND


def open_lab(root: Path) -> None:
    """With the Python that runs LAB (the guard has the same one): the start
    files differ, the downloaded package has its own (2026-12-23)."""
    python = Path(sys.executable).with_name("pythonw.exe")
    launch(f'"{python if python.is_file() else sys.executable}" "{Path(root) / "main.py"}"', root)


def launch(command: str, root: Path) -> None:
    """Started by Windows itself (WMI): a child of this process could be ended
    together with it, as LAB was on 2026-12-22."""
    try:
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        process = win32com.client.GetObject("winmgmts:").Get("Win32_Process")
        arguments = process.Methods_("Create").InParameters.SpawnInstance_()
        arguments.Properties_("CommandLine").Value = command
        arguments.Properties_("CurrentDirectory").Value = str(root)
        if process.ExecMethod_("Create", arguments).Properties_("ReturnValue").Value == 0:
            return
    except Exception:
        pass
    subprocess.Popen(command, cwd=str(root), creationflags=0x01000000)  # CREATE_BREAKAWAY_FROM_JOB


def note(folder: Path, text: str) -> None:
    try:
        path = Path(folder) / "diagnostics" / LOG_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > MAX_LOG_BYTES:
            path.replace(path.with_name(path.name + ".1"))
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")
    except OSError:
        pass


class Guard:
    def __init__(self, root: Path, folder: Path, *, running=mutex_held, opener=open_lab, clock=time.time):
        self.root, self.folder = Path(root), Path(folder)
        self.running, self.opener, self.clock = running, opener, clock
        self.gone_at = None                 # when LAB was first seen missing
        self.starts = []
        self.gave_up = False

    def done(self) -> bool:
        """LAB is gone and stays closed: nothing left to guard."""
        if self.gone_at is None or self.clock() - self.gone_at < DONE_WAIT:
            return False
        state = _read(self.folder / STATE_NAME)
        if not state:
            return False                    # not readable just now: not an answer
        return state.get("exit") not in ("running", "outside", "update") or not held_names(state)

    def check(self) -> bool:
        """One look; True when it opened LAB."""
        now = self.clock()
        if self.running():
            if self.gone_at is not None and self.starts:
                note(self.folder, "LAB 已經在執行。")
            self.gone_at, self.gave_up = None, False
            return False
        state = _read(self.folder / STATE_NAME)
        if self.gone_at is None:
            self.gone_at = now
            note(self.folder, f"LAB 不在（{state.get('exit')}），持倉中：{'、'.join(held_names(state)) or '無'}")
        if not should_open(state, now - self.gone_at, now, self.starts):
            recent = [at for at in self.starts if now - at < STARTS_WINDOW]
            if len(recent) >= MAX_STARTS and not self.gave_up:
                self.gave_up = True
                note(self.folder, f"{STARTS_WINDOW // 60} 分鐘內開了 {MAX_STARTS} 次都沒成功，先停一下。")
            return False
        self.starts = [at for at in self.starts if now - at < STARTS_WINDOW] + [now]
        try:
            _write(self.folder / REOPENED_NAME, {"gone": self.gone_at, "held": held_names(state)})
        except OSError:
            pass                            # only the notice is lost
        try:
            self.opener(self.root)
            note(self.folder, "有持倉，已重新開啟 LAB。")
        except Exception as exc:
            note(self.folder, f"重新開啟失敗：{exc}")
        return True


def run(folder: Path) -> None:
    """Until there is nothing to guard, or LAB's files changed (an update):
    the running LAB starts the new version."""
    kernel = _kernel32()
    mutex = kernel.CreateMutexW(None, 0, GUARD_MUTEX)
    if not mutex or ctypes.get_last_error() == 183:     # already guarding
        return
    here = Path(__file__).resolve()
    files = (here, here.with_name("__init__.py"))       # __init__: LAB's version

    def version():
        try:
            return [path.stat().st_mtime_ns for path in files]
        except OSError:
            return None
    started = version()
    guard = Guard(here.parent.parent, folder)
    note(folder, "守門開始。")
    while True:
        try:
            guard.check()
            # A changed file only matters while LAB is there to start the new one.
            if guard.done() or (guard.gone_at is None and version() != started):
                note(folder, "守門結束。")
                return
        except Exception as exc:
            note(folder, f"檢查失敗：{exc}")
        time.sleep(CHECK_SECONDS)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
