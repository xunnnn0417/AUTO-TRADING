"""Read-only account milestone computations and a compact PySide6 ruler.

Never sends orders or writes sheet values. All firm-specific limits and
contract value assumptions must be configured explicitly per profile.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
from typing import Mapping

from . import crash_log, motion
from .models import without_commas
from PySide6.QtCore import Qt, QPointF, QRectF, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from .number_style import big_number_width, draw_big_number, number_font

TEXT, SUB, MUTED = "#f5f5fa", "#c9c4d4", "#8d879b"
GAIN, LOSS = "#55e597", "#ff6b74"
# Scale from now to the loss limit / to the profit goal (the earlier design).
LOSS_ROOM, WIN_ROOM = "#9279e7", "#cbc9d1"
# Milestone dots, one step dimmer than pure white.
NODE_TICK, NODE_EDGE, NODE_FILL = "#a9a3b4", "#c9c3d3", "#bdb7c7"


FIELDS = (
    ("initial_balance", "帳號初始餘額"),
    ("maximum_loss", "最大虧損"),
    ("daily_max_loss", "每日最大虧損"),
    ("daily_profit_goal", "今天獲利目標"),
    ("account_profit_goal", "帳號獲利目標"),
    ("cash_per_price_unit", "每手價差 1 的損益金額"),
)


def decimal_value(value: object) -> Decimal | None:
    try:
        out = Decimal(without_commas(value).strip())
        return out if out.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def money(value: Decimal) -> str:
    return f"{value:,.2f}"


SIZE_NOTE_MARK = "對不上試算表的場內倉位"


def account_size_note(size: object, balance: object, *, kind: str = "", pnl: object = None) -> str:
    """What to change when the sheet is set to another account size than the
    balance it holds ("" = they fit, or one of them is not known).

    A new 100,000 account on a new sheet still set to 50,000 reads 「已達到獲利
    目標」 there, a smaller account 「今日已達到每日最大虧損」: neither is about
    today (使用者 2026-12-30). Only when they are far apart: an account is
    closed at about 12% down and passes at about 12% up.
    kind ("profit" / "loss") = what the sheet says about today, pnl = today's
    每日獲利/虧損: a verdict that today's own result can explain stays."""
    size, balance, pnl = decimal_value(size), decimal_value(balance), decimal_value(pnl)
    if size is None or balance is None or size <= 0 or balance <= 0:
        return ""
    if size * Decimal("0.7") <= balance <= size * Decimal("1.4"):
        return ""
    if kind == "loss" and pnl is not None and pnl <= -balance * Decimal("0.02"):
        return ""           # a real loss today is never explained away
    if kind == "profit" and pnl is not None and pnl >= balance * Decimal("0.05"):
        return ""
    return (f"場內餘額 {money(balance)} {SIZE_NOTE_MARK} {size:,.0f}，不是今天達標或虧滿。"
            "餘額沒有打錯的話，請在電腦按「管理 → 帳號規模」，改成這個帳號的大小")


def is_size_note(reason: object) -> bool:
    return SIZE_NOTE_MARK in str(reason or "")


# What the sheet says about today, told apart when it is about the whole
# account (added to its words where they are read).
ACCOUNT_GOAL_MARK, ACCOUNT_LOST_MARK = "（帳號目標已達成）", "（已到帳號最大虧損）"


def account_end_mark(kind: str, balance: object, floor: object, goal: object) -> str:
    """kind ("profit" / "loss") = the sheet's own verdict. F7 / B9 of 運算區
    are balances: at or past them it is the account, not only today."""
    balance, floor, goal = decimal_value(balance), decimal_value(floor), decimal_value(goal)
    if balance is None or floor is None or goal is None or not 0 <= floor < goal:
        return ""
    if kind == "profit" and balance >= goal:
        return ACCOUNT_GOAL_MARK
    return ACCOUNT_LOST_MARK if kind == "loss" and balance <= floor else ""


# A limit is reached: (its name on the scale, good or bad, the words).
ENDS = {
    "today_goal": ("今天獲利目標", True, "今日目標達成"),
    "daily_loss": ("每日最大虧損", False, "已到每日最大虧損"),
    "account_goal": ("帳號獲利目標", True, "帳號目標達成"),
    "max_loss": ("最大虧損", False, "已到最大虧損"),
    "waiting": ("帳號獲利目標", True, "等待出金"),
    "reset": ("", True, "等待帳號重設"),         # (the goal of the next stage is another one)
}
TODAY_ENDS = ("today_goal", "daily_loss")


def approximate_orders(distance: Decimal, single: Decimal, *, win: bool) -> str:
    """Display-only hint, NOT number of trades needed to breach a limit."""
    if distance <= 0:
        return "已達目標" if win else "已觸及限制"
    if single <= 0:
        return "無法估算"
    ratio = distance / single
    base = int(ratio.to_integral_value(rounding=ROUND_FLOOR))
    part = ratio - Decimal(base)
    if win:
        count = base if part <= Decimal("0.3") else base + 1
        if count == 0:
            count = 1
    else:
        count = base
        # The user explicitly wants 0.4 remaining SLs displayed near 0.
        if count == 0 and part < Decimal("0.4"):
            return "不足 1 單"
    return f"接近 {count} 單"


@dataclass(frozen=True)
class RulerState:
    markers: tuple[tuple[str, Decimal], ...]
    balance: Decimal
    win_hint: str
    loss_hint: str
    win_crossing: int
    loss_crossing: int
    tp_cash: Decimal
    sl_cash: Decimal
    # 今日盈虧 (shown under the big balance); None = unknown.
    daily_pnl: Decimal | None = None
    # Which limit is reached (see ENDS; "" = none), the small line with it
    # and the words on its button ("" = no button).
    end: str = ""
    sub: str = ""
    key: str = ""


def prioritized_markers(
    *,
    initial: Decimal,
    maximum_floor: Decimal,
    daily_floor: Decimal,
    balance: Decimal,
    today_goal: Decimal,
    account_goal: Decimal,
) -> tuple[tuple[str, Decimal], ...]:
    """Preserve all six named values, even when two share a plotted tick.

    The UI co-locates grouped thresholds; calculation separately uses the
    stricter effective boundary, without hiding the other source value.
    """
    return (
        ("最大虧損", maximum_floor),
        ("每日最大虧損", daily_floor),
        ("當前餘額", balance),
        ("帳號初始餘額", initial),
        ("今天獲利目標", today_goal),
        ("帳號獲利目標", account_goal),
    )


def display_groups(
    markers: tuple[tuple[str, Decimal], ...],
) -> list[tuple[Decimal, tuple[tuple[str, Decimal], ...]]]:
    """One physical tick per applicable boundary; keep every source label."""
    values = dict(markers)
    coords = dict(values)
    if values["每日最大虧損"] <= values["最大虧損"]:
        coords["每日最大虧損"] = values["最大虧損"]
    if values["今天獲利目標"] >= values["帳號獲利目標"]:
        coords["今天獲利目標"] = values["帳號獲利目標"]
    groups: dict[Decimal, list[tuple[str, Decimal]]] = {}
    for name, value in markers:
        groups.setdefault(coords[name], []).append((name, value))
    return [(anchor, tuple(nodes)) for anchor, nodes in sorted(groups.items())]


def calculate_ruler(
    settings: Mapping[str, object],
    *,
    balance: Decimal | None,
    daily_pnl: Decimal | None,
    lot: Decimal,
    tp_distance: Decimal,
    sl_distance: Decimal,
) -> tuple[RulerState | None, str]:
    vals = {k: decimal_value(settings.get(k, "")) for k, _ in FIELDS}
    missing = [label for k, label in FIELDS if vals[k] is None]
    if balance is None or daily_pnl is None:
        return None, "請先讀取場內餘額及每日盈虧"
    if missing:
        return None, "請設定考核門檻與每手價差換算：" + "、".join(missing)
    if any(v <= 0 for v in vals.values()) or balance < 0 or lot <= 0:
        return None, "進度尺設定須為正數，且須有有效的場內手數"
    initial = vals["initial_balance"]
    daily_start = balance - daily_pnl
    maximum_floor = initial - vals["maximum_loss"]
    daily_floor = daily_start - vals["daily_max_loss"]
    today_goal = daily_start + vals["daily_profit_goal"]
    account_goal = initial + vals["account_profit_goal"]
    tp_cash = abs(tp_distance) * lot * vals["cash_per_price_unit"]
    sl_cash = abs(sl_distance) * lot * vals["cash_per_price_unit"]
    if tp_cash <= 0 or sl_cash <= 0:
        return None, "本單場內 TP／SL 無法換算為有效金額"

    win_distance = min(today_goal, account_goal) - balance
    loss_distance = balance - max(daily_floor, maximum_floor)
    win_crossing = max(0, int((win_distance / tp_cash).to_integral_value(rounding=ROUND_CEILING)))
    loss_crossing = max(0, int((loss_distance / sl_cash).to_integral_value(rounding=ROUND_CEILING)))
    return RulerState(
        markers=prioritized_markers(
            initial=initial, maximum_floor=maximum_floor,
            daily_floor=daily_floor, balance=balance,
            today_goal=today_goal, account_goal=account_goal,
        ),
        balance=balance,
        win_hint=approximate_orders(win_distance, tp_cash, win=True),
        loss_hint=approximate_orders(loss_distance, sl_cash, win=False),
        win_crossing=win_crossing,
        loss_crossing=loss_crossing,
        tp_cash=tp_cash,
        sl_cash=sl_cash,
        daily_pnl=daily_pnl,
    ), ""


SHEET_RULER_REFERENCES = {
    "運算區": ("B2", "F7", "F6", "B9", "C20"),
    "主要計算區": ("E2", "F2"),
}
# Optional cells for the NORMAL single trade (the sheet shrinks E2/F2 to
# what is left near a limit, which would always read as "1 單"):
#   loss = 單次虧損上限金額 B15 − 每日止損少抓 E17 (or the random SL J8 when I2 = 是)
#   win  = 獲利目標 B8 ÷ 獲利一致性次數 E12 (when E12 > 1)
SHEET_NORMAL_TRADE_REFERENCES = {
    "運算區": ("B15", "E17", "B8", "E12", "B3", "B7", "B24", "E16", "B1", "B4"),
    "主要計算區": ("I2", "J8", "B6"),
}


def normal_trade_amounts(calc, main):
    """(normal SL cash, normal TP cash); None where the sheet has no value."""
    sl = tp = None
    if str(main.get("I2", "")).strip() == "是" and decimal_value(main.get("J8")) is not None:
        sl = abs(decimal_value(main.get("J8")))
    else:
        cap, short = decimal_value(calc.get("B15")), decimal_value(calc.get("E17"))
        if cap is not None and short is not None and cap > 0:
            sl = abs(-cap - short)
    # 最小交易日目標 on (B24 ≠ 0 and 主要計算區 B6 = 是): a day's target is
    # B24 × 初始餘額 + 獲利目標多抓; otherwise 獲利目標 ÷ 一致性次數.
    min_day, initial, extra = (percent_value(calc.get("B24")), decimal_value(calc.get("B2")),
                               decimal_value(calc.get("E16")))
    if (str(main.get("B6", "")).strip() == "是" and min_day and initial is not None
            and extra is not None and min_day > 0):
        return sl, min_day * initial + extra
    goal, times = decimal_value(calc.get("B8")), decimal_value(calc.get("E12"))
    if goal is not None and times is not None and goal > 0 and times > 1:
        tp = goal / times
    return sl, tp


def percent_value(value):
    """「0.50%」→ 0.005; a plain number is taken as already a fraction."""
    text = without_commas(value if value is not None else "").strip()
    if text.endswith("%"):
        number = decimal_value(text[:-1])
        return None if number is None else number / 100
    return decimal_value(text)


def calculate_ruler_from_sheet(
    source: Mapping[str, Mapping[str, object]],
    *,
    balance: Decimal | None,
    daily_pnl: Decimal | None,
    over: bool = False,
) -> tuple[RulerState | None, str]:
    """Read balance thresholds and single-trade P/L directly from sheet cells.

    F7 and B9 are absolute equity levels, never amounts subtracted/added to B2.
    F6 and C20 are amounts relative to the day's starting balance.
    over: the sheet says today (or the account) is over. Nothing is left to
    win or to lose then: C20 / F2 may be 0 or less and E2 0, or no number.
    """
    if balance is None or daily_pnl is None:
        return None, "請先讀取場內餘額及每日盈虧"
    if not balance.is_finite() or not daily_pnl.is_finite() or balance < 0:
        return None, "場內餘額或今日盈虧不是有效數字"
    calc = source.get("運算區", {})
    main = source.get("主要計算區", {})
    labels = {
        "B2": "初始餘額",
        "F7": "最大虧損餘額",
        "F6": "每日最大虧損金額",
        "B9": "帳號目標餘額",
        "C20": "今日獲利目標金額",
    }
    values = {cell: decimal_value(calc.get(cell)) for cell in labels}
    values["E2"] = decimal_value(main.get("E2"))
    values["F2"] = decimal_value(main.get("F2"))
    if over:
        values["E2"], values["F2"] = values["E2"] or Decimal(0), values["F2"] or Decimal(0)
    missing = [
        f"{'運算區' if cell in labels else '主要計算區'} {cell}"
        for cell, amount in values.items() if amount is None
    ]
    if missing:
        return None, "試算表資料不完整：" + "、".join(missing)
    initial, maximum_floor, daily_limit, target_balance, daily_target = (
        values["B2"], values["F7"], values["F6"], values["B9"], values["C20"]
    )
    raw_loss, raw_win = values["E2"], values["F2"]
    if (
        initial <= 0 or maximum_floor < 0 or daily_limit <= 0
        or target_balance <= 0
        or (not over and (daily_target <= 0 or raw_loss >= 0 or raw_win <= 0))
    ):
        return None, "考核門檻必須有效，且主要計算區 E2 應為負、F2 應為正"
    daily_start = balance - daily_pnl
    # C20 / F6 were computed by the sheet from ITS balance (B3) and P/L (B7).
    # A balance typed here before the sheet is re-read must not be mixed with
    # them, or today's target jumps up and then back: anchor to the sheet's day.
    # C20 is the take-profit amount from the CURRENT balance (it already
    # adds back today's loss), so today's target = balance + C20, not day start + C20.
    anchor = balance
    sheet_balance, sheet_pnl = decimal_value(calc.get("B3")), decimal_value(calc.get("B7"))
    if sheet_balance is not None and sheet_pnl is not None:
        daily_start = sheet_balance - sheet_pnl
        anchor = sheet_balance
    daily_floor = daily_start - daily_limit
    today_target = anchor + daily_target
    sl_cash, tp_cash = abs(raw_loss), raw_win
    win_remaining = min(today_target, target_balance) - balance
    loss_remaining = balance - max(daily_floor, maximum_floor)
    # Count with a NORMAL trade, not the one the sheet shrank to what is left.
    normal_sl, normal_tp = normal_trade_amounts(calc, main)
    sl_cash = max(sl_cash, normal_sl or 0)
    tp_cash = max(tp_cash, normal_tp or 0)
    win_crossing = max(0, int((win_remaining / tp_cash).to_integral_value(rounding=ROUND_CEILING))) if tp_cash > 0 else 0
    loss_crossing = max(0, int((loss_remaining / sl_cash).to_integral_value(rounding=ROUND_CEILING))) if sl_cash > 0 else 0
    return RulerState(
        markers=prioritized_markers(
            initial=initial, maximum_floor=maximum_floor,
            daily_floor=daily_floor, balance=balance,
            today_goal=today_target, account_goal=target_balance,
        ),
        balance=balance,
        win_hint=approximate_orders(win_remaining, tp_cash, win=True),
        loss_hint=approximate_orders(loss_remaining, sl_cash, win=False),
        win_crossing=win_crossing,
        loss_crossing=loss_crossing,
        tp_cash=tp_cash,
        sl_cash=sl_cash,
        daily_pnl=daily_pnl,
    ), ""


def render_mobile_ruler(state, counter_side="external"):
    """Use the desktop painter at phone width, including all grouping/labels."""
    if state is None:
        return b''
    from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QPoint
    from PySide6.QtGui import QBitmap, QImage, QRegion
    widget = AccountRuler(compact=True)
    widget.counter_side = counter_side
    widget.resize(340, widget.minimumHeight())
    widget.set_state(state)
    image = QImage(680, widget.height()*2, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.scale(2, 2)
    try:
        widget.render(painter, QPoint(), QRegion(), QWidget.DrawChildren)
    finally:
        painter.end()
        widget.deleteLater()
    # Remove only fully transparent top rows on phones. Stacked labels
    # remain intact; the desktop widget and its geometry are unchanged.
    bounds = QRegion(QBitmap.fromImage(image.createAlphaMask())).boundingRect()
    trim = max(0, bounds.top() - 4) if not bounds.isEmpty() else 0
    if trim:
        image = image.copy(0, trim, image.width(), image.height() - trim)
    output = QByteArray()
    buffer = QBuffer(output)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, 'PNG')
    buffer.close()
    return bytes(output)


def mobile_ruler_key(state, picture) -> list:
    """Where the key is in render_mobile_ruler's picture: [left, top, width,
    height] in percent, [] without one. The page lays its button over it."""
    if state is None or not state.key or not picture:
        return []
    widget = AccountRuler(compact=True)
    widget.resize(340, widget.minimumHeight())
    widget.set_state(state)
    key, high = widget.key_rect(), int.from_bytes(picture[20:24], "big") / 2      # (PNG: its height)
    empty = widget.height() - high                              # the rows left out at the top
    widget.deleteLater()
    return [round(value * 100, 3) for value in (key.x() / 340, (key.y() - empty) / high, key.width() / 340,
                                                key.height() / high)]


# The balance on its way, for a phone: WAY_STEPS pictures of the two parts of
# render_mobile_ruler that change, in its pixels. The number: this wide, down
# to this row of the widget. The scale: this many rows, this far from the end.
WAY_STEPS, WAY_WIDE, WAY_DOWN, WAY_SCALE, WAY_END = 10, 400, 100, 52, 154


def render_mobile_ruler_way(old, new, picture, counter_side="external"):
    """The balance going from old to new: the parts that change, one step below
    the other, evenly in time (first: still the old balance; after the last:
    picture, which is render_mobile_ruler(new)). Opaque: laid over picture."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPoint
    from PySide6.QtGui import QImage, QRegion
    widget = AccountRuler(compact=True)
    widget.counter_side = counter_side
    widget.resize(340, widget.minimumHeight())
    widget.set_state(new)
    page = QImage(680, widget.height() * 2, QImage.Format_ARGB32)   # (as picture: no coloured edges on the letters)
    top = page.height() - int.from_bytes(picture[20:24], "big")     # empty rows left out (PNG: its height)
    number = WAY_DOWN - top
    image = QImage(680, WAY_STEPS * (number + WAY_SCALE), QImage.Format_RGB32)
    image.fill(QColor("#09090c"))           # the page
    widget._run, widget._run_from = True, (old.balance, old.daily_pnl)
    painter, strip = QPainter(), QPainter(image)
    try:
        for step in range(WAY_STEPS):
            widget._run_at = motion.BALANCE.valueForProgress(step / WAY_STEPS)
            page.fill(QColor("#09090c"))
            painter.begin(page)
            painter.scale(2, 2)
            widget.render(painter, QPoint(), QRegion(), QWidget.DrawChildren)
            painter.end()
            at = step * (number + WAY_SCALE)
            strip.drawImage(0, at, page, 0, top, WAY_WIDE, number)
            strip.drawImage(0, at + number, page, 0, page.height() - WAY_END, 680, WAY_SCALE)
    finally:
        strip.end()
        widget._run = None
        widget.deleteLater()
    output = QByteArray()
    buffer = QBuffer(output)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, 'PNG', 80)           # 80: packed quickly, this is the window's thread
    buffer.close()
    return bytes(output)


# The account-level limits sit under the scale at its two ends; the daily ones above.
ACCOUNT_LIMITS = ("最大虧損", "帳號獲利目標")


class AccountRuler(QWidget):
    """Read-only, hover-aware account ruler with grouped threshold labels.

    The source amounts are all displayed. When the account target supersedes
    today's goal (or the total loss line supersedes the daily line), both
    names/amounts attach to ONE geometric marker without misleading renaming.
    """

    # The button that goes with a reached limit (state.key) was pressed.
    key_pressed = Signal()

    def __init__(self, parent=None, *, compact: bool = False):
        super().__init__(parent)
        self.compact = compact
        self.state: RulerState | None = None
        self.placeholder = "等待試算表的帳號進度資料"
        self._hot_anchor: Decimal | None = None
        self._hot_segment: str | None = None
        # Which 方案 and sheet the values are of (set before set_state; None:
        # a balance never moves), and 「being read again」 for an empty state.
        self.scope: tuple | None = None
        self.reading = False
        self._last: tuple | None = None         # (scope, state) last drawn
        self._run = None                        # the balance on its way ...
        self._run_from: tuple = (None, None)    # ... from this one and its 今日
        self._run_at = 1.0
        self._hit_regions: list[tuple[QRectF, Decimal]] = []
        self._segment_regions: list[tuple[QRectF, str]] = []
        self._key_hot = self._key_down = False
        self.setMouseTracking(True)
        # Big balance + 今日 (0-48), labels above the scale, the scale, labels
        # below it, then the two 「接近 N 單」 hints (axis + 46 .. + 62).
        self.setMinimumHeight(self.AXIS + 64)   # same height everywhere

    AXIS = 104

    def set_state(self, state: RulerState | None, reason: str = "") -> None:
        try:
            self._follow_balance(state)
        except Exception:               # only the way there: the values come in any case
            crash_log.record("motion: move the balance")
            self._run, self._run_at = None, 1.0
        self.state = state
        self.placeholder = reason or "尚未設定"
        self._hot_anchor = None
        self._hot_segment = None
        if state is None or not state.key:
            self._key_hot = self._key_down = False
            self.unsetCursor()
        self.setToolTip(
            "\n".join(f"{name}：{money(v)}" for name, v in state.markers)
            if state else self.placeholder
        )
        self.update()

    def _follow_balance(self, state: RulerState | None) -> None:
        """Another balance of the same account: only the drawing goes there
        from the old one (self.state is the new one at once)."""
        last, self._last = self._last, (self.scope, state) if state else None
        old = last[1] if last and self.scope is not None and last[0] == self.scope else None
        if state is None:
            if self.reading and old:
                self._last = last               # empty only until it is read
            self._end_run()
        elif old and self._run and (old.balance, old.daily_pnl) == (state.balance, state.daily_pnl):
            pass                                # same place to go to
        elif (old and old.balance != state.balance and self._same_lines(old, state)
              and motion.can_play(self)):
            begin = self._shown() if self._run else (old.balance, old.daily_pnl)
            self._end_run()
            self._run_from, self._run_at = begin, 0.0
            self._run = motion.start(self, motion.BALANCE_MS, self._run_step,
                                     curve=motion.BALANCE, done=self._end_run)
        else:
            self._end_run()

    @staticmethod
    def _same_lines(old: RulerState, new: RulerState) -> bool:
        """Every limit and goal where it was (the sheet rounds: 1 is nothing)."""
        before = dict(old.markers)
        return all(name == "當前餘額" or abs(before.get(name, Decimal("Infinity")) - value) < 1
                   for name, value in new.markers)

    def _run_step(self, value: float) -> None:
        if not self.isVisible():
            self._end_run()
            return
        self._run_at = value
        self.update()

    def _end_run(self) -> None:
        run, self._run, self._run_at = self._run, None, 1.0
        if run is not None:
            run.stop()
            run.deleteLater()
            self.update()

    def _shown(self) -> tuple[Decimal, Decimal | None]:
        """The balance and 今日 to draw."""
        state = self.state
        if self._run is None:
            return state.balance, state.daily_pnl
        part = Decimal(str(round(self._run_at, 4)))

        def between(a, b):
            return b if a is None or b is None else (a + (b - a) * part).quantize(Decimal("0.01"))
        return between(self._run_from[0], state.balance), between(self._run_from[1], state.daily_pnl)

    @staticmethod
    def _short_label(name: str) -> str:
        return {
            "帳號初始餘額": "初始餘額",
            "帳號獲利目標": "帳號獲利目標",
            "今天獲利目標": "今日獲利目標",
        }.get(name, name)

    @staticmethod
    def _segment_text(hint: str, *, win: bool, side: str = "external") -> str:
        event = ("場內止盈" if win else "場內止損") if side == "internal" else ("場外止損" if win else "場外止盈")
        if hint.startswith("已"):
            return f"{event} · {hint}"
        if hint.startswith("接近"):
            return f"{event} · {hint}結束"
        return f"{event} · {hint}"

    @staticmethod
    def _label_positions(items: list[tuple[float, tuple]], width: int, *, min_width=74) -> tuple[float, list[float]]:
        if not items:
            return 100, []
        n = len(items)
        pad = 5
        gap = 5
        label_width = min(140, max(min_width, (width - 2 * pad - (n - 1) * gap) / n))
        out: list[float] = []
        for x, _ in items:
            intended = max(pad, min(width - pad - label_width, x - label_width / 2))
            out.append(max(intended, out[-1] + label_width + gap if out else pad))
        if out and out[-1] + label_width > width - pad:
            out[-1] = width - pad - label_width
            for i in range(n - 2, -1, -1):
                out[i] = min(out[i], out[i + 1] - label_width - gap)
        return label_width, out

    def _geometry(self):
        if not self.state:
            return [], {}, lambda v: 0.0
        groups = display_groups(self.state.markers)
        all_anchors = [anchor for anchor, _ in groups]
        min_anchor = min(all_anchors)
        span = max(all_anchors) - min_anchor
        if span <= 0:
            span = Decimal(1)
        inset = 10
        extent = max(self.width() - 2 * inset, 1)
        def x_for(value):
            return inset + float((value - min_anchor) / span) * extent
        return groups, {anchor: x_for(anchor) for anchor, _ in groups}, x_for

    KEY_TOP, KEY_HEIGHT = 30, 22

    @staticmethod
    def _key_font() -> QFont:
        return QFont("Microsoft JhengHei UI", 8, QFont.DemiBold)

    def key_rect(self) -> QRectF:
        """Where the button is (empty: none): right, under the words."""
        if not self.state or not self.state.key:
            return QRectF()
        width = QFontMetrics(self._key_font()).horizontalAdvance(self.state.key) + 30
        return QRectF(self.width() - width - 1, self.KEY_TOP, width, self.KEY_HEIGHT)

    def _on_key(self, event) -> bool:
        # (two pixels around it count: it is only 22 high)
        return bool(self.state and self.state.key) and self.key_rect().adjusted(-2, -2, 1, 2).contains(event.position())

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._on_key(event):
            self._key_down = True
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._key_down:
            self._key_down = False
            self.update()
            event.accept()
            if self._on_key(event):
                self.key_pressed.emit()
            return
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event) -> None:
        px, py = event.position().x(), event.position().y()
        on_key = self._on_key(event)
        if on_key != self._key_hot:
            self._key_hot = on_key
            self.setCursor(Qt.PointingHandCursor) if on_key else self.unsetCursor()
            self.update()
        hovered = next(
            (anchor for bounds, anchor in reversed(self._hit_regions)
             if bounds.contains(px, py)), None)
        segment = next(
            (side for bounds, side in self._segment_regions if bounds.contains(px, py)),
            None
        )
        if (hovered, segment) != (self._hot_anchor, self._hot_segment):
            self._hot_anchor, self._hot_segment = hovered, segment
            if hovered is not None and self.state:
                nodes = next((nodes for anchor, nodes in display_groups(self.state.markers)
                              if anchor == hovered), ())
                self.setToolTip("\n".join(f"{name}：{money(v)}" for name, v in nodes))
            else:
                self.setToolTip("將滑鼠移到刻度或區間，可查看相對位置")
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._hot_anchor = None
        self._hot_segment = None
        self._key_hot = False
        self.unsetCursor()
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        """Big balance + 今日 line, then ONE scale: milestone labels take turns
        above / below it, violet runs to the loss limit and silver to the goal, and
        the two 「接近 N 單」 hints sit in the bottom corners. A limit that is
        reached: the way the money went in green or red, and what it means."""
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        self._hit_regions = []
        self._segment_regions = []
        if not self.state:
            p.setPen(QColor("#9995a7"))
            p.drawText(QRectF(4, 24, self.width()-8, self.height()-40),
                       Qt.AlignCenter | Qt.TextWordWrap, self.placeholder)
            p.end()
            return

        groups, coordinates, x_for = self._geometry()
        amounts = dict(self.state.markers)
        risk = max(amounts["最大虧損"], amounts["每日最大虧損"])
        goal = min(amounts["今天獲利目標"], amounts["帳號獲利目標"])
        balance = self.state.balance
        shown, pnl = self._shown()          # what is drawn; places to point at are the real ones
        width = self.width()
        axis = self.AXIS
        label_font = QFont("Microsoft JhengHei UI", 8)

        # -- big current balance and today's P/L under it --------------------
        hot_balance = self._hot_anchor == balance
        big = 20 if self.compact else 22
        big_w = draw_big_number(p, 1, 0, 30, money(shown), "#ffffff" if hot_balance else TEXT, big)
        if shown != balance:
            big_w = big_number_width(money(balance), big)
        self._hit_regions.append((QRectF(0, 0, big_w + 4, 30), balance))
        if pnl is not None:
            color = QColor(GAIN if pnl > 0 else LOSS if pnl < 0 else MUTED)
            x = 2.0
            if pnl:
                p.setFont(QFont("Microsoft JhengHei UI", 7))
                p.setPen(color)
                arrow = "▲" if pnl > 0 else "▼"
                p.drawText(QRectF(x, 32, 14, 16), Qt.AlignLeft | Qt.AlignVCenter, arrow)
                x += QFontMetrics(p.font()).horizontalAdvance(arrow) + 4
            p.setFont(number_font(13))
            p.setPen(color)
            amount = money(abs(pnl))
            p.drawText(QRectF(x, 32, 120, 16), Qt.AlignLeft | Qt.AlignVCenter, amount)
            x += QFontMetrics(p.font()).horizontalAdvance(amount) + 8
            p.setFont(label_font)
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(x, 32, 40, 16), Qt.AlignLeft | Qt.AlignVCenter, "今日")

        # -- the scale: violet from now down to the nearer loss limit, silver
        #    from now up to the nearer profit goal (how far each can go) -----
        minimum_x = coordinates[groups[0][0]]
        maximum_x = coordinates[groups[-1][0]]
        p.setPen(QPen(QColor("#65616e"), 1.8))
        p.drawLine(QPointF(minimum_x, axis), QPointF(maximum_x, axis))
        current_x = x_for(balance)
        shown_x = current_x if shown == balance else min(max(x_for(shown), minimum_x), maximum_x)
        lo = x_for(risk)
        hi = x_for(goal)
        end = self.state.end if self.state.end in ENDS else ""
        reached, good, words = ENDS.get(end, ("", True, ""))
        tone = QColor(GAIN if good else LOSS)
        if end:
            p.setPen(QPen(QColor("#4a4653"), 2.2))
            p.drawLine(QPointF(minimum_x, axis), QPointF(maximum_x, axis))
            begin = (x_for(balance - (self.state.daily_pnl or 0)) if end in TODAY_ENDS
                     else x_for(amounts["帳號初始餘額"]))
            p.setPen(QPen(tone, 3, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(begin, axis), QPointF(shown_x, axis))
            if end in TODAY_ENDS:
                p.setPen(QPen(tone, 1.6))
                p.drawLine(QPointF(begin, axis - 4), QPointF(begin, axis + 4))
        for side, left, right, base in () if end else (
                ("loss", lo, current_x, LOSS_ROOM), ("win", current_x, hi, WIN_ROOM)):
            hot = self._hot_segment == side
            p.setPen(QPen(QColor("#ffffff") if hot else QColor(base), 2.8 if hot else 2.2))
            a, b = (left, shown_x) if side == "loss" else (shown_x, right)
            p.drawLine(QPointF(min(a, b), axis), QPointF(max(a, b), axis))
            self._segment_regions.append((QRectF(min(left, right), axis - 10, max(abs(right - left), 6), 20), side))

        # -- milestone dots: a short bar through each -------------------------
        lanes = []
        for anchor, nodes in groups:
            labels = tuple((name, value) for name, value in nodes
                           if name not in ("當前餘額", "帳號初始餘額"))
            if labels:
                lanes.append((coordinates[anchor], (anchor, labels)))
            x = coordinates[anchor]
            active = self._hot_anchor == anchor
            here = any(name == "當前餘額" for name, _ in nodes)
            if here and (shown == balance or len(nodes) == 1):
                continue                      # the violet diamond is drawn last
            if len(nodes) == 1 and nodes[0][0] == "帳號初始餘額":
                size = 7 if active else 4
                p.setPen(QPen(QColor("#ffffff") if active else QColor("#77717e"), 0.8))
                p.setBrush(QColor("#ffffff") if active else QColor("#67626f"))
                p.drawEllipse(QRectF(x-size/2, axis-size/2, size, size))
            else:
                p.setPen(QPen(QColor("#ffffff") if active else QColor(NODE_TICK), 1.4))
                p.drawLine(QPointF(x, axis - 7), QPointF(x, axis + 7))
                radius = 5 if active else 3.6
                p.setPen(QPen(QColor("#ffffff") if active else QColor(NODE_EDGE), 1))
                p.setBrush(QColor("#ffffff") if active else QColor(NODE_FILL))
                p.drawEllipse(QPointF(x, axis), radius, radius)
            if not here:
                self._hit_regions.append((QRectF(x-11, axis-11, 22, 22), anchor))

        # -- labels: today's two above the scale, each over its own dot; the
        #    account's two below it, pinned to the two ends ------------------
        taken = []
        rows = {True: [], False: []}
        for x, (anchor, nodes) in sorted(lanes, key=lambda e: e[0]):
            # A merged dot (e.g. today's goal past the account goal) is split:
            # each name still goes to its own row, at the same dot.
            for upper in (True, False):
                mine = tuple((name, value) for name, value in nodes
                             if (name in ACCOUNT_LIMITS) != upper)
                if mine:
                    rows[upper].append((x, anchor, mine))
        for upper, items in rows.items():
            placed = []
            for x, anchor, nodes in items:
                active = self._hot_anchor == anchor
                font = QFont("Microsoft JhengHei UI", 8, QFont.DemiBold if active else QFont.Normal)
                metrics = QFontMetrics(font)
                block_w = max(max(metrics.horizontalAdvance(self._short_label(name)),
                                  metrics.horizontalAdvance(money(value))) for name, value in nodes) + 4
                # 2 px in from the edges: the hover box stays inside the widget
                if upper:
                    left = min(max(x - block_w / 2, 2.0), max(2.0, width - 2 - block_w))
                else:
                    left = 2.0 if x < width / 2 else max(2.0, width - 2 - block_w)
                placed.append([x, anchor, nodes, font, block_w, left])
            # neighbours on one row never overlap; pushed back in from the right
            for prev, item in zip(placed, placed[1:]):
                item[5] = max(item[5], prev[5] + prev[4] + 6)
            if placed and placed[-1][5] + placed[-1][4] > width - 2:
                placed[-1][5] = max(2.0, width - 2 - placed[-1][4])
                for i in range(len(placed) - 2, -1, -1):
                    placed[i][5] = min(placed[i][5], placed[i + 1][5] - placed[i][4] - 6)
            for x, anchor, nodes, font, block_w, left in placed:
                active = self._hot_anchor == anchor
                height = len(nodes) * 27
                top = axis - 17 - height if upper else axis + 14
                if left <= 2.5:
                    align = Qt.AlignLeft
                elif left + block_w >= width - 2.5:
                    align = Qt.AlignRight
                else:
                    align = Qt.AlignHCenter
                p.setPen(QPen(QColor("#726b7e"), 1.05))
                if upper:
                    p.drawLine(QPointF(x, axis - 11), QPointF(x, axis - 8))
                else:
                    p.drawLine(QPointF(x, axis + 8), QPointF(x, axis + 11))
                p.setFont(font)
                for i, (name, value) in enumerate(nodes):
                    y = top + i * 27
                    p.setPen(QColor("#ffffff") if active else tone if name == reached else QColor(MUTED))
                    p.drawText(QRectF(left, y, block_w, 13), align | Qt.AlignVCenter, self._short_label(name))
                    p.setPen(QColor("#ffffff") if active else QColor(SUB))
                    p.drawText(QRectF(left, y + 13, block_w, 14), align | Qt.AlignVCenter, money(value))
                rect = QRectF(left - 2, top - 1, block_w + 4, height + 2)
                taken.append(rect)
                self._hit_regions.append((rect, anchor))

        # -- 初始 under (or above) its quiet dot, only where there is room -----
        initial = amounts["帳號初始餘額"]
        caption = f"初始 {money(initial)}"
        p.setFont(label_font)
        caption_w = QFontMetrics(label_font).horizontalAdvance(caption) + 6
        ix = x_for(initial)
        left = max(0.0, min(width - caption_w, ix - caption_w / 2))
        initial_hot = self._hot_anchor == initial
        for top in (axis + 14, axis - 31):
            rect = QRectF(left, top, caption_w, 15)
            if not any(rect.intersects(other) for other in taken):
                p.setPen(QColor("#ffffff") if initial_hot else QColor(MUTED))
                p.drawText(rect, Qt.AlignCenter, caption)
                self._hit_regions.append((rect, initial))
                break

        # -- 「接近 N 單」 in the bottom corners --------------------------------
        side_name = getattr(self, "counter_side", "external")
        hint_y = axis + 46
        half = max(10.0, width / 2 - 4)
        if end:
            self._paint_end(p, amounts, words, good, tone, end != "waiting" and end != "reset", hint_y)
        for side, text, align, left in () if end else (
                ("loss", "← " + self._segment_text(self.state.loss_hint, win=False, side=side_name),
                 Qt.AlignLeft, 0.0),
                ("win", self._segment_text(self.state.win_hint, win=True, side=side_name) + " →",
                 Qt.AlignRight, width - half)):
            hot = self._hot_segment == side
            font = QFont("Microsoft JhengHei UI", 8, QFont.DemiBold if hot else QFont.Normal)
            p.setFont(font)
            p.setPen(QColor("#ffffff") if hot else QColor(SUB))
            text = QFontMetrics(font).elidedText(text, Qt.ElideMiddle, int(half))
            rect = QRectF(left, hint_y, half, 16)
            p.drawText(rect, align | Qt.AlignVCenter, text)
            self._segment_regions.append((rect, side))

        # -- current balance last: a violet diamond with a soft halo ----------
        highlighted = self._hot_anchor == balance
        p.setPen(Qt.NoPen)
        for radius in (12, 10, 8, 6):
            halo = QColor(tone) if end else QColor(124, 92, 255)
            halo.setAlpha(20)
            p.setBrush(halo)
            p.drawEllipse(QPointF(shown_x, axis), radius, radius)
        d = 7
        p.setPen(QPen(QColor("#f5f5fa" if end else "#e3d9ff"), 1))
        p.setBrush(QColor("#ffffff") if highlighted else tone if end else QColor("#7752ed"))
        p.drawPolygon(QPolygonF([QPointF(shown_x, axis - d), QPointF(shown_x + d, axis),
                                 QPointF(shown_x, axis + d), QPointF(shown_x - d, axis)]))
        self._hit_regions.append((QRectF(current_x-11, axis-11, 22, 22), balance))
        p.end()

    def _left_over(self, amounts) -> tuple[tuple[str, str], tuple[str, str]]:
        """The line at the bottom: (words, number) left and right."""
        balance = self.state.balance
        if self.state.end in TODAY_ENDS:
            return (("離最大虧損還有", money(balance - amounts["最大虧損"])),
                    ("離帳號目標還差", money(amounts["帳號獲利目標"] - balance)))
        gain = balance - amounts["帳號初始餘額"]
        return (("帳號總獲利" if gain >= 0 else "帳號總虧損",
                 ("+" if gain > 0 else "-" if gain else "") + money(abs(gain))), ("", ""))

    def _paint_end(self, p, amounts, words, good, tone, arrow, hint_y) -> None:
        width, font = self.width(), QFont("Microsoft JhengHei UI", 8)
        metrics = QFontMetrics(font)
        p.setFont(font)
        for (label, number), right in zip(self._left_over(amounts), (False, True)):
            if not label:
                continue
            x = width - metrics.horizontalAdvance(label + "  " + number) - 1.5 if right else 0.0
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(x, hint_y, width, 16), Qt.AlignLeft | Qt.AlignVCenter, label)
            p.setPen(QColor(SUB))
            p.drawText(QRectF(x + metrics.horizontalAdvance(label + "  "), hint_y, width, 16),
                       Qt.AlignLeft | Qt.AlignVCenter, number)
        # what happened, at the height of the big number (a little smaller
        # where the number is smaller too)
        big = QFont("Microsoft JhengHei UI")
        big.setWeight(QFont.DemiBold)
        big.setPointSizeF(10 if self.compact else 11)
        p.setFont(big)
        p.setPen(tone)
        p.drawText(QRectF(0, 3, width - 1, 24), Qt.AlignRight | Qt.AlignVCenter, words)
        if arrow:
            size, top = (0.78, 9) if self.compact else (1.0, 7)
            left = width - 1 - QFontMetrics(big).horizontalAdvance(words) - (26 if self.compact else 34)
            p.setPen(QPen(tone, 1.7 if self.compact else 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            for line in ((((0, 9), (7, 13), (24, 3)), ((18, 2.2), (24.4, 2.8), (21.6, 8.6))) if good else
                         (((0, 5), (7, 1), (24, 11)), ((21.6, 5.4), (24.4, 11.2), (18, 11.8)))):
                p.drawPolyline(QPolygonF([QPointF(left + x * size, top + y * size) for x, y in line]))
        key = self.key_rect()
        p.setFont(font)
        p.setPen(QColor(MUTED))
        p.drawText(QRectF(0, hint_y if self.state.key else 32, width - 1, 16), Qt.AlignRight | Qt.AlignVCenter, self.state.sub)
        if not self.state.key:
            return
        hot = self._key_hot or self._key_down
        p.setPen(QPen(QColor("#7a6ea8" if hot else "#4b4363"), 1))
        p.setBrush(QColor("#1b1826" if self._key_down else "#2f2942" if hot else "#231f30"))
        p.drawRoundedRect(key.adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        p.setFont(self._key_font())
        p.setPen(QColor("#efeaf8"))
        p.drawText(key.adjusted(10, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, self.state.key)
        p.setPen(QPen(QColor("#b9aee0"), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        x, y = key.right(), key.top()
        p.drawPolyline(QPolygonF([QPointF(x - 13, y + 7.5), QPointF(x - 9.5, y + 11), QPointF(x - 13, y + 14.5)]))
