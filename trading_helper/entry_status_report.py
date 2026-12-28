"""Build a truthful, read-only receipt for an attempted dual-Demo entry.

Never query brokers, send an order, or reinterpret a missing position as a
rejection. A journal confirms events observed at a point in time, not an
ongoing guarantee that the position remains open.
"""
from __future__ import annotations

import re


# After an order may have gone out nothing may sound like 「press it again」.
_MAYBE_SENT = re.compile(r"送單後|已按過送單鍵|已經成交（單號|再次送單|不能推定|自動補單|可能已(?:成交|送出)|無法確認成交|確認唯一成交")
def may_have_sent(text: str) -> bool:
    return bool(_MAYBE_SENT.search(str(text or "")))


_WHAT_TO_DO = tuple((re.compile(pattern), advice) for pattern, advice in (
    (r"MT5.*(?:訂單視窗|訂單對話框|下單視窗|送單鍵)",
     "在 MT5 把開著的訂單視窗都關掉，再按一次。如果 Sell、Buy 是灰色的，代表休市、"
     "用投資者密碼登入，或這個帳戶不能交易這個商品。"),
    (r"cTrader.*帳號", "把 cTrader 視窗最大化，右上角的帳號號碼要看得到，再按一次。"),
    (r"cTrader.*(?:方向|勾選框|Place order|控制項|下單面板|下單視窗|開單商品)",
     "看 cTrader 右邊的下單面板：要打開、停在「Market」分頁，止損和止盈都勾起來；看不到面板就把視窗最大化。"
     "弄好再按一次。"),
    (r"持倉.*(?:唯一|不只一筆)|唯一.*持倉|Positions|Trade (?:分頁|清單)",
     "打開平台下面的持倉清單（cTrader 停在「Positions」、MT5 停在「交易」分頁）。"
     "同一個商品有兩筆以上時，程式分不出要動哪一筆，要自己在平台上處理。"),
    (r"讀回|重讀|ValuePattern|輸入欄位|可讀欄位|校準尺寸|校準點|calibration points",
     "平台的視窗大小或版面可能變了：把它最大化，再按一次。還是一樣，就到「編輯」重新校準。"),
))


def what_to_do(text: str) -> str:
    """The next step for a stopped operation whose reason does not say one.
    The reasons are written for whoever repairs it (「找不到唯一方向按鈕」)."""
    from .windows import MT5_OPEN_CHART
    if re.search(r"MT5.*沒有.*的圖表", text):
        return MT5_OPEN_CHART
    if _MAYBE_SENT.search(text):
        return "" if re.search(r"核對|平台", text) else "先到平台看這筆有沒有成交，看清楚之前不要再按一次進場。"
    if "請" in text:
        return ""
    return next((advice for pattern, advice in _WHAT_TO_DO if pattern.search(text)), "")


def summarize_interruption_reason(reason: str, *, next_step: bool = False) -> str:
    """Keep action receipts short while retaining the useful order reference.
    next_step: also what to do - only where nothing was sent (a receipt of an
    entry that stopped half way must not say 「再按一次」)."""
    raw = str(reason or "").strip()
    if not raw:
        return ""
    if "已經成交（單號" in raw:       # the position is known: never 「無法確認成交」
        first = raw.splitlines()[0]
        return first[:220] + ("\n詳細原因見操作記錄。" if len(raw) > len(first[:220]) else "")
    if "cTrader" in raw and any(marker in raw for marker in (
        "持倉表資料列與原生列數不一致", "持倉讀取失敗", "欄沒有唯一原生讀值",
        "持倉表在讀取中更新",
    )):
        return "cTrader 持倉資料未讀完整，無法確認成交。請保持 Positions 清單展開並核對持倉，勿直接重複進場；完整原因見操作紀錄。"

    pending_match = re.search(
        r"MT5 唯讀 API 回報 (\d+) 筆仍有效委託[^\n]*", raw
    )
    if pending_match:
        order = re.search(r"(?:^|\n)\s*-\s*(.+)", raw)
        count = pending_match.group(1)
        message = [f"MT5 讀到 {count} 筆未完成訂單（不是持倉）。"]
        if order:
            detail = order.group(1).strip()
            simple_order = re.search(
                r"([^|]+)\|[^|]*(買入|賣出)[^|]*\|\s*單號\s*([^|]+)"
                r"\|\s*([\d.,]+)\s*手",
                detail,
            )
            if simple_order:
                symbol, side, ticket, volume = (
                    part.strip() for part in simple_order.groups()
                )
                message.append(
                    f"{symbol} {side} {volume} 手，單號 {ticket}。"
                )
            else:
                message.append(detail)
        message.append("請到 MT5「交易」核對單號；完整原因見操作記錄。")
        return "\n".join(message)

    reason_marker = "原因："
    sent = may_have_sent(raw)       # (said in front of 「原因：」, which is dropped here)
    if reason_marker in raw:
        raw = raw.split(reason_marker, 1)[1].strip()
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    first = lines[0] if lines else raw
    if len(first) > 180:
        first = first[:177].rstrip() + "…"
    advice = what_to_do(raw) if next_step else ""
    if next_step and sent and not may_have_sent(raw):
        advice = "先到平台看這筆有沒有成交，看清楚之前不要再按一次進場。"
    if next_step and not advice:
        # 「還沒選金鑰檔…」 was shown without its second line, where to choose it.
        told = next((line for line in lines[1:] if line.startswith("請") and len(line) <= 180), "")
        if told:
            return f"{first}\n{told}" + ("" if len(lines) == 2 and lines[0] == first else "\n詳細原因見操作記錄。")
    advice = f"\n\n怎麼做：{advice}" if advice else ""
    if len(lines) > 1 or len(raw) > len(first):
        return f"{first}\n詳細原因見操作記錄。{advice}"
    return first + advice


def entry_spread(entry: dict) -> str:
    """場內外點差 number from the two confirmed fill prices ("" if unknown).

    Internal long / external short: internal − external. Internal short /
    external long: external − internal. Positive means some slippage cost is
    likely; negative is favourable.
    """
    from decimal import Decimal, InvalidOperation
    fills = entry.get("leg_fills") if isinstance(entry, dict) else None
    if not isinstance(fills, dict):
        return ""
    try:
        internal = fills["internal"]
        external = fills["external"]
        internal_price = Decimal(str(internal["price"]))
        external_price = Decimal(str(external["price"]))
    except (KeyError, TypeError, InvalidOperation):
        return ""
    direction = str(internal.get("direction", "")).upper()
    if direction == "BUY":
        spread = internal_price - external_price
    elif direction == "SELL":
        spread = external_price - internal_price
    else:
        return ""
    return format(spread.normalize(), "f") if spread else "0"


def entry_spread_line(entry: dict) -> str:
    """The 進場 receipt line for 場內外點差; empty when either price is missing."""
    text = entry_spread(entry)
    if not text:
        return ""
    if text == "0":
        return "場內外點差：0，沒有點差磨損"
    if text.startswith("-"):
        return f"場內外點差：{text}，本次進場點差為負，可能不會有磨損"
    return f"場內外點差：{text}，可能會有些許磨損"


DIRECTION_WORDS = {"BUY": "買入", "SELL": "賣出"}


def _leg_text(fills: dict, role: str, price=None) -> str:
    """「場內 買入 3628.11」, "" without a fill price."""
    from decimal import Decimal, InvalidOperation
    label = "場內" if role == "internal" else "場外"
    fill = fills.get(role)
    if not isinstance(fill, dict) or not str(fill.get("price") or "").strip():
        return ""
    value = str(fill["price"]).strip()
    if price is not None:
        try:
            value = price(Decimal(value))
        except (InvalidOperation, TypeError, ValueError):
            pass
    word = DIRECTION_WORDS.get(str(fill.get("direction", "")).upper(), "")
    return " ".join(part for part in (label, word, value) if part)


NOTHING_SENT_TITLE = "沒有進場"       # the phone's own words for it (remote_ui)


ALREADY_HELD_TITLE = "已有持倉，沒有送單"


def already_held_report(internal_platform: str, external_platform: str, held=()) -> dict[str, object]:
    """A position is open in a bound account: nothing was sent. held: the
    sides it was read on (internal / external), if known."""
    sides = "、".join(f"{'場內' if role == 'internal' else '場外'}（{platform}）" for role, platform in
                     (("internal", internal_platform), ("external", external_platform)) if role in held)
    # Not both known to be open: one may be alone without its hedge.
    check = "" if len(set(held)) == 2 else "請核對兩邊目前持倉；"
    lines = ([f"{sides}目前還有持倉。"] if sides else []) + [
        "這次沒有送出任何訂單。", check + "要再進一筆，請先把原本的平掉。"]
    return dict(title=ALREADY_HELD_TITLE, message="\n".join(lines), success=False,
                single_confirmed_role=None, internal_platform=internal_platform,
                external_platform=external_platform,
                push=dict(title=ALREADY_HELD_TITLE, body=check + "要再進一筆，請先把原本的平掉"))


def both_entered_push(entry: dict | None, price=None) -> dict[str, str]:
    """Said the moment both fills are confirmed; the SL／TP sync takes some
    seconds more. Only when that does not go well is there another push."""
    entry = entry if isinstance(entry, dict) else {}
    fills = entry.get("leg_fills")
    fills = fills if isinstance(fills, dict) else {}
    legs = " · ".join(part for part in (_leg_text(fills, "internal", price),
                                        _leg_text(fills, "external", price)) if part)
    spread = entry_spread(entry)
    second = " · ".join(part for part in (f"點差 {spread}" if spread else "", "SL／TP 同步中，沒同步好才會再通知") if part)
    return dict(title="兩邊已進場", body="\n".join(part for part in (legs, second) if part))


def entry_push(entry: dict | None, report: dict, *, sync_requested: bool,
               price=None) -> dict[str, str]:
    """The phone push for an entry started on the phone: the person may be
    watching TradingView meanwhile. Same look as the news pushes (a bold
    title, one or two lines joined by ·), and sent whether or not the entry
    succeeded (使用者 2026-12-18 定案 v2). ``price`` formats a fill price
    like the product's other prices; the platform's own text otherwise."""
    entry = entry if isinstance(entry, dict) else {}
    fills = entry.get("leg_fills")
    fills = fills if isinstance(fills, dict) else {}
    confirmed = entry.get("confirmed_legs")
    confirmed = confirmed if isinstance(confirmed, dict) else {}
    success = bool(report.get("success"))
    both = bool(entry.get("confirmed_both")) or bool(
        str(confirmed.get("internal") or "").strip()
        and str(confirmed.get("external") or "").strip())
    internal = success or both or bool(str(confirmed.get("internal") or "").strip())
    external = success or both or bool(str(confirmed.get("external") or "").strip())

    def leg(role: str) -> str:
        return _leg_text(fills, role, price)

    legs = " · ".join(part for part in (leg("internal"), leg("external")) if part)
    title = str(report.get("title") or "")
    if report.get("nothing_sent") and not internal and not external:
        return dict(title=NOTHING_SENT_TITLE, body="已按下停止，沒有送出訂單" if "已按下停止" in str(report.get("message") or "")
                    else "這次沒有送出任何訂單 · 原因請看 LAB")
    if title.startswith("持倉讀取未完成"):
        return dict(title="持倉讀取未完成",
                    body="\n".join(part for part in (legs, "請回 LAB 核對兩邊") if part))
    if success and internal and external:
        spread = entry_spread(entry)
        second = " · ".join(part for part in (
            f"點差 {spread}" if spread else "",
            "SL／TP 已同步" if sync_requested and entry.get("sl_tp_synchronized") else "",
        ) if part)
        return dict(title="兩邊進場完成",
                    body="\n".join(part for part in (
                        legs, second, "平倉後請自己讀一次場內餘額（兩邊都是 cTrader）"
                        if report.get("internal_platform") == report.get("external_platform") == "cTrader" else "")
                        if part))
    if internal and external:
        problem = title.split("，", 1)[1] if "，" in title else "後續處理未完成"
        return dict(title=problem,
                    body="\n".join(part for part in (legs, "兩邊已進場 · 請回 LAB 核對") if part))
    if internal or external:
        role = "internal" if internal else "external"
        missing = "場外" if internal else "場內"
        done = leg(role) or ("場內" if internal else "場外")
        return dict(title=f"{missing}尚未確認進場", body=f"{done} 已進場 · 請回 LAB 處理")
    return dict(title="進場結果待確認", body="請回 LAB 核對兩邊")


def build_entry_status_report(
    entry: dict | None, *, success: bool, sync_requested: bool,
    tv_requested: bool, reason: str = "",
    internal_platform: str = "場內",
    external_platform: str = "場外",
    nothing_sent: bool = False,
) -> dict[str, object]:
    entry = entry if isinstance(entry, dict) else {}
    confirmed = entry.get("confirmed_legs", {})
    if not isinstance(confirmed, dict):
        confirmed = {}
    internal_ticket = str(confirmed.get("internal") or "").strip()
    external_ticket = str(confirmed.get("external") or "").strip()
    # Each leg is durably recorded as soon as its matching new position is
    # verified. A crash can occur after the second leg record but before the
    # combined ``confirmed_both`` milestone, so the two independent tickets
    # are also sufficient evidence that both entries were confirmed.
    both = bool(entry.get("confirmed_both")) or bool(
        internal_ticket and external_ticket
    )
    internal = success or both or bool(internal_ticket)
    external = success or both or bool(external_ticket)
    sync_verified = bool(entry.get("sl_tp_synchronized"))
    protected = bool(entry.get("internal_protected"))

    if nothing_sent and not success and not internal and not external:
        # The caller knows no send key was clicked in this attempt: say that,
        # not 「進場結果待確認…請核對兩邊目前持倉」.
        parts = ["這次沒有送出任何訂單。"]      # of this attempt only: an older position may be there
        if "緊急停止" in reason:
            parts.append("原因：已按下停止。")
        elif reason:
            parts.append("原因：" + summarize_interruption_reason(reason))
        return {
            "title": NOTHING_SENT_TITLE, "message": "\n".join(parts), "success": False,
            "single_confirmed_role": None, "nothing_sent": True,
            "internal_platform": internal_platform,
            "external_platform": external_platform,
        }

    if success and internal and external:
        title = (
            "雙邊開倉及 SL／TP 同步完成"
            if sync_requested and sync_verified else "雙邊開倉已確認"
        )
    elif both and sync_requested and not protected:
        title = "雙邊開倉已確認，場內止盈止損尚未確認"
    elif both and sync_requested and not sync_verified:
        title = "雙邊開倉已確認，場外 SL／TP 同步未完成"
    elif both and tv_requested and not success:
        title = "雙邊開倉已確認，TradingView 繪圖未完成"
    elif both:
        title = "雙邊開倉已確認，後續處理未完成"
    elif internal or external:
        title = "開倉後續結果需要核對"
    else:
        title = "進場結果待確認"
    if "cTrader" in reason and any(marker in reason for marker in (
        "持倉表資料列與原生列數不一致", "持倉讀取失敗", "欄沒有唯一原生讀值",
        "持倉表在讀取中更新",
    )):
        title = "持倉讀取未完成，請核對兩邊"

    def side(label: str, platform: str, verified: bool) -> str:
        if (not verified and platform == "cTrader"
                and (f"{label}（cTrader）" in reason or f"{label} cTrader" in reason)
                and any(marker in reason for marker in ("持倉表", "持倉讀取", "原生讀值"))):
            return f"{label}（{platform}）：持倉讀取失敗，成交待核對"
        return f"{label}（{platform}）：{'已確認進場' if verified else '尚未確認進場'}"

    spread = entry_spread_line(entry) if internal and external else ""
    parts = ([spread] if spread else []) + [
        side("場內", internal_platform, internal),
        side("場外", external_platform, external),
    ]
    if sync_requested:
        parts.append(f"場內止盈止損：{'已核對' if protected else '未核對'}")
        parts.append(f"場外 SL／TP：{'已同步' if sync_verified else '未完成'}")

    if tv_requested:
        parts.append(f"TradingView：{'已完成' if success else '未完成'}")

    incident_role = (
        "internal" if internal and not external and not success
        else "external" if external and not internal and not success
        else None
    )
    # Only an actual rescue confirmation may be described as successful.
    rescued = str(entry.get("rescued_role", ""))
    if rescued in ("internal", "external"):
        parts.append(f"自動補進：{'場內' if rescued == 'internal' else '場外'}已確認")
    elif entry.get("rescue_attempted"):
        parts.append("自動補進：已嘗試，結果待核對；不會重試")
    elif incident_role:
        parts.append("未補進：還不能確認另一邊沒進場")
    if success and internal_platform == external_platform == "cTrader":
        # Only MT5 tells LAB that a trade has ended.
        parts.append("兩邊都是 cTrader：在平台平倉或止盈止損後，LAB 不會自己知道，請自己讀一次場內餘額。")
    if not success:
        parts.append("已停止，不會重送或自行平倉；請核對兩邊目前持倉。")
        if reason:
            parts.append("原因：" + summarize_interruption_reason(reason))
    return {
        "title": title, "message": "\n".join(parts), "success": success,
        "single_confirmed_role": incident_role,
        "internal_platform": internal_platform,
        "external_platform": external_platform,
    }
