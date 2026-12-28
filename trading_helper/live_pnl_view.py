"""Desktop bar for the live hedge P/L (display only).

  -$186.48                                                   [場外｜空]
                              現價 3,670.50            進場 3,647.19
  |───────────────────────────────●━━━━━━━━━━━━━━━━━━━━━|──────|
  SL -$561.20 · 3,717.34                          TP +$57.60 · 3,639.99
  離 SL 46.84 點                                          離 TP 30.51 點
  ─────────────────────────────────────────────────────────────────
  ▎場內｜多  盈虧 +$994.17 · TP +$2,991.94 · SL -$334.11
"""
from __future__ import annotations

import math
import time
from datetime import datetime, timedelta, timezone

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QFontMetricsF, QLinearGradient, QPainter, QPen,
                           QRadialGradient)
from PySide6.QtWidgets import QWidget

from .number_style import draw_big_number, number_font

GAIN, LOSS = "#7fe0a8", "#ff8f8f"
# 場外 (outside) numbers are brighter so they stand out from 場內.
EXT_GAIN, EXT_LOSS = "#55e597", "#ff6b74"
FILL_GAIN, FILL_LOSS = "#4fb37f", "#d4677a"
TRACK_LOSS, TRACK_GAIN = "#3a2328", "#1f3a2c"
TICK, PRICE, MUTED, TAG_BG = "#d8d2e6", "#e7e2f0", "#8d879b", "#2b2735"
SUB = "#c9c4d4"
SUB_PRICE, TRACK, END_TICK, ZERO_TICK, DOT = "#c9c4d4", "#24222d", "#c9c3d3", "#c9c4d4", "#d6d1de"
FONT = "Microsoft JhengHei UI"
SIDE_LONG, SIDE_SHORT = "#68d994", "#de7b8d"


# Where 進場 sits on the line (0 = SL end, 1 = TP end), see bar_positions.
ENTRY_RIGHT = 0.75  # 進場 starts no further right than this ...
TP_END = 0.45       # ... and is here (or its true spot, if further left) when price reaches TP
ENTRY_LEFT = 0.25   # mirror for a near SL / far TP: 進場 starts no further left than this ...
SL_END = 0.5        # ... and is here (or its true spot, if further right) when price reaches SL


def bar_positions(zero: float, x: float) -> tuple[float, float]:
    """Where 進場 (zero) and 現價 (x) are drawn on the line (0 = SL end, 1 = TP end).

    By price, a near TP / far SL squeezes 進場 against the TP end. Instead 進場
    starts at its true spot kept within ENTRY_LEFT..ENTRY_RIGHT and slides with
    the price: 0 -> 100 % toward TP moves it to TP_END (or stays at its true
    spot when that is further left), 0 -> -100 % toward SL moves it to SL_END
    (or its true spot when further right). Each side of 進場 stays linear and
    the two ends stay put. (Mirrored in the phone page: lpBar in remote_mobile.py.)
    """
    zero, x = max(0.0, min(1.0, zero)), max(0.0, min(1.0, x))
    start = max(ENTRY_LEFT, min(ENTRY_RIGHT, zero))
    if x >= zero:
        f = 1.0 if zero >= 1 else (x - zero) / (1 - zero)     # 0 at entry, 1 at TP
        c = start + (min(zero, TP_END) - start) * f
        return c, c + (1 - c) * f
    f = (zero - x) / zero                                      # 0 at entry, 1 at SL
    c = start + (max(zero, SL_END) - start) * f
    return c, c * x / zero


def place_now_label(zero, now, entry_x, entry_w, now_w, lo, hi, gap, previous=None):
    """x of the 現價 label and the side it took ('left' / 'right' of 進場).

    進場 never moves; 現價 follows the dot and steps aside when they meet.
    Once beside 進場 it keeps that side while the two would overlap, and only
    changes side when the price has gone far enough for the label to sit
    freely on the other side, so a price ticking around entry no longer makes
    the 現價 label jump back and forth. (Mirrored on the phone: lpNowPlace.)"""
    now_x = min(max(now - now_w / 2, lo), max(lo, hi - now_w))
    if not (now_x < entry_x + entry_w + gap and entry_x < now_x + now_w + gap):
        return now_x, "right" if now_x >= entry_x else "left"
    right_x, left_x = entry_x + entry_w + gap, entry_x - gap - now_w
    side = previous
    if side not in ("left", "right"):
        side = "right" if now >= zero else "left"
    if side == "right" and right_x + now_w > hi and left_x >= lo:
        side = "left"
    elif side == "left" and left_x < lo and right_x + now_w <= hi:
        side = "right"
    return (right_x if side == "right" else left_x), side


def side_color(label):
    return SIDE_LONG if label.endswith("｜多") else SIDE_SHORT if label.endswith("｜空") else "#d8d2e6"


def closed_clock(card, now=None) -> str:
    """「15:27:09」: when this close was confirmed, else when it was noticed."""
    for key in ("internal_closed_confirmed_at", "observed_at"):
        at = (card or {}).get(key)
        if isinstance(at, (int, float)) and math.isfinite(at) and at > 0:
            break
    else:
        return ""
    zone = timezone(timedelta(hours=8))
    try:
        stamp = datetime.fromtimestamp(at, zone)
    except (OverflowError, OSError, ValueError):
        return ""
    today = datetime.fromtimestamp(time.time() if now is None else now, zone).date()
    return stamp.strftime("%H:%M:%S" if stamp.date() == today else "%m/%d %H:%M:%S")


def closed_time_text(card, now=None):
    at = card.get("internal_closed_confirmed_at")
    if not isinstance(at, (int, float)) or not math.isfinite(at) or at <= 0:
        # 場內 not confirmed yet: the time the close was noticed is known.
        note, clock = card.get("closure_note", ""), closed_clock(card, now)
        if not clock:
            return note
        side = "場內" if card.get("side") == "internal" else "場外"
        return f"{side}平倉 {clock}" + (f" · {note}" if note else "")
    now = time.time() if now is None else now
    seconds = max(0, int(now - at))
    if seconds < 60:
        elapsed = f"{seconds} 秒前"
    elif seconds < 3600:
        elapsed = f"{seconds // 60} 分 {seconds % 60} 秒前"
    elif seconds < 86400:
        elapsed = f"{seconds // 3600} 小時 {seconds % 3600 // 60} 分前"
    else:
        elapsed = f"{seconds // 86400} 天 {seconds % 86400 // 3600} 小時前"
    zone = timezone(timedelta(hours=8))
    try:
        stamp = datetime.fromtimestamp(at, zone)
    except (OverflowError, OSError, ValueError):
        return ""
    fmt = "%H:%M:%S" if stamp.date() == datetime.fromtimestamp(now, zone).date() else "%m/%d %H:%M:%S"
    return f"場內平倉確認 {stamp.strftime(fmt)} · {elapsed}"


PNL_ROW = 26  # 「本筆盈虧」 row on the closed card


def has_trade_pnl(card) -> bool:
    return bool(card.get("pnl_internal") or card.get("pnl_external"))


def money(value: float) -> str:
    return f"{'+' if value > 0 else '-' if value < 0 else ''}${abs(value):,.2f}"


def price_text(value) -> str:
    return "—" if value is None else f"{value:,.2f}"


def side_label(state, role: str) -> str:
    """「場外｜多」: the top row's side is long when its TP is above its SL;
    the bottom row (場內, two sides) is the opposite. With only one real
    side, the top row is that side (top_role)."""
    top = role == "external"
    name = ("場內" if state.get("top_role") == "internal" else "場外") if top else "場內"
    sl, tp = state.get("sl_price"), state.get("tp_price")
    if sl is None or tp is None or sl == tp:
        return name
    long_ = (tp > sl) == top
    return f"{name}｜{'多' if long_ else '空'}"


class LivePnlBar(QWidget):
    # Big P/L (0-36), prices over the line (44-62), line 74, SL/TP and 離 rows
    # (84-120), then the 場內 row at the bottom.
    BASE_HEIGHT = 158

    def __init__(self, parent=None, *, compact=False):
        super().__init__(parent)
        self.compact = compact
        self.scale = 1.0       # side panel: 側邊持倉大小 (everything drawn k times)
        self.state = None
        self.closed = None  # 「訂單已結束」 card (side panel only)
        self.dismissed = None  # ticket whose card was closed by the user
        self.closed_time_align = Qt.AlignLeft | Qt.AlignVCenter
        self._apply_height()
        self.setAccessibleName("目前持倉")
        self._closed_clock = QTimer(self)
        self._closed_clock.setInterval(500)
        self._closed_clock.timeout.connect(self.update)

    def set_scale(self, scale: float) -> None:
        if scale != self.scale:
            self.scale = float(scale)
            self._apply_height()
            self.update()

    def _apply_height(self) -> None:
        self.setMinimumHeight(round(self._wanted_height() * self.scale))

    # Everything is laid out for scale 1; the painter does the enlarging.
    def _w(self):
        return self.width() if self.scale == 1.0 else self.width() / self.scale

    def _h(self):
        return self.height() if self.scale == 1.0 else self.height() / self.scale

    def _wanted_height(self) -> int:
        """A position needs the full layout; the 「訂單已結束」 card / 目前沒有持倉
        keep their old, shorter heights (taller only with the confirmed-time footer)."""
        if self.state:
            return self.BASE_HEIGHT
        extra = PNL_ROW if self.closed and has_trade_pnl(self.closed) else 0
        return (156 if self.closed and closed_time_text(self.closed) else 128) + extra

    def set_state(self, state) -> None:
        self.state = state
        self._apply_height()
        self.update()

    def dismiss_closed(self) -> None:
        """The user closed 目前持倉: next time it says 目前沒有持倉."""
        if self.closed:
            self.dismissed = self.closed.get("ticket")
            self.closed = None
            self._closed_clock.stop()
            self._apply_height()
            self.update()

    empty_text = "目前沒有持倉"

    def set_held(self, held) -> None:
        """The same answer as 交易資訊's 「持倉未確認」 (position_status)."""
        # Held, and nothing to draw here (only one side filled, no live data
        # yet): it said 「目前沒有持倉」 right under 「● 持倉中」 (2026-12-26).
        text = ("持倉未確認，請看平台" if held is None
                else "持倉中，這裡沒有即時盈虧" if held is True else "目前沒有持倉")
        if text != self.empty_text:
            self.empty_text = text
            self.update()

    def set_closed(self, card) -> None:
        if card and card.get("ticket") == self.dismissed:
            card = None
        if card != self.closed:
            self.closed = dict(card) if card else None
            footer = bool(self.closed and closed_time_text(self.closed))
            self._apply_height()
            if footer or (self.closed and not self.closed.get('balance')):
                self._closed_clock.start()
            else:
                self._closed_clock.stop()
            self.update()

    def _paint_closed(self, p, card) -> None:
        """B v2: 方案 name left + result tag right, 場內目前餘額, a line,
        then 場外止盈 / 場外止損 (same height as before)."""
        w = self._w()
        outcome = card.get("outcome")
        pnl_row = has_trade_pnl(card)
        top = max(0.0, (self._h() - 120 - (PNL_ROW if pnl_row else 0)) / 2)
        side = "場內" if card.get("side") == "internal" else "場外"
        text = {"tp": f"{side}止盈 · 已結束", "sl": f"{side}止損 · 已結束"}.get(outcome, "訂單已結束")
        fg, bg = {"tp": (EXT_GAIN, "#173626"), "sl": (EXT_LOSS, "#3a1d24")}.get(outcome, ("#d8d2e6", TAG_BG))
        font = QFont(FONT, 9, QFont.DemiBold)
        tag_w = QFontMetrics(font).horizontalAdvance(text) + 16
        rect = QRectF(w - tag_w, top, tag_w, 22)
        name = str(card.get("profile") or "")
        if name:
            name_font = QFont(FONT, 10, QFont.DemiBold)
            room = max(0, int(w - tag_w - 10))
            name = QFontMetrics(name_font).elidedText(name, Qt.ElideRight, room)
            self._text(p, QRectF(0, top, room, 22), name, "#ffffff", size=10, bold=True)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(bg))
        p.drawRoundedRect(rect, 5, 5)
        self._text(p, rect, text, fg, size=9, bold=True, align=Qt.AlignCenter)
        from .trade_notice import balance_text
        counter = "場內" if card.get("counter_side") == "internal" else "場外"
        from .waiting_text import waiting_text
        rows = [("場內目前餘額", waiting_text(balance_text(card)), "#c9c3d6", True),
                *(["pnl"] if pnl_row else []), None,
                (counter + "止盈", card.get("tp") or "—", EXT_GAIN, False),
                (counter + "止損", card.get("sl") or "—", EXT_LOSS, False)]
        y = top + 32
        for row in rows:
            if row == "pnl":
                self._paint_trade_pnl(p, card, y, w)
                y += PNL_ROW
                continue
            if row is None:
                p.setPen(QPen(QColor("#2c2c35"), 1))
                p.drawLine(QPointF(0, y + 4), QPointF(w, y + 4))
                y += 10
                continue
            label, value, color, big = row
            self._text(p, QRectF(0, y, w / 2, 24), label, color, size=9)
            self._text(p, QRectF(w / 2, y, w / 2, 24), value, PRICE, size=11 if big else 9,
                       bold=big, align=Qt.AlignRight | Qt.AlignVCenter)
            y += 26

        footer = closed_time_text(card)
        if footer:
            font = QFont(FONT, 8)
            if QFontMetrics(font).horizontalAdvance(footer) > w:
                # Too narrow for both: 「尚待確認／仍有持倉」 matters more than
                # the clock (距上次平倉 shows that one too).
                footer = card.get("closure_note") or footer
            footer = QFontMetrics(font).elidedText(footer, Qt.ElideRight, int(w))
            self._text(p, QRectF(0, y, w, 18), footer, "#a39cad", size=8, align=self.closed_time_align)

    def _paint_trade_pnl(self, p, card, y, w) -> None:
        """One row: 本筆盈虧 … 場內 -$1,240.00　場外 約 +$1,260.00, the
        numbers flush right; 「約」 = estimated from the sheet."""
        from .trade_pnl import APPROX
        font = QFont(FONT, 9)
        fm = QFontMetrics(font)
        parts = []
        for word, value in (("場內 ", card.get("pnl_internal")), ("　場外 ", card.get("pnl_external"))):
            value = str(value or "—")
            parts.append((word, MUTED))
            if value.startswith(APPROX):
                parts.append((APPROX, MUTED))
                value = value[len(APPROX):]
            parts.append((value, GAIN if value.startswith("+") else LOSS if value.startswith("-") else MUTED))
        width = sum(fm.horizontalAdvance(text) for text, _ in parts)
        # Narrow card: the label gets shorter first, the numbers stay whole.
        room = w - width - 10
        label = next((t for t in ("本筆盈虧", "本筆") if fm.horizontalAdvance(t) <= room), "")
        if label:
            self._text(p, QRectF(0, y, room, 24), label, "#c9c3d6", size=9)
        x = max(0.0, w - width)
        for text, color in parts:
            advance = fm.horizontalAdvance(text)
            self._text(p, QRectF(x, y, advance + 2, 24), text, color, size=9)
            x += advance

    # -- small drawing helpers ------------------------------------------------
    def _text(self, p, rect, text, color, *, size=9, bold=False, align=Qt.AlignLeft | Qt.AlignVCenter):
        p.setFont(QFont(FONT, size, QFont.DemiBold if bold else QFont.Normal))
        p.setPen(QColor(color))
        p.drawText(rect, align, text)

    @staticmethod
    def _pieces_width(pieces):
        return sum(QFontMetricsF(font).horizontalAdvance(text) for text, _color, font in pieces)

    def _pieces(self, p, x, y, h, pieces, *, right=False):
        """Draw (text, color, font) pieces on one baseline; x is the right edge when right."""
        if right:
            x -= self._pieces_width(pieces)
        baseline = None
        for text, color, font in pieces:
            fm = QFontMetricsF(font)
            if baseline is None:
                baseline = y + (h + fm.ascent() - fm.descent()) / 2
            p.setFont(font)
            p.setPen(QColor(color))
            p.drawText(QPointF(x, baseline), text)
            x += fm.horizontalAdvance(text)
        return x

    def _corner_tag(self, p, text):
        """場外｜空 at the top-right corner: a filled tag in the side's colour."""
        font = QFont(FONT, 8, QFont.DemiBold)
        width = QFontMetrics(font).horizontalAdvance(text) + 18
        rect = QRectF(self._w() - width, 0, width, 22)
        long_ = text.endswith("｜多")
        short = text.endswith("｜空")
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(SIDE_LONG if long_ else SIDE_SHORT if short else TAG_BG))
        p.drawRoundedRect(rect, 5, 5)
        p.setFont(font)
        p.setPen(QColor("#0f2a1c" if long_ else "#3a1218" if short else "#d8d2e6"))
        p.drawText(rect, Qt.AlignCenter, text)
        return width

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        s = self.state
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.scale != 1.0:
            p.scale(self.scale, self.scale)
        if not s and self.closed:
            self._paint_closed(p, self.closed)
            p.end()
            return
        if not s:
            self._text(p, QRectF(0, 0, self._w(), self._h()), self.empty_text, MUTED, size=9, align=Qt.AlignCenter)
            p.end()
            return
        if s.get("no_quote"):
            # One side on cTrader, priced from MT5: no MT5 is open yet.
            self._text(p, QRectF(0, 0, self._w(), self._h() / 2 + 2), "沒有 MT5 報價，無法顯示",
                       "#c9c3d6", size=9, align=Qt.AlignHCenter | Qt.AlignBottom)
            self._text(p, QRectF(0, self._h() / 2 + 6, self._w(), 18),
                       "打開任一台 MT5 後會自動接上", MUTED, size=8, align=Qt.AlignHCenter | Qt.AlignTop)
            p.end()
            return
        w, h = self._w(), self._h()
        ext, inn = s["external"], s["internal"]
        # Compact (side panel / phone PiP): everything under the prices one
        # size smaller so the 場內 row no longer fills the whole width.
        small = 1 if self.compact else 0
        label = QFont(FONT, 8 - small)
        number = QFont(FONT, 9 - small)

        # Top: the 場外 P/L as the big number; its side as a tag top right.
        big = 22 if self.compact else 24
        pnl_w = draw_big_number(p, 0, 0, 36, money(ext["pnl"]), EXT_GAIN if ext["pnl"] >= 0 else EXT_LOSS, big)
        if s.get("estimated") == "external":
            self._text(p, QRectF(pnl_w + 6, 12, 30, 20), "估", MUTED, size=8)
        self._corner_tag(p, side_label(s, "external"))

        # The line: SL end (left) to TP end (right); colour only 0 -> now.
        extra = max(0.0, h - self.BASE_HEIGHT)
        axis = 74 + extra / 2
        x0, x1 = 6.0, w - 6.0
        span = max(1.0, x1 - x0)
        zero_at, now_at = bar_positions(s["zero"], s["x"])
        zero = x0 + span * zero_at
        now = x0 + span * now_at
        gain = now >= zero
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(TRACK))
        p.drawRoundedRect(QRectF(x0, axis - 2, span, 4), 2, 2)
        fill = QColor(FILL_GAIN if gain else FILL_LOSS)
        faint = QColor(fill)
        faint.setAlpha(30)
        gradient = QLinearGradient(zero, 0, now, 0)
        gradient.setColorAt(0, faint)
        gradient.setColorAt(1, fill)
        p.setBrush(gradient)
        p.drawRoundedRect(QRectF(min(zero, now), axis - 2, abs(now - zero), 4), 2, 2)
        p.setPen(QPen(QColor(END_TICK), 2, Qt.SolidLine, Qt.RoundCap))
        for x in (x0, x1):
            p.drawLine(QPointF(x, axis - 8), QPointF(x, axis + 8))
        p.setPen(QPen(QColor(ZERO_TICK), 1.5, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(zero, axis - 6), QPointF(zero, axis + 6))
        halo = QRadialGradient(QPointF(now, axis), 16)
        glow = QColor(110, 200, 150, 60) if gain else QColor(200, 120, 130, 60)
        halo.setColorAt(0, glow)
        glow.setAlpha(0)
        halo.setColorAt(1, glow)
        p.setPen(Qt.NoPen)
        p.setBrush(halo)
        p.drawEllipse(QPointF(now, axis), 16, 16)
        p.setBrush(QColor(DOT))
        p.drawEllipse(QPointF(now, axis), 5, 5)

        # 現價 sits on the dot and 進場 on the 0 tick. 進場 never moves (the
        # entry price is fixed); when they meet, only 現價 steps aside, and it
        # keeps its side until it fits freely on the other side (see place_now_label).
        caption = QFont(FONT, 7)
        value = number_font(14)
        entry_pieces = [("進場 ", MUTED, caption), (price_text(s.get("entry_price")), SUB_PRICE, value)]
        now_pieces = [("現價 ", MUTED, caption), (price_text(s.get("price")), "#ffffff", value)]
        entry_w, now_w = self._pieces_width(entry_pieces), self._pieces_width(now_pieces)
        entry_x = min(max(zero - entry_w / 2, 0.0), max(0.0, w - entry_w))
        now_x, self._now_side = place_now_label(zero, now, entry_x, entry_w, now_w, 0.0, w, 10,
                                                getattr(self, "_now_side", None))
        self._pieces(p, entry_x, axis - 30, 18, entry_pieces)
        self._pieces(p, now_x, axis - 30, 18, now_pieces)

        # SL / TP money · price under the two ends, and how far price is from each.
        self._pieces(p, 0, axis + 10, 16, [("SL ", EXT_LOSS, label), (money(ext["sl"]), EXT_LOSS, number),
                                           (" · ", MUTED, label), (price_text(s.get("sl_price")), MUTED, number)])
        self._pieces(p, w, axis + 10, 16, [("TP ", EXT_GAIN, label), (money(ext["tp"]), EXT_GAIN, number),
                                           (" · ", MUTED, label), (price_text(s.get("tp_price")), MUTED, number)],
                     right=True)
        price, sl_price, tp_price = s.get("price"), s.get("sl_price"), s.get("tp_price")
        distance = QFont(FONT, 10 - small)
        if price is not None and sl_price is not None:
            self._pieces(p, 0, axis + 28, 18, [("離 SL ", MUTED, label), (f"{abs(price - sl_price):,.2f}", "#e3909a", distance),
                                               (" 點", MUTED, label)])
        if price is not None and tp_price is not None:
            self._pieces(p, w, axis + 28, 18, [("離 TP ", MUTED, label), (f"{abs(tp_price - price):,.2f}", "#7fd3a5", distance),
                                               (" 點", MUTED, label)], right=True)

        if inn is None:   # only one real side: no 場內 row
            p.end()
            return
        # Bottom: a thin line, then 場內 marked by a short bar in its colour.
        p.setPen(QPen(QColor("#26242f"), 1))
        p.drawLine(QPointF(0, h - 30), QPointF(w, h - 30))
        name = side_label(s, "internal")
        color = side_color(name)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(0, h - 19, 3, 14), 1.5, 1.5)
        x = self._pieces(p, 10, h - 22, 20, [(name, color, QFont(FONT, 8, QFont.DemiBold))]) + 12
        estimated = s.get("estimated") == "internal"
        row = [("估 " if estimated else "盈虧 ", SUB, label), (money(inn["pnl"]), SUB, number),
               ("　·　TP ", SUB, label), (money(inn["tp"]), SUB, number),
               ("　·　SL ", SUB, label), (money(inn["sl"]), SUB, number)]
        if x + self._pieces_width(row) > w:   # narrow (side panel): shorter separators
            row = [(t.replace("　·　", " · "), c, f) for t, c, f in row]
        self._pieces(p, x, h - 22, 20, row)
        p.end()
