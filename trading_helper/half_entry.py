"""交易紀錄 of a two-side entry that stopped with one side filled (使用者
2026-12-22). One row from the first fill on: completed when the other side is
added, closed when the filled one is closed - with LAB's buttons, or by hand on
the platform (then the background position list tells, no extra reads).

Records and the balance update after a close only; never an order.
"""
from __future__ import annotations

import hashlib
import time

from PySide6.QtCore import QTimer

SIDES = {"internal": "場內", "external": "場外"}
LOOK_AGAIN_MS, LOOK_APART = 15000, 10.0     # two empty looks: not a platform that is reconnecting
MT5_LOOK_APART = 45.0                       # MT5 says it itself (closed_in_mt5); without a word: longer
TOLD_AGAIN_MS, TOLD_TIMES = 10000, 6        # how long its word waits for both sides to be read empty


def trade_entry(profile, item, spread, targets, balance, tickets=None, half=False, at=None) -> dict:
    """What _record_trade_entry needs of a two-side entry. ``half``: it
    stopped with one side; the other one's direction stays empty (the closing
    code trusts this row's directions)."""
    tickets = {role: str(ticket) for role, ticket in (tickets or {}).items() if role in SIDES and ticket}
    missing = [role for role in SIDES if role not in tickets]
    entry = dict(profile=profile, internal_dir=item.internal_direction, external_dir=item.external_direction,
                 spread=spread, internal_targets=targets, balance_before=balance, tickets=tickets)
    if half and len(missing) == 1:
        entry.update({"half": missing[0], missing[0] + "_dir": "", "spread": ""})
        if isinstance(at, (int, float)):
            entry["at"] = at            # when the first order was sent
    return entry


def account(config, role) -> str:
    """Which account the 方案 is bound to on this side ("" = none set)."""
    platform = (config.get("ui") or {}).get(role + "_platform")
    number = ((config.get("platforms") or {}).get(platform) or {}).get("account_number") or {}
    number = str(number.get(role) or "").strip()
    return hashlib.sha256(f"{platform}|{number}".encode()).hexdigest()[:12] if number else ""


def for_record(app, entry) -> dict:
    """What the row keeps of a half entry: the empty side, the filled one's
    ticket and account, the time of the first order."""
    (role, ticket), = entry["tickets"].items()
    try:
        bound = account(app._profile_config(entry["profile"]), role)
    except Exception:
        bound = ""
    return dict(half=entry["half"], ticket=ticket, account=bound, at=entry.get("at"))


def _open_row(app, profile, ticket=None):
    """This 方案's 持倉中 row that began with one side (None: there is none);
    with ``ticket``: only if it began with that one."""
    history = getattr(app, "close_history", None)
    if history is None or not profile:
        return None
    row = history.row(history.open_entry(profile))
    if not row or not row.get("entry_ticket") or (ticket is not None and str(row["entry_ticket"]) != str(ticket)):
        return None
    return row


def open_half(app, profile, ticket=None):
    """The same, while the other side is still missing."""
    row = _open_row(app, profile, ticket)
    return row if row and row.get("half") else None


def _filled(row) -> str:
    return "external" if row["half"] == "internal" else "internal"


def _save(app, row, **values) -> None:
    try:
        app.close_history.upsert(dict(values, close_id=row["id"]))
        view = getattr(app, "close_history_view", None)
        if view is not None and view.isVisible():
            view.refresh()
    except (ValueError, OSError) as exc:
        app.log(f"交易紀錄沒有寫入：{exc}")


def joined(app, entry) -> bool:
    """Fills LAB reports that belong to the half row (補進, or the same half
    again): no second row."""
    row = _open_row(app, entry.get("profile"))
    tickets = [str(ticket) for ticket in (entry.get("tickets") or {}).values()]
    if row is None or str(row["entry_ticket"]) not in tickets:
        return False
    if not entry.get("half"):
        _save(app, row, half="", internal_dir=entry.get("internal_dir"), external_dir=entry.get("external_dir"),
              entry_spread=entry.get("spread") or "",
              tickets=dict(row.get("tickets") or {}, **(entry.get("tickets") or {})))
    return True


def seen_by_list(app, name, config, result) -> None:
    """The background position list was read for this 方案 (GUI thread)."""
    row = open_half(app, name)
    looks = app.__dict__.setdefault("_half_entry_empty", {})
    platforms = {role: (config.get("ui") or {}).get(role + "_platform") for role in SIDES}
    if (row is None or name not in (result.get("read") or ()) or name in (result.get("unknown") or ())
            or any(platform not in ("cTrader", "MT5") for platform in platforms.values())
            or (row.get("entry_account") or "") != (account(config, _filled(row)) or row.get("entry_account") or "")):
        looks.pop(name, None)
        return
    held = next((r for r in result.get("rows") or () if r.get("name") == name), None)
    if held is not None:
        looks.pop(name, None)
        ways = next((side["directions"] for side in held["sides"] if side["role"] == row["half"]), [])
        if len(ways) == 1:
            _save(app, row, **{"half": "", row["half"] + "_dir": ways[0]})
        return
    role = _filled(row)
    told = app.__dict__.get("_half_entry_told", {}).get(row["id"])
    if told == "left":
        return                          # its balance was read without this row
    apart = MT5_LOOK_APART if platforms[role] == "MT5" and not told else LOOK_APART
    seen, since = looks.get(name) or ("", 0.0)
    if seen != row["id"] or time.monotonic() - since < apart:
        if seen != row["id"]:
            looks[name] = (row["id"], time.monotonic())     # one empty look is not enough
        inventory = getattr(app, "_close_inventory", None)
        if inventory is not None and apart == LOOK_APART:
            QTimer.singleShot(LOOK_AGAIN_MS, app, lambda: inventory.tick(force=True))
        return
    looks.pop(name)
    closed(app, dict(profile=name, role=role, platforms=platforms, ticket=row.get("entry_ticket")), by_lab=False)


def balance_follows(app, info) -> bool:
    """Before closed() below: will the balance be read, so that its notice
    tells the phone about this close? Not without its row or for 方案「測試」."""
    from .gui import is_test_profile
    return not is_test_profile(info["profile"]) and _open_row(
        app, info["profile"], str(info.get("ticket") or "")) is not None


def closed(app, info, by_lab=True) -> None:
    """The one filled side is closed and BOTH sides were read empty: the row
    ends and the balance is read, the same way as after 兩邊平倉."""
    name, role, ticket = info["profile"], info["role"], str(info.get("ticket") or "")
    if _open_row(app, name, ticket) is None:
        return                          # already ended, or another trade
    if by_lab:                          # MT5's word of LAB's own close is no second one
        # Another 方案 closed a moment ago keeps its own.
        now = time.monotonic()
        recent = now - getattr(app, "_close_both_at", -1e9) < 120
        profiles = getattr(app, "_close_both_result_profiles", None) if recent else []
        tickets = getattr(app, "_close_both_closed_tickets", None) if recent else ()
        if profiles:
            # A 方案 entered again since its own close is not carried along.
            entered, before = app.__dict__.get("_entered_at", {}), getattr(app, "_close_both_at", -1e9)
            profiles = [one for one in profiles if one == name or not entered.get(one, -1e9) > before]
        app._close_both_at = now
        app._close_both_result_profiles = None if profiles is None else [*dict.fromkeys([*profiles, name])]
        app._close_both_closed_tickets = None if tickets is None else {*tickets, (name, ticket)}
    waiting = getattr(app, "_close_both_balance_profiles", None) or []
    app._close_both_balance_profiles = [*dict.fromkeys([*waiting, name])]
    app._close_both_target_roles = {
        **{key: r for key, r in (getattr(app, "_close_both_target_roles", None) or {}).items() if key[0] != name},
        (name, ticket): role}
    app._register_manual_closes("\n".join(
        f"{name}｜{SIDES[side]} {info['platforms'][side]}：{'已平倉' if side == role else '無持倉'}"
        for side in SIDES), reason="手動平倉" if by_lab else "")
    app._close_both_balance_tries = 20
    if not waiting:                     # else its read is on the way and takes both
        QTimer.singleShot(0, app, app._balance_after_close_both)


def own_side_only(app, info):
    """MT5's close event speaks of 場外 and estimates the other side's money:
    for a half entry only the side that was filled counts."""
    info = info or {}
    name, ticket, history = info.get("profile"), str(info.get("ticket") or "-"), getattr(app, "close_history", None)
    row = next((r for r in (history.rows() if history is not None else ()) if r.get("half")
                and r.get("profile") == name and str(r.get("entry_ticket") or "") == ticket), None)
    if row is None:
        return info
    role = _filled(row)
    out = dict(info, side=role)
    if role == "internal" and info.get("side", "external") != "internal" and info.get("outcome") in ("tp", "sl"):
        out["outcome"] = "sl" if info["outcome"] == "tp" else "tp"
    if info.get("pnl"):
        out["pnl"] = {side: value for side, value in info["pnl"].items() if side == role}
    return out


def closed_in_mt5(app, name, info) -> bool:
    """MT5 tells the filled side was closed, not by a TP / SL (by hand). The
    row ends when the list has read BOTH sides empty; if that does not come,
    the event goes on as for any other trade (the row stays, 待確認)."""
    row = open_half(app, name, info.get("ticket") or "")
    told = app.__dict__.setdefault("_half_entry_told", {})
    if row is None or told.get(row["id"]) == "left":
        return False
    if row["id"] not in told:
        told[row["id"]] = "told"
        _await_empty(app, name, info, row["id"], TOLD_TIMES)
    return True


def _await_empty(app, name, info, identifier, times) -> None:
    row = app.close_history.row(identifier)
    if not row or row.get("state") != "open":
        return                          # ended by the list or by LAB's own close
    if not row.get("half") or not times:
        app._half_entry_told[identifier] = "left"
        app._live_pnl_closed(dict(info, by_hand=""))      # the row stays (see closed_in_mt5)
        return
    free = app.can_update()             # LAB may be closing it itself: its result comes first
    inventory = getattr(app, "_close_inventory", None)
    if free and inventory is not None:  # nothing happens while a round is still being read
        inventory.tick(force=True)
    QTimer.singleShot(TOLD_AGAIN_MS, app,
                      lambda: _await_empty(app, name, info, identifier, times - 1 if free else times))
