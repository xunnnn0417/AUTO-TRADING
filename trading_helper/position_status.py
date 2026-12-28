"""「有沒有持倉」與「距上次平倉多久」 of one 方案: display only.

Answered from what the helper already knows (目前持倉's reads, the background
選方案平倉 list, 交易紀錄). Nothing here reads a platform or sends anything.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from .close_history import close_time, is_open

TAIPEI = timezone(timedelta(hours=8))
HELD_COLOR, IDLE_COLOR = "#55e597", "#8d879b"
WORDS = {True: "持倉中", False: "沒有持倉", None: "持倉未確認"}
KNOWN_SECONDS = 180.0   # an older answer is no answer (the list is re-read every 60 s)


def last_closed(rows, profile) -> float | None:
    """When this 方案's latest trade ended (None: no close on record). A row
    whose close was never seen (平倉結果未記錄) does not count: its time is
    the entry's."""
    times = [close_time(row) for row in rows
             if row.get("profile") == profile and not is_open(row)
             and (row.get("internal_closed_confirmed_at") or row.get("closed_at") or row.get("outcome"))]
    return max(times, default=0) or None


def open_since(rows, profile) -> float | None:
    """進場 time of this 方案's 持倉中 row in 交易紀錄, if any."""
    times = [row.get("entry_at") or row.get("recorded_at") or 0 for row in rows
             if row.get("profile") == profile and is_open(row)]
    return max(times, default=0) or None


def _ui(app, profile) -> dict:
    config = app.store.data if profile == app.profiles.active_name else app.profiles.load_profile(profile)
    return config.get("ui", {})


def _other_side_unsure(app, profile, rows) -> bool:
    """MT5 showing no position is not enough to say 「沒有持倉」: the other
    side is cTrader on this computer and nothing confirmed it closed (場外
    hits its TP first, 場內 is still held until its own SL)."""
    ui = _ui(app, profile)
    if "cTrader" not in (ui.get("internal_platform"), ui.get("external_platform")):
        return False
    if open_since(rows, profile):
        return True
    mine = [row for row in rows if row.get("profile") == profile and not is_open(row)
            and (row.get("internal_closed_confirmed_at") or row.get("closed_at") or row.get("outcome"))]
    newest = max(mine, key=close_time, default=None)
    if newest is None:
        return False
    if ui.get("internal_platform") == "cTrader":
        return not newest.get("internal_closed_confirmed_at")
    return newest.get("side") == "internal"      # 場外 is the cTrader: only 場內 was seen closed


def _inventory(app, profile):
    """(True / False / None, time) from the background 選方案平倉 reads."""
    cache = getattr(getattr(app, "_close_inventory", None), "cache", None)
    record = (getattr(cache, "records", None) or {}).get(profile)
    if not record:
        return None, 0.0
    at = time.time() - max(0.0, time.monotonic() - record[1])
    result = record[2]
    if any(row.get("name") == profile for row in result.get("rows") or ()):
        return True, at
    # Nothing readable (both sides 其他裝置／無), or a side it could not read.
    ui = _ui(app, profile)
    readable = any(ui.get(role + "_platform") in ("cTrader", "MT5") for role in ("internal", "external"))
    if not readable or profile in (result.get("unknown") or ()):
        return None, at
    return (False, at) if profile in (result.get("read") or ()) else (None, at)


def _monitor_says_none(app, profile) -> float:
    """When 目前持倉's MT5 read last saw no position for it (0: it did not)."""
    monitor = getattr(app, "_live_pnl_monitor", None)
    if (getattr(monitor, "_has_position", None) or {}).get(profile) is not False:
        return 0.0
    for entry in (getattr(app, "_live_ctx", None) or {}).get("profiles") or ():
        if entry.get("profile") == profile:
            account = entry["account"]
            key = (str(entry["terminal"]), account.account_id, str(account.server).casefold())
            read = getattr(monitor, "_read_at", {}).get(key)
            if read is not None:
                return time.time() - max(0.0, time.monotonic() - read)
    return 0.0


def seen_now(app, profile, within=5.0) -> bool:
    """目前持倉's MT5 read saw a position of it within the last seconds."""
    monitor = getattr(app, "_live_pnl_monitor", None)
    if (getattr(monitor, "_has_position", None) or {}).get(profile) is not True:
        return False
    for entry in (getattr(app, "_live_ctx", None) or {}).get("profiles") or ():
        if entry.get("profile") == profile:
            account = entry["account"]
            key = (str(entry["terminal"]), account.account_id, str(account.server).casefold())
            read = getattr(monitor, "_read_at", {}).get(key)
            return read is not None and 0 <= time.monotonic() - read <= within
    return False


def holding(app, profile, rows) -> bool | None:
    """True 持倉中, False 沒有持倉, None 未確認 (no platform open / not read)."""
    from .close_inventory import likely_open
    if profile in likely_open(app):
        return True
    now = time.time()
    opened, closed = open_since(rows, profile) or 0.0, last_closed(rows, profile) or 0.0
    try:
        answer, at = _inventory(app, profile)
    except Exception:
        answer, at = None, 0.0
    if now - at <= KNOWN_SECONDS:
        # What happened after that read (a close, an entry) outranks it.
        if answer is True and at > closed:
            return True
        if answer is False and at > max(opened, closed):
            return False
    try:
        none_at = _monitor_says_none(app, profile)
    except Exception:
        none_at = 0.0
    if none_at > opened and now - none_at <= KNOWN_SECONDS:
        try:
            return None if _other_side_unsure(app, profile, rows) else False
        except Exception:
            return None
    return True if opened else None


def elapsed(seconds) -> str:
    """「6 分 12 秒」 - how long ago, counted up."""
    s = max(0, int(seconds))
    if s < 60:
        return f"{s} 秒"
    if s < 3600:
        return f"{s // 60} 分 {s % 60:02d} 秒"    # 2 digits: the line keeps its width
    if s < 86400:
        return f"{s // 3600} 小時 {s % 3600 // 60} 分"
    return f"{s // 86400} 天 {s % 86400 // 3600} 小時"


def _clock(at, now) -> str:
    moment, today = datetime.fromtimestamp(at, TAIPEI), datetime.fromtimestamp(now, TAIPEI)
    return moment.strftime("%H:%M:%S" if moment.date() == today.date() else "%m/%d %H:%M")


def status(app, profile=None, now=None) -> dict:
    """{"held", "word", "color", "ago", "clock", "entry_at", "entry_ago", "entered"};
    ago / clock "" = no close on record; entry_*: while 持倉中, its 進場
    (None / "" = not on record)."""
    now = time.time() if now is None else now
    profile = profile or app.profiles.active_name
    store = getattr(app, "close_history", None)
    rows = store.rows() if store is not None else []
    held, closed = holding(app, profile, rows), last_closed(rows, profile)
    since = open_since(rows, profile) if held else None
    return {"held": held, "word": WORDS[held], "color": HELD_COLOR if held else IDLE_COLOR, "at": closed,
            "ago": elapsed(now - closed) if closed else "", "clock": _clock(closed, now) if closed else "",
            "entry_at": since, "entry_ago": elapsed(now - since) if since else "",
            "entered": _clock(since, now) if since else ""}


DOT = "<span style='color:{color}'>●</span> <span style='color:#e9e7ef'>{word}</span>"


def _since(label, value) -> str:
    return (f"<span style='color:#b8b0c3'>{label}</span> "
            f"<span style='color:#ffffff;font-weight:600'>{value}</span>")


def phone(value) -> dict | None:
    """For the phone: it counts the time itself."""
    if not value:
        return None
    return {"word": value["word"], "color": value["color"], "held": value["held"] is True,
            "at": round(value["at"]) if value["at"] else None, "clock": value.get("clock") or "",
            "entry_at": round(value["entry_at"]) if value.get("entry_at") else None,
            "entered": value.get("entered") or ""}


def main_html(value) -> str:
    """Main screen, beside 交易資訊."""
    left = DOT.format(**value)
    if value["held"]:
        # 持倉中: how long since it was entered (same look as 距上次平倉).
        if not value.get("entry_ago"):
            return left
        return (left + "<span style='color:#3a3545'>　│　</span>" + _since("本筆已進場", value["entry_ago"])
                + f" <span style='color:#8d879b'>（{value['entered']}）</span>")
    if not value["ago"]:
        return left + "<span style='color:#8d879b'>　│　沒有平倉紀錄</span>"
    return (left + "<span style='color:#3a3545'>　│　</span>" + _since("距上次平倉", value["ago"])
            + f" <span style='color:#8d879b'>（{value['clock']}）</span>")


def side_choices(value) -> list:
    """[(plain text for measuring, html)], longest first: the side panel shows
    the first one that fits beside 「已核對 …」."""
    dot, word = DOT.format(**value), "● " + value["word"]
    # 持倉中 counts from this trade's entry (「本筆已進場」), 沒有持倉 from the last close.
    ago, labels = ((value.get("entry_ago"), ("本筆已進場", "已進場", "進場")) if value["held"]
                   else (value["ago"], ("距上次平倉", "上次平倉", "平倉")))
    if not ago:
        return [(word, dot)]
    out = []
    if value["held"] and value.get("entered"):
        # 進場 time in brackets as on the main screen, when there is room.
        clock = value["entered"]
        out = [(f"{word}  {label} {ago}（{clock}）",
                f"{dot}&nbsp; {_since(label, ago)} <span style='color:#8d879b'>（{clock}）</span>")
               for label in labels]
    out += [(f"{word}  {label} {ago}", f"{dot}&nbsp; {_since(label, ago)}")
            for label in labels]
    short = ago.rpartition(" ")[0].rpartition(" ")[0]       # 「6 分 12 秒」 -> 「6 分」
    if short:
        out += [(f"{word}  {label} {short}", f"{dot}&nbsp; {_since(label, short)}")
                for label in labels[1:]]
    return out + [(word, dot)]
