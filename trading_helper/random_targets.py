"""隨機 TP/SL 點數: the sheet's 場內 TP/SL points get one random change per
trade so the positions do not all look the same. The sheet is never written.

- 止盈 moves between −down% and +up%; 止損 only shrinks (−down% .. 0).
- 場外 keeps the sheet's gap to 場內: 場外止損 − 場內止盈 and
  場內止損 − 場外止盈 stay as in the sheet (e.g. 0.3 each).
- One draw per trade: it is redrawn only after a close, when the sheet's TP/SL
  points change (自動調 SL, a hand edit), or when the option is turned on again.
  Fill, sync, recovery all use the same numbers.
- 最後一單 (limit_sides): the side whose sheet value takes the 場內 balance to
  最大虧損 (運算區 F7) or 帳號獲利目標 (運算區 B9) keeps the sheet's value;
  the other side is still drawn. Daily lines do not count.

Per 方案 in ui["random_tpsl"]:
  enabled, confirmed, tp_up, tp_down, sl_down (percent strings),
  lines = {sheet, floor, goal} of the last good read,
  draw = {basis: [4 sheet points], tp: factor, sl: factor, at: epoch seconds}.
"""
from __future__ import annotations

from dataclasses import replace
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
import random
import time

from .models import without_commas

KEY = "random_tpsl"
FIELDS = ("tp_up", "tp_down", "sl_down")
# Shown faintly until the 方案 confirms its own range (final defaults: later).
SUGGESTED = {"tp_up": "15", "tp_down": "15", "sl_down": "13"}
MAX_PERCENT = Decimal("50")
GOLD_CONTRACT = Decimal("100")   # 1 lot of gold = 100 oz


def config(ui: dict) -> dict:
    value = ui.get(KEY)
    return value if isinstance(value, dict) else {}


def percent(text) -> Decimal | None:
    """A range percentage 0..50, or None."""
    try:
        value = Decimal(str(text).replace("%", "").strip())
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite() or value < 0 or value > MAX_PERCENT:
        return None
    return value


def ranges(cfg: dict) -> dict[str, Decimal] | None:
    """The confirmed range of this 方案, or None while it is not confirmed."""
    if cfg.get("confirmed") is not True:
        return None
    values = {name: percent(cfg.get(name, "")) for name in FIELDS}
    return None if any(v is None for v in values.values()) else values


def basis(item) -> list[str]:
    return [str(item.internal.tp_points), str(item.internal.sl_points),
            str(item.external.tp_points), str(item.external.sl_points)]


def draw_factors(found: dict[str, Decimal], rng=random) -> dict[str, str]:
    def pick(low: Decimal, high: Decimal) -> str:
        return str(Decimal(str(rng.uniform(float(low), float(high)))).quantize(Decimal("0.000001")))
    hundred = Decimal(100)
    return {"tp": pick(1 - found["tp_down"] / hundred, 1 + found["tp_up"] / hundred),
            "sl": pick(1 - found["sl_down"] / hundred, Decimal(1))}


def needs_new_draw(draw, item, last_close_at: float | None) -> bool:
    if not isinstance(draw, dict) or draw.get("basis") != basis(item):
        return True
    try:
        made = float(draw.get("at", 0))
    except (TypeError, ValueError):
        return True
    return bool(last_close_at and last_close_at > made)


def new_draw(item, found, rng=random, now=None) -> dict:
    """Never the sheet's own TP or SL (after rounding to the price step),
    unless the range leaves no other value (e.g. 止損 0%)."""
    factors = draw_factors(found, rng)
    for _ in range(50):
        used = apply(item, factors)
        if (used.internal.tp_points != item.internal.tp_points
                and used.internal.sl_points != item.internal.sl_points):
            break
        retry = draw_factors(found, rng)
        same_tp = used.internal.tp_points == item.internal.tp_points
        same_sl = used.internal.sl_points == item.internal.sl_points
        factors = {"tp": retry["tp"] if same_tp else factors["tp"],
                   "sl": retry["sl"] if same_sl else factors["sl"]}
    return {"basis": basis(item), **factors, "at": time.time() if now is None else now}


def limit_lines(values) -> tuple[Decimal | None, Decimal | None]:
    """(最大虧損餘額 運算區 F7, 帳號目標餘額 運算區 B9) - both balances -
    from the ruler's sheet read; None where missing."""
    calc = values.get("運算區") if isinstance(values, dict) else None
    if not isinstance(calc, dict):
        return None, None
    floor, goal = _line_number(calc.get("F7", "")), _line_number(calc.get("B9", ""))
    return (floor if floor is not None and floor >= 0 else None,
            goal if goal is not None and goal > 0 else None)


def limit_lines_read(values) -> bool:
    """Were both cells really read? 最大虧損 must be a number. An empty
    帳號獲利目標 is an answer (none, e.g. 真金); a formula error, "Loading..."
    or a missing cell is not."""
    calc = values.get("運算區") if isinstance(values, dict) else None
    if not isinstance(calc, dict) or "F7" not in calc or "B9" not in calc:
        return False
    return (_line_number(calc["F7"]) is not None
            and (not str(calc["B9"]).strip() or _line_number(calc["B9"]) is not None))


def _line_number(text) -> Decimal | None:
    try:
        value = Decimal(without_commas(text).replace("$", "").strip())
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() else None


def lines_to_keep(sheet_url, floor, goal) -> dict:
    return {"sheet": str(sheet_url or ""), "floor": "" if floor is None else str(floor),
            "goal": "" if goal is None else str(goal)}


def kept_lines(cfg: dict, sheet_url) -> tuple[Decimal | None, Decimal | None]:
    """The lines of the last good read of this same sheet (a restart)."""
    saved = cfg.get("lines")
    if not isinstance(saved, dict) or saved.get("sheet") != str(sheet_url or ""):
        return None, None
    return limit_lines({"運算區": {"F7": saved.get("floor", ""), "B9": saved.get("goal", "")}})


def limit_sides(item, floor, goal) -> frozenset:
    """最後一單: "sl" when the sheet's 場內止損 takes the balance to 最大虧損
    (floor), "tp" when its 場內止盈 takes it to 帳號獲利目標 (goal). That side
    is not drawn: 隨機 would stop just short of the line. Money from the
    sheet's own lots; one price step of slack for the sheet's rounding."""
    from .products import sheet_usd_per_point
    try:
        balance = item.internal_balance
        size = sheet_usd_per_point(item, "internal") or contract_size(item.symbol)
        if balance is None or size is None:
            return frozenset()
        inside = item.internal
        slack = Decimal(1).scaleb(-int(item.price_digits)) * abs(inside.lot) * size + Decimal("0.01")
        sides = set()
        if floor is not None and balance - abs(inside.sl_points) * abs(inside.lot) * size <= floor + slack:
            sides.add("sl")
        if goal is not None and balance + abs(inside.tp_points) * abs(inside.lot) * size >= goal - slack:
            sides.add("tp")
        return frozenset(sides)
    except (AttributeError, InvalidOperation, TypeError, ValueError):
        return frozenset()


def apply(item, draw: dict, keep=frozenset()):
    """The instruction with the drawn 場內 TP/SL and 場外 following by the
    same gap. Unchanged when the result would not be a valid trade. A side
    in `keep` ("tp" / "sl", see limit_sides) stays the sheet's value."""
    step = Decimal(1).scaleb(-int(item.price_digits))
    try:
        tp_factor, sl_factor = Decimal(str(draw["tp"])), Decimal(str(draw["sl"]))
    except (KeyError, InvalidOperation, ValueError):
        return item
    tp_factor = Decimal(1) if "tp" in keep else tp_factor
    sl_factor = Decimal(1) if "sl" in keep else sl_factor
    inside, outside = item.internal, item.external
    tp = (inside.tp_points * tp_factor).quantize(step, ROUND_HALF_UP)
    sl = (inside.sl_points * sl_factor).quantize(step, ROUND_HALF_UP)
    tp_change = tp - inside.tp_points
    sl_change = abs(sl) - abs(inside.sl_points)
    outside_sl = abs(outside.sl_points) + tp_change
    outside_tp = outside.tp_points + sl_change
    if tp <= 0 or sl == 0 or outside_sl <= 0 or outside_tp <= 0:
        return item
    outside_sl = outside_sl if outside.sl_points >= 0 else -outside_sl
    return replace(item,
                   internal=replace(inside, tp_points=tp, sl_points=sl),
                   external=replace(outside, tp_points=outside_tp, sl_points=outside_sl))


def example(raw, values: dict[str, Decimal], key: str) -> str:
    """「目前 65 點（$2,990）→ 58.5～71.5 點（$2,691～$3,289）」 for "tp" or "sl"."""
    side, symbol, hundred = raw.internal, raw.symbol, Decimal(100)
    points = abs(side.tp_points if key == "tp" else side.sl_points)
    low = points * (1 - values["tp_down" if key == "tp" else "sl_down"] / hundred)
    high = points * (1 + values["tp_up"] / hundred) if key == "tp" else points

    def number(value: Decimal) -> str:
        return f"{value.quantize(Decimal('0.01')).normalize():f}"
    from .products import usd_per_point
    size = usd_per_point(raw, "internal")
    now_money, low_money, high_money = (money(v, side.lot, symbol, size) for v in (points, low, high))
    return (f"目前 {number(points)} 點" + (f"（{now_money}）" if now_money else "")
            + f" → {number(low)}～{number(high)} 點" + (f"（{low_money}～{high_money}）" if low_money else ""))


def contract_size(symbol: str) -> Decimal | None:
    """Dollars per 1.00 price move per lot, when known (gold, NAS100, US30).
    GER40 / JPN225 are not in dollars: None here; the sheet's converted
    value (products.usd_per_point) is used where an instruction is known."""
    name = str(symbol).strip().upper()
    if name == "GOLD" or name.startswith("XAU"):
        return GOLD_CONTRACT
    from .products import index_product
    index = index_product(name)
    return index.contract if index is not None and index.currency == "USD" else None


def money(points, lot, symbol, size=None) -> str:
    size = size if size is not None else contract_size(symbol)
    if size is None:
        return ""
    try:
        value = abs(Decimal(str(points))) * Decimal(str(lot)) * size
    except (InvalidOperation, ValueError):
        return ""
    return f"${value:,.0f}"
