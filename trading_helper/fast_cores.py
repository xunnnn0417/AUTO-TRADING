"""Keep LAB and the platforms it uses off the slow processor cores.

Windows moves a program whose window is covered to the few power-saving cores,
together with everything else that runs behind. With those cores busy a covered
cTrader answered one read in up to 16 s (2026-12-23) while the fast cores had
nothing to do. Asking Windows not to treat a program as background work lasts
until that program ends. Its windows, orders and settings are not touched, and
a refusal (older Windows, a platform run as administrator) changes nothing.
"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

PROCESS_SET_INFORMATION = 0x0200
PROCESS_POWER_THROTTLING = 4
EXECUTION_SPEED = 1

_ASKED: set = set()     # (window, program) asked already


class _Throttling(ctypes.Structure):
    _fields_ = [(name, wintypes.ULONG) for name in ("version", "control", "state")]


def _ask(pid: int) -> bool:
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.SetProcessInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    process = kernel32.OpenProcess(PROCESS_SET_INFORMATION, False, pid)
    if not process:
        return False
    try:
        never_slow = _Throttling(1, EXECUTION_SPEED, 0)
        return bool(kernel32.SetProcessInformation(
            process, PROCESS_POWER_THROTTLING, ctypes.byref(never_slow), ctypes.sizeof(never_slow)))
    finally:
        kernel32.CloseHandle(process)


def this_program() -> bool:
    try:
        return _ask(os.getpid())
    except Exception:
        return False


def platform_window(handle) -> None:
    """The program of a cTrader / MT5 main window LAB just identified: asked
    once, again only after that platform was opened anew. Never raises."""
    try:
        from .ui_inspector import process_id_for_window
        pid = process_id_for_window(int(handle))
        key = (int(handle), pid)
        if not pid or key in _ASKED:
            return
        _ASKED.add(key)
        _ask(pid)
    except Exception:
        pass
