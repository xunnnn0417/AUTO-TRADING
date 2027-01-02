"""Where a window that stopped answering is stuck inside Windows.

The Python stack ends at qt.exec() when Qt or Windows itself is waiting, so
this looks one level lower: the native call stack of the window's thread, which
program it is waiting for, and whether the taskbar is alive. Read only, and it
never suspends a thread: suspending the window from inside its own process can
freeze it for good. Only program, file and function names are written down; no
window titles, no memory contents.
"""
from __future__ import annotations

import ctypes
import ntpath
import struct
import sys
import threading
import time
import traceback
from ctypes import wintypes

MAX_FRAMES = 48
CLOCK_TICK = 0.015625    # seconds
NAME_REACH = 0x2000      # further from an exported name than this: some other function
_CONTEXT_SIZE, _FLAGS_AT, _RSP_AT, _RIP_AT = 1232, 0x30, 0x98, 0xF8
_CONTEXT_FULL = 0x10000B
_WAITS = {1: "a critical section", 2: "SendMessage", 3: "a mutex", 4: "ALPC", 5: "COM", 6: "a thread to end",
          7: "a process to end", 9: "COM activation", 11: "a socket", 12: "a network file"}


def _libraries():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    pointer, size = ctypes.c_void_p, ctypes.c_size_t
    kernel32.OpenThread.restype = kernel32.OpenProcess.restype = kernel32.GetCurrentProcess.restype = pointer
    kernel32.OpenThread.argtypes = kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [pointer]
    kernel32.GetThreadContext.argtypes = [pointer, pointer]
    kernel32.ReadProcessMemory.argtypes = [pointer, pointer, pointer, size, pointer]
    kernel32.K32EnumProcessModules.argtypes = [pointer, pointer, wintypes.DWORD, pointer]
    kernel32.K32GetModuleInformation.argtypes = [pointer, pointer, pointer, wintypes.DWORD]
    kernel32.GetModuleFileNameW.argtypes = [pointer, wintypes.LPWSTR, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [pointer, wintypes.DWORD, wintypes.LPWSTR, pointer]
    ntdll.NtQueryInformationThread.argtypes = [pointer, ctypes.c_int, pointer, wintypes.ULONG, pointer]
    ntdll.RtlLookupFunctionEntry.restype = pointer
    ntdll.RtlLookupFunctionEntry.argtypes = [ctypes.c_uint64, pointer, pointer]
    ntdll.RtlVirtualUnwind.restype = pointer
    ntdll.RtlVirtualUnwind.argtypes = [wintypes.DWORD, ctypes.c_uint64, ctypes.c_uint64, pointer, pointer,
                                       pointer, pointer, pointer]
    return kernel32, ntdll


class _Memory:
    """This process's own memory, read so that a bad address is an error, not a crash."""

    def __init__(self, kernel32):
        self.kernel32, self.process = kernel32, kernel32.GetCurrentProcess()

    def read(self, address: int, size: int) -> bytes:
        buffer = ctypes.create_string_buffer(size)
        if not self.kernel32.ReadProcessMemory(self.process, address, buffer, size, None):
            raise OSError("unreadable address")
        return buffer.raw

    def number(self, address: int, code: str = "<Q") -> int:
        return struct.unpack(code, self.read(address, struct.calcsize(code)))[0]


class _Modules:
    """Turns an address into file + offset, with the nearest exported name."""

    def __init__(self, kernel32, memory):
        self.memory, self.exports, self.rows = memory, {}, []
        handles, needed = (ctypes.c_void_p * 2048)(), wintypes.DWORD()
        kernel32.K32EnumProcessModules(memory.process, handles, ctypes.sizeof(handles), ctypes.byref(needed))
        for handle in handles[:min(needed.value // ctypes.sizeof(ctypes.c_void_p), len(handles))]:
            info = (ctypes.c_uint64 * 3)()                   # base, size, entry point
            name = ctypes.create_unicode_buffer(1024)
            if handle and kernel32.K32GetModuleInformation(memory.process, handle, info, ctypes.sizeof(info)):
                kernel32.GetModuleFileNameW(handle, name, len(name))
                self.rows.append((info[0], info[1] & 0xFFFFFFFF, ntpath.basename(name.value)))

    def _names(self, base: int) -> list[tuple[int, str]]:
        if base not in self.exports:
            found = []
            try:
                read, number = self.memory.read, self.memory.number
                table = number(base + number(base + 0x3C, "<I") + 24 + 112, "<I")
                if table:
                    count, functions, names, ordinals = struct.unpack("<4I", read(base + table + 24, 16))
                    total = number(base + table + 20, "<I")
                    where = struct.unpack(f"<{total}I", read(base + functions, 4 * total))
                    texts = struct.unpack(f"<{count}I", read(base + names, 4 * count))
                    order = struct.unpack(f"<{count}H", read(base + ordinals, 2 * count))
                    found = sorted((where[o], t) for o, t in zip(order, texts) if o < total)
            except (OSError, struct.error):
                pass
            self.exports[base] = found
        return self.exports[base]

    def describe(self, address: int) -> str:
        from bisect import bisect_right
        for base, size, name in self.rows:
            if base <= address < base + size:
                offset, names = address - base, self._names(base)
                at = bisect_right(names, (offset, 0xFFFFFFFF)) - 1
                if at >= 0 and offset - names[at][0] < NAME_REACH:
                    try:
                        text = self.memory.read(base + names[at][1], 96).split(b"\0")[0].decode("ascii", "replace")
                        return f"{name}+0x{offset:x} ({text[:80]}+0x{offset - names[at][0]:x})"
                    except OSError:
                        pass
                return f"{name}+0x{offset:x}"
        return f"0x{address:x}"


def native_stack(thread_id: int) -> list[str]:
    """The thread's call stack, innermost first, taken without stopping it.
    Only a thread that is waiting has one that can be trusted, so its position
    is read before and after; if it moved, only where it was is given."""
    if struct.calcsize("P") != 8 or sys.getwindowsversion().platform != 2:
        return ["(only on 64-bit Windows)"]
    kernel32, ntdll = _libraries()
    memory = _Memory(kernel32)
    thread = kernel32.OpenThread(0x0008 | 0x0040, False, thread_id)      # GET_CONTEXT | QUERY_INFORMATION
    if not thread:
        return ["(thread cannot be read)"]
    try:
        raw = ctypes.create_string_buffer(_CONTEXT_SIZE + 16)
        context = (ctypes.addressof(raw) + 15) & ~15

        def position():
            ctypes.memset(context, 0, _CONTEXT_SIZE)
            ctypes.c_uint32.from_address(context + _FLAGS_AT).value = _CONTEXT_FULL
            if not kernel32.GetThreadContext(thread, context):
                raise OSError("no thread context")
            return rip.value, rsp.value

        rip = ctypes.c_uint64.from_address(context + _RIP_AT)
        rsp = ctypes.c_uint64.from_address(context + _RSP_AT)
        basic = (ctypes.c_uint64 * 6)()                      # [1] is the thread's TEB
        if ntdll.NtQueryInformationThread(thread, 0, basic, ctypes.sizeof(basic), None):
            raise OSError("no thread information")
        top = memory.number(basic[1] + 8)                    # where its stack starts
        modules = _Modules(kernel32, memory)
        for _ in range(2):                                   # working: its stack changes while being read
            start = position()
            time.sleep(0.05)
            if position() != start:
                return ["(working, not waiting) " + modules.describe(start[0])]
        addresses = [start[0]]
        image, handler, frame = ctypes.c_uint64(), ctypes.c_void_p(), ctypes.c_uint64()
        while len(addresses) < MAX_FRAMES:
            before = rsp.value
            if not before or before % 8 or not before < top - 8:
                break
            entry = ntdll.RtlLookupFunctionEntry(rip.value, ctypes.byref(image), None)
            if entry:
                ntdll.RtlVirtualUnwind(0, image.value, rip.value, entry, context,
                                       ctypes.byref(handler), ctypes.byref(frame), None)
            else:                                            # a function that keeps nothing on the stack
                rip.value, rsp.value = memory.number(before), before + 8
            if not rip.value or rsp.value <= before:
                break
            addresses.append(rip.value)
        if position() != start:
            return ["(working, not waiting) " + modules.describe(start[0])]
        return [modules.describe(address) for address in addresses]
    finally:
        kernel32.CloseHandle(thread)


def process_name(process_id: int) -> str:
    kernel32, _ = _libraries()
    handle = kernel32.OpenProcess(0x1000, False, process_id)             # QUERY_LIMITED_INFORMATION
    if not handle:
        return f"process {process_id}"
    try:
        name, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        kernel32.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size))
        return f"{ntpath.basename(name.value) or 'process'} {process_id}"
    finally:
        kernel32.CloseHandle(handle)


def waiting_for(thread_id: int) -> list[str]:
    """What the thread waits for and which program holds it, as Windows knows it."""
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    pointer = ctypes.c_void_p
    advapi32.OpenThreadWaitChainSession.restype = pointer
    advapi32.OpenThreadWaitChainSession.argtypes = [wintypes.DWORD, pointer]
    advapi32.GetThreadWaitChain.argtypes = [pointer, pointer, wintypes.DWORD, wintypes.DWORD, pointer, pointer, pointer]
    advapi32.CloseThreadWaitChainSession.argtypes = [pointer]
    advapi32.RegisterWaitChainCOMCallback.argtypes = [pointer, pointer]
    advapi32.RegisterWaitChainCOMCallback.restype = None
    ole32 = ctypes.WinDLL("ole32")
    advapi32.RegisterWaitChainCOMCallback(ctypes.cast(ole32.CoGetCallState, pointer),
                                          ctypes.cast(ole32.CoGetActivationState, pointer))
    session = advapi32.OpenThreadWaitChainSession(0, None)
    if not session:
        return []
    try:
        clock = ctypes.WinDLL("kernel32").GetTickCount64
        clock.restype = ctypes.c_uint64
        now = clock() / 1000
        size, count = 280, wintypes.DWORD(16)                # sizeof(WAITCHAIN_NODE_INFO), WCT_MAX_NODE_COUNT
        nodes, cycle = ctypes.create_string_buffer(size * 16), wintypes.BOOL()
        if not advapi32.GetThreadWaitChain(session, None, 7, thread_id, ctypes.byref(count), nodes,
                                           ctypes.byref(cycle)):
            return []
        rows = []
        for index in range(min(count.value, 16)):
            kind, status, process, thread, since = struct.unpack_from("<5I", nodes, index * size)
            if kind == 8:                                    # a thread
                state = "blocked" if status == 3 else "running" if status == 2 else f"status {status}"
                waited = max(0.0, now - since * CLOCK_TICK)  # Windows gives when it began, in clock ticks
                rows.append(f"{process_name(process)} thread {thread}: {state}"
                            + (f" for {waited:.1f} s" if status == 3 and waited < 86400 else ""))
            else:
                rows.append(f"waits for {_WAITS.get(kind, f'something else ({kind})')}")
        return rows + (["these wait for each other"] if cycle.value else [])
    finally:
        advapi32.CloseThreadWaitChainSession(session)


def desktop_state() -> list[str]:
    """Is the taskbar there and answering, and which program is in front?"""
    user32 = ctypes.WinDLL("user32")
    user32.FindWindowW.restype = user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.IsHungAppWindow.argtypes = [ctypes.c_void_p]
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    rows = []
    for label, window in (("taskbar", user32.FindWindowW("Shell_TrayWnd", None)),
                          ("in front", user32.GetForegroundWindow())):
        if not window:
            rows.append(f"{label}: none")
            continue
        process = wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(process))
        rows.append(f"{label}: {process_name(process.value)}, "
                    + ("not answering" if user32.IsHungAppWindow(window) else "answering"))
    return rows


def other_threads(thread_id: int) -> list[str]:
    """One line for what each other thread of the program is doing."""
    names = {thread.ident: thread.name for thread in threading.enumerate()}
    rows = []
    for ident, frame in list(sys._current_frames().items()):
        if ident in (thread_id, threading.get_ident()):
            continue
        last = traceback.extract_stack(frame, limit=1)[-1]
        rows.append(f"{names.get(ident, '?')}: {ntpath.basename(last.filename)}:{last.lineno} {last.name}")
    return rows


def describe(thread_id: int) -> str:
    """Everything above as text; a part that fails says so and the rest still comes."""
    text = []
    # What it waits for comes first: reading the stack starts Windows' count of the wait again.
    for title, part in (("waiting for", lambda: waiting_for(thread_id)),
                        ("window thread in Windows (innermost first)", lambda: native_stack(thread_id)),
                        ("desktop", desktop_state),
                        ("other threads", lambda: other_threads(thread_id))):
        try:
            rows = part()
        except Exception as error:
            rows = [f"(could not be read: {type(error).__name__})"]
        text.append(f"  {title}:\n" + "".join(f"    {row}\n" for row in rows or ["-"]))
    return "".join(text)
