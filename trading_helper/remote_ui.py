"""Mobile adapter: share the desktop widgets/callbacks, never broker logic."""
from __future__ import annotations

import ctypes
import json
import os
import re
import time
import math
from dataclasses import asdict

from PySide6.QtCore import QObject, QSignalBlocker, Signal, QTimer, Qt, QSize
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QLineEdit, QListWidget, QPushButton, QTextBrowser

from .remote_control import MobileServer, RemoteStore
from .remote_mobile import ASSETS
from .close_followup import public_closed_card
from . import account_step, balance_audit, motion, position_status
from .progress_ruler import is_size_note
from .remote_tunnel import QuickTunnel, FixedTunnel

FIELDS = ("internal_balance", "daily_pnl", "expected_sl_combined", "internal_entry_price")
ACTIONS = {"direction", "stage", "profile", "product", "update", "fill_both", "fill_internal",
           "fill_external", "sync", "view_sl_tp", "rule", "option", "warning", "refresh_news",
           "close_both", "read_balance", "rest_settings", "live_profile", "day_start_pnl", "balance_help", "refresh_sheet",
           "account_step"}


class DeviceList(QListWidget):
    """Single selection with a second click to deselect the same phone."""

    def mousePressEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        if event.button() == Qt.LeftButton and (item is None or item.isSelected()):
            self.clearSelection()
            self.setCurrentRow(-1)
            event.accept()
            return
        super().mousePressEvent(event)


def interactive_desktop() -> bool:
    """A locked Windows desktop cannot be treated as ready for UI input."""
    if os.name != "nt":
        return True
    user32 = ctypes.windll.user32
    user32.OpenInputDesktop.restype = ctypes.c_void_p
    handle = user32.OpenInputDesktop(0, False, 0x100)
    if not handle:
        return False
    user32.CloseDesktop.argtypes = [ctypes.c_void_p]
    user32.CloseDesktop(handle)
    return True


def keep_pip_address(store, stream) -> None:
    """The same PiP stream address after a LAB restart: an open phone PiP
    keeps asking it and carries on, instead of a dead address until its page
    is opened again (2026-12-14). Only paired phones get it (authenticated
    socket), as before."""
    saved = store.setting("pip_stream_token")
    if re.fullmatch(r"[a-f0-9]{32}", saved or ""):
        stream.token = saved
    else:
        store.set_setting("pip_stream_token", stream.token)


class RemoteController(QObject):
    both_entered = Signal(object)       # from the entry's worker thread

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.store = RemoteStore(app.store.path.parent / "mobile-remote.sqlite3")
        self.server = MobileServer(self.store, ASSETS, self)
        self.server.history_page = self._history_page
        self.server.command.connect(self._command)
        self.tunnel = QuickTunnel(self, diagnostic_path=app.store.path.parent / 'diagnostics' / 'mobile-connection.json')
        self.tunnel.ready.connect(self._tunnel_ready)
        self.tunnel.failed.connect(self._tunnel_failed)
        self.fixed_tunnel = FixedTunnel(self, diagnostic_path=app.store.path.parent / 'diagnostics' / 'mobile-fixed-connection.json')
        self.fixed_tunnel.ready.connect(self._fixed_ready)
        self.fixed_tunnel.failed.connect(self._fixed_failed)
        self.temporary_connection = False
        self.active = None
        self.dialog_owner = None
        self.dialog_widgets = {}
        self.dialog_id = ""
        self.dialog = None
        self.consumed_dialog = None
        self.phase = "就緒"
        self.last_busy = self.last_work = time.monotonic()
        self._desktop_ok = True
        self._desktop_checked = 0.0
        self._message_counts = {}
        self.timer = QTimer(self)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self.tick)
        self.heartbeat = QTimer(self)
        self.heartbeat.setInterval(1000)
        self.heartbeat.timeout.connect(self._heartbeat)
        app.signals.status.connect(self._status)
        app.signals.auto_entry_result.connect(self._report)
        single_done = getattr(app.signals, "single_entry_done", None)
        if single_done is not None:
            single_done.connect(self._single_report)
        app.signals.close_both_result.connect(self._close_result)
        app.signals.remote_task_result.connect(self._task_result)
        pressed = getattr(getattr(app, "emergency", None), "on_commit", None)
        if isinstance(pressed, list):
            pressed.append(self._order_pressed)
        # Phone progress card for 「填入兩邊」 (display only).
        self._fill_steps = None
        self._pair_shown = None     # the entry (fill_progress id) this phone started
        from . import fill_progress
        fill_progress.add_listener(self._fill_step)
        self.both_entered.connect(self._push_both_entered)
        fill_progress.add_entered_listener(self._both_entered)
        QApplication.instance().aboutToQuit.connect(self.stop)
        self.settings_dialog = None
        # Computer-rendered PiP video (see pip_stream); idle unless a phone plays it.
        from .pip_stream import PipStream, FPS
        self.pip_stream = PipStream(self._render_pip_frame)
        keep_pip_address(self.store, self.pip_stream)
        self.server.pip_stream = self.pip_stream
        self.server.ruler_way = self._ruler_way
        self._pip_bar = None
        self.pip_timer = QTimer(self)
        self.pip_timer.setInterval(1000 // FPS)
        self.pip_timer.timeout.connect(self._pip_tick)
        self.pip_timer.start()

    def start(self, origin: str = "", port: int = 8765):
        self.server.start(origin, port)
        self.timer.start()
        self.heartbeat.start()
        self.tick()

    def stop(self):
        self.tunnel.stop()
        self.fixed_tunnel.stop()
        self.temporary_connection = False
        self.timer.stop()
        self.heartbeat.stop()
        self.pip_stream.stop()
        if self.active:
            self.store.finish(self.active["device"], self.active["id"], "unknown",
                              {"message": "手機連線已關閉，請在電腦核對本次結果；不會重送。"})
            self.active = None
        self.server.stop()

    def start_temporary(self, port=8765):
        if self.active or self._busy():
            raise ValueError('電腦正在操作，請完成後再開啟手機連線。')
        self.stop()
        # Temporary hostnames cannot restore a browser session after restart.
        # Never persist one as if it were a stable, configured endpoint.
        self.store.set_setting('enabled', '0')
        self.temporary_connection = True
        try:
            self.start(port=port)
            self.tunnel.start(self.server.local_origin)
        except ValueError:
            self.stop()
            raise

    def _tunnel_ready(self, origin):
        from .remote_control import normalized_origin
        self.server.public_origin = normalized_origin(origin)
        self.server.arm_pairing()
        self.server.changed.emit()

    def start_fixed(self, port=8765):
        if self.active or self._busy():
            raise ValueError('電腦正在操作，請完成後再設定固定入口。')
        # Check prerequisites before stopping a working temporary connection.
        from .remote_tunnel import tailscale_path
        if not tailscale_path():
            raise ValueError('請先安裝 Tailscale 並登入，再按「建立固定入口」。不需要購買網域。')
        self.stop()
        try:
            self.start(port=port)
            self.fixed_tunnel.start(self.server.local_origin)
        except ValueError:
            self.stop()
            raise

    def _fixed_ready(self, origin):
        from .remote_control import normalized_origin
        self.server.public_origin = normalized_origin(origin)
        self.store.set_setting('origin', self.server.public_origin)
        self.store.set_setting('provider', 'tailscale')
        self.store.set_setting('enabled', '1')
        self.server.arm_pairing()
        self.server.changed.emit()

    def _fixed_failed(self, message):
        self.stop()
        self.fixed_tunnel.message = message
        self.tunnel.message = message
        self.app.log(message)
        self.server.changed.emit()

    def resume(self):
        if self.store.setting('provider') == 'tailscale':
            self.start_fixed()
        else:
            self.start(self.store.setting('origin'))

    def _tunnel_failed(self, message):
        self.stop()
        self.tunnel.message = message
        self.app.log(message)
        self.server.changed.emit()

    def _heartbeat(self):
        self.server.notifications.poll(getattr(self.app, '_event_calendar', None), self.server.public_origin)
        for sock in list(self.server.sockets):
            self.server.send(sock, {"type": "heartbeat", "time": time.time()})

    def _busy(self):
        from .operation_state import busy
        return busy(self.app)

    def _working(self):
        """Busy, or LAB goes on by itself in a moment with no task running yet:
        waiting for the live price, the sheet's lines or the fresh balance
        after a question. Not over: the order may still be sent."""
        state = vars(self.app)
        return bool(self._busy() or state.get("_margin_wait_token") is not None
                    or state.get("_balance_reentry_pending") is not None)

    def _declined(self, item):
        """The operation's last question was answered 取消 (or was a notice
        read and closed). Unknown counts as 「go on」: then it is reported."""
        if not item.get("asked") or self.dialog is None:
            return False
        try:
            said_no = getattr(self.dialog, "said_no", None)
            return bool(said_no() if said_no is not None else self.dialog.result() == 0)
        except RuntimeError:
            return False

    def _direction_queueable(self):
        """Only a sheet read (e.g. right after switching 方案, also from the
        phone) is running: the 方向 can be picked now, like on the computer."""
        from .operation_state import only_reading
        active = self.active
        return (only_reading(self.app) and self._desktop_ok and self._current_dialog() is None
                and (active is None or active.get("action") == "profile"))

    def _sync_queueable(self):
        """Busy only with a sheet read / the automatic sync: a 階段 or 方案
        picked on the phone waits for it instead of being refused."""
        from .operation_state import only_reading
        return (self.active is None and self._busy() and only_reading(self.app)
                and self._desktop_ok and self._current_dialog() is None)

    def _status(self, text):
        self.phase = text

    def _fill_step(self, step):
        # Called from the worker thread: only records a finished step.
        steps = self._fill_steps
        if steps is not None:
            self._fill_steps = dict(steps, done=steps["done"] | {step})

    def _both_entered(self, entry):
        self.both_entered.emit(entry)       # worker thread -> window thread

    def _push_both_entered(self, entry):
        """An entry started on the phone: pushed as soon as both fills are
        confirmed, without waiting for the SL／TP sync (使用者 2026-12-22:
        the push came 4–5 s late). All well after it: nothing more is pushed."""
        item = self.active
        push = getattr(self.app, "_push_trade_message", None)
        if (push is None or not item or item.get("action") != "fill_both" or item.get("single")
                or item.get("entered_tag") or not (self._fill_steps or {}).get("sync")):
            return
        from .entry_status_report import both_entered_push
        price = getattr(getattr(self.app, "instruction", None), "format_price", None)
        message = both_entered_push(entry, price)
        item["entered_tag"] = "entry-" + str(item["id"])
        push(message["title"], message["body"], tag=item["entered_tag"])

    def _fill_progress(self):
        app = getattr(self, "app", None)
        if (getattr(app, "_active_tasks", 0) and getattr(app, "_active_task_name", "") == "兩邊平倉"):
            # 一鍵平倉 running: the same progress card as 填入兩邊, one line
            # (display only - the close itself reports its result as before).
            count = int(getattr(app, "_close_both_sides_shown", 2) or 2)
            label = "場內／外平倉" if count == 2 else "平倉" if count == 1 else f"平倉（{count} 個帳戶）"
            return [dict(label=label, done=False)]
        steps = self._fill_steps
        if not (self.active and self.active.get("action") == "fill_both" and steps):
            return None
        from .trade_notice import fill_progress
        return fill_progress(steps)

    def _pair_progress(self):
        """The two lines of the same card (fill_progress.pair): an entry
        started on the phone, or any 平倉. Display only."""
        from .fill_progress import pair
        state = pair()
        if state is None:
            return None
        if state["kind"] == "enter":
            if self.active and self.active.get("action") == "fill_both" and not state["over"]:
                self._pair_shown = state["id"]
            if self._pair_shown != state["id"]:
                return None
        return state

    def _error(self, text):
        if self.active:
            kind = self.app._daily_end_kind(text)
            if kind:
                title, body = self.app._daily_end_copy(self.app.profiles.active_name, kind)
                self.active["sheet_notice"] = dict(title=title, message=body)
                # The same read already supplied a shared desktop/phone
                # notice, or the profile-switch toast; do not stack an error.
                self.active["receipt_shown"] = True
                text = body
            elif str(text).startswith("試算表讀取失敗："):
                text = f"{self.app.profiles.active_name}：試算表讀取失敗，暫停進場，請重新讀取。"
                self.active["sheet_notice"] = dict(title="試算表讀取失敗", message=text)
                self.active["receipt_shown"] = True
            self.active["errors"].append(str(text))

    def _order_pressed(self):
        # From the worker thread, right before the first order / 平倉 click.
        item = self.active
        if item is not None:
            item["order_pressed"] = True
            # An error ends its run, so one from before this click belongs to
            # an earlier try (再填入兩邊): not the result of this entry.
            item["errors"].clear()

    @staticmethod
    def _ran(tasks):
        """「waiting」 only asked something (已有進場紀錄, 換算手數): not a run."""
        return [task for task in tasks if task["status"] != "waiting"]

    @staticmethod
    def _nothing_done(item):
        """What certainly did not happen; "" when an order was pressed or
        something else may have been changed already."""
        if item.get("order_pressed"):
            return ""
        action = item["action"]
        return "沒有送單" if action.startswith("fill_") else "沒有平倉" if action == "close_both" else ""

    def _task_result(self, result):
        if self.active:
            tasks, name = self.active["tasks"], str(result.get("name") or "")
            before = [task for task in tasks if task.get("name") == name and task["status"] in {"failed", "stopped"}]
            if before and result.get("status") == "completed" and name.startswith("填入"):
                # Filled again and done this time: the first try is history.
                tasks[:] = [task for task in tasks if task not in before]
                self.active["errors"].clear()
            tasks.append(dict(result))
            ours = (("同步",) if self.active["action"] == "sync" or self.active.get("single")
                    else ("填入", "重新", "異常後", "倒數進場"))
            if (result.get("status") != "waiting" and name.startswith(ours)
                    and not self.active.pop("receipt_new", False)):
                # A result of its own without a receipt: never the last one's words.
                self.active.update(told=False, push=None)
            self.last_busy = self.last_work = time.monotonic()

    def _report(self, result):
        if self.active:
            self.active["report"] = {key: result.get(key) for key in ("title", "message", "success")}
            # 平掉／補進 after a one-side entry has no push text: its own words,
            # not once more those of the entry before it.
            self.active["push"] = (dict(result["push"]) if isinstance(result.get("push"), dict) else
                                   dict(title=result["title"], body=str(result.get("message") or ""))
                                   if self.active.get("push") and result.get("title") else None)
            # 平掉 one side: told with the balance when that notice comes (one close, one push).
            from .half_entry import balance_follows
            told = bool(result.get("_half_closed")) and balance_follows(self.app, result["_half_closed"])
            self.active.update(told=told, receipt_new=True)
            self.last_busy = self.last_work = time.monotonic()

    def _single_report(self, result):
        """A one-side entry (other side 其他裝置／無) has no two-side receipt:
        its own confirmed fill is the phone's result, never 「尚未取得完整成交確認，
        請核對兩側」 (2026-12-08: two such entries were recorded that way)."""
        if not self.active or not str(self.active.get("action", "")).startswith("fill_"):
            return
        role = result.get("role")
        if role not in ("internal", "external"):
            return
        # A one-side entry sends its own push (gui), never the two-side one.
        self.active["single"] = True
        side = "場內" if role == "internal" else "場外"
        lines = [f"{side}（{result.get('platform', '')}）：已確認進場",
                 f"{side}成交價：{result.get('entry', '')}"]
        if result.get("other_device", True):
            if role == "internal":
                lines.append(f"場外請在別的裝置設定：止損價 {result.get('sl', '')}，止盈價 {result.get('tp', '')}")
            else:
                lines.append("請輸入場內進場價，讓電腦調整場外止損／止盈。")
        if result.get("price_gap"):
            lines.append(str(result["price_gap"]))
        self.active["report"] = dict(title=f"{side}開倉已確認", message="\n".join(lines), success=True)
        self.last_busy = time.monotonic()

    def _close_result(self, text):
        """兩邊平倉 started on the phone: its record says what really happened
        on each side, never 「已完成」 when a side was not closed."""
        if not self.active or self.active.get("action") != "close_both":
            return
        from .close_both import close_result_status, close_result_title, compact_close_results
        lines = [line for line in str(text).splitlines() if line.strip()]
        success = bool(lines) and all(close_result_status(line) in {"closed", "empty"} for line in lines)
        single = getattr(self.app, "_close_both_sides_shown", 2) == 1
        self.active["report"] = dict(title=close_result_title(text, "平倉結果" if single else "兩邊平倉結果"),
                                     message=compact_close_results(text, self.app.profiles.active_name),
                                     success=success)
        if not success:
            # The desktop result box is already mirrored to the phone.
            self.active["receipt_shown"] = True
        self.last_busy = time.monotonic()

    def _current_dialog(self):
        modal = QApplication.activeModalWidget()
        if modal is not None:
            return modal
        candidates = (*reversed(getattr(self.app, "_after_close_notices", []) or []),
                      *reversed(list((getattr(self.app, "_single_boxes", {}) or {}).values())),
                      getattr(self.app, "_auto_entry_receipt", None),
                      getattr(self.app, "_close_selection_dialog", None), self.dialog)
        for candidate in candidates:
            if candidate is not None:
                try:
                    if candidate.isVisible():
                        return candidate
                except RuntimeError:
                    pass
        return None

    @staticmethod
    def _needs_desktop(dialog):
        """A window the phone cannot answer faithfully: not a plain message
        (a settings / calibration window), or one with choices the phone
        does not show (lists, drop-downs, number boxes)."""
        from PySide6.QtWidgets import (QAbstractItemView, QAbstractSlider, QAbstractSpinBox,
                                       QComboBox, QMessageBox as QtBox, QRadioButton)
        from .gui import ThemedMessageBox
        if not isinstance(dialog, (QtBox, ThemedMessageBox)):
            return True
        return any(widget.isVisible() for kind in (QComboBox, QAbstractSpinBox, QAbstractItemView,
                                                   QAbstractSlider, QRadioButton)
                   for widget in dialog.findChildren(kind))

    def _dialog_snapshot(self):
        dialog = self._current_dialog()
        if dialog is self.settings_dialog or dialog is None:
            return None
        shared = dialog.property("phoneDialog") is True
        # Shown to the phone that started this operation, as before.
        owned = bool(self.dialog_owner) and (self.active is not None or dialog is self.dialog)
        if self.active is None and dialog is not self.dialog:
            # Every window that waits on the computer is shown on the phone
            # too (2026-12-08: an unseen computer question blocked a phone
            # entry). A new one is claimed on its first valid click.
            self.dialog_owner = None
        if dialog is self.consumed_dialog:
            return dict(id="", title=dialog.windowTitle(), text="正在處理確認…",
                        buttons=[], checks=[], desktop_required=False)
        if dialog is not self.dialog:
            import secrets
            self.dialog_id = secrets.token_hex(12)
            self.dialog_widgets.clear()
            self.dialog = dialog
        if self.active:
            self.active["asked"] = True
            if dialog.objectName() == "autoEntryResultDialog":
                self.active["receipt_shown"] = True
        import re as _re
        texts = []
        for label in dialog.findChildren(QLabel):
            if (label.isVisible() and label.objectName() not in
                    {"dialogTitle", "messageIcon"} and label.text().strip() not in {"?", "!", "×", "i"}):
                if label.text().strip():
                    texts.append(_re.sub(r"<[^>]+>", "", label.text()))
        for browser in dialog.findChildren(QTextBrowser):
            if browser.isVisible():
                texts.append(browser.toPlainText())
        buttons, checks = [], []
        for widget in dialog.findChildren(QPushButton)+dialog.findChildren(QCheckBox):
            if not widget.isVisible() or not widget.text().strip() or widget.property("phoneHidden") is True:
                continue
            key = str(id(widget))
            self.dialog_widgets[key] = widget
            enabled = widget.isEnabled() and (not self._busy() or bool(self.active)
                        or widget.property("phoneDismiss") is True)
            item = dict(id=key, text=widget.text().replace("&", ""), enabled=enabled)
            if isinstance(widget, QPushButton):
                item["default"] = bool(widget.isDefault())
                # The computer colours the action (accept) button; the phone
                # highlights that same button instead of the focused default.
                item["accept"] = widget.property("messageRole") == "accept"
                item["danger"] = widget.property("danger") is True
                item["pip"] = widget.property("phonePip") is True
                copy_text = widget.property("phoneCopyText")
                if isinstance(copy_text, str):
                    item.update(copy_text=copy_text, copy_label=widget.property("phoneCopyLabel") or widget.text(),
                                copy_role=widget.property("phoneCopyRole") or "")
            if isinstance(widget, QCheckBox):
                item["checked"] = widget.isChecked()
                checks.append(item)
            else:
                buttons.append(item)
        # Editors: read-only boxes are shown as text; a box marked
        # phoneInput (e.g. 場內進場價) can be typed on the phone; any other
        # editor still means the step must be done on the computer.
        inputs = []
        # Rows the phone draws itself (換新帳號, 出金…); their labels and
        # editors on the computer are not sent a second time.
        form = dialog.phone_form() if callable(getattr(dialog, "phone_form", None)) else None
        # Not marked for the phone and not part of its own operation: the
        # phone sees it, but only a plain message can be answered there.
        unsupported = dialog.property("desktopOnly") is True or (
            not shared and not owned and self._needs_desktop(dialog))
        for editor in dialog.findChildren(QLineEdit):
            if form is not None or not editor.isVisible():
                continue
            if editor.isReadOnly() and dialog.property("phoneDialog") is True:
                continue
            if editor.property("phoneInput") is True:
                key = str(id(editor))
                self.dialog_widgets[key] = editor
                inputs.append(dict(id=key, placeholder=editor.placeholderText(), value=editor.text()))
            else:
                unsupported = True
        from .close_selection import selection_snapshot
        return dict(id=self.dialog_id, title=dialog.windowTitle(),
                    text=(dialog.property("phonePriceSummary") or dialog.property("noticeText")
                          or "\n".join(dict.fromkeys(texts)))[:12000],
                    notice=dialog.property("tradeNotice"),
                    price_grid=dialog.property("phonePriceGrid") is True,
                    close_selection=(selection_snapshot(dialog)
                                     if dialog.property("closeSelection") is True else None),
                    form=form, buttons=[] if unsupported else buttons, checks=checks,
                    inputs=[] if unsupported else inputs, desktop_required=unsupported)

    def snapshot(self):
        app = self.app
        busy = self._busy()
        modal = self._current_dialog()
        dialog_state = self._dialog_snapshot()
        available = not busy and not self.active and modal is None and self._desktop_ok
        from .operation_state import only_reading
        queueable = self._sync_queueable()
        queued = bool(self.active and self.active.get("queued"))
        syncing = (bool(getattr(getattr(app, "_sheet_balance_sync_manager", None), "busy", False))
                   and (not busy or only_reading(app)))
        parameters = {key: dict(raw=app.parameter_inputs[key].text(),
                               value=app.parameter_inputs[key].placeholderText(),
                               enabled=available and app.parameter_inputs[key].isEnabled()) for key in FIELDS}
        options = {key: dict(checked=widget.isChecked(), enabled=available and widget.isEnabled())
                   for key, widget in self._options().items()}
        calendar = getattr(app, "_event_calendar", None)
        # The news list is the costly part and this runs every 0.15 s on the
        # GUI thread (it made the spinner and dragging stutter). Rebuild it
        # only when the calendar changed, or every 5 s for the time window.
        news_key = None
        if calendar is not None:
            items = getattr(calendar, "news", None) or []
            news_key = (id(calendar), len(items), id(items[0]) if items else None,
                        len(getattr(calendar, "events", None) or ()), int(time.monotonic() // 5))
        cached = getattr(self, "_news_cache", None)
        news = cached[1] if cached is not None and cached[0] == news_key else []
        if calendar is not None and (cached is None or cached[0] != news_key):
            from datetime import datetime, timedelta, timezone
            from .calendar_events import publication_values, events_for_display
            from .news_relevance import assess_headline, KEYWORDS
            def news_item(event, scheduled):
                title = calendar.title(event.title)
                assessment = assess_headline(event.title, scheduled=scheduled)
                parts, end = [], 0
                for match in KEYWORDS.finditer(title):
                    parts.extend(((title[end:match.start()],False),(match.group(),True)))
                    end = match.end()
                parts.append((title[end:],False))
                return dict(when=event.when.isoformat(), title=title, original=event.title, source=event.source,
                    scheduled=scheduled, details=event.details, local_rest=event.source == '休市提醒',
                    category='休市提醒' if event.source == '休市提醒' else assessment.category,
                    color='#aaa5b7' if event.source == '休市提醒' else assessment.color, parts=parts,
                    values=publication_values(event.details) if scheduled else {})
            recent = datetime.now(timezone.utc)-timedelta(days=1)
            for event in sorted(event for event in events_for_display(calendar, datetime.now(timezone.utc))
                                if recent <= event.when <= datetime.now(timezone.utc)+timedelta(days=45))[:60]:
                news.append(news_item(event, True))
            recent = datetime.now(timezone.utc)-timedelta(days=7)  # published news: one week
            for event in calendar.news[:150]:
                from .news_relevance import assess_headline
                from .event_summary import relevant_announcement
                if not recent <= event.when <= datetime.now(timezone.utc) or not relevant_announcement(event.title):
                    continue
                news.append(news_item(event, False))
            self._news_cache = (news_key, news)
        # 「已達到獲利目標」 etc.: the "!" sits on 每日獲利/虧損 (same as desktop).
        pnl_warning = app._balance_warning_active() and app._pnl_warning(app._balance_range_warning_detail())
        daily_kind = app._daily_end_kind(app._balance_range_warning_detail())
        daily_title = app._daily_end_copy("", daily_kind)[0] if daily_kind else ""
        entry_available = available and not app._balance_warning_active() and not getattr(app, "_sheet_read_pending", False)
        # (with a payout recorded, or a reset to wait for, 填入 only asks)
        waits = account_step.waiting(app)
        fill_available = entry_available or (available and bool(waits))
        ruler = app.account_ruler.state
        ruler_key = (ruler, getattr(app.account_ruler, 'counter_side', 'external'))
        if ruler_key != getattr(self, '_ruler_state', None):
            from .progress_ruler import mobile_ruler_key, render_mobile_ruler
            import hashlib
            self.server.ruler_image = render_mobile_ruler(ruler, ruler_key[1])
            self._ruler_state = ruler_key
            self._ruler_revision = hashlib.sha256(self.server.ruler_image).hexdigest()[:16]
            self._ruler_key = mobile_ruler_key(ruler, self.server.ruler_image)
            self._ruler_moved(ruler, ruler_key[1])
        return dict(
            profile=app.profiles.active_name, profiles=app.profiles.names(),
            stage=app.stage_selector.currentText(),
            stages=[app.stage_selector.itemText(i) for i in range(app.stage_selector.count())],
            stage_enabled=(available and app.stage_selector.isEnabled())
                          or (queueable and app.stage_selector.count() > 0),
            **self._products(available, queueable),
            profile_enabled=available or queueable,
            direction=app.internal_direction_input.currentData(),
            direction_enabled=(available or self._direction_queueable()) and app.internal_direction_input.isEnabled(),
            platforms={role: getattr(app, role+"_platform").currentText() for role in ("internal", "external")},
            parameters=parameters, options=options,
            values={key: value.text() for key, value in app.data_labels.items()},
            ruler=json.loads(json.dumps(asdict(ruler), default=str)) if ruler is not None else None,
            ruler_revision=getattr(self, '_ruler_revision', ''),
            # The picture from which only the balance moved to this one.
            ruler_from=getattr(self, '_ruler_from', ''),
            ruler_key=getattr(self, '_ruler_key', []),
            warnings={"internal_balance": app._balance_warning_active() and not pnl_warning,
                      "daily_pnl": pnl_warning,
                      "expected_sl_combined": app._expected_sl_warning_values() is not None},
            actions={"fill_both": fill_available and app.action_buttons["填入兩邊"].isEnabled(),
                     "fill_internal": fill_available and app.action_buttons["填入場內"].isEnabled(),
                     "fill_external": fill_available and app.action_buttons["填入場外"].isEnabled(),
                     "update": available, "sync": available, "view_sl_tp": available,
                     "close_both": available,
                     "account_step": available and bool(getattr(ruler, "key", "")),
                     "read_balance": available and app.internal_platform.currentText() in ("cTrader", "MT5")
                     and not getattr(app, "_balance_read_running", False),
                     "day_start_pnl": available and not getattr(app, "_balance_read_running", False)},
            balance_ready=getattr(app, "_balance_button_state", "") == "ready",
            balance_recorded=app._day_start_record() is not None,
            balance_intro=not app._shared_setting("balance_intro_seen", False),
            pnl_ready=getattr(app, "_day_start_button_state", "") == "ready",
            balance_same_note=dict(getattr(app, "balance_same_note", None) or {"id": 0}),
            balance_audit=balance_audit.payload(app),
            rest_settings=self._rest_settings(),
            available=available, busy=busy or bool(self.active),
            can_stop=self._can_stop_operation(busy),
            # One 「同步中」 for the whole automatic sync (no 操作中 → 正常 →
            # 操作中 flicker); a dialog it waits for still comes first.
            health="無法操作" if not self._desktop_ok else "排隊中" if queued
                   else "執行中" if (busy and not syncing) or self.active else
                   f"請先處理電腦上的「{modal.windowTitle() or '確認'}」視窗" if modal and dialog_state is None else
                   "請確認下方提示" if modal else "同步中" if syncing else waits if waits else daily_title if daily_title else "請確認場內倉位" if is_size_note(app._balance_range_warning_detail()) else "請調整場內餘額" if app._balance_warning_active()
                   else "等待交易資料" if app.instruction is None else "正常",
            phase=self.phase, dialog=dialog_state, news=news,
            fill_progress=self._fill_progress(),
            pair=self._pair_progress(), motion=motion.chosen(),
            platform_opening=app.platform_launch_text() if hasattr(app, "platform_launch_text") else "",
            # Same as the side panel's 目前持倉: may be another 方案 with a position.
            live_pnl=(getattr(app, "live_pnl_payload", None) or {}).get("state"),
            live_profile=(getattr(app, "live_pnl_payload", None) or {}).get("profile") or app.profiles.active_name,
            live_choices=list((getattr(app, "live_pnl_payload", None) or {}).get("choices") or []),
            # 有沒有持倉／距上次平倉 of the active 方案, as on the computer.
            position_status=position_status.phone(getattr(app, "position_status_value", None)),
            live_closed=public_closed_card(app.shown_after_close_card()) if hasattr(app, "shown_after_close_card") else None,
            news_error=calendar.error if calendar else "消息尚未載入",
            pip_stream=self.pip_stream.path,
        )

    def _ruler_moved(self, state, side):
        """Another 帳號進度 picture: does only the balance differ from the last
        one of the same 方案 and sheet? Then a phone may show it going there."""
        from .progress_ruler import AccountRuler
        self._ruler_from, self._ruler_steps, self._ruler_strip = '', None, b''
        if state is None:
            return                          # being read again: the last one still counts
        scope, last = getattr(self.app.account_ruler, 'scope', None), getattr(self, '_ruler_last', None)
        self._ruler_last = (scope, side, state, self._ruler_revision)
        if (last and scope is not None and last[:2] == (scope, side) and motion.chosen()
                and last[2].balance != state.balance and AccountRuler._same_lines(last[2], state)):
            self._ruler_from, self._ruler_steps = last[3], (last[2], state, self.server.ruler_image, side)

    def _ruler_way(self, version, before):
        """The strip of that, painted only when a phone asks (once per close,
        about 50 ms of this thread); never while a platform is operated."""
        from .windows import operating
        if ((version, before) != (getattr(self, '_ruler_revision', ''), getattr(self, '_ruler_from', ''))
                or not self._ruler_steps or operating()):
            return b''
        if not self._ruler_strip:
            from .progress_ruler import render_mobile_ruler_way
            try:
                self._ruler_strip = render_mobile_ruler_way(*self._ruler_steps)
            except Exception:               # only the way there: the picture itself is served as ever
                from . import crash_log
                crash_log.record('motion: the balance for a phone')
                self._ruler_steps = None
        return self._ruler_strip

    def _products(self, available, queueable):
        """商品 as the side panel shows it; without the sheet's list (old
        sheet / CSV) it is shown only."""
        source = self.app.product_selector
        names = [source.itemText(i) for i in range(source.count())]
        if names:
            return dict(products=names, product=source.currentText(),
                        product_enabled=(available and source.isEnabled()) or queueable)
        symbol = self.app.data_labels["symbol"].text().strip()
        return dict(products=[symbol] if symbol not in ("", "-", "—") else [],
                    product=symbol, product_enabled=False)

    def _entry_started(self):
        """The first order / 平倉 was clicked: it is finished, never stopped half way."""
        return getattr(getattr(self.app, "emergency", None), "committed", False) is True

    def _can_stop_operation(self, busy):
        item = self.active
        if not item or not busy or item.get("stop_requested") or self._entry_started():
            return False
        return (item["action"] in {"fill_both", "fill_internal", "fill_external", "sync", "close_both"}
                or (item["action"] == "dialog" and bool(item.get("dialog_started_tasks"))))

    def _pip_tick(self):
        # Keep the stream warm while a phone page is open so PiP starts at once;
        # while a phone's PiP is open it waits much longer for a quiet player
        # (locked / swiped aside) before stopping - see pip_stream.
        self.pip_stream.hold = getattr(self.server, "pip_active", False) is True
        if self.server.sockets and self.pip_stream.available:
            self.pip_stream.last_request = time.monotonic()
            if not self.pip_stream.running:
                self.pip_stream.start()
        self.pip_stream.tick()

    def _render_pip_frame(self) -> bytes:
        """目前持倉 for the phone PiP: title, 方案, time, then the side panel's bar."""
        from datetime import datetime
        from PySide6.QtCore import QPoint, QRectF
        from PySide6.QtGui import QColor, QFont, QImage, QPainter, QRegion
        from PySide6.QtWidgets import QWidget
        from .live_pnl_view import FONT, LivePnlBar, MUTED
        from .pip_stream import HEIGHT, WIDTH
        app = self.app
        payload = getattr(app, "live_pnl_payload", None) or {}
        if self._pip_bar is None:
            # Same bar as the desktop 目前持倉 panel (compact, 360 wide window).
            self._pip_bar = LivePnlBar(compact=True)
            self._pip_bar.resize(332, LivePnlBar.BASE_HEIGHT)
        bar = self._pip_bar
        bar.closed_time_align = Qt.AlignCenter
        bar.set_state(payload.get("state"))
        status = getattr(app, "position_status_value", None)
        bar.set_held(status["held"] if status else False)
        bar.set_closed(app.shown_after_close_card() if hasattr(app, "shown_after_close_card") else None)
        image = QImage(WIDTH, HEIGHT, QImage.Format_ARGB32)
        image.fill(QColor("#111116"))   # the desktop 目前持倉 panel's background
        p = QPainter(image)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        k = WIDTH / 360
        p.scale(k, k)

        def text(rect, value, color, size, bold=False, align=Qt.AlignVCenter | Qt.AlignLeft):
            font = QFont(FONT)
            font.setPixelSize(size)
            font.setBold(bold)
            p.setFont(font)
            p.setPen(QColor(color))
            p.drawText(rect, align, value)

        # Header like the desktop 目前持倉 panel: 「目前持倉」 + 方案 on the left,
        # 更新 time on the right; inset from the corners because a small PiP
        # window rounds/crops them.
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QFontMetricsF

        def line(x, value, color, size, bold=False, anchor="left", baseline=23):
            font = QFont(FONT)
            font.setPixelSize(size)
            font.setBold(bold)
            p.setFont(font)
            p.setPen(QColor(color))
            width = QFontMetricsF(font).horizontalAdvance(value)
            left = x - width if anchor == "right" else x - width / 2 if anchor == "center" else x
            p.drawText(QPointF(left, baseline), value)
            return width

        title = line(22, "目前持倉", "#ece8f1", 13, True)
        stamp = line(338, datetime.now().strftime("%H:%M:%S"), "#8d879b", 10, anchor="right")
        if getattr(self.server, "pip_silent", False):
            stamp += 4 + line(338 - stamp - 4, "鎖定不更新", MUTED, 6, anchor="right")  # small, before the time
        profile = payload.get("profile") or app.profiles.active_name or ""
        room = 338 - stamp - 12 - (22 + title + 8)
        font = QFont(FONT)
        font.setPixelSize(11)
        profile = QFontMetricsF(font).elidedText(profile, Qt.ElideRight, max(0, room))
        line(22 + title + 8, profile, "#b8a8d5", 11)
        deadline = getattr(app, "entry_countdown_deadline", None)
        if deadline and getattr(app, "entry_countdown_phone", False):
            # 其他裝置 entry countdown: shown on the phone PiP (no Dynamic Island for web).
            remaining = max(0.0, deadline - time.monotonic())
            line(180, getattr(app, "entry_countdown_label", "倒數進場"), MUTED, 12, anchor="center", baseline=110)
            line(180, f"{remaining:.1f}", "#ffffff", 44, True, "center", baseline=165)
        else:
            p.translate(14, 36)
            bar.render(p, QPoint(0, 0), QRegion(), QWidget.RenderFlag.DrawChildren)
        p.end()
        return bytes(image.constBits())[:WIDTH * HEIGHT * 4]

    def _history_page(self, query):
        """Read-only view of the desktop stores; never part of the quote loop."""
        import hashlib
        from .close_history import FIELDS as history_fields
        if query['tab'] == 'close':
            history = self.app.close_history
            from .close_history import current_day_rows, sort_rows
            # Same order as the computer: 持倉中 on top, then 進場／平倉 time.
            stored = sort_rows(current_day_rows(history,self.app), query.get('sort', 'entry'))
            profiles = sorted({r.get('profile', '') for r in stored if r.get('profile')})
            rows = [{key: row[key] for key in ('id', 'recorded_at', *history_fields) if key in row}
                    for row in stored if not query['profile'] or row.get('profile') == query['profile']]
            error = history.error
        else:
            rows = [dict(text=line) for line in reversed(self.app.log_text.toPlainText().splitlines())]
            profiles, error = [], ''
        revision = hashlib.sha256(json.dumps([rows, profiles, error], ensure_ascii=False,
                                             sort_keys=True).encode()).hexdigest()[:16]
        offset, limit = query['offset'], query['limit']
        return dict(rows=rows[offset:offset+limit], total=len(rows), profiles=profiles,
                    revision=revision, error=error)

    def _rest_settings(self):
        from .gui import rest_close_minutes
        from .rest_reminders import normalize_settings
        ui = self.app.store.data.get("ui", {})
        try:
            reminder = normalize_settings(ui.get("rest_reminder", {}))
        except ValueError:
            reminder = {"enabled": False, "minutes": [60, 30], "custom": False}
        scope = ui.get("rest_close_all", {})
        from datetime import datetime, timedelta, timezone
        from .calendar_events import format_event_time
        from .gui import next_rest_close_time, rest_close_notice, rest_starts_for
        from .rest_reminders import rest_occurrences
        now = datetime.now(timezone.utc)
        revision = self._rest_revision()
        cached = getattr(self, '_rest_settings_cache', None)
        cache_key = (revision, json.dumps(reminder, sort_keys=True), int(now.timestamp() // 30))
        if cached is not None and cached[0] == cache_key:
            return cached[1]
        taipei = timezone(timedelta(hours=8))
        rest = next((t for t in rest_occurrences({"enabled": True}, now) if t > now), None)
        next_rest = (f"下次黃金例行休市：{rest.astimezone(taipei):%m/%d} {format_event_time(rest)}（台北）"
                     if rest else "")
        # This 方案's rest (the sheet note 「關單時間」 may make it earlier).
        close_rest = min((t for t in rest_starts_for(self.app.store.data, now) if t > now), default=None)
        # Same wording as the computer's 休市平倉設定.
        when = next_rest_close_time(self.app.store.data, now)
        if ui.get("rest_close_enabled") is not True:
            next_close = "這個方案沒有開休市平倉（主畫面勾選後才會執行）"
        else:
            next_close = ("這個方案下次約 " + when.astimezone(taipei).strftime("%m/%d %H:%M") + " 執行（台北時間）"
                          if when else "下次執行時間：無")
        schedule_rows = getattr(self.app, "rest_close_schedule", lambda: [])()
        schedule = ("有開休市平倉的方案（依執行順序）：\n" + "\n".join(
            f"{i}. {name}：{at.astimezone(taipei):%m/%d %H:%M}（休市前 {minutes} 分鐘）"
            for i, (at, name, minutes) in enumerate(schedule_rows, 1))
            + "\n不管目前開哪個方案，以上都會執行。") if schedule_rows else "目前沒有方案開啟休市平倉。"
        from types import SimpleNamespace
        from .gui import RestCloseSettingsDialog
        proxy = SimpleNamespace(app=self.app, _data=lambda: self.app.store.data)
        rows = RestCloseSettingsDialog._profile_rows(proxy, now)
        try:
            seconds = max(1, min(60, int(ui.get('entry_countdown_seconds', 15))))
        except (TypeError, ValueError):
            seconds = 15
        value = {"reminder": {"enabled": reminder["enabled"], "minutes": reminder["minutes"],
                             "custom": reminder["custom"], "next": next_rest},
                "close": {"minutes": rest_close_minutes(self.app.store.data),
                          "internal": scope.get("internal") is True,
                          "external": scope.get("external") is True,
                          "next": next_close, "schedule": schedule, "revision": revision,
                          "countdown": seconds,
                          "rest_at": close_rest.timestamp() if close_rest else None,
                          "note": rest_close_notice(self.app.store.data, now),
                          "profiles": [dict(name=name, minutes=minutes, checked=on, active=active,
                                            when=at.timestamp() if at else None, note=note)
                                       for at, name, minutes, on, active, note in rows]}}
        value["random"] = self._random_settings()
        self._rest_settings_cache = (cache_key, value)
        return value

    def _random_settings(self):
        """隨機 TP/SL 點數 of the open 方案 for the phone's 設定; the sheet's
        current points so the phone can show 點數／金額 as it is typed."""
        from . import random_targets
        cfg = random_targets.config(self.app.store.data.get("ui", {}))
        confirmed = random_targets.ranges(cfg) is not None
        raw = getattr(self.app, "sheet_instruction", None)
        basis = None
        if raw is not None:
            from .products import usd_per_point
            size = usd_per_point(raw, "internal") or random_targets.contract_size(raw.symbol)
            basis = dict(tp=float(abs(raw.internal.tp_points)), sl=float(abs(raw.internal.sl_points)),
                         money=float(size * raw.internal.lot) if size is not None else None)
        return dict(profile=self.app.profiles.active_name, confirmed=confirmed,
                    values={k: str(cfg.get(k, "")) if confirmed else "" for k in random_targets.FIELDS},
                    suggested=dict(random_targets.SUGGESTED), basis=basis,
                    enabled=bool(getattr(getattr(self.app, "random_tpsl_checkbox", None), "isChecked", lambda: False)()))

    def _rest_revision(self):
        """Opaque guard, including bindings; never send configurations to phones."""
        import hashlib
        from .close_followup import binding_context
        profiles = self.app.profiles
        values = []
        for name in profiles.names():
            data = self.app.store.data if name == profiles.active_name else profiles.load_profile(name)
            ui = data.get('ui', {})
            random_cfg = ui.get('random_tpsl') if isinstance(ui.get('random_tpsl'), dict) else {}
            values.append((name, {key: ui.get(key) for key in ('rest_close_minutes', 'rest_close_enabled',
                           'entry_countdown_seconds')}, binding_context(data, self.app._trading_day_now()),
                           {k: random_cfg.get(k) for k in ('confirmed', 'tp_up', 'tp_down', 'sl_down')}))
        return hashlib.sha256(json.dumps([profiles.active_name, values], default=str,
                                        sort_keys=True).encode()).hexdigest()[:16]

    @staticmethod
    def _clean_rest_settings(args):
        """Phone 休市提醒 (消息 page) and/or 休市平倉 (gear): either part alone."""
        from .gui import REST_CLOSE_CUSTOM_RANGE
        from .rest_reminders import normalize_settings
        if set(args) == {'editor'}:
            editor = args['editor']
            if not isinstance(editor, dict) or not isinstance(editor.get('revision'), str):
                raise ValueError('設定已變更，請重新開啟。')
            op = editor.get('op')
            fields = {'countdown': {'seconds'}, 'profile': {'name', 'checked'},
                      'apply': {'time', 'profiles'}, 'close_draft': {'time', 'profiles'},
                      'random': {'tp_up', 'tp_down', 'sl_down'}}
            if op not in fields or set(editor) != fields[op] | {'op', 'revision'}:
                raise ValueError('設定操作格式不正確。')
            if op == 'countdown' and (type(editor['seconds']) is not int or not 1 <= editor['seconds'] <= 60):
                raise ValueError('倒數時間請填 1–60 秒。')
            if op == 'profile' and (not isinstance(editor['name'], str) or type(editor['checked']) is not bool):
                raise ValueError('方案選項不正確。')
            if op == 'random' and any(not isinstance(editor[k], str) or len(editor[k]) > 8
                                      for k in ('tp_up', 'tp_down', 'sl_down')):
                raise ValueError('隨機範圍請輸入 0～50 的數字。')
            if op in {'apply', 'close_draft'} and (
                    not isinstance(editor['time'], str) or len(editor['time']) > 16
                    or not isinstance(editor['profiles'], list) or len(editor['profiles']) > 1000
                    or any(not isinstance(n, str) for n in editor['profiles'])
                    or len(set(editor['profiles'])) != len(editor['profiles'])):
                raise ValueError('套用時間格式不正確。')
            return None, None
        if (not args or not set(args) <= {"reminder", "close"}
                or not all(isinstance(args[k], dict) for k in args)):
            raise ValueError("休市設定格式不正確。")
        reminder = close = None
        if "reminder" in args:
            if not set(args["reminder"]) <= {"enabled", "minutes", "custom"}:
                raise ValueError("休市提醒格式不正確。")
            reminder = normalize_settings(args["reminder"])
        if "close" in args:
            close = args["close"]
            low, high = REST_CLOSE_CUSTOM_RANGE
            if (set(close) != {"minutes", "internal", "external"} or type(close["minutes"]) is not int
                    or not low <= close["minutes"] <= high
                    or type(close["internal"]) is not bool or type(close["external"]) is not bool):
                raise ValueError(f"休市平倉時間請填 {low}–{high} 分鐘。")
        return reminder, close

    def _apply_rest_settings(self, args):
        reminder, close = self._clean_rest_settings(args)
        if 'editor' in args:
            self._apply_rest_editor(args['editor'])
            return
        app = self.app
        ui = app.store.data.setdefault("ui", {})
        previous = {key: ui.get(key) for key in ("rest_reminder", "rest_close_minutes", "rest_close_all")}
        if reminder is not None:
            ui["rest_reminder"] = reminder
        if close is not None:
            ui["rest_close_minutes"] = close["minutes"]
            ui["rest_close_all"] = {"internal": close["internal"], "external": close["external"]}
        try:
            app.save_config()
        except OSError:
            for key, value in previous.items():
                if value is None:
                    ui.pop(key, None)
                else:
                    ui[key] = value
            raise ValueError("休市設定未儲存，請重試。")
        calendar = app._get_event_calendar()
        calendar.changed.emit()
        calendar._check_reminders()
        if reminder is not None:
            # Show the phone's change in the computer's 休市提醒 panel too.
            from .rest_reminder_settings import RestReminderSettings
            for editor in QApplication.allWidgets():
                if isinstance(editor, RestReminderSettings):
                    editor.load()

    def _apply_rest_editor(self, request):
        """Use the desktop editor's real persistence and confirmations, hidden host only."""
        from .gui import RestCloseSettingsDialog, rest_close_minutes_from_text
        from datetime import datetime, timezone
        if request['revision'] != self._rest_revision():
            raise ValueError('方案或休市設定已改變，請查看最新設定後再操作。')
        editor = RestCloseSettingsDialog(self.app)
        editor._phone_guard = lambda: request['revision'] == self._rest_revision()
        result = dict(closed=False, applied=False)
        try:
            op = request['op']
            if op == 'countdown':
                editor.countdown_seconds.setValue(request['seconds'])
                if not editor._save_countdown():
                    raise ValueError('倒數時間未儲存，請重試。')
                result['applied'] = True
            elif op == 'profile':
                if request['name'] not in editor.profile_checks:
                    raise ValueError('方案已改變，請重新開啟設定。')
                editor._set_profile_enabled(request['name'], request['checked'])
                editor._refresh_next()
                result['applied'] = editor.profile_checks[request['name']].isChecked() == request['checked']
            elif op == 'random':
                from .random_targets import SUGGESTED
                if not editor.random_inputs:
                    raise ValueError('這個方案目前無法設定隨機範圍。')
                for key, edit in editor.random_inputs.items():
                    edit.setText(request[key].strip() or SUGGESTED[key])
                if not editor._save_random():
                    raise ValueError(editor.random_error.text() or '隨機範圍未儲存，請重試。')
                self.app._refresh_random_tpsl()
                self.app._show_rest_settings_dot(False)
                result['applied'] = True
            else:
                names = [n for n, c in editor.profile_checks.items() if c.isChecked()]
                if set(names) != set(request['profiles']):
                    raise ValueError('勾選方案已改變，請查看最新設定後再操作。')
                from .gui import rest_close_too_late, rest_starts_for
                now = datetime.now(timezone.utc)
                starts = rest_starts_for(self.app.store.data, now)
                minutes = rest_close_minutes_from_text(request['time'], now, starts)
                if minutes is None:
                    raise ValueError(rest_close_too_late(request['time'], now, starts)
                                     or '請填 1–240 分鐘，或休市前 4 小時內的時間。')
                editor.draft_minutes = minutes
                editor._update_apply_button()
                if op == 'apply':
                    editor._apply_minutes()
                else:
                    result['closed'] = editor._ask_unapplied()
                result['applied'] = editor.draft_minutes is None and not getattr(editor, '_discarded', False)
            if self.active is not None:
                self.active['rest_editor_result'] = result
        finally:
            editor.draft_minutes = None
            editor.deleteLater()

    def _options(self):
        app = self.app
        return {"auto_entry": app.auto_entry_on_fill_both,
                "auto_sync": app.auto_sync_sl_tp_after_entry,
                "auto_sl": app.auto_adjust_repeat_sl,
                **{"rule:"+key: value for key, value in app.trade_rule_checkboxes.items()},
                **({"random_tpsl": app.random_tpsl_checkbox}
                   if getattr(app, "random_tpsl_checkbox", None) is not None else {}),
                "rest_close": app.rest_close_checkbox}

    def tick(self):
        if time.monotonic()-self._desktop_checked > 2:
            self._desktop_ok = interactive_desktop()
            self._desktop_checked = time.monotonic()
        state = self.snapshot()
        self.server.publish(state)
        item = self.active
        if item is not None and item.get("queued"):
            if self._busy():
                if time.monotonic()-item["queued"] > 90:
                    item.pop("queued")
                    item["errors"].append("電腦一直在讀取，本次未切換；請再選一次。")
                    self._finish()
                return
            item.pop("queued")
            waiting = self._current_dialog()
            try:
                if waiting is not None:
                    title = "手機連線" if waiting is self.settings_dialog else waiting.windowTitle()
                    raise ValueError(f"電腦還有「{title}」沒處理，本次未切換；請先處理後再選。")
                self._validate(item["action"], item["args"])
            except ValueError as exc:
                item["errors"].append(str(exc))
                self._finish()
                return
            item["context"] = self._decision_context()
            self.last_busy = time.monotonic()
            self._dispatch()
            return
        if self.active:
            now = time.monotonic()
            if self._working():
                self.last_busy = self.last_work = now
            elif state["dialog"]:
                self.last_busy = now
                if self.active.get("stop_requested") and now-self.last_work > 0.7:
                    # Stopped, and nothing runs any more: this phone operation
                    # is over. The box that tells it (「沒有進場」) stays for
                    # whoever closes it. While the operation was kept open
                    # with it, the phone could not close that box, could
                    # start nothing, and an entry made on the computer
                    # afterwards was reported to the phone as 「已停止後續
                    # 操作」 (2026-12-26).
                    self._finish()
                # The result box stays open until somebody closes it. The push
                # waited for that: 「同步未完成」 reached the phone 56 minutes
                # late, when it was opened again (2026-12-24).
                elif now-self.last_work > 0.7 and self._result_known():
                    self._push_result(self.active)
            elif now-self.last_busy > 0.7:
                self._finish()

    def _finish(self):
        item = self.active
        report = item["report"]
        tasks = self._ran(item["tasks"])
        nothing = self._nothing_done(item)
        quiet = False       # the person at this phone decided it: a line, no box
        if item.get("stop_requested"):
            status, message = "needs_review", "已停止後續操作；請核對目前已完成的結果，不會撤銷已成交持倉。"
            if nothing:
                # No send / close key was pressed. Said so also when LAB's
                # own receipt (「沒有進場」) is on the screen: it read 「請核對
                # 目前已完成的結果，不會撤銷已成交持倉」 with nothing sent.
                message, quiet = f"已停止，{nothing}。", True
        elif item["errors"]:
            status, message = "failed", item["errors"][-1]
        elif report:
            status = "completed" if report.get("success") else "needs_review"
            message = str(report.get("message") or "請核對兩側進場結果。")
        elif item.get("step") and isinstance(getattr(self.app, "_step_said", None), str) and self.app._step_said:
            # (said in a 快訊 or a window already; nothing of an entry ran)
            status, message, quiet = "completed", self.app._step_said, True
        elif item.get("step"):
            status, message, quiet = "not_started", "沒有更改。", True
        elif any(t["status"] in {"failed", "stopped"} for t in tasks):
            status, message = "needs_review", "操作已停止，請核對目前結果；不會重送。"
            if nothing and tasks[-1]["status"] == "stopped":
                message = f"電腦按了停止（ESC 或右鍵），{nothing}。"
        elif tasks and all(t["status"] == "completed" for t in tasks):
            status = "completed"
            message = "填入已完成。" if item["action"].startswith("fill_") else "操作流程已完成。"
            if item["action"] in {"read_balance", "day_start_pnl"}:
                message = getattr(self.app, "_balance_read_message", "") or "餘額讀取流程已結束，請核對目前數值。"
            if item["action"] == "fill_both" and self.app.auto_entry_on_fill_both.isChecked():
                status, message = "needs_review", "流程已結束，但尚未取得完整成交確認，請核對兩側。"
        elif item["action"] in {"warning", "view_sl_tp"}:
            status, message = "completed", "已顯示止盈／止損核對資料。"
        elif item["action"] == "dialog":
            status, message = "completed", "提示已處理。"
        elif item["action"] == "rest_settings":
            updated = item.get('rest_editor_result', {}).get('applied', True)
            status, message = ('completed', '休市設定已儲存。') if updated else ('completed', '未變更休市設定。')
        elif item["action"] == "live_profile":
            status, message = "completed", "已切換顯示的持倉方案。"
        elif item["action"] in {"read_balance", "day_start_pnl"}:
            status = "failed" if getattr(self.app, "_balance_read_error", False) else "completed"
            message = getattr(self.app, "_balance_read_message", "") or "餘額讀取流程已結束，請核對目前數值。"
        elif item["action"] == "balance_help":
            status, message = "completed", "已開啟餘額與今日盈虧說明。"
        elif item["action"] == "refresh_news":
            status, message = "completed", "已要求背景更新消息，來源完成後會同步顯示。"
        elif item["action"] in {"option", "rule"}:
            widget = self._options().get(item["args"]["key"])
            matched = widget is not None and widget.isChecked() == item["args"]["checked"]
            status, message = ("completed", "交易選項已更新。") if matched else ("not_started", "未變更交易選項。")
        elif self._declined(item):
            status, message, quiet = "not_started", f"本次{nothing or '沒有執行'}。", True
        elif nothing:
            # Told to go on (or nobody was asked), but LAB did not.
            status, message = "not_started", f"本次{nothing}：LAB 沒有繼續，請看電腦上的原因後再按一次。"
        else:
            status, message = "not_started", "操作已結束，沒有新增執行結果；請查看畫面或確認是否已取消。"
        result = dict(message=message[:12000], title=report.get("title", "操作結果") if report else "操作結果")
        if item.get('rest_editor_result') is not None:
            result['rest_editor'] = item['rest_editor_result']
        if item.get("sheet_notice") and not report:
            result.update(item["sheet_notice"])
        result["popup_required"] = status != 'completed' and not quiet and not item.get("receipt_shown", False)
        self._push_result(item)
        self.store.finish(item["device"], item["id"], status, result)
        self.active = None
        self.server.reply(item["device"], {"type": "result", "operation": self.store.latest(item["device"])})
        # Keep ownership of an already displayed result card, but not a later
        # unrelated desktop settings window.
        if self._current_dialog() is None:
            self.dialog_owner = None
            self.dialog = None
            self.consumed_dialog = None
        self.server.publish(self.snapshot())

    def _result_known(self):
        """With a box still open: is it the result, not a question before it?"""
        item = self.active
        ran = self._ran(item["tasks"])
        return bool(item["errors"] or item["report"] or ran and (
            ran[-1]["status"] in {"failed", "stopped"} or item["action"] == "sync"))

    def _push_result(self, item):
        """Each result once, as soon as it is known."""
        if item.get("told") or item.get("step"):
            return
        if item["action"] == "sync" or item.get("single"):
            self._push_sync_result(item)
        elif item["action"] == "fill_both":
            self._push_entry_result(item)

    def _push_sync_result(self, item):
        """同步場外 SL／TP pressed on the phone, whether or not it went well
        (使用者 2026-12-24). 同步到場外 (進場價 typed in, also right after a
        one-side entry) says itself what became of it unless it failed."""
        push = getattr(self.app, "_push_trade_message", None)
        ran = [task for task in self._ran(item["tasks"]) if str(task.get("name") or "").startswith("同步")]
        if push is None:
            return
        status = ran[-1]["status"] if ran else "failed" if item["errors"] and not item.get("single") else ""
        if not status or item.get("stop_requested"):
            return
        if status == "failed":
            from .entry_status_report import summarize_interruption_reason
            reason = summarize_interruption_reason(item["errors"][-1]) if item["errors"] else ""
            message = ("場外 SL／TP 同步未完成", (reason + "\n" if reason else "") + "請回 LAB 核對")
        elif status != "completed":
            message = ("場外 SL／TP 同步已停止", "請回 LAB 核對")
        elif ran[-1]["name"] == "同步到場外":
            return
        else:
            message = getattr(self.app, "manual_sync_message", None) or ("場外 SL／TP 同步結束", "請回 LAB 核對")
        item["told"] = True
        push(*message)

    def _push_entry_result(self, item):
        """下單 pressed on the phone: the person may be watching TradingView,
        so the result comes as a push like the news ones, whether or not the
        entry succeeded (使用者 2026-12-18 定案 v2). Not for a one-side entry
        (it sends its own), 只填入 without an entry, or a stop the person
        pressed before anything ran."""
        push = getattr(self.app, "_push_trade_message", None)
        if push is None or item.get("single"):
            return
        message = item.get("push")
        if not message:
            if item.get("stop_requested") or not self.app.auto_entry_on_fill_both.isChecked():
                return
            ran = self._ran(item["tasks"])
            if not (item["errors"] or ran) and (not item.get("asked") or self._declined(item)):
                return
            notice = item.get("sheet_notice") or {}
            message = dict(title=str(notice.get("title") or "進場結果待確認"),
                           body="請回 LAB 處理" if notice else "請回 LAB 核對兩邊")
            if item["errors"] and not notice and self._nothing_done(item):
                message = dict(title="沒有進場", body="填入沒有完成，沒有送單 · 請回 LAB 處理")
            elif not item["errors"] and self._nothing_done(item):
                if not ran:
                    message = dict(title="沒有進場", body="LAB 沒有繼續，沒有送單；請看電腦上的原因")
                elif ran[-1]["status"] == "stopped":
                    message = dict(title="沒有進場", body="電腦按了停止，沒有送單")
        title = str(message.get("title") or "進場結果待確認")
        item["told"] = True
        if item.get("entered_tag") and title == "兩邊進場完成":
            # 「兩邊已進場」 is there already, and an iPhone does not replace it:
            # two notices for one entry (使用者 2026-12-22). A problem still is.
            self.app.log(f"{title}：{message.get('body') or ''}".replace("\n", "；"))
            return
        push(title, str(message.get("body") or ""))

    def _reject(self, device, identifier, message):
        self.server.reply(device, dict(type="rejected", id=identifier, message=message))

    def _command(self, device: str, payload: dict):
        identifier = payload.get("id")
        if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9-]{16,64}", identifier):
            self._reject(device, "", "操作編號無效，請重新連線。")
            return
        try:
            action, args = payload.get("action"), payload.get("args", {})
            if not isinstance(action, str) or not isinstance(args, dict):
                raise ValueError("無法辨識操作。")
            if action in {"dialog", "stop"}:
                self._dialog_command(device, identifier, action, args)
                return
            if action not in ACTIONS | {"draft"}:
                raise ValueError("手機不提供此功能。")
            digest = self.store.digest(json.dumps([action, args], sort_keys=True, ensure_ascii=False))
            refresh_ids = self.__dict__.setdefault("_page_refresh_ids", {})
            if action == "refresh_sheet" and (device, identifier) in refresh_ids:
                if refresh_ids[device, identifier] != digest:
                    raise ValueError("此操作編號已使用，請核對結果。")
                self.server.reply(device, dict(type="ack", id=identifier, status="applied"))
                return
            previous = self.store.operation(device, identifier)
            if previous:
                if previous["digest"] != digest:
                    raise ValueError("此操作編號已使用，請核對結果。")
                previous.pop("digest")
                self.server.reply(device, {"type": "result", "operation": previous})
                return
            if action == "direction" and self._direction_queueable():
                # Same as the computer: picked during a sheet read, written
                # (and read back) once that read is done; same 方向 = no write.
                # An absolute choice: the sync's frequent revisions don't matter.
                self._validate(action, args)
                self.app.internal_direction_input.setCurrentIndex(0 if args["value"] == "BUY" else 1)
                self.server.publish(self.snapshot())
                self.server.reply(device, dict(type="ack", id=identifier, status="applied"))
                return
            if action == "live_profile":
                # Only which 方案's position is shown: the computer never locks it.
                self._validate(action, args)
                self.app.set_live_preference(args["name"])
                self.server.publish(self.snapshot())
                self.server.reply(device, dict(type="ack", id=identifier, status="applied"))
                return
            if action in {"stage", "profile", "product"} and self._sync_queueable():
                # The automatic sync is only reading: take the choice now and
                # run it as soon as that read is done (「排隊中」 on the phone).
                self._validate(action, args, queued=True)
                self.store.begin(device, identifier, action, digest)
                self._fill_steps = None
                self.active = dict(device=device, id=identifier, action=action, args=args,
                                   errors=[], tasks=[], report=None, context=None,
                                   queued=time.monotonic())
                self.dialog_owner = device
                self.dialog = None
                self.consumed_dialog = None
                self.last_busy = time.monotonic()
                self.server.reply(device, dict(type="ack", id=identifier, status="accepted"))
                self.server.publish(self.snapshot())
                return
            # Read the live desktop before comparing revisions, not just the
            # last periodic snapshot: local edits must never be overwritten.
            self.server.publish(self.snapshot())
            if (type(payload.get("revision")) is not int or payload["revision"] != self.server.revision
                    or payload.get("lease") != self.server.lease
                    or time.monotonic() > self.server.lease_until):
                raise ValueError("電腦資料已更新，請看最新數值後再操作。")
            if action == "refresh_sheet":
                self._validate(action, args)
                self.app.request_full_refresh("phone")
                refresh_ids[device, identifier] = digest
                if len(refresh_ids) > 256:
                    refresh_ids.pop(next(iter(refresh_ids)))
                # This is a queued refresh acknowledgement, not a trade
                # receipt. Never replace a still-running fill/stop result.
                self.server.reply(device, dict(type="ack", id=identifier, status="applied"))
                self.server.publish(self.snapshot())
                return
            waiting = self._current_dialog()
            if waiting is not None and not (self.active or self._busy()):
                # Say which window: it is on the phone too (or needs the computer).
                title = "手機連線" if waiting is self.settings_dialog else waiting.windowTitle()
                raise ValueError(f"電腦還有「{title}」沒處理，請先處理後再操作。")
            if self.active or self._busy() or not interactive_desktop():
                raise ValueError("電腦正在操作或等待確認，請稍後再試。")
            self._validate(action, args)
            if action == "draft":
                for key, raw in args.items():
                    self.app.parameter_inputs[key].setText(raw)
                self.server.publish(self.snapshot())
                self.server.reply(device, dict(type="ack", id=identifier, status="applied"))
                return
            self.store.begin(device, identifier, action, digest)
            if action == "fill_both":
                from .gui import PLATFORMS, SIDE_NONE
                sync = getattr(self.app, "auto_sync_sl_tp_after_entry", None)
                entry = self.app.auto_entry_on_fill_both.isChecked()
                direction = self.app.internal_direction_input.currentData()
                sides = {role: getattr(self.app, role+"_platform").currentText()
                         for role in ("internal", "external")}
                self._fill_steps = {"done": frozenset(), "entry": entry,
                                    "roles": tuple(role for role, side in sides.items() if side in PLATFORMS),
                                    # 無 on the other side: entered right after filling (no countdown).
                                    "together": SIDE_NONE in sides.values(),
                                    "directions": {"internal": direction,
                                                   "external": "SELL" if direction == "BUY" else "BUY" if direction == "SELL" else ""},
                                    "sync": entry and (sync is None or sync.isChecked())}
            else:
                self._fill_steps = None
            self.active = dict(device=device, id=identifier, action=action, args=args,
                               errors=[], tasks=[], report=None, context=self._decision_context())
            self.dialog_owner = device
            self.dialog = None
            self.consumed_dialog = None
            self.last_busy = time.monotonic()
            self.server.reply(device, dict(type="ack", id=identifier, status="accepted"))
            QTimer.singleShot(0, self, self._dispatch)
        except (ValueError, TypeError, KeyError) as exc:
            self._reject(device, identifier, str(exc))

    def _decision_context(self):
        state = self.snapshot()
        return json.dumps({
            key: state[key] for key in ("profile", "stage", "direction", "platforms", "values")
        } | {"inputs": {key: (item["raw"], item["value"]) for key, item in state["parameters"].items()},
             "options": {key: item["checked"] for key, item in state["options"].items()}},
            sort_keys=True, ensure_ascii=False)

    def _validate(self, action, args, queued=False):
        if action == "draft":
            if not args or set(args)-set(FIELDS):
                raise ValueError("交易欄位不正確。")
            for key, value in args.items():
                if (not isinstance(value, str) or len(value) > 64
                        or not re.fullmatch(r"[0-9.,+\-~=%\s]*", value)
                        or not self.app.parameter_inputs[key].isEnabled()):
                    raise ValueError("請輸入有效的交易數值。")
        elif action in {"direction", "stage", "profile", "product"}:
            if set(args) != {"value"} or not isinstance(args["value"], str):
                raise ValueError("選項不正確。")
            allowed = ({"BUY", "SELL"} if action == "direction" else self.app.profiles.names()
                       if action == "profile" else
                       [self.app.product_selector.itemText(i) for i in range(self.app.product_selector.count())]
                       if action == "product" else
                       [self.app.stage_selector.itemText(i) for i in range(self.app.stage_selector.count())])
            if args["value"] not in allowed:
                raise ValueError("選項已改變，請重新選擇。")
            if action == "stage" and not queued and not self.app.stage_selector.isEnabled():
                raise ValueError("階段尚未載入。")
            if action == "product" and not queued and not self.app.product_selector.isEnabled():
                raise ValueError("商品尚未載入。")
        elif action in {"option", "rule"}:
            if (set(args) != {"key", "checked"} or type(args["checked"]) is not bool
                    or args["key"] not in self._options()
                    or not self._options()[args["key"]].isEnabled()):
                raise ValueError("此交易選項目前無法調整。")
        elif action == "rest_settings":
            self._clean_rest_settings(args)
        elif action == "live_profile":
            choices = (getattr(self.app, "live_pnl_payload", None) or {}).get("choices") or []
            if set(args) != {"name"} or args["name"] not in choices:
                raise ValueError("這個方案目前沒有持倉。")
        elif action == "warning":
            if set(args) != {"key"} or args["key"] not in {"internal_balance", "daily_pnl", "expected_sl_combined"}:
                raise ValueError("提醒項目不正確。")
        elif args:
            raise ValueError("操作資料不正確。")
        if action.startswith("fill_") and not self.snapshot()["actions"].get(action):
            raise ValueError("目前交易資料尚未就緒。")

    def _dispatch(self):
        item = self.active
        if item is None:
            return
        if item.get("stop_requested"):
            self._finish()
            return
        try:
            app, action, args = self.app, item["action"], item["args"]
            app._step_said = ""
            item["step"] = action == "account_step" or (
                action.startswith("fill_") and bool(account_step.waiting(app)))
            if action == "balance_help":
                # Reading Help changes only the introduction's seen marker.
                # It must not depend on a trading-value snapshot remaining equal.
                app._mark_balance_intro_read()
                self._finish()
                return
            # Recheck immediately before side effects; a local timer may have
            # opened a dialog or begun a task after the command was accepted.
            if self._busy() or QApplication.activeModalWidget() is not None or not interactive_desktop():
                raise ValueError("電腦狀態已改變，本次未執行。")
            if item["context"] != self._decision_context():
                raise ValueError("電腦交易數值已改變，本次未執行；請核對最新數值。")
            if action == "direction":
                app.internal_direction_input.setCurrentIndex(0 if args["value"] == "BUY" else 1)
            elif action == "stage":
                app.stage_selector.setCurrentText(args["value"])
            elif action == "product":
                # Same as choosing it on the computer (writes D2, re-reads).
                app.product_selector.setCurrentIndex(app.product_selector.findText(args["value"]))
            elif action == "profile":
                app.switch_profile(args["value"])
            elif action in {"option", "rule"}:
                self._options()[args["key"]].setChecked(args["checked"])
            elif action == "update":
                if getattr(app, "_balance_button_state", "") == "ready":
                    app._set_balance_button_state("idle")
                if getattr(app, "_day_start_button_state", "") == "ready":
                    app._set_day_start_button_state("idle")
                if any(entry.text().strip() for entry in app.parameter_inputs.values()):
                    app.parameter_update_button.click()
                else:
                    app.reload_sheet_pressed("phone")
            elif action == "warning":
                (app._show_balance_warning if args["key"] in ("internal_balance", "daily_pnl")
                 else app._show_expected_sl_warning)()
            elif action == "refresh_news":
                app._get_event_calendar().refresh()
            elif action == "rest_settings":
                self._apply_rest_settings(args)
            elif action == "live_profile":
                app.set_live_preference(args["name"])
            else:
                {"fill_both": app.fill_both, "fill_internal": lambda: app.fill_role("internal"),
                 "fill_external": lambda: app.fill_role("external"), "sync": app.sync_external_sl_tp,
                 "close_both": app.close_both_sides,
                 "account_step": lambda: app.account_step_pressed("phone"),
                 "read_balance": lambda: app.balance_button_clicked("phone"),
                 "day_start_pnl": lambda: app.balance_button_clicked("phone"),
                 "view_sl_tp": app.show_internal_external_sl_tp}[action]()
        except Exception as exc:
            item["errors"].append(str(exc))
        self.last_busy = time.monotonic()
        self.tick()

    def _dialog_tick(self, args):
        """A box ticked on the phone is ticked on the computer at once: a button
        waiting for it (已核對兩邊持倉 → 核對持倉並繼續) opens on both. It only
        ticks: nothing is pressed and no operation starts (2026-12-22: the
        phone kept its tick to itself, so that button never opened there)."""
        descriptor = self._dialog_snapshot()
        checks = args.get("checks")
        if (not descriptor or set(args) != {"dialog", "checks"} or args["dialog"] != self.dialog_id
                or not self.dialog_id or self.dialog is self.consumed_dialog
                or descriptor["desktop_required"] or descriptor["close_selection"]):
            raise ValueError("確認畫面已改變，請查看最新提示。")
        enabled = {check["id"] for check in descriptor["checks"] if check["enabled"]}
        if (not isinstance(checks, dict) or not checks or set(checks)-enabled
                or any(type(value) is not bool for value in checks.values())):
            raise ValueError("確認選項已改變。")
        for key, value in checks.items():
            self.dialog_widgets[key].setChecked(value)
        self.server.publish(self.snapshot())

    def _dialog_command(self, device, identifier, action, args):
        current = self._current_dialog()
        # Any window waiting on the computer can be answered from a paired
        # phone; one the phone cannot answer is refused below (desktop_required).
        claim = (action == "dialog" and self.active is None and current is not None
                 and (self.dialog_owner is None or current is not self.dialog))
        if self.dialog_owner != device and not claim:
            raise ValueError("這不是此手機發起的操作。")
        if claim and (not self.store.authorized(device) or not interactive_desktop()):
            raise ValueError("手機授權或電腦狀態已改變，請重新連線後再確認。")
        if action == "stop":
            if not self.active or args:
                raise ValueError("目前沒有此手機可停止的操作。")
            if self._entry_started():
                word = "平倉" if getattr(self.app, "_active_task_name", "") == "兩邊平倉" else "進場"
                raise ValueError(f"已經開始{word}，不能停止，會自動做完。")
            self.active["stop_requested"] = True
            if self.active["action"] != "dialog" or self.active.get("dialog_started_tasks"):
                self.app.emergency.stop()
            if current is self.dialog and current is not None and current.property("desktopOnly") is not True:
                QTimer.singleShot(0, current, current.reject)
        elif "button" not in args:
            self._dialog_tick(args)
            self.server.reply(device, dict(type="ack", id=identifier, status="applied"))
            return
        else:
            descriptor = self._dialog_snapshot()
            if (not descriptor or args.get("dialog") != self.dialog_id
                    or not self.dialog_id or self.dialog is self.consumed_dialog
                    or set(args)-{"dialog", "button", "checks", "inputs", "fields"} or descriptor["desktop_required"]):
                raise ValueError("確認畫面已改變，請查看最新提示。")
            button = self.dialog_widgets.get(args.get("button"))
            if isinstance(button, QPushButton) and isinstance(button.property("phoneCopyText"), str):
                raise ValueError("請直接在手機複製價格。")
            dismiss_only = isinstance(button, QPushButton) and button.property("phoneDismiss") is True
            if self.active is None and self._busy() and not dismiss_only:
                raise ValueError("電腦正在執行其他操作，完成後再處理這個提示。")
            checks = args.get("checks", {})
            selection = current is not None and current.property("closeSelection") is True
            selection_execute = selection and button is getattr(current, "execute_button", None)
            if not isinstance(button, QPushButton) or not button.isVisible() or (not button.isEnabled() and not selection_execute):
                raise ValueError("此按鈕目前無法操作。")
            if not isinstance(checks, dict):
                raise ValueError("確認選項不正確。")
            for key, value in checks.items():
                checkbox = self.dialog_widgets.get(key)
                if not isinstance(checkbox, QCheckBox) or type(value) is not bool or not checkbox.isEnabled():
                    raise ValueError("確認選項已改變。")
            if selection_execute:
                enabled = {str(id(c)):c for c in current._close_checks.values() if c.isEnabled()}
                if set(checks) != set(enabled) or not any(checks.values()) or not current._close_ready:
                    raise ValueError("請選擇已確認有持倉的方案。")
            inputs = args.get("inputs", {})
            if not isinstance(inputs, dict):
                raise ValueError("輸入內容不正確。")
            for key, value in inputs.items():
                editor = self.dialog_widgets.get(key)
                if (not isinstance(editor, QLineEdit) or editor.property("phoneInput") is not True
                        or not isinstance(value, str) or len(value) > 40):
                    raise ValueError("輸入欄位已改變。")
            form = callable(getattr(current, "apply_phone", None))
            if "fields" in args:
                if not form or not isinstance(args["fields"], dict):
                    raise ValueError("輸入欄位已改變。")
                if button.property("messageRole") == "accept":
                    current.apply_phone(args["fields"])
            if self.active is None:
                digest = self.store.digest(json.dumps(["dialog", args], sort_keys=True, ensure_ascii=False))
                self.store.begin(device, identifier, "dialog", digest)
                self.dialog_owner = device
                self.active = dict(device=device, id=identifier, action="dialog", args={},
                                   errors=[], tasks=[], report=None, dialog_pending=True,
                                   dialog_started_tasks=False, context=self._decision_context(), step=form)
                if form:
                    self.app._step_said = ""
                self.last_busy = time.monotonic()
            for key, value in checks.items():
                self.dialog_widgets[key].setChecked(value)
            for key, value in inputs.items():
                self.dialog_widgets[key].setText(value)
            # Disable before posting the click, preventing a double tap from
            # reusing the old dialog/button while its nested loop unwinds.
            self.dialog_widgets = {}
            self.dialog_id = ""
            self.consumed_dialog = self.dialog
            operation = self.active
            owned_dialog = self.dialog

            def answer_again():
                # The press was not made, or it changed nothing (an input
                # refused): the same box can be answered again. It stayed
                # 「正在處理確認…」 on the phone, with no key, until somebody
                # closed it on the computer (2026-12-26).
                try:
                    still_open = self._current_dialog() is owned_dialog
                except RuntimeError:
                    still_open = False
                if self.consumed_dialog is owned_dialog and still_open:
                    import secrets
                    self.consumed_dialog = None
                    # (a new id: the old one went with the press)
                    self.dialog_id = secrets.token_hex(12)
                    self.dialog_widgets.clear()
                    self.server.publish(self.snapshot())

            def click_if_running():
                if self.active is not operation or operation.get("stop_requested"):
                    answer_again()
                    return
                if (self._current_dialog() is not owned_dialog or not button.isVisible()
                        or not button.isEnabled() or (operation["action"] == "dialog" and self._busy() and not dismiss_only)):
                    operation["errors"].append("確認畫面或電腦狀態已改變，本次未執行。")
                    answer_again()
                    return
                button.click()
                if operation["action"] == "dialog":
                    operation["dialog_pending"] = False
                    operation["dialog_started_tasks"] = self._working()
                if not self._working():
                    answer_again()
            QTimer.singleShot(0, owned_dialog, click_if_running)
        self.server.reply(device, dict(type="ack", id=identifier, status="accepted"))

    def show_settings(self):
        import webbrowser
        from .gui import QMessageBox
        from .window_chrome import ThemedDialog
        from .ui_theme import themed_icon, DIALOG_THEME
        from PySide6.QtWidgets import QGroupBox, QHBoxLayout, QListWidget, QVBoxLayout, QScrollArea, QWidget
        from PySide6.QtCore import Qt
        if self.settings_dialog is not None:
            self.settings_dialog.show()
            self.settings_dialog.raise_()
            self.settings_dialog.activateWindow()
            return
        dialog = ThemedDialog(self.app)
        dialog.setStyleSheet(DIALOG_THEME)
        self.settings_dialog = dialog
        dialog.setWindowModality(Qt.NonModal)
        dialog.setWindowTitle('手機連線')
        dialog.resize(520, 540)
        root = QVBoxLayout(dialog)
        scroll = QScrollArea()
        scroll.setObjectName('phoneSettingsScroll')
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName('phoneSettingsBody')
        body.setAttribute(Qt.WA_StyledBackground, True)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(body)
        root.addWidget(scroll)
        note = QLabel('首次掃碼並配對；之後從手機桌面圖示直接連線。')
        note.setWordWrap(True)
        layout.addWidget(note)
        fixed_group = QGroupBox('固定手機入口')
        fixed_group.setObjectName('phoneFixedSetup')
        fixed_layout = QVBoxLayout(fixed_group)
        guide = QLabel('① 電腦安裝 Tailscale 並登入，完成後可關閉它的視窗。\n② 按「建立固定入口」，依提示允許；手機不用安裝 Tailscale。\nTailscale 需在背景執行，請勿登出或結束其服務。')
        guide.setWordWrap(True)
        fixed_layout.addWidget(guide)
        row = QHBoxLayout()
        download = QPushButton('安裝與登入')
        fixed_start = QPushButton('建立固定入口')
        row.addWidget(download)
        row.addWidget(fixed_start)
        fixed_layout.addLayout(row)
        approval = QPushButton('允許固定入口')
        approval.hide()
        fixed_layout.addWidget(approval)
        stop = QPushButton('停止手機連線')
        stop.setObjectName('phoneStop')
        stop.setToolTip('中斷手機連線；不會平倉或撤回已送出的操作。')
        fixed_layout.addWidget(stop)
        layout.addWidget(fixed_group)
        status = QLabel()
        status.setWordWrap(True)
        status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(status)
        waiting = QLabel('第一次啟用若無法建立安全連線，請等幾分鐘再開啟；網址生效可能需約 10 分鐘。')
        waiting.setWordWrap(True)
        layout.addWidget(waiting)
        phone_url = QLineEdit()
        phone_url.setReadOnly(True)
        phone_url.setPlaceholderText('建立入口後顯示固定手機網址')
        layout.addWidget(phone_url)
        qr_toggle = QPushButton('顯示 QR Code ▾')
        qr_toggle.setObjectName('phoneQrToggle')
        qr_toggle.setCheckable(True)
        qr_toggle.setStyleSheet('QPushButton:checked { background: #292531; border-color: #74658f; }')
        layout.addWidget(qr_toggle)
        qr = QLabel()
        qr.setAlignment(Qt.AlignCenter)
        qr.setFixedHeight(236)
        qr.hide()
        layout.addWidget(qr)
        code_row = QHBoxLayout()
        code = QLabel()
        code.setObjectName('phonePairCode')
        code.setWordWrap(True)
        countdown_text = QLabel()
        countdown_text.setObjectName('phonePairCountdown')
        countdown_text.setMinimumWidth(42)
        countdown_text.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        pair = QPushButton()
        pair.setIcon(themed_icon('refresh'))
        pair.setFixedSize(32, 32)
        pair.setToolTip('重新產生配對碼')
        pair.setAccessibleName('重新產生配對碼')
        code_row.addWidget(code, 1)
        code_row.addWidget(countdown_text)
        code_row.addWidget(pair)
        layout.addLayout(code_row)
        layout.addWidget(QLabel('已配對裝置'))
        devices = DeviceList()
        devices.setObjectName('pairedDevices')
        devices.setFixedHeight(80)
        # Fill the whole box in the dialog's colours; rows are full width with
        # a clear (not system-blue) selection instead of a grey empty area.
        devices.setStyleSheet(
            'QListWidget#pairedDevices { background: #131218; border: 1px solid #34303d;'
            ' border-radius: 8px; padding: 4px; outline: 0; }'
            'QListWidget#pairedDevices::item { padding: 0; border: 0; border-radius: 6px;'
            ' color: #e9e7ef; }'
            'QListWidget#pairedDevices::item:hover:!selected { background: #1d1b24; }'
            'QListWidget#pairedDevices::item:selected { background: #2d2738; color: #ffffff; }'
        )
        layout.addWidget(devices)
        test_push = QPushButton('傳送測試通知到手機')
        test_push.setObjectName('phoneTestNotification')
        test_push.setToolTip('傳一則測試通知給已開啟通知的手機；不含任何交易資料。')
        layout.addWidget(test_push)

        def send_test_notification():
            origin = self.server.public_origin
            if not origin:
                QMessageBox.information(dialog, '測試通知', '請先建立固定入口。')
                return
            sent, waiting, errors = 0, 0, []
            for device in self.store.devices():
                try:
                    if not self.server.notifications.subscribed(device['id'], origin):
                        continue
                    result = self.server.notifications.test(device['id'], origin)
                    if result.get('queued', True):
                        sent += 1
                    else:
                        waiting += 1
                except Exception as exc:  # show why instead of failing silently
                    errors.append(f"{device['name']}：{exc}")
            if errors:
                QMessageBox.warning(dialog, '測試通知', '傳送失敗：\n' + '\n'.join(errors))
            elif sent:
                QMessageBox.information(dialog, '測試通知', f'已傳送給 {sent} 支手機，幾秒內應該會收到。')
            elif waiting:
                QMessageBox.information(dialog, '測試通知', '剛剛才傳過，請等 10 秒後再試。')
            else:
                QMessageBox.information(dialog, '測試通知',
                                        '沒有已開啟通知的手機。請在手機頁面開啟通知後再試。')
        test_push.clicked.connect(send_test_notification)

        def fit():
            if self.settings_dialog is not dialog:
                return
            layout.activate()
            root.activate()
            area = dialog.screen().availableGeometry()
            height = body.sizeHint().height()+root.contentsMargins().top()+root.contentsMargins().bottom()+dialog.title_bar.height()+8
            dialog.resize(dialog.width(), min(height, area.height()-24))
            if dialog.frameGeometry().bottom() > area.bottom():
                dialog.move(dialog.x(), max(area.top(), area.bottom()-dialog.height()+1))

        def show_qr(visible):
            qr.setVisible(visible)
            qr_toggle.setText('收起 QR Code ▴' if visible else '顯示 QR Code ▾')
            QTimer.singleShot(0, dialog, fit)
        qr_toggle.toggled.connect(show_qr)

        def update_code():
            remaining = max(0, math.ceil(self.server.pair_until-time.monotonic()))
            countdown_text.setText('')
            if not self.server.http.isListening():
                code.setText('建立入口後，可在此產生一次性配對碼。')
            elif self.server.pair_code and self.server.pair_attempts > 5:
                code.setText('配對碼已停用，請按右側重整。')
            elif self.server.pair_code and remaining:
                code.setText('配對碼：'+self.server.pair_code)
                countdown_text.setText(f'{remaining//60:02d}:{remaining%60:02d}')
            elif self.server.pair_code:
                code.setText('配對碼已過期，請按右側重整。')
            else:
                code.setText('新手機請按右側重整；已配對手機可直接連線。')

        def selection_changed():
            # The list's own ::item:selected style paints the row; the row
            # widget stays transparent so the colour fills the whole width.
            for index in range(devices.count()):
                item = devices.item(index)
                row = devices.itemWidget(item)
                if row is not None:
                    row.findChild(QPushButton, 'phoneRevoke').setVisible(item.isSelected())
        devices.itemSelectionChanged.connect(selection_changed)

        def refresh():
            listening = self.server.http.isListening()
            ready = listening and bool(self.server.public_origin) and (not self.fixed_tunnel.running or self.fixed_tunnel.connected)
            fixed_start.setEnabled(not listening)
            from .waiting_text import set_waiting_label
            set_waiting_label(fixed_start, '固定入口已啟用' if ready else '正在建立入口…' if self.fixed_tunnel.running else '建立固定入口')
            stop.setEnabled(listening)
            approval.setVisible(bool(self.fixed_tunnel.approval_url))
            pair.setEnabled(ready)
            phone_url.setText(self.server.public_origin if ready else '')
            qr_toggle.setEnabled(ready)
            if ready and qr.property('origin') != phone_url.text():
                from .remote_qr import phone_qr_image
                from PySide6.QtGui import QPixmap
                try:
                    qr.setPixmap(QPixmap.fromImage(phone_qr_image(phone_url.text())))
                    qr.setProperty('origin', phone_url.text())
                except (ImportError, AttributeError, ValueError):
                    qr.setText('QR Code 無法顯示，請在手機開啟上方網址。')
            elif not ready:
                qr.clear()
                qr.setProperty('origin', '')
            status.setText('固定入口已建立，請用手機掃碼。' if ready else self.fixed_tunnel.message)
            update_code()
            selected = {item.data(Qt.UserRole) for item in devices.selectedItems()}
            signature = [(device['id'],device['name']) for device in self.store.devices()]
            if signature != getattr(devices, '_device_signature', None):
                devices._device_signature = signature
                with QSignalBlocker(devices):
                    devices.clear()
                    for device_id, name in signature:
                        # Text lives only in the row widget (not also drawn
                        # underneath by the item); the item keeps it for access.
                        devices.addItem('')
                        item = devices.item(devices.count()-1)
                        item.setData(Qt.UserRole, device_id)
                        item.setData(Qt.AccessibleTextRole, name)
                        item.setSizeHint(QSize(0,36))
                        row = QWidget()
                        row.setStyleSheet('background: transparent;')
                        row_layout = QHBoxLayout(row)
                        row_layout.setContentsMargins(14,2,6,2)
                        name_label = QLabel(name)
                        name_label.setAttribute(Qt.WA_TransparentForMouseEvents)
                        row_layout.addWidget(name_label,1)
                        slot = QWidget()
                        slot.setFixedSize(30,30)
                        revoke = QPushButton(slot)
                        revoke.setObjectName('phoneRevoke')
                        revoke.setFixedSize(28,28)
                        revoke.move(1,1)  # centred in its 30x30 slot
                        # Plain square icon button: the dialog's button
                        # padding/min-width pushed the icon off-centre.
                        revoke.setStyleSheet(
                            'QPushButton#phoneRevoke { padding: 0; margin: 0; min-width: 0; min-height: 0;'
                            ' border: 1px solid #4a4356; border-radius: 6px; background: #1d1b24; }'
                            'QPushButton#phoneRevoke:hover { background: #3a2730; border-color: #b9576a; }')
                        revoke.setIconSize(QSize(16,16))
                        revoke.setIcon(themed_icon('trash'))
                        revoke.setAccessibleName('移除'+name)
                        revoke.setToolTip('移除此手機的連線授權')
                        revoke.clicked.connect(remove)
                        row_layout.addWidget(slot)
                        devices.setItemWidget(item,row)
                        item.setSelected(device_id in selected)
                # Fit the box to the phones (1–3 rows) instead of a fixed
                # height that left an empty grey band under a single phone.
                devices.setFixedHeight(min(max(len(signature), 1), 3) * 38 + 12)
            selection_changed()

        def start_fixed():
            try:
                self.start_fixed()
            except ValueError as exc:
                QMessageBox.warning(dialog, '固定手機入口', str(exc))
            refresh()

        def stop_connection():
            self.stop()
            self.store.set_setting('enabled', '0')
            refresh()

        def arm():
            self.server.arm_pairing()
            update_code()

        def remove():
            selected = devices.selectedItems()
            if selected:
                self.store.revoke(selected[0].data(Qt.UserRole))
                self.server.publish(self.snapshot())
                refresh()

        download.clicked.connect(lambda: webbrowser.open('https://tailscale.com/download/windows'))
        approval.clicked.connect(lambda: webbrowser.open(self.fixed_tunnel.approval_url) if self.fixed_tunnel.approval_url else None)
        fixed_start.clicked.connect(start_fixed)
        stop.clicked.connect(stop_connection)
        pair.clicked.connect(arm)
        self.server.changed.connect(refresh)
        self.tunnel.changed.connect(refresh)
        self.fixed_tunnel.changed.connect(refresh)
        countdown = QTimer(dialog)
        countdown.setInterval(1000)
        countdown.timeout.connect(update_code)
        countdown.start()
        dialog.install_chrome()
        def cleanup():
            self.server.changed.disconnect(refresh)
            self.tunnel.changed.disconnect(refresh)
            self.fixed_tunnel.changed.disconnect(refresh)
            countdown.stop()
            self.settings_dialog = None
            dialog.deleteLater()
        dialog.finished.connect(cleanup)
        refresh()
        dialog.show()
        QTimer.singleShot(0, dialog, fit)
