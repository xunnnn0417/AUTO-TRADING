"""本筆盈虧 of a closed result, per side (場內 / 場外). Display only.

Sources, best first:
- MT5 side: its own closed deals, read through the read-only link
  (profit + commission + swap + fee of every deal of that position).
- 場內 after the balance is read back: new balance - balance before.
- Otherwise (cTrader 場外, 其他裝置): the sheet's TP / SL amount, shown with
  「約」 because fees and slippage are not in it.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

APPROX = "約 "
ROLES = ("internal", "external")


def to_decimal(value):
    """"$98,760.00" / "-1240" / 1262.5 -> Decimal; None when unknown."""
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip().replace(",", "").replace("$", "").replace(" ", "")
    if text.startswith(APPROX.strip()):
        text = text[len(APPROX.strip()):]
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def signed_money(value) -> str:
    number = to_decimal(value)
    if number is None:
        return ""
    number = number.quantize(Decimal("0.01"))
    sign = "+" if number > 0 else "-" if number < 0 else ""
    return f"{sign}${abs(number):,.2f}"


def amount_text(value, *, approx=False) -> str:
    text = signed_money(value)
    return (APPROX + text) if text and approx else text


def is_approx(text) -> bool:
    return str(text or "").startswith(APPROX)


def balance_change(before, after):
    """New balance - balance before; None when either is unknown or they are
    the same (the platform may not have updated yet)."""
    old, new = to_decimal(before), to_decimal(after)
    if old is None or new is None or old == new:
        return None
    return new - old


def pnl_check(deals, contract=None):
    """One closed MT5 position, for 「盈虧對不對」: points moved x lots x the
    money per point LAB counts with, against what MT5 actually paid (price
    profit only; fees and swap are not part of the per-point money).
    None when the opening or closing deal is missing."""
    opens = [d for d in deals or () if int(getattr(d, "entry", -1)) == 0]
    closes = [d for d in deals or () if int(getattr(d, "entry", -1)) in (1, 3)]
    if not opens or not closes:
        return None
    first = opens[0]
    volume = sum(Decimal(str(d.volume)) for d in closes)
    if volume <= 0:
        return None
    close_price = sum(Decimal(str(d.price)) * Decimal(str(d.volume)) for d in closes) / volume
    sign = 1 if int(getattr(first, "type", 0)) == 0 else -1      # DEAL_TYPE_BUY = 0
    points = (close_price - Decimal(str(first.price))) * sign
    actual = sum(Decimal(str(d.profit)) for d in closes)
    record = {"symbol": str(first.symbol), "direction": "BUY" if sign > 0 else "SELL",
              "lots": str(volume), "open": str(first.price), "close": str(close_price.normalize()),
              "points": str(points.normalize()), "profit": str(actual)}
    if points:
        record["per_point_lot"] = str((actual / (points * volume)).quantize(Decimal("0.000001")))
    lab = to_decimal(contract)
    if lab and lab > 0:
        expected = points * volume * lab
        record["lab_per_point_lot"] = str(lab)
        record["expected"] = str(expected.quantize(Decimal("0.01")))
        # 2 %: a non-dollar index (GER40 / JPN225) is converted at the rate of
        # the moment; small moves also round to a cent.
        record["ok"] = abs(actual - expected) <= max(Decimal("0.05"), abs(expected) * Decimal("0.02"))
    return record


def note_pnl_check(record) -> None:
    """Kept in the app's diagnostics (pnl-check.jsonl); tests stub it."""
    try:
        import json
        import time
        from .config import APP_DIR
        with open(APP_DIR / "diagnostics" / "pnl-check.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps(dict(time=time.strftime("%Y-%m-%d %H:%M:%S"), **record),
                                    ensure_ascii=False) + chr(10))
    except Exception:
        pass


def mt5_realized(deals):
    """Sum of every deal of one position; None without a closing deal."""
    deals = list(deals or ())
    if (not any(int(getattr(d, "entry", -1)) in (1, 3) for d in deals)
            or not any(hasattr(d, "profit") for d in deals)):
        return None
    total = 0.0
    for deal in deals:
        for name in ("profit", "commission", "swap", "fee"):
            try:
                total += float(getattr(deal, name, 0) or 0)
            except (TypeError, ValueError):
                pass
    return round(total, 2)


def apply_event(card, pnl) -> None:
    """{"internal": (value, approx), ...} from a close event -> the card.
    An exact amount already on the card is never replaced by an estimate."""
    for role, item in (pnl or {}).items():
        if role not in ROLES or not item:
            continue
        value, approx = item
        text = amount_text(value, approx=approx)
        key = "pnl_" + role
        if text and (not card.get(key) or is_approx(card[key]) or not approx):
            card[key] = text


def notice_line(card) -> str:
    """「本筆盈虧：場內 -$1,240.00｜場外 約 +$1,260.00」, "" when nothing is known."""
    if not card or not (card.get("pnl_internal") or card.get("pnl_external")):
        return ""
    return (f"本筆盈虧：場內 {card.get('pnl_internal') or '—'}"
            f"｜場外 {card.get('pnl_external') or '—'}")
