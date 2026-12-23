"""Temporary Windows physical-mouse suppression for LAB automation.

Only physical mouse events are swallowed. A physical right-click during the
guard stops the task like Escape and its context-menu click is consumed.
Injected automation and all keyboard input remain available - except, once the
first order was clicked (emergency.committed), a physical Escape: the entry is
no longer stoppable and Escape would close the broker's order window. The Windows hook
is released on every exit or error, with a hard watchdog.
No input suppression occurs merely by importing this module.
"""
from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

from .windows import AutomationError

_WH_MOUSE_LL = 14
_WH_KEYBOARD_LL = 13
_WM_BLOCK_ESCAPE = 0x8000 + 1   # WM_APP + 1, to the hook thread
_VK_ESCAPE = 0x1B
_LLKHF_INJECTED = 0x10
_WM_QUIT = 0x0012
_WM_RBUTTONDOWN = 0x0204
_WM_RBUTTONUP = 0x0205
_LLMHF_INJECTED = 0x01
_RIGHT_RELEASE_DRAIN_SECONDS = 1.0
_LRESULT = ctypes.c_ssize_t
_HOOKPROC = ctypes.WINFUNCTYPE(
    _LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM
)


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _MOUSE_HOOK_DATA(ctypes.Structure):
    _fields_ = [
        ("pt", _POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEY_HOOK_DATA(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


def entry_committed(emergency) -> bool:
    """開始進場了: the operation can no longer be stopped by the user."""
    return getattr(emergency, "committed", False) is True


def physical_escape_blocked(key: int, flags: int, committed: bool) -> bool:
    """Only a physical Escape, only once the entry can no longer be stopped."""
    return committed and key == _VK_ESCAPE and not (flags & _LLKHF_INJECTED)


def should_block_physical_mouse(flags: int, active: bool,
                                emergency_stopped: bool) -> bool:
    """Never suppress injected automation, after release, or after Escape."""
    return active and not emergency_stopped and not (flags & _LLMHF_INJECTED)


def physical_right_click_stops(message: int, flags: int, active: bool,
                               emergency_stopped: bool) -> bool:
    """Only a physical right-button press during the guard acts as Escape."""
    return (
        message == _WM_RBUTTONDOWN
        and active
        and not emergency_stopped
        and not (flags & _LLMHF_INJECTED)
    )


def physical_right_click_release_consumed(
    message: int, flags: int, active: bool, right_down_consumed: bool,
) -> bool:
    """Consume only the physical release paired with a cancelling right press."""
    return (
        message == _WM_RBUTTONUP
        and active
        and right_down_consumed
        and not (flags & _LLMHF_INJECTED)
    )


class PhysicalMouseGuard:
    """Temporary physical-mouse filter for one foreground automation task.

    Closing the LAB process also makes Windows release the low-level hook.
    This is intentionally NOT BlockInput or cursor clipping: those interfere
    with user Escape and/or the application's own mouse movements.
    """

    def __init__(
        self, emergency, *, maximum_seconds: float = 180.0,
        suppress_physical_mouse: bool = True,
    ):
        self.emergency = emergency
        self.maximum_seconds = maximum_seconds
        self.suppress_physical_mouse = bool(suppress_physical_mouse)
        self._active = threading.Event()
        self._ready = threading.Event()
        self._startup_error = None
        self._thread = None
        self._thread_id = 0
        self._timer = None
        self._hook_proc = None
        self._right_down_consumed = threading.Event()
        self._right_release_consumed = threading.Event()

    def _hook_loop(self) -> None:
        api = ctypes.WinDLL("user32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        api.SetWindowsHookExW.argtypes = [
            ctypes.c_int, _HOOKPROC, ctypes.c_void_p, wintypes.DWORD
        ]
        api.SetWindowsHookExW.restype = ctypes.c_void_p
        api.CallNextHookEx.argtypes = [
            ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM
        ]
        api.CallNextHookEx.restype = _LRESULT
        api.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
        api.UnhookWindowsHookEx.restype = wintypes.BOOL
        api.PeekMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG), wintypes.HWND,
            wintypes.UINT, wintypes.UINT, wintypes.UINT,
        ]
        api.GetMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG), wintypes.HWND,
            wintypes.UINT, wintypes.UINT,
        ]
        api.GetMessageW.restype = wintypes.BOOL
        kernel.GetCurrentThreadId.restype = wintypes.DWORD

        hook = key_hook = None
        try:
            self._thread_id = int(kernel.GetCurrentThreadId())
            msg = wintypes.MSG()
            # Create the hook-owning thread's message queue before startup.
            api.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

            @_HOOKPROC
            def callback(code, wparam, lparam):
                if code >= 0 and self._active.is_set():
                    try:
                        mouse = ctypes.cast(
                            lparam, ctypes.POINTER(_MOUSE_HOOK_DATA)
                        ).contents
                        flags = int(mouse.flags)
                        if physical_right_click_stops(
                            int(wparam), flags, True,
                            self.emergency.event.is_set()
                            or entry_committed(self.emergency),
                        ):
                            # Consume the opening edge and its matching release
                            # so no broker context menu appears after stopping.
                            self._right_down_consumed.set()
                            self._right_release_consumed.clear()
                            self.emergency.stop()
                            return 1
                        if physical_right_click_release_consumed(
                            int(wparam), flags, True,
                            self._right_down_consumed.is_set(),
                        ):
                            self._right_down_consumed.clear()
                            self._right_release_consumed.set()
                            return 1
                        if self.suppress_physical_mouse and should_block_physical_mouse(
                            flags, True,
                            self.emergency.event.is_set(),
                        ):
                            return 1
                    except Exception:
                        # A broken hook must never make the user's mouse stuck.
                        return api.CallNextHookEx(None, code, wparam, lparam)
                return api.CallNextHookEx(None, code, wparam, lparam)

            @_HOOKPROC
            def keyboard(code, wparam, lparam):
                if code >= 0 and self._active.is_set():
                    try:
                        data = ctypes.cast(
                            lparam, ctypes.POINTER(_KEY_HOOK_DATA)
                        ).contents
                        if physical_escape_blocked(
                            int(data.vkCode), int(data.flags),
                            entry_committed(self.emergency),
                        ):
                            return 1
                    except Exception:
                        pass
                return api.CallNextHookEx(None, code, wparam, lparam)

            self._hook_proc = callback
            hook = api.SetWindowsHookExW(_WH_MOUSE_LL, callback, None, 0)
            if not hook:
                raise ctypes.WinError(ctypes.get_last_error())
            self._ready.set()
            while True:
                ret = api.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret == 0:
                    break
                if ret == -1:
                    raise ctypes.WinError(ctypes.get_last_error())
                if msg.message == _WM_BLOCK_ESCAPE:
                    # Not before: typing into the forms keeps its full speed.
                    key_hook = key_hook or api.SetWindowsHookExW(
                        _WH_KEYBOARD_LL, keyboard, None, 0)
                    continue
                api.TranslateMessage(ctypes.byref(msg))
                api.DispatchMessageW(ctypes.byref(msg))
        except Exception as exc:
            self._startup_error = exc
            self._ready.set()
        finally:
            self._active.clear()
            for handle in (hook, key_hook):
                if handle:
                    api.UnhookWindowsHookEx(handle)
            self._hook_proc = None
            self._ready.set()

    def _watchdog(self) -> None:
        if not self._active.is_set():
            return
        self.close()
        # Stop the automation as well; never keep working with unguarded
        # physical mouse after the time limit has expired (even an entry that
        # the user can no longer stop).
        release = getattr(self.emergency, "release", None)
        if callable(release):
            release()
        self.emergency.stop()

    def _block_escape(self) -> None:
        """First order about to be clicked (any thread): see _hook_loop."""
        if self._thread_id and self._active.is_set():
            self._post(_WM_BLOCK_ESCAPE)

    def _post(self, message: int) -> None:
        api = ctypes.WinDLL("user32", use_last_error=True)
        api.PostThreadMessageW.argtypes = [
            wintypes.DWORD, wintypes.UINT,
            wintypes.WPARAM, wintypes.LPARAM,
        ]
        api.PostThreadMessageW(self._thread_id, message, 0, 0)

    def start(self):
        if self._thread is not None:
            raise AutomationError("Mouse guard cannot be started twice.")
        self._active.set()
        self._thread = threading.Thread(
            target=self._hook_loop, name="LABPhysicalMouseGuard", daemon=True
        )
        self._thread.start()
        if not self._ready.wait(3.0) or self._startup_error:
            self.close()
            raise AutomationError(
                "Cannot safely lock physical mouse for LAB operation: "
                + str(self._startup_error or "hook did not become ready")
            )
        listeners = getattr(self.emergency, "on_commit", None)
        if isinstance(listeners, list):
            listeners.append(self._block_escape)
        if entry_committed(self.emergency):
            self._block_escape()    # started after the first press: not told of it
        self._timer = threading.Timer(self.maximum_seconds, self._watchdog)
        self._timer.daemon = True
        self._timer.start()
        return self

    def close(self) -> None:
        # The caller wakes as soon as the right-button down cancels its task.
        # Keep the low-level hook alive briefly so Windows cannot deliver the
        # paired button-up to MT5/cTrader and open their context menu.
        if self._right_down_consumed.is_set():
            self._right_release_consumed.wait(
                timeout=_RIGHT_RELEASE_DRAIN_SECONDS
            )
        self._active.clear()
        listeners = getattr(self.emergency, "on_commit", None)
        if isinstance(listeners, list) and self._block_escape in listeners:
            listeners.remove(self._block_escape)
        timer = self._timer
        if timer is not None:
            timer.cancel()
            self._timer = None
        if self._thread_id:
            self._post(_WM_QUIT)
        if self._thread and threading.current_thread() is not self._thread:
            self._thread.join(timeout=0.8)

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
        return False
