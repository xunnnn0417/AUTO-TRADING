"""Close every position on both bound accounts with the platforms' own
close-all controls (the 全關 fields calibrated on each platform).

Only runs after the user's two-step confirmation (or the rest-close
countdown). Clicks exactly: cTrader 「全部平倉」 then that confirmation's Yes;
MT5 right-click on the positions list → 「批量操作」 → 「所有持倉平倉」.
Anything unexpected stops that side and is reported; nothing is retried.
"""
from __future__ import annotations

import re
import time

from .bulk_close_calibration import (
    ctrader_close_all_state, find_ctrader_confirmation, find_mt5_menu_item,
    hover_mt5_bulk_actions, last_mt5_match_enabled, open_mt5_context,
)
from .windows import AutomationError

SUPPORTED = ("cTrader", "MT5")
NOTHING_TO_CLOSE = re.compile(r'nothing to close|沒有可平倉|没有可平仓', re.I)


def missing_calibration(platform: str, points: dict) -> str:
    """Why this platform cannot be closed automatically yet ('' when ready)."""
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


def commit(abort) -> None:
    """開始平倉: from this press on every selected side is closed, the user
    can no longer stop half way. A stop pressed before it still stops."""
    start = getattr(abort, "commit", None)
    if callable(start):
        start()


def _centre(rect):
    left, top, right, bottom = rect
    return (left + right) // 2, (top + bottom) // 2


from .phase_timing_report import timed_phase

# A side already pressed, its 「平乾淨了嗎」 check comes after all sides.
CONFIRM_PENDING = "\u5f85\u78ba\u8a8d"
# Seconds between looks while waiting (were 0.2 / 0.4 / 0.5).
CONFIRM_POLL = 0.1
AFTER_CLOSE_POLL = 0.25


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


def close_ctrader(controller, main, points, list_windows, pid_for_window, abort, click_at,
                  before_click=None, verify_account=None, confirm_later=None,
                  focus_first=False) -> str:
    """before_click: called right before the final 「Yes」 (everything else
    is already done), e.g. to wait for a countdown's zero.
    focus_first: this window showed the bound account and a position moments
    ago - skip the slow background precheck (a background cTrader reads
    several times slower) and check right after bringing it to the front."""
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
        rect, caption = ctrader_close_all_state(window)
    if caption and NOTHING_TO_CLOSE.search(caption):
        return "cTrader：無持倉，已略過。"
    if rect is None:
        # User left the bottom panel on Orders / History: the button is only
        # on the Positions tab, so switch there and read again.
        with timed_phase("cTrader 切到持倉分頁", platform="cTrader"):
            if select_ctrader_positions_tab(window):
                deadline = time.monotonic() + 1.5
                while True:
                    rect, caption = ctrader_close_all_state(window)
                    if rect is not None or time.monotonic() >= deadline:
                        break
                    time.sleep(CONFIRM_POLL)
        if caption and NOTHING_TO_CLOSE.search(caption):
            return "cTrader：無持倉，已略過。"
    if verify_account is not None:
        verify_account(window)
    if rect is None:
        # The real 「全部平倉」 button could not be read on the screen just
        # now: never click a remembered position blindly.
        return ("cTrader：⚠ 需確認：讀不到「全部平倉」按鈕，沒有平倉。"
                "請把 cTrader 視窗打開、持倉清單顯示出來後再平倉，或到 cTrader 自己平倉。")
    if before_click is None:
        commit(abort)       # cTrader may close right on this press (no confirm window)
    click_at(*_centre(rect))
    found = None
    deadline = time.monotonic() + 4
    with timed_phase("cTrader 等確認視窗", platform="cTrader"):
        while found is None and time.monotonic() < deadline:
            abort.guard()
            time.sleep(CONFIRM_POLL)
            found = find_ctrader_confirmation(window, list_windows(), pid_for_window)
    if found is None:
        return ("cTrader：已按「全部平倉」，但沒有出現確認視窗"
                "（可能已直接平倉，或按鈕沒有反應），請到 cTrader 核對持倉。")
    abort.guard()
    if before_click is not None:
        before_click()
        abort.guard()
    if verify_account is not None:
        verify_account(window)
    commit(abort)           # a countdown can be cancelled until here
    click_at(*_centre(found["yes"]))

    def confirm() -> str:
        deadline = time.monotonic() + 4
        with timed_phase("cTrader 平倉後確認", platform="cTrader"):
            while time.monotonic() < deadline:
                _rect, caption = ctrader_close_all_state(window)
                if caption and NOTHING_TO_CLOSE.search(caption):
                    return "cTrader：已平倉，並確認無剩餘持倉。"
                time.sleep(AFTER_CLOSE_POLL)
        return "cTrader：已按確認平倉，但還讀得到持倉，請到 cTrader 核對。"
    if confirm_later is not None:
        # The next side is pressed right away; this check runs at the end.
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
              read_positions=None, before_click=None, confirm_later=None) -> str:
    abort.guard()
    if read_positions is not None:
        with timed_phase("MT5 平倉前讀持倉", platform="MT5"):
            before = read_positions()
        if not isinstance(before, (tuple, list)):
            raise AutomationError("MT5：無法確認目前持倉，未執行平倉。")
        if not before:
            return "MT5：無持倉，已略過。"
    window = controller.focus(main)
    abort.guard()
    # The bottom 工具箱 may show 歷史 / 日誌: the positions are only on 「交易」.
    click_mt5_trade_tab(controller, window, points)
    abort.guard()
    with timed_phase("MT5 開平倉選單", platform="MT5"):
        open_mt5_context(controller, window, points["position_order_row"])
    abort.guard()
    try:
        with timed_phase("MT5 找所有持倉平倉", platform="MT5"):
            hover_mt5_bulk_actions(main, pid_for_window, click_at)
            rect = find_mt5_menu_item(main, "bulk_close_all", pid_for_window)
        if rect is None:
            raise AutomationError("MT5：子選單裡找不到「所有持倉平倉」，沒有平倉。")
        if not last_mt5_match_enabled():
            raise _NoPositions()
        abort.guard()
        if before_click is not None:
            before_click()  # menu is open on 「所有持倉平倉」: click it at zero
            abort.guard()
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
    def confirm() -> str:
        left, error = None, ""
        deadline = time.monotonic() + 8
        with timed_phase("MT5 平倉後確認", platform="MT5"):
            while time.monotonic() < deadline:
                time.sleep(AFTER_CLOSE_POLL)
                try:
                    left = read_positions()
                    error = ""
                except Exception as exc:  # keep polling; report the last error
                    error = str(exc)
                    continue
                if isinstance(left, (tuple, list)) and not left:
                    return "MT5：已平倉，並確認無剩餘持倉。"
        if left:
            return f"MT5：已按平倉，但還讀到 {len(left)} 筆持倉，請到 MT5 核對。"
        return f"MT5：已按平倉，但讀不到持倉清單（{error or '未知原因'}），請到 MT5 核對。"
    if confirm_later is not None:
        confirm_later.append(confirm)
        return CONFIRM_PENDING
    return confirm()


class _NoPositions(Exception):
    pass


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
        for line in details:
            role=line.split(' ',1)[0].split('：',1)[0]
            detail=line.split('：',1)[-1]
            status=close_result_status(detail)
            if status=='closed':state='已平倉'
            elif status=='empty':state='無持倉，已略過'
            elif '已按' in detail:state='已執行，結果待確認'
            elif '未執行' in detail or '沒有平倉' in detail:state='未執行'
            else:state='結果待確認'
            if status=='review':
                reason=('找不到綁定視窗' if '未找到綁定視窗' in detail else
                        '無法啟用平台視窗' if '無法啟用平台視窗' in detail else
                        '仍有持倉' if '還讀到' in detail else '請核對平台；詳見操作紀錄')
                state+='（'+reason+'）'
            parts.append(role+state)
        rows.append(name+'｜'+'；'.join(parts))
    return '\n'.join(rows) or '沒有可顯示的平倉結果。'
