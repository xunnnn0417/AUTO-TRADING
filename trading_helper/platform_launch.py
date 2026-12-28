"""開啟平台: remember how a bound cTrader / MT5 window was started, and
start it again later. Read-only towards the platforms: it only starts the
program (never clicks, never trades) and reads process / window data."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

OFFICIAL = "official"      # 官方 cTrader
BROKER = "broker"          # 券商版 cTrader (e.g. GooeyTrade cTrader)
MT5 = "mt5"

_PROFILE = re.compile(r'/startup-profile\s*=\s*"?([0-9A-Fa-f]+)"?', re.IGNORECASE)


def _wmi_processes(names: tuple[str, ...]) -> list[dict[str, Any]]:
    """[{pid, exe, cmd}] of running processes with these exe names."""
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    try:
        wmi = win32com.client.GetObject("winmgmts:")
        where = " OR ".join(f"Name='{name}'" for name in names)
        rows = wmi.ExecQuery(
            f"select ProcessId,ExecutablePath,CommandLine from Win32_Process where {where}")
        return [{"pid": int(row.ProcessId), "exe": str(row.ExecutablePath or ""),
                 "cmd": str(row.CommandLine or "")} for row in rows]
    finally:
        rows = wmi = None       # let go of them first: a crash inside Windows otherwise, now and then
        pythoncom.CoUninitialize()


def file_description(exe: str) -> str:
    try:
        import win32api
        lang, page = win32api.GetFileVersionInfo(exe, "\\VarFileInfo\\Translation")[0]
        return str(win32api.GetFileVersionInfo(
            exe, f"\\StringFileInfo\\{lang:04x}{page:04x}\\FileDescription") or "").strip()
    except Exception:
        return ""


def command_tail(cmd: str) -> str:
    """Everything after the (quoted or plain) program path."""
    cmd = cmd.strip()
    if cmd.startswith('"'):
        end = cmd.find('"', 1)
        return cmd[end + 1:].strip() if end > 0 else ""
    parts = cmd.split(None, 1)
    return parts[1].strip() if len(parts) > 1 else ""


def profile_from_tail(tail: str) -> tuple[str, str]:
    """(hex, decoded name) of cTrader's /startup-profile, or ("", "")."""
    match = _PROFILE.search(tail or "")
    if not match:
        return "", ""
    raw = match.group(1)
    try:
        return raw.upper(), bytes.fromhex(raw).decode("utf-8")
    except ValueError:
        return raw.upper(), raw


def info_from_process(exe: str, cmd: str, platform: str) -> dict[str, Any]:
    tail = command_tail(cmd)
    if "MT5" in platform.upper():
        return {"exe": exe, "tail": tail, "kind": MT5, "profile": "", "profile_hex": "", "brand": ""}
    profile_hex, profile = profile_from_tail(tail)
    description = file_description(exe)
    brand = re.sub(r"\s*ctrader\s*$", "", description, flags=re.IGNORECASE).strip()
    return {"exe": exe, "tail": f'/startup-profile="{profile_hex}"' if profile_hex else "",
            "kind": BROKER if brand else OFFICIAL, "profile": profile,
            "profile_hex": profile_hex, "brand": brand}


def program_name(pid: int) -> str:
    """File name of a running program in lower case, e.g. 「terminal64.exe」
    ("" = it cannot be told; nothing is decided from that). Read only."""
    return os.path.basename(program_path(pid)).lower()


def program_version(path: str) -> int:
    """The first number of a program file's version (0 = cannot be told)."""
    try:
        import win32api
        return int(win32api.GetFileVersionInfo(path, "\\")["FileVersionMS"]) >> 16
    except Exception:
        return 0


def program_path(pid: int) -> str:
    if not pid:
        return ""
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, int(pid))     # QUERY_LIMITED_INFORMATION
        if not handle:
            return ""
        try:
            size = wintypes.DWORD(520)
            buffer = ctypes.create_unicode_buffer(520)
            if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                return ""
            return buffer.value
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return ""


_BROWSERS = ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "arc.exe")


def not_the_desktop_program(platform: str, pid: int, title: str) -> str:
    """The window carries the platform's name but is not the program this
    works on: its web version in a browser, MT4, a folder ("" = fine, or it
    cannot be told). It was bound or calibrated and failed later."""
    program = program_name(pid)
    named = re.search(r"MetaTrader|MT5" if "MT5" in platform.upper() else r"cTrader|GooeyTrade",
                      str(title or ""), re.IGNORECASE)
    if program in _BROWSERS and named:
        return (f"這是瀏覽器裡的網頁，小幫手按不到網頁版的 {platform}。"
                f"請到券商網站下載電腦版的 {platform}，安裝好、登入後再來一次。")
    # (a logged-in MT4 is titled like MT5 and its program is terminal.exe, as an old MT5's)
    # (and the server of an MT5 may be called 「Broker-MT4」)
    if "MT5" in platform.upper():
        named_4 = re.search(r"MetaTrader\s*4|\bMT4\b", str(title or ""), re.IGNORECASE)
        version = program_version(program_path(pid)) if named_4 or program == "terminal.exe" else 0
        if version == 4 or (named_4 and version != 5):
            return "這是 MT4，小幫手只能用 MT5。請安裝券商的 MT5，登入後再來一次。"
    if program in ("explorer.exe", "notepad.exe") and named:
        return f"點到的不是 {platform}，是別的程式（{program}）。請點 {platform} 的視窗。"
    return ""


def opened_as_admin(pid: int) -> bool:
    """Windows lets no ordinary program press or read a program that was
    opened as administrator: every click is dropped without a word. True only
    when that is certain (and this program is not one itself). Read only."""
    if not pid:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        if ctypes.windll.shell32.IsUserAnAdmin():
            return False
        kernel32, advapi32 = ctypes.WinDLL("kernel32"), ctypes.WinDLL("advapi32")
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        advapi32.OpenProcessToken.argtypes = (
            wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
        advapi32.GetTokenInformation.argtypes = (
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
        process = kernel32.OpenProcess(0x1000, False, int(pid))     # QUERY_LIMITED_INFORMATION
        if not process:
            return False
        token = wintypes.HANDLE()
        try:
            if not advapi32.OpenProcessToken(process, 0x0008, ctypes.byref(token)):     # TOKEN_QUERY
                return False
            elevated, size = wintypes.DWORD(), wintypes.DWORD()
            return bool(advapi32.GetTokenInformation(
                token, 20, ctypes.byref(elevated), 4, ctypes.byref(size)) and elevated.value)   # TokenElevation
        finally:
            if token:
                kernel32.CloseHandle(token)
            kernel32.CloseHandle(process)
    except Exception:
        return False


def as_admin_text(platform: str) -> str:
    return (f"這個 {platform} 是用「系統管理員」身分開的，Windows 不讓小幫手讀它、按它。"
            f"請把 {platform} 關掉，直接點兩下它的圖示重新打開（不要用右鍵的「以系統管理員身分執行」）。"
            "如果每次都這樣：在圖示上按右鍵 → 內容 → 相容性，取消「以系統管理員身分執行此程式」。")


def launch_info_for_pid(pid: int, platform: str) -> dict[str, Any] | None:
    """How the process behind a bound window was started (None if unknown)."""
    if not pid:
        return None
    for row in _wmi_processes(("cTrader.exe", "terminal64.exe", "terminal.exe")):
        if row["pid"] == pid and row["exe"]:
            return info_from_process(row["exe"], row["cmd"], platform)
    return None


def describe(info: dict[str, Any] | None) -> str:
    """「官方 cTrader・設定檔「Lark 考試」」 etc."""
    if not info:
        return ""
    if info.get("kind") == MT5:
        return f"MT5・{Path(info.get('exe', '')).parent.name}"
    label = "官方 cTrader" if info.get("kind") == OFFICIAL else f"券商版 cTrader（{info.get('brand')}）"
    profile = info.get("profile")
    return f"{label}・" + (f"設定檔「{profile}」" if profile else "沒有設定檔")


def key(info: dict[str, Any]) -> tuple[str, str]:
    """Same key = same program instance (MT5: one per folder)."""
    exe = os.path.normcase(os.path.normpath(str(info.get("exe", ""))))
    if info.get("kind") == MT5:
        return exe, ""
    return exe, str(info.get("profile_hex", "")).upper()


def running() -> dict[tuple[str, str], list[int]]:
    """{key: [pid, ...]} of cTrader / MT5 programs running now."""
    found: dict[tuple[str, str], list[int]] = {}
    for row in _wmi_processes(("cTrader.exe", "terminal64.exe", "terminal.exe")):
        if not row["exe"]:
            continue
        kind = MT5 if Path(row["exe"]).name.lower().startswith("terminal") else OFFICIAL
        tail = command_tail(row["cmd"])
        hex_ = "" if kind == MT5 else profile_from_tail(tail)[0]
        found.setdefault(key({"exe": row["exe"], "kind": kind, "profile_hex": hex_}), []).append(row["pid"])
    return found


def start(info: dict[str, Any]) -> None:
    """Start the program exactly like its shortcut did."""
    exe = str(info.get("exe", ""))
    if not exe or not Path(exe).is_file():
        raise FileNotFoundError(exe)
    tail = str(info.get("tail", "")).strip()
    command = f'"{exe}"' + (f" {tail}" if tail else "")
    startup = None
    if hasattr(subprocess, "STARTUPINFO"):
        # Ask for a window that shows without taking the focus (programs
        # may ignore it; the GUI then puts the user's window back in front).
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 4          # SW_SHOWNOACTIVATE
    subprocess.Popen(command, cwd=str(Path(exe).parent), close_fds=True,
                     startupinfo=startup,
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))


def keep_foreground(on: bool) -> bool:
    """While platforms start, stop other programs from pulling their window
    to the front (LockSetForegroundWindow). The user's own clicks and Alt
    still switch windows. Best effort: False when Windows refuses."""
    try:
        import ctypes
        return bool(ctypes.windll.user32.LockSetForegroundWindow(1 if on else 2))
    except Exception:
        return False


def foreground_window() -> int:
    """Top-level window the user is working in now (0 = unknown). A Qt menu
    popup resolves to the window that owns it."""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = int(user32.GetForegroundWindow() or 0)
        return int(user32.GetAncestor(hwnd, 3) or hwnd) if hwnd else 0  # GA_ROOTOWNER
    except Exception:
        return 0


def bring_back(hwnd: int, platform_hwnd: int = 0) -> bool:
    """Put the user's window back in front of a platform window that just
    jumped up. Never minimizes the platform (calibration / balance reading
    need it on screen) and never sends keys or clicks to it. Best effort."""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        if not hwnd or not user32.IsWindow(hwnd):
            return False
        front = int(user32.GetForegroundWindow() or 0)
        me = ctypes.windll.kernel32.GetCurrentThreadId()
        other = int(user32.GetWindowThreadProcessId(front, None) or 0) if front else 0
        attached = bool(other and other != me and user32.AttachThreadInput(me, other, True))
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(me, other, False)
        if int(user32.GetForegroundWindow() or 0) == hwnd:
            return True
        if platform_hwnd and user32.IsWindow(platform_hwnd):
            # Windows refused: at least send the platform behind the others
            # without activating it (it stays its size, not minimized).
            user32.SetWindowPos(platform_hwnd, 1, 0, 0, 0, 0,   # HWND_BOTTOM
                                0x0001 | 0x0002 | 0x0010)        # NOSIZE|NOMOVE|NOACTIVATE
        return False
    except Exception:
        return False


def maximize(hwnd: int) -> bool:
    """Make an opened platform window full screen (not minimized: reading
    needs it on screen). True when it was changed."""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        if not hwnd or not user32.IsWindow(hwnd) or user32.IsZoomed(hwnd):
            return False
        user32.ShowWindow(hwnd, 3)        # SW_MAXIMIZE
        return True
    except Exception:
        return False


def close_programs(pids) -> int:
    """Ask these platform programs to close (WM_CLOSE to their visible
    top-level windows, like pressing ✕). Never clicks inside them and never
    touches positions. Returns how many windows were asked."""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
    except Exception:
        return 0
    wanted = {int(pid) for pid in pids}
    windows = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _lparam):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if (pid.value in wanted and user32.IsWindowVisible(hwnd)
                and not user32.GetWindow(hwnd, 4)):        # GW_OWNER: top-level only
            windows.append(hwnd)
        return True

    user32.EnumWindows(each, 0)
    for hwnd in windows:
        user32.PostMessageW(hwnd, 0x0010, 0, 0)            # WM_CLOSE
    return len(windows)



# Buttons that answer the platform's own 「要關閉嗎？」 with yes.
YES_NAMES = ("yes", "是", "exit", "ok", "確定", "退出", "結束")


def _alive(pid: int) -> bool:
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, int(pid))   # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel32.CloseHandle(handle)
        return code.value == 259                                 # STILL_ACTIVE
    except Exception:
        return False


def _top_windows(pids, titled_only: bool = False) -> list[int]:
    """Visible top-level windows of these programs (titled_only: skip the
    untitled helper windows - the close question always has a title)."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _lparam):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if (pid.value in pids and user32.IsWindowVisible(hwnd)
                and (not titled_only or user32.GetWindowTextLengthW(hwnd) > 0)):
            found.append(int(hwnd))
        return True

    user32.EnumWindows(each, 0)
    return found


_NO_YES: set = set()


def _yes_buttons(pids, skip=(), note=None):
    """「Yes」 buttons in NEW windows of these programs (their own close
    question; the main windows in skip are never looked into)."""
    from pywinauto import Desktop
    found = []
    # Only NEW windows with a title (cTrader: 「Exit application - …」): the
    # slow UI read is not spent on the untitled helper windows.
    for hwnd in _top_windows(pids, titled_only=True):
        if hwnd in skip or hwnd in _NO_YES:
            continue
        try:
            window = Desktop(backend="uia").window(handle=hwnd)
            buttons = window.descendants(control_type="Button")
            names = [str(b.window_text()).strip() for b in buttons]
            if note:
                note(f"視窗 {window.window_text()!r} 按鈕 {names}")
            yes = [b for b, name in zip(buttons, names) if name.casefold() in YES_NAMES]
            if not yes and buttons:
                _NO_YES.add(hwnd)        # a window without 「Yes」: not read again
            found += yes
        except Exception as exc:
            if note:
                note(f"讀不到視窗 {hwnd}：{exc}")
    return found


CONFIRM_POLL = 0.1   # seconds between looks for the close question (was 0.4)


def confirm_close(pids, seconds: float = 15.0, sleep=None, skip=(), note=None) -> int:
    """After close_programs(): press 「Yes」 on the platform's own close
    question (cTrader asks once per window). Only that button, only in a
    new window of these programs, only while they are closing. Returns how
    many were pressed."""
    import time
    sleep = sleep or time.sleep
    pids = {int(pid) for pid in pids}
    pressed = 0
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        pids = {pid for pid in pids if _alive(pid)}
        if not pids:
            break
        try:
            buttons = _yes_buttons(pids, skip, note)
        except Exception:
            buttons = []
        for button in buttons:
            try:
                button.invoke()
                pressed += 1
            except Exception:
                pass
        sleep(CONFIRM_POLL)
    return pressed


def close_and_confirm(pids, log_path=None) -> None:
    """Run by a small separate process after 對沖小幫手 has closed:
    WM_CLOSE to the platforms, then answer their close question."""
    import time
    lines = []

    def note(text):
        lines.append(f"{time.strftime('%H:%M:%S')} {text}")
    pids = {int(pid) for pid in pids}
    try:
        skip = set(_top_windows(pids))
        note(f"關閉平台 {sorted(pids)}，主視窗 {len(skip)} 個")
        # Load the UI reader BEFORE asking them to close (~1 s): the 「Yes」
        # is then pressed as soon as the question shows.
        try:
            from pywinauto import Desktop  # noqa: F401
        except Exception:
            pass
        close_programs(pids)
        pressed = confirm_close(pids, skip=skip, note=note)
        left = sorted(pid for pid in pids if _alive(pid))
        note(f"按了 {pressed} 次 Yes；還沒關的程式：{left or '無'}")
    except Exception as exc:
        note(f"失敗：{exc}")
    if log_path:
        try:
            Path(log_path).parent.mkdir(parents=True, exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as handle:
                handle.write("\n".join(lines[-80:]) + "\n")
        except Exception:
            pass


def spawn_close_helper(pids) -> bool:
    """Start close_and_confirm() in its own process (no window), so
    對沖小幫手 itself closes at once and never waits for the platforms."""
    import sys
    try:
        from .config import APP_DIR
        log_path = str(APP_DIR / "diagnostics" / "platform-close.log")
    except Exception:
        log_path = ""
    args = ["--close-platforms", log_path, *[str(int(pid)) for pid in pids]]
    if getattr(sys, "frozen", False):
        command = [sys.executable, *args]
    else:
        command = [sys.executable, str(Path(__file__).resolve().parents[1] / "main.py"), *args]
    try:
        subprocess.Popen(command, close_fds=True,
                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
                         | getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return True
    except Exception:
        return False


class BehindWhileOpening:
    """While platforms start: every cTrader window that appears (its start-up
    picture, then the main window) is pushed to the bottom of the window
    stack the moment Windows shows it, so it never covers the user's screen.
    It is never hidden, minimized, clicked or closed (reading still works).
    Win32 event hook on its own thread; best effort, never raises."""

    EVENT_OBJECT_SHOW = 0x8002

    # MT5 too (terminal64.exe / terminal.exe): its window used to cover
    # 對沖小幫手 while opening. Matched from the START of the file name, so
    # e.g. WindowsTerminal.exe is never touched.
    def __init__(self, names=("ctrader", "terminal64", "terminal")):
        self.names = tuple(n.lower() for n in names)
        self._thread = None
        self._thread_id = 0

    def _is_target(self, hwnd) -> bool:
        import ctypes
        from ctypes import wintypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        if int(user32.GetAncestor(hwnd, 2) or 0) != int(hwnd):      # GA_ROOT: top level only
            return False
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        handle = kernel32.OpenProcess(0x1000, False, pid.value)     # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            size = wintypes.DWORD(520)
            buffer = ctypes.create_unicode_buffer(520)
            if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                return False
            exe = os.path.basename(buffer.value).lower()
        finally:
            kernel32.CloseHandle(handle)
        return any(exe.startswith(name) for name in self.names)

    def _run(self, ready) -> None:
        import ctypes
        from ctypes import wintypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()
        proc = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                                  wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)

        def on_show(_hook, _event, hwnd, id_object, _id_child, _thread, _time):
            try:
                if hwnd and id_object == 0 and self._is_target(hwnd):
                    user32.SetWindowPos(hwnd, 1, 0, 0, 0, 0,             # HWND_BOTTOM
                                        0x0001 | 0x0002 | 0x0010)        # NOSIZE|NOMOVE|NOACTIVATE
            except Exception:
                pass

        self._callback = proc(on_show)          # keep a reference while hooked
        hook = user32.SetWinEventHook(self.EVENT_OBJECT_SHOW, self.EVENT_OBJECT_SHOW,
                                      0, self._callback, 0, 0, 0)          # OUTOFCONTEXT
        ready.set()
        if not hook:
            return
        try:
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), 0, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            user32.UnhookWinEvent(hook)

    def start(self) -> "BehindWhileOpening":
        import threading
        if os.name != "nt" or self._thread is not None:
            return self
        ready = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(ready,), daemon=True)
        self._thread.start()
        ready.wait(1.0)
        return self

    def stop(self) -> None:
        if self._thread is None:
            return
        try:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)  # WM_QUIT
        except Exception:
            pass
        self._thread = None
