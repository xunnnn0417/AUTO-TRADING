import ctypes
import os
import sys
from pathlib import Path

MUTEX_NAME = "Local\\HedgeAssistantTest"
ERROR_ALREADY_EXISTS = 183
APP_ID = "Xun.HedgeAssistant.Test"
APP_BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
APP_ICON = APP_BASE / "assets" / "app.ico"
UI_SCALE = "0.9"


def enable_dpi_awareness() -> None:
    """Keep Win32, Qt, and PyAutoGUI coordinates in the same pixel space."""
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


def acquire_single_instance():
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not mutex:
        return None, False
    already_running = ctypes.windll.kernel32.GetLastError() == ERROR_ALREADY_EXISTS
    return mutex, not already_running


def focus_running_instance() -> bool:
    """Bring the helper, or its active owned prompt, to the foreground."""
    from ctypes import wintypes
    from trading_helper.platform_launch import bring_back
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    own_pid = os.getpid()
    found = []

    def exe_name(pid: int) -> str:
        handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return ""
        try:
            size = wintypes.DWORD(1024)
            buffer = ctypes.create_unicode_buffer(size.value)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                return Path(buffer.value).name.lower()
            return ""
        finally:
            kernel32.CloseHandle(handle)

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        title = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title, 256)
        klass = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, klass, 256)
        text = title.value
        if not klass.value.startswith("Qt") or not (
                text == "對沖小幫手" or text.startswith("校準 ")):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value != own_pid and exe_name(pid.value) in {"pythonw.exe", "python.exe"}:
            found.append(hwnd)
        return True

    try:
        user32.EnumWindows(visit, 0)
        for hwnd in found:
            root_pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(root_pid))
            seen = {hwnd}
            for _ in range(8):
                popup = user32.GetLastActivePopup(hwnd)
                if not popup or popup in seen or not user32.IsWindowVisible(popup):
                    break
                popup_pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(popup, ctypes.byref(popup_pid))
                if popup_pid.value != root_pid.value:
                    break
                seen.add(popup)
                hwnd = popup
            if not user32.IsWindowEnabled(hwnd):
                continue
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            if bring_back(hwnd):
                return True
    except (AttributeError, OSError):
        pass
    return False


def allow_foreground(pid: int) -> None:
    """Pass a user-initiated launch's foreground permission to its runtime."""
    if type(pid) is not int or pid <= 0:
        return
    try:
        ctypes.windll.user32.AllowSetForegroundWindow(pid)
    except (AttributeError, OSError):
        pass


def show_main_window(app) -> None:
    """Request the foreground once at startup, without an always-on-top flag."""
    app.show()
    app.raise_()
    app.activateWindow()
    try:
        from trading_helper.platform_launch import bring_back
        bring_back(int(app.winId()))
    except (AttributeError, OSError):
        pass


def main() -> None:
    if len(sys.argv) > 2 and sys.argv[1] == "--close-platforms":
        # Started by 對沖小幫手 while closing: close the chosen platforms and
        # answer their own 「要關閉嗎？」, then exit (no window of its own).
        from trading_helper.platform_launch import close_and_confirm
        close_and_confirm(sys.argv[3:], sys.argv[2] or None)
        return
    # Existing desktop/taskbar shortcuts keep working after a runtime update.
    # Select the private, verified runtime before importing any Qt/OCR DLLs.
    from trading_helper.self_update import installed_python
    selected=installed_python(APP_BASE)
    if selected and Path(sys.executable).resolve()!=selected.resolve():
        import subprocess
        runtime = subprocess.Popen([str(selected),str(APP_BASE/"main.py")],cwd=APP_BASE)
        allow_foreground(runtime.pid)
        return
    enable_dpi_awareness()
    # The platforms cover LAB while it fills: do not slow it down for that.
    from trading_helper import fast_cores
    fast_cores.this_program()
    # Whole-app size (trial): 0.9 = everything at 90 %. Must be set before Qt starts;
    # an explicit QT_SCALE_FACTOR in the environment still wins.
    os.environ.setdefault("QT_SCALE_FACTOR", UI_SCALE)
    from trading_helper import crash_log
    crash_log.install()
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except (AttributeError, OSError):
        pass

    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    qt = QApplication(sys.argv)
    # Qt's own words (the file chooser, the right-click menu of a box) in Chinese.
    from PySide6.QtCore import QLibraryInfo, QTranslator
    words = QTranslator(qt)
    if words.load("qtbase_zh_TW", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        qt.installTranslator(words)
    if APP_ICON.exists():
        qt.setWindowIcon(QIcon(str(APP_ICON)))
    mutex, is_first = acquire_single_instance()
    if not is_first:
        # This copy must not look like a running LAB while its message is open.
        if mutex:
            ctypes.windll.kernel32.CloseHandle(mutex)
        if not focus_running_instance():
            from trading_helper.gui import ThemedMessageBox as QMessageBox
            QMessageBox.warning(
                None,
                "對沖小幫手",
                "工具已經在執行中，但找不到可顯示的視窗。\n"
                "請查看螢幕右側的側邊快捷；若仍無反應，請先關閉舊的小幫手再重新開啟。",
            )
        sys.exit(0)
    # Before everything that takes time: a picture of its own thread.
    from trading_helper import start_picture
    start_picture.begin()
    from trading_helper.gui import TradingHelperApp, ThemedMessageBox as QMessageBox
    from trading_helper.update_ui import UpdateController
    start_picture.step(1)
    app = TradingHelperApp()
    # Only closing the main window ends the helper. With Qt's default, a
    # parentless popup closed while the main window was hidden for an
    # operation (e.g. a sidebar fill) silently quit the whole app.
    qt.setQuitOnLastWindowClosed(False)
    # Before qt.quit: how LAB ended is written down for the guard, which opens
    # LAB again when it disappears while a position is held.
    from trading_helper import lab_guard
    lab_guard.watch(app)
    app.main_window_closed.connect(qt.quit)
    show_main_window(app)
    start_picture.done()
    QTimer.singleShot(100, app.initialize_side_panel)
    updater = UpdateController(app, APP_BASE)
    qt._update_controller = updater
    QTimer.singleShot(1200, updater.start)
    # Started late: building the window must not count as not answering.
    QTimer.singleShot(5000, lambda: crash_log.watch_window(qt))
    receipt = os.environ.pop("HEDGE_UPDATE_RECEIPT", "")
    if receipt:
        app.begin_update()
        app.setEnabled(False)
        def confirm_startup():
            Path(receipt).write_text("started", encoding="utf-8")
            app.end_update()
            app.setEnabled(True)
        QTimer.singleShot(2000, confirm_startup)
    error_file = os.environ.pop("HEDGE_UPDATE_ERROR", "")
    if error_file:
        QTimer.singleShot(500, lambda: QMessageBox.warning(
            app, "更新未完成", "已重新開啟原版本。\n" + Path(error_file).read_text(encoding="utf-8")))
    exit_code = qt.exec()
    if updater.job is not None and updater.job.isRunning():
        updater.job.wait(20_000)
    if mutex:
        ctypes.windll.kernel32.CloseHandle(mutex)
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
