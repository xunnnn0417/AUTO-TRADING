"""Close every position on both bound accounts with the platforms' own
close-all controls (the 全關 fields calibrated on each platform).

Only runs after the user's two-step confirmation (or the rest-close
countdown). Clicks exactly: cTrader 「全部平倉」 then that confirmation's Yes;
MT5 right-click on the positions list → 「批量操作」 → 「所有持倉平倉」.
Both or neither (close_together): every side is checked before the first
press, and the other side is pressed only once the first is really closed.
Anything unexpected before that stops the whole 方案 and is reported; only a
side left open alone after the other one closed is tried again.
Something lying over the place to click (clear): waited for, never clicked.
"""
from __future__ import annotations

import re
import time

from .bulk_close_calibration import (
    ctrader_close_all_state, find_ctrader_confirmation, find_mt5_menu_item,
    hover_mt5_bulk_actions, last_mt5_match_enabled, open_mt5_context,
)
from .windows import AutomationError, EmergencyStopped, hold_on_top

SUPPORTED = ("cTrader", "MT5")
NOTHING_TO_CLOSE = re.compile(r'nothing to close|沒有可平倉|没有可平仓', re.I)


def missing_calibration(platform: str, points: dict) -> str:
    """Why this platform cannot be closed automatically yet ('' when ready)."""
    if not str(platform or "").strip():
        return "還沒選擇平台。"      # (it read 「場內： 尚未支援自動平倉。」)
    if platform not in SUPPORTED:
        return f"{platform} 尚未支援自動平倉。"
    if platform == "cTrader" and not points.get("bulk_close_button"):
        return "cTrader 還沒校準「全部平倉按鈕」。"
    if platform == "MT5" and not points.get("position_order_row"):
        return "MT5 還沒校準持倉列表（③ 持倉列表 SL 欄）。"
    return ""


def ctrader_position_text(main) -> str:
    """cTrader's close-all caption, e.g. 'Close 2' or 'Nothing to close'."""
    _rect, caption = ctrader_close_all_state(main)
    return caption


def verify_ctrader_account(controller, main, config, role):
    """Action barrier: never use the display lookup's memoised account."""
    expected = str(config.get('platforms', {}).get('cTrader', {})
                   .get('account_number', {}).get(role, '') or '').strip()
    if expected and controller.read_ctrader_account(main) != expected:
        raise AutomationError('cTrader 帳戶已變更，未執行平倉。請重新確認綁定帳戶。')


NOT_THAT_ONE = "{} 的持倉跟剛才讀到的不一樣了，沒有平倉。請到平台看一下，再決定要不要平。"


# 「平掉場內／場外」 presses within this long after the read that showed the one
# position (normally under a second); later another one may have come in.
FRESH_SECONDS = 3.0


class ReadTooOld(AutomationError):
    """Nothing was pressed and the menu is closed again: read anew first."""


def _only_that_one(caption) -> None:
    """cTrader's button says how many it closes (「Close 2」)."""
    count = re.search(r"\d+", caption or "")
    if count is not None and int(count.group()) != 1:
        raise AutomationError(NOT_THAT_ONE.format("cTrader"))


def commit(abort) -> None:
    """開始平倉: from this press on every selected side is closed, the user
    can no longer stop half way. A stop pressed before it still stops."""
    start = getattr(abort, "commit", None)
    if callable(start):
        start()


def _centre(rect):
    left, top, right, bottom = rect
    return (left + right) // 2, (top + bottom) // 2


def _had_to_wait(clear, window, rect, inside=None) -> bool:
    """Nothing lies over the button any more (raises when it stays covered).
    True: that took a while, so what was read before may have changed."""
    return clear is not None and clear(window, *_centre(rect), inside) is True


from .phase_timing_report import timed_phase

# A side already pressed, its 「平乾淨了嗎」 check comes after all sides.
CONFIRM_PENDING = "\u5f85\u78ba\u8a8d"
# Seconds between looks while waiting (were 0.2 / 0.4 / 0.5).
CONFIRM_POLL = 0.1
AFTER_CLOSE_POLL = 0.25
# Covered, clear, read again, covered again...: not more often than this.
CLEAR_ROUNDS = 3
# Pressed and still open: refused by the platform, or only slow? The other
# side waits for the answer, so a late close must not be missed. Counted anew
# whenever some of the positions are gone (many are closed one by one).
STILL_OPEN_SECONDS = 15.0
CLOSING_SECONDS = 90.0
# Nothing readable at all after the press: not waited for any longer, but one
# MT5 read that fails takes 5.5 s, so also this many looks.
UNREADABLE_SECONDS = 10.0
UNREADABLE_LOOKS = 3
# Still open after that: looked at this much longer, with the mouse free,
# before the other side is finally left alone.
LATE_SECONDS = 30.0
LOCK_SECONDS = 60.0
LATE_POLL = 1.0
# One side closed, the other could not be: it is tried again this often,
# with the mouse free in between (to move away what is in the way).
HALF_TRIES = 4
HALF_PAUSE = 3.0


def _watch_closed(look, *, pause_first=False):
    """After the press. look() -> ("closed" / "open" / "unknown", detail).
    Last seen open and then unreadable is "open": never taken for closed."""
    began = moved = time.monotonic()
    left, looks = None, 0
    while True:
        if pause_first:
            time.sleep(AFTER_CLOSE_POLL)
        state, detail = look()
        now = time.monotonic()
        looks += 1
        if state == "closed":
            return state, detail
        if state == "open" and detail != left:
            if left is not None:
                moved = now
            left = detail
        if left is not None:
            if now - moved >= STILL_OPEN_SECONDS or now - began >= CLOSING_SECONDS:
                return "open", left
        elif now - began >= UNREADABLE_SECONDS and looks >= UNREADABLE_LOOKS:
            return state, detail
        if not pause_first:
            time.sleep(AFTER_CLOSE_POLL)


def select_ctrader_positions_tab(window) -> bool:
    """cTrader bottom panel back to the leftmost 「Positions」 tab (the
    「全部平倉」 button only exists there), e.g. from Orders / History.
    Only a tab select; never raises."""
    from .demo_broker_port import DemoUiBrokerPort
    try:
        handle = int(window.handle)
    except Exception:
        return False
    try:
        tabs = DemoUiBrokerPort.find_ctrader_tabs(handle)
        if tabs is None:
            return False
        tabs[1].select()
        return True
    except Exception:
        DemoUiBrokerPort._ctrader_tabs.pop(handle, None)  # stale: find again next time
        return False


def _ctrader_button(window):
    """(rect, caption) of 「全部平倉」. The user left the bottom panel on Orders /
    History: the button is only on the Positions tab, so switch there first."""
    rect, caption = ctrader_close_all_state(window)
    if rect is None and not (caption and NOTHING_TO_CLOSE.search(caption)):
        with timed_phase("cTrader 切到持倉分頁", platform="cTrader"):
            if select_ctrader_positions_tab(window):
                deadline = time.monotonic() + 1.5
                while True:
                    rect, caption = ctrader_close_all_state(window)
                    if rect is not None or time.monotonic() >= deadline:
                        break
                    time.sleep(CONFIRM_POLL)
    return rect, caption


def ready_ctrader(controller, main, verify_account, clear) -> str:
    """Can this side be closed right now? Nothing is pressed. '': yes; a text:
    no position there; raises with the reason when it cannot be closed."""
    window = controller.focus(main)
    with timed_phase("cTrader 平倉前核對", platform="cTrader"):
        verify_account(window)
        rect, caption = _ctrader_button(window)
    if caption and NOTHING_TO_CLOSE.search(caption):
        return "cTrader：無持倉，已略過。"
    if rect is None:
        raise AutomationError("讀不到「全部平倉」按鈕，請把 cTrader 的持倉清單顯示出來。")
    clear(window, *_centre(rect))
    return ""


def close_left_mt5_windows(controller, main) -> None:
    """A 「修改持倉」 or 「新訂單」 window left open locks MT5's position list:
    its close menu would not open. Closed like its X, nothing is changed."""
    close = getattr(controller, "mt5_close_left", None)
    if close is not None:
        close(main, orders=True)


def ready_mt5(controller, main, points, read_positions, clear) -> str:
    """The same for MT5 (its 「交易」 tab is opened; the menu is not)."""
    with timed_phase("MT5 平倉前讀持倉", platform="MT5"):
        positions = read_positions()
    if not isinstance(positions, (tuple, list)):
        raise AutomationError("無法確認目前持倉。")
    if not positions:
        return "MT5：無持倉，已略過。"
    close_left_mt5_windows(controller, main)
    window = controller.focus(main)
    click_mt5_trade_tab(controller, window, points)
    window, x, y = controller.calibrated_place(
        window, getattr(controller, "row_point_now", lambda _window, point: point)(window, points["position_order_row"]))
    clear(window, x, y)
    return ""


def look_ctrader(main, verify_account) -> str:
    """"closed" / "open" / "unknown" of the bound account, only read."""
    verify_account(main)
    _rect, caption = ctrader_close_all_state(main)
    return "unknown" if not caption else "closed" if NOTHING_TO_CLOSE.search(caption) else "open"


def look_mt5(read_positions) -> str:
    left = read_positions()
    return "unknown" if not isinstance(left, (tuple, list)) else "open" if left else "closed"


def close_ctrader(controller, main, points, list_windows, pid_for_window, abort, click_at,
                  before_click=None, verify_account=None, confirm_later=None,
                  focus_first=False, clear=None, only_one=False) -> str:
    """only_one: 「平掉場內／場外」 is about exactly one position; the button
    says how many it closes (「Close 2」) and is not pressed for more.
    before_click: called right before the final 「Yes」 (everything else
    is already done), e.g. to wait for a countdown's zero.
    focus_first: this window showed the bound account and a position moments
    ago - skip the slow background precheck (a background cTrader reads
    several times slower) and check right after bringing it to the front.
    clear: WindowController.close_click_guard(), asked before each click."""
    abort.guard()
    if not focus_first:
        with timed_phase("cTrader 平倉前核對", platform="cTrader"):
            if verify_account is not None:
                verify_account(main)
            rect, caption = ctrader_close_all_state(main)
        if caption and NOTHING_TO_CLOSE.search(caption):
            return "cTrader：無持倉，已略過。"
    with timed_phase("cTrader 切到前景", platform="cTrader"):
        window = controller.focus(main)
    abort.guard()
    # Re-read after focusing: positions may have changed since the precheck.
    with timed_phase("cTrader 前景再讀", platform="cTrader"):
        if focus_first and verify_account is not None:
            verify_account(window)
        rect, caption = _ctrader_button(window)
    if caption and NOTHING_TO_CLOSE.search(caption):
        return "cTrader：無持倉，已略過。"
    if verify_account is not None:
        verify_account(window)
    # The real 「全部平倉」 button could not be read on the screen just
    # now: never click a remembered position blindly.
    unreadable = ("cTrader：⚠ 需確認：讀不到「全部平倉」按鈕，沒有平倉。"
                  "請把 cTrader 視窗打開、持倉清單顯示出來後再平倉，或到 cTrader 自己平倉。")
    if rect is None:
        return unreadable
    for _ in range(CLEAR_ROUNDS):
        if not _had_to_wait(clear, window, rect):
            break
        rect, caption = ctrader_close_all_state(window)
        if caption and NOTHING_TO_CLOSE.search(caption):
            return "cTrader：無持倉，已略過。"
        if verify_account is not None:
            verify_account(window)
        if rect is None:
            return unreadable
    else:
        raise AutomationError("「全部平倉」按鈕一直被別的視窗擋住，沒有平倉。請把它關掉或移開再試。")
    if only_one:
        _only_that_one(caption)
    if before_click is None:
        commit(abort)       # cTrader may close right on this press (no confirm window)
    click_at(*_centre(rect))

    def look():
        _rect, now = ctrader_close_all_state(window)
        return ("unknown" if not now else "closed" if NOTHING_TO_CLOSE.search(now) else "open"), now

    def confirm() -> str:
        with timed_phase("cTrader 平倉後確認", platform="cTrader"):
            state, now = _watch_closed(look)
        partly = PARTLY + "，" if state == "open" and _fewer(caption, now) else ""
        return {"closed": "cTrader：已平倉，並確認無剩餘持倉。",
                "open": f"cTrader：已按確認平倉，{partly}但還讀得到持倉，請到 cTrader 核對。",
                }.get(state, "cTrader：已按確認平倉，但讀不到持倉，請到 cTrader 核對。")

    found = None
    deadline = time.monotonic() + 4
    with timed_phase("cTrader 等確認視窗", platform="cTrader"):
        while found is None and time.monotonic() < deadline:
            abort.guard()
            time.sleep(CONFIRM_POLL)
            found = find_ctrader_confirmation(window, list_windows(), pid_for_window)
    if found is None:
        # A cTrader that asks nothing closes on that press: what is left?
        state, now = look()
        if state == "open" and now == caption:
            raise AutomationError("按了「全部平倉」但沒有出現確認視窗，持倉還在，沒有平倉。")
        if state != "unknown":
            if confirm_later is not None:
                confirm_later.append(confirm)
                return CONFIRM_PENDING
            return confirm()
        return ("cTrader：已按「全部平倉」，但沒有出現確認視窗"
                "（可能已直接平倉，或按鈕沒有反應），請到 cTrader 核對持倉。")
    abort.guard()
    if before_click is not None:
        before_click()
        abort.guard()
    if verify_account is not None:
        verify_account(window)
    # The main window is held above everything now: its question too.
    hold_on_top(found.get("window"))
    try:
        for _ in range(CLEAR_ROUNDS):
            if not _had_to_wait(clear, window, found["yes"], found.get("window")):
                break
            if verify_account is not None:
                verify_account(window)
            if only_one:
                _only_that_one(ctrader_close_all_state(window)[1])
        else:
            raise AutomationError("確認視窗一直被別的視窗擋住，沒有平倉。")
    except EmergencyStopped:
        raise
    except AutomationError as exc:
        raise AutomationError(f"{exc}（還沒按 Yes，cTrader 的平倉確認視窗可能還開著）") from exc
    commit(abort)           # a countdown can be cancelled until here
    click_at(*_centre(found["yes"]))
    if confirm_later is not None:
        # The caller runs this check before it presses the next side.
        confirm_later.append(confirm)
        return CONFIRM_PENDING
    return confirm()


def click_mt5_trade_tab(controller, window, points) -> None:
    """MT5 工具箱 back to 「交易」 (positions), e.g. from 歷史. Only a tab click."""
    point = (points or {}).get("trade_tab")
    if not point or not hasattr(controller, "click"):
        return
    try:
        controller.click(window, point)
        time.sleep(0.2)
    except Exception:
        pass        # an outdated tab point must not stop the close itself


def close_mt5(controller, main, points, pid_for_window, abort, click_at, press_key,
              read_positions=None, before_click=None, confirm_later=None, clear=None,
              tab_ready=False, only_one=False) -> str:
    """only_one: 「平掉場內／場外」 is about the one position just read.
    clear: WindowController.close_click_guard(), asked before each click.
    tab_ready: ready_mt5() opened the 「交易」 tab a moment ago."""
    def menu_clear(x, y) -> None:
        if clear is not None:
            from .bulk_close_calibration import mt5_menu_at
            clear(window, x, y, mt5_menu_at(window, pid_for_window, x, y), True)

    def click_header(x, y) -> None:
        menu_clear(x, y)
        click_at(x, y)

    abort.guard()
    if read_positions is not None:
        with timed_phase("MT5 平倉前讀持倉", platform="MT5"):
            before = read_positions()
        if not isinstance(before, (tuple, list)):
            raise AutomationError("MT5：無法確認目前持倉，未執行平倉。")
        if not before:
            return "MT5：無持倉，已略過。"
    read_at = time.monotonic()
    close_left_mt5_windows(controller, main)
    window = controller.focus(main)
    abort.guard()
    # The bottom 工具箱 may show 歷史 / 日誌: the positions are only on 「交易」.
    if not tab_ready:
        click_mt5_trade_tab(controller, window, points)
    abort.guard()
    with timed_phase("MT5 開平倉選單", platform="MT5"):
        open_mt5_context(controller, window, points["position_order_row"])
    abort.guard()
    try:
        with timed_phase("MT5 找所有持倉平倉", platform="MT5"):
            hover_mt5_bulk_actions(main, pid_for_window, click_header)
            rect = find_mt5_menu_item(main, "bulk_close_all", pid_for_window)
        if rect is None:
            raise AutomationError("MT5：子選單裡找不到「所有持倉平倉」，沒有平倉。")
        if not last_mt5_match_enabled():
            raise _NoPositions()
        abort.guard()
        if before_click is not None:
            before_click()  # menu is open on 「所有持倉平倉」: click it at zero
            abort.guard()
        menu_clear(*_centre(rect))
        if only_one and time.monotonic() - read_at > FRESH_SECONDS:
            raise ReadTooOld("MT5 的平倉選單被別的視窗擋住太久，沒有平倉。請把那個視窗移開再按一次。")
    except _NoPositions:
        for _ in range(3):
            press_key("esc")
        if read_positions is not None and before:
            # The read just before saw positions: never call this 「無持倉」.
            return (f"MT5：⚠ 需確認：讀到 {len(before)} 筆持倉，但「所有持倉平倉」按不了，"
                    "沒有平倉。請到 MT5 確認後再平倉。")
        return "MT5：無持倉，已略過（選單停用）。"
    except Exception:
        for _ in range(3):
            press_key("esc")
        raise
    try:
        commit(abort)
    except Exception:
        for _ in range(3):
            press_key("esc")
        raise
    click_at(*_centre(rect))
    if read_positions is None:
        return "MT5：已按「所有持倉平倉」，請到 MT5 核對持倉。"
    # Same read-only MT5 connection used to confirm fills after entry.
    def look():
        try:
            left = read_positions()
        except Exception as exc:  # keep polling; report the last error
            return "unknown", str(exc)
        if not isinstance(left, (tuple, list)):
            return "unknown", ""
        return ("open" if left else "closed"), len(left)

    def confirm() -> str:
        with timed_phase("MT5 平倉後確認", platform="MT5"):
            state, detail = _watch_closed(look, pause_first=True)
        if state == "closed":
            return "MT5：已平倉，並確認無剩餘持倉。"
        if state == "open":
            partly = PARTLY + "，" if detail < len(before) else ""
            return f"MT5：已按平倉，{partly}但還讀到 {detail} 筆持倉，請到 MT5 核對。"
        return f"MT5：已按平倉，但讀不到持倉清單（{detail or '未知原因'}），請到 MT5 核對。"
    if confirm_later is not None:
        confirm_later.append(confirm)
        return CONFIRM_PENDING
    return confirm()


class _NoPositions(Exception):
    pass


STILL_OPEN = re.compile(r"還讀得到持倉|還讀到")
MAYBE_CLOSED = "可能已直接平倉"
PARTLY = "只平掉一部分"
# In the text of every side left alone because the other could not be closed.
TOGETHER = "要平就兩邊一起平"


def _profile_of(label: str) -> str:
    return label.rsplit("｜", 1)[0] if "｜" in label else ""


def close_groups(plan, account=None, aliases=None) -> list:
    """The sides that are closed together or not at all: both sides of a 方案,
    and those of every 方案 that shares an account with it (closing the shared
    account opens up the other 方案 too). account(entry): its account or None;
    aliases: {label: labels of other 方案 on the same account}."""
    parent = {}

    def find(name):
        parent.setdefault(name, name)
        while parent[name] != name:
            name = parent[name]
        return name

    seen = {}
    for entry in plan:
        name = _profile_of(entry[1])
        find(name)
        key = account(entry) if account is not None else None
        if key is not None:
            parent[find(name)] = find(seen.setdefault(key, name))
    for label, others in (aliases or {}).items():
        for other in others:
            parent[find(_profile_of(other))] = find(_profile_of(label))
    groups = {}
    for entry in plan:
        groups.setdefault(find(_profile_of(entry[1])), []).append(entry)
    return list(groups.values())


def _fewer(before: str, now: str) -> bool:
    """「Close 2」 -> 「Close 1」: some of the positions are closed."""
    counts = [re.search(r"\d+", str(text or "")) for text in (before, now)]
    return all(counts) and int(counts[1].group()) < int(counts[0].group())


def _side_state(text: str) -> str:
    """closed / empty / open (still there) / pressed (closed, not readable)."""
    status = close_result_status(text)
    if status in ("closed", "empty"):
        return status
    if STILL_OPEN.search(text) or MAYBE_CLOSED in text or "已按" not in text:
        return "open"
    return "pressed"


def close_sides(plan, account=None, aliases=None) -> dict:
    """{label: (which account it is, the 方案 it is a side of)}."""
    names, key_of = {}, {}
    for entry in plan:
        label = entry[1]
        key = account(entry) if account is not None else None
        key_of[label] = label if key is None else key
        names.setdefault(key_of[label], set()).update(
            _profile_of(name) for name in (label, *(aliases or {}).get(label, ())))
    return {label: (key, frozenset(names[key])) for label, key in key_of.items()}


# Pressed: closed, already without a position, or gone from the readable list.
GONE = ("closed", "empty", "pressed")


class _Together:
    """close_together(): what is known of every side, and what may be pressed."""

    def __init__(self, group, done, check, press, mouse, half, look, sides):
        self.group, self.done, self.half = group, done, half
        self.check, self.press, self.mouse, self.look = check, press, mouse, look
        self.sides = sides or close_sides(group)
        self.state = {}             # label -> closed / empty / pressed / open
        self.retried = set()
        self.lock, self.locked_at = None, 0.0
        self.fresh = len(group) > 1     # checked a moment ago

    # ---- the physical mouse: locked while LAB works, free while it waits ----
    def hold(self):
        # A new lock for the next side when many positions took long: the lock
        # stops everything by itself after 180 s.
        if self.lock is not None and time.monotonic() - self.locked_at > LOCK_SECONDS:
            self.free()
        if self.lock is None:
            lock = self.mouse()
            lock.__enter__()
            self.lock, self.locked_at = lock, time.monotonic()

    def free(self):
        lock, self.lock = self.lock, None
        if lock is not None:
            self.fresh = False
            lock.__exit__(None, None, None)

    # ---- which side leaves which other one open ------------------------------
    def partners(self, entry):
        key, names = self.sides[entry[1]]
        return [other for other in self.group
                if self.sides[other[1]][0] != key and names & self.sides[other[1]][1]]

    def same_account(self, entry):
        """The same account, listed once more for another 方案."""
        return [other for other in self.group
                if other[1] != entry[1] and self.sides[other[1]][0] == self.sides[entry[1]][0]]

    def alone(self, entry) -> bool:
        """The other side of (one of) its 方案 is gone already."""
        return any(self.state.get(other[1]) in GONE for other in self.partners(entry))

    def held_up_by(self, entry):
        """A side that could not be closed and still has a hedge with this one,
        directly or over a shared account: pressing this one would break it.
        The same account listed for another 方案 is this very side."""
        reached, todo = {entry[1]}, [entry]
        while todo:
            for other in self.partners(todo.pop()):
                if (other[1] in reached or self.state.get(other[1]) in GONE
                        or self.sides[other[1]][0] == self.sides[entry[1]][0]):
                    continue
                if self.state.get(other[1]) == "open":
                    return other
                reached.add(other[1])
                todo.append(other)
        return None

    def exposed(self, entry) -> bool:
        """alone(), or this one holds up a side of which the other is gone
        (a shared account: 方案 A has only its shared side left)."""
        reached, todo = {entry[1]}, [entry]
        while todo:
            side = todo.pop()
            if self.alone(side):
                return True
            for other in self.partners(side):
                if other[1] not in reached and self.state.get(other[1]) not in GONE:
                    reached.add(other[1])
                    todo.append(other)
        return False

    def waits(self, entry) -> bool:
        """Just pressed: is its result needed before any other one is pressed?"""
        state = self.state[entry[1]]
        if state == "pressed":          # not readable: never taken for closed at once
            return any(self.state.get(other[1]) not in GONE for other in self.partners(entry))
        return state == "open" and PARTLY not in self.done[entry[1]] and not self.exposed(entry)

    # ---- one side ------------------------------------------------------------
    def tell(self, entry, text) -> None:
        self.done[entry[1]] = text
        self.state[entry[1]] = _side_state(text)
        if self.state[entry[1]] == "closed":
            for other in self.same_account(entry):
                if self.state.get(other[1]) == "open":
                    del self.state[other[1]], self.done[other[1]]
                    self.retried.discard(other[1])

    def attempt(self, entry) -> None:
        try:
            self.hold()
            text, confirm = self.press(entry, self.fresh)
            if confirm is not None:
                try:
                    text = confirm()
                except Exception as exc:
                    text = f"{entry[2]}：已按平倉，但沒辦法確認——{exc}，請到平台核對。"
        except EmergencyStopped:
            raise
        except Exception as exc:
            text = f"{entry[2]}：沒有完成——{exc}"
        self.tell(entry, text)
        if self.state[entry[1]] == "empty" and not self.surely_empty(entry):
            self.tell(entry, f"{entry[2]}：沒有完成——持倉一下讀得到、一下讀不到")

    def surely_empty(self, entry) -> bool:
        """「無持倉」 decides that the other side is closed alone: seen twice
        (a list that is just being refreshed is empty for a moment)."""
        if self.look is None or all(self.state.get(other[1]) in GONE for other in self.partners(entry)):
            return True
        time.sleep(0.5)
        try:
            return self.look(entry) != "open"
        except EmergencyStopped:
            raise
        except Exception:
            return True

    def gone(self, entry) -> bool:
        """Looked at once more (nothing is pressed or brought to the front):
        True: no position there any more (seen twice)."""
        if self.look is None:
            return False
        before = self.state.get(entry[1])
        try:
            state = self.look(entry)
            if state == "closed":
                time.sleep(0.5)
                state = self.look(entry)
        except EmergencyStopped:
            raise
        except Exception:
            return False
        if state == "closed":
            self.tell(entry, f"{entry[2]}：" + ("無持倉，已略過。" if before is None else
                                              "已平倉，並確認無剩餘持倉。"))
        elif state == "open" and before == "pressed":
            self.tell(entry, f"{entry[2]}：已按平倉，但還讀得到持倉，請到平台核對。")
        return state == "closed"

    def wait_for(self, entry) -> None:
        """The first side could not be closed, or nobody can read whether it is.
        It may have closed by itself at that moment (止盈／止損), or be slow: the
        other side then has to follow. Still not readable after all that: it was
        pressed and nothing says it is open, so the other side follows too."""
        text = self.done[entry[1]]
        for _ in range(3):
            if self.gone(entry):
                return
            time.sleep(0.5)
        if "已按" not in text and "按了" not in text:
            return                      # never pressed: nothing is on its way
        if self.half is not None:
            self.half(entry, text, True)
        self.free()
        end = time.monotonic() + LATE_SECONDS
        while time.monotonic() < end:
            time.sleep(LATE_POLL)
            if self.gone(entry):
                break

    def try_again(self, entry) -> None:
        """Its other side is closed (or a part of this one is): not left so."""
        self.retried.update(other[1] for other in (entry, *self.same_account(entry)))
        partly = PARTLY in self.done[entry[1]]
        if self.half is not None:
            self.half(entry, self.done[entry[1]], False)
        self.free()
        for _ in range(HALF_TRIES):
            time.sleep(HALF_PAUSE)
            try:
                self.attempt(entry)
            finally:
                self.free()
            if self.state[entry[1]] == "empty":     # closed late, or by the user meanwhile
                self.tell(entry, f"{entry[2]}：已平倉，並確認無剩餘持倉。")
            if self.state[entry[1]] != "open":
                return
            if partly and PARTLY not in self.done[entry[1]]:
                self.done[entry[1]] += f"（{PARTLY}）"

    # ---- the whole group -----------------------------------------------------
    def check_all(self) -> None:
        for entry in reversed(self.group):      # the first to be pressed ends in front
            for last in (False, True):
                began = time.monotonic()
                try:
                    text = self.check(entry)
                    break
                except EmergencyStopped:
                    raise
                except Exception as exc:
                    text = f"{entry[2]}：沒有完成——{exc}"
                    # Once more after a hiccup (focus, a caption mid-refresh);
                    # not after it already waited for something in the way.
                    if last or time.monotonic() - began > 5:
                        break
                time.sleep(0.5)
            if text:
                self.tell(entry, text)
        for entry in self.group:
            if self.state.get(entry[1]) == "empty" and not self.surely_empty(entry):
                del self.state[entry[1]], self.done[entry[1]]
                self.fresh = False

    def next(self):
        for entry in self.group:
            state = self.state.get(entry[1])
            if state in GONE or entry[1] in self.retried:
                continue
            if state == "open" and not (len(self.group) > 1 and (
                    self.exposed(entry) or PARTLY in self.done[entry[1]])):
                continue
            if self.held_up_by(entry) is None:
                return entry
        return None

    def run(self) -> None:
        together = len(self.group) > 1
        self.hold()
        if together:
            self.check_all()
        while True:
            entry = self.next()
            if entry is None:
                # Before giving up, and for a side nobody could read: how is it
                # now? One left alone may have closed by itself meanwhile.
                unsure = [entry for entry in self.group
                          if together and self.state.get(entry[1]) in (None, "open", "pressed")]
                if not [entry for entry in unsure if self.changed(entry)]:
                    return
                continue
            if self.state.get(entry[1]) == "open":
                self.try_again(entry)
            else:
                self.attempt(entry)
            if together and self.waits(entry):
                self.wait_for(entry)

    def changed(self, entry) -> bool:
        before = self.state.get(entry[1])
        self.gone(entry)
        return self.state.get(entry[1]) != before


def close_together(group, done, check, press, mouse, half=None, look=None, sides=None) -> None:
    """Both or neither (使用者 2026-12-22). group: plan entries (role, label,
    platform, ...). done: label -> result text, filled in as it goes.
    check(entry): '' ready / a 「無持倉」 text / raises, nothing pressed.
    press(entry, prepared): (text, confirm or None), or raises without having
    closed anything. mouse(): the physical-mouse lock. look(entry): "closed" /
    "open" / anything else = not readable; only reads. sides: close_sides().
    half(entry, text, waiting): told at once - waiting: pressed and still open,
    the other side is left alone meanwhile; else: the other side is closed and
    this one is not, it is tried again."""
    work = _Together(group, done, check, press, mouse, half, look, sides)
    try:
        work.run()
    finally:
        work.free()
    for entry in group:
        if entry[1] in done:
            continue
        blocked = work.held_up_by(entry)
        if blocked is None:
            done[entry[1]] = f"{entry[2]}：沒有完成——這一邊沒有按到，請到平台核對。"
            continue
        same = work.sides[blocked[1]][1] & {_profile_of(entry[1])}
        who = blocked[1].rsplit("｜", 1)[-1] if same else blocked[1].replace("｜", "的")
        done[entry[1]] = (f"{entry[2]}：沒有平倉，因為{who}"
                          + ("按了平倉但還沒平掉" if "已按" in done[blocked[1]] else "平不掉") + f"（{TOGETHER}）。")


def short_reason(detail: str) -> str:
    """Why a side could not be closed, in a few words."""
    detail = detail.split("：", 1)[-1] if detail.startswith(SUPPORTED) else detail
    detail = detail.split("（共用帳戶", 1)[0].strip()
    detail = detail.removeprefix("沒有完成——").removeprefix("⚠ 需確認：")
    covered = re.search(r"被「.+?」擋住|被別的視窗擋住", detail)
    if covered:
        return covered.group(0)
    if "No visible window matched" in detail or "對應 0 個主視窗" in detail or "未找到綁定視窗" in detail:
        return "找不到平台視窗"
    if "取得焦點" in detail or "無法啟用平台視窗" in detail:
        return "平台視窗叫不出來"
    if PARTLY in detail:
        return "只平掉一部分，還有持倉"
    if STILL_OPEN.search(detail):
        return "按了平倉但持倉還在"
    return re.split(r"[，。；\n]", detail, maxsplit=1)[0][:40]


def close_result_title(text: str, title: str) -> str:
    """Seen first, so the title says it: a side left open alone, or both kept."""
    groups = {}
    for line in text.splitlines():
        if line.strip():
            groups.setdefault(_profile_of(line), []).append(_side_state(line))
    states = list(groups.values())
    short = ""
    if any("closed" in row and "open" in row for row in states):
        short = "只平到一邊"
    elif any("empty" in row and "open" in row for row in states):
        short = "還有一邊沒確認平掉"
    elif PARTLY in text:
        short = "只平掉一部分"
    elif (TOGETHER in text and "已按" not in text
            and not any(state in ("closed", "pressed") for row in states for state in row)):
        short = "兩邊都沒有平倉"
    if not short:
        return title
    return "休市前平倉：" + short if title.startswith("休市前") else short


def close_result_status(text: str) -> str:
    detail = text.split("：", 1)[-1].strip()
    if detail.startswith("已平倉"):
        return "closed"
    if detail.startswith(("無持倉", "沒有持倉")):
        return "empty"
    return "review"


def format_close_results(text: str, default_profile: str = "目前方案") -> str:
    """One section per account plan; never turn unknown state into empty."""
    groups = {}
    last_profile = default_profile
    for raw in text.splitlines():
        if not raw.strip():
            continue
        match = re.match(r"^(?:(.+)｜)?(場內|場外)\s*(cTrader|MT5)?[：:]?\s*(.*)$", raw.strip())
        if match:
            profile, role, platform, detail = match.groups()
            profile = profile or default_profile
            label = role + (" " + platform if platform else "")
        else:
            if last_profile in groups:
                line, status = groups[last_profile][-1]
                groups[last_profile][-1] = (line + " " + raw.strip(), status)
                continue
            profile, label, detail = default_profile, "執行結果", raw.strip()
        status = close_result_status(detail)
        if "No visible window matched:" in detail or "綁定帳號對應 0 個主視窗" in detail:
            detail = "未找到綁定視窗，未執行平倉。"
        elif "取得焦點" in detail:
            detail = "無法啟用平台視窗，未執行平倉。"
        elif status == "empty":
            detail = "無持倉，已略過。"
        else:
            detail = detail.removeprefix("沒有完成——")
        groups.setdefault(profile, []).append((f"{label}：{detail}", status))
        last_profile = profile
    counts = {"closed": 0, "empty": 0, "review": 0}
    for rows in groups.values():
        status = ("review" if any(s == "review" for _,s in rows) else
                  "closed" if any(s == "closed" for _,s in rows) else "empty")
        counts[status] += 1
    summary = f"本次處理 {len(groups)} 個方案：" + "、".join(
        f"{counts[key]} 個{label}" for key,label in
        (("closed","完成"),("empty","無持倉"),("review","需確認")) if counts[key]) + "。"
    blocks = [name + "\n" + "\n".join(line for line,_ in rows) for name,rows in groups.items()]
    return summary + "\n\n" + "\n\n".join(blocks)


def compact_close_results(text, default_profile='目前方案'):
    """Summarize per profile without hiding an unconfirmed execution."""
    full=format_close_results(text,default_profile)
    blocks=full.split('\n\n')[1:]
    statuses=[close_result_status(line) for line in text.splitlines() if line.strip()]
    if statuses and all(status=='empty' for status in statuses):
        return f'所選 {len(blocks)} 個方案均無持倉，未執行平倉。'
    rows=[]
    for block in blocks:
        name,*details=block.splitlines()
        parts=[]
        if TOGETHER in block and not any(
                close_result_status(line.split('：',1)[-1])!='review' for line in details):
            # Left alone together: one reason, not one line per side.
            kept=[line for line in details if TOGETHER in line]
            why=[line.split(' ',1)[0].split('：',1)[0]+short_reason(line.split('：',1)[-1])
                 for line in details if TOGETHER not in line
                 and close_result_status(line.split('：',1)[-1])=='review']
            if not why:
                why=[kept[0].split('因為',1)[-1].split('（',1)[0]]
            pressed='已按' in block
            rows.append(name+'｜'+('平倉沒有完成：' if pressed else '兩邊都沒有平倉：')+'；'.join(why)
                        +('，'+'、'.join(line.split(' ',1)[0].split('：',1)[0] for line in kept)+'沒有動'
                          if pressed else ''))
            continue
        for line in details:
            role=line.split(' ',1)[0].split('：',1)[0]
            detail=line.split('：',1)[-1]
            status=close_result_status(detail)
            if status=='closed':state='已平倉'
            elif status=='empty':state='無持倉，已略過'
            elif TOGETHER in detail:    # its other side has no position any more
                parts.append(role+'沒有平倉（'+detail.split('因為',1)[-1].split('（',1)[0]+'）');continue
            elif '已按' in detail:state='已執行，結果待確認'
            elif any(word in detail for word in ('未執行','沒有平倉','沒有點')):state='未執行'
            else:state='結果待確認'
            if status=='review':
                reason=('找不到綁定視窗' if '未找到綁定視窗' in detail else
                        '無法啟用平台視窗' if '無法啟用平台視窗' in detail else
                        '仍有持倉' if STILL_OPEN.search(detail) else
                        short_reason(detail) if '擋住' in detail else '請核對平台；詳見操作紀錄')
                state+='（'+reason+'）'
            parts.append(role+state)
        rows.append(name+'｜'+'；'.join(parts))
    return '\n'.join(rows) or '沒有可顯示的平倉結果。'
