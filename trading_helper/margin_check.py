"""保證金用量檢查（只讀試算表，不碰平台）。

運算區 A31:B33 由試算表依目前的考試商、商品、階段帶出：
  B31 目前槓桿（1:N 或 N）、B32 保證金上限、B33 提醒線（上限 × 85%）；
  B43 每手每點金額（黃金 100、指數 1）。

用量 ＝ 場內手數 × 即時價 × 每點每手金額 ÷（場內餘額 × 槓桿）。
  即時價：按下去的當下，從開著的 MT5 只讀報價（不用表上的 D6，也不寫表）；
  MT5 讀不到 → 改讀場內 cTrader 下單面板的「當日最高價」（只讀，偏保守）。
  超過上限 → 不能填入／進場；過提醒線 → 照常進場，完成後跳視窗提醒；
  槓桿留空 → 擋下（官方沒寫的考試商就不能打這個商品）；
  兩個都讀不到 → 照常進場，完成後跳視窗說這筆沒檢查。
試算表還沒有這三列（A31 不是「目前槓桿」）或資料不足 → 不檢查，只記紀錄，
跟改之前完全一樣。
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from .models import without_commas

# 主要計算區 E8／C6 跟 運算區 一起、同一次讀（B31 會照 E8 查槓桿級距）。
MARGIN_SHEET_REFERENCES = {"運算區": ("A31", "B31", "A32", "B32", "A33", "B33", "B43"),
                           "主要計算區": ("E8", "C6")}
LEVERAGE_LABEL = "目前槓桿"
QUOTE_FRESH_SECONDS = 5.0      # a quote older than this is not "live"
QUOTE_RETRY_SECONDS = 3.0      # look for a (re)opened MT5 this often
QUOTE_INTERVAL = 0.25          # margin needs no tick-by-tick stream
QUOTE_WARMUP_SECONDS = 3.0     # a just-started MT5 link needs about 1 s
LIVE_PRICE = "即時價"
DAY_HIGH_PRICE = "cTrader 當日最高價"
CTRADER_HIGH_ID = "Resources_ResourceDictionaryTemplates__QuoteTextBlock_High_AId"


@dataclass(frozen=True)
class MarginCheck:
    state: str                    # skip / blank / changed / noprice / over / near / ok
    reason: str = ""
    usage: Decimal | None = None  # 0.455 = 45.5%
    limit: Decimal | None = None
    line: Decimal | None = None
    leverage: Decimal | None = None
    lot: Decimal | None = None
    price: Decimal | None = None
    per_point: Decimal | None = None
    balance: Decimal | None = None
    label: str = ""
    price_source: str = LIVE_PRICE


def _number(value) -> Decimal | None:
    text = without_commas(value if value is not None else "").strip()
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def parse_leverage(value) -> Decimal | None:
    """「1:30」「1:7.4」「30」→ 30 / 7.4 / 30；空白或看不懂 → None。"""
    text = str(value if value is not None else "").replace(" ", "").replace("：", ":")
    if ":" in text:
        head, _, text = text.partition(":")
        if _number(head) != 1:
            return None
    number = _number(text)
    return number if number is not None and number > 0 else None


def parse_percent(value) -> Decimal | None:
    """「20%」→ 0.2；沒有 % 的數字 ≤ 1 當成比例，> 1 當成百分比。"""
    text = without_commas(value if value is not None else "").strip()
    if text.endswith("%"):
        number = _number(text[:-1])
        return None if number is None else number / 100
    number = _number(text)
    if number is None:
        return None
    return number / 100 if number > 1 else number


def percent_text(value: Decimal | None) -> str:
    if value is None:
        return "—"
    return f"{(value * 100).quantize(Decimal('0.1'))}%"


def check_margin(calc, *, label: str, per_point, lot, price, balance,
                 price_source: str = LIVE_PRICE) -> MarginCheck:
    """calc: 運算區 values by cell. per_point: $ per 1.00 move per lot."""
    calc = calc or {}
    if not str(calc.get("A31", "")).strip().startswith(LEVERAGE_LABEL):
        return MarginCheck("skip", "試算表還沒有槓桿欄位（運算區 A31:B33）", label=label)
    if per_point is None:
        return MarginCheck("skip", f"{label} 沒有每點金額，無法算保證金", label=label)
    leverage = parse_leverage(calc.get("B31"))
    limit = parse_percent(calc.get("B32"))
    line = parse_percent(calc.get("B33"))
    if leverage is None or limit is None or limit <= 0:
        return MarginCheck("blank", "試算表的槓桿或保證金上限是空的", label=label,
                           leverage=leverage, limit=limit)
    if line is None or line <= 0 or line > limit:
        line = limit * Decimal("0.85")
    if _number(price) is None or _number(price) <= 0:
        return MarginCheck("noprice", "讀不到即時價格", label=label,
                           leverage=leverage, limit=limit, line=line)
    lot, price, balance = _number(lot), _number(price), _number(balance)
    if lot is None or price is None or balance is None or lot <= 0 or price <= 0 or balance <= 0:
        return MarginCheck("skip", "試算表的手數或場內餘額不完整，無法算保證金",
                           label=label, leverage=leverage, limit=limit, line=line)
    per_point = Decimal(per_point)
    usage = lot * price * per_point / (balance * leverage)
    state = "over" if usage > limit else "near" if usage >= line else "ok"
    return MarginCheck(state, usage=usage, limit=limit, line=line, leverage=leverage,
                       lot=lot, price=price, per_point=per_point, balance=balance, label=label,
                       price_source=price_source)


def _plain(value: Decimal) -> str:
    text = f"{value.normalize():,f}"
    return text


def formula_text(check: MarginCheck) -> str:
    return (f"{_plain(check.lot)} 手 × {check.price_source} {_plain(check.price)}"
            f" × 每點 ${_plain(check.per_point)}"
            f" ÷（餘額 {_plain(check.balance)} × 槓桿 {_plain(check.leverage)}）。")


def block_message(check: MarginCheck) -> tuple[str, str, str] | None:
    """(title, text, informative) for a check that stops the fill, else None."""
    if check.state == "over":
        return ("超過保證金上限",
                f"{check.label} 保證金用量 {percent_text(check.usage)}，"
                f"超過上限 {percent_text(check.limit)}，不能進場。",
                formula_text(check) + "\n已停止，未送單。要進場請先在試算表降低手數。")
    if check.state == "changed":
        return ("試算表剛變過",
                f"{check.label} 場內手數：LAB 要填 {_plain(check.lot)} 手，"
                f"試算表現在是 {check.reason} 手，槓桿可能也跟著變了。",
                "已停止，未送單。請按「重新讀取」後再按一次。")
    if check.state == "blank":
        return ("沒有槓桿資料",
                f"這家考試商 {check.label} 的槓桿或保證金上限，試算表是空的，不能打。",
                "官方沒寫的就留空。已停止，未送單。\n要打的話，先在考試商分頁補上槓桿。")
    return None


def near_message(check: MarginCheck) -> tuple[str, str, str]:
    return ("保證金快到上限",
            f"這筆 {check.label} 保證金用量 {percent_text(check.usage)}，"
            f"過了提醒線 {percent_text(check.line)}（上限 {percent_text(check.limit)}）。",
            formula_text(check) + "\n價格再漲或手數再加，就可能超過上限、下一筆不能進場。")


def noprice_message(check: MarginCheck) -> tuple[str, str, str]:
    return ("沒有檢查保證金",
            f"讀不到 {check.label} 的價格（MT5 即時價、cTrader 當日最高價都沒有），"
            "這筆沒有算保證金用量。",
            "LAB 先用開著的 MT5 報價，讀不到再讀場內 cTrader 下單面板的當日最高價"
            "（都只讀，不會動平台）。\n"
            "請確認 MT5 有開著、報價列表裡有這個商品，或 cTrader 下單面板開著這個商品。")


def after_entry_message(check: MarginCheck) -> tuple[str, str, str] | None:
    """The notice shown once the fill / entry finished, else None."""
    if check is None:
        return None
    if check.state == "near":
        return near_message(check)
    if check.state == "noprice":
        return noprice_message(check)
    return None


def parse_quote_text(text) -> Decimal | None:
    """cTrader draws the last digit apart: 「27087.2 0」「53833. 0」「3823.01 」."""
    raw = "".join(str(text or "").split()).replace(",", "")
    number = _number(raw)
    return number if number is not None and number > 0 else None


def day_high_name_ok(symbol, name) -> bool:
    """The order panel shows THIS product (gold / an index), by its name."""
    from .demo_broker_port import CTRADER_DESCRIPTIONS
    from .products import gold_name, index_name_matches, index_product
    name = str(name or "").strip()
    if not name:
        return False
    wanted = str(symbol or "").strip().upper()
    if wanted in ("GOLD", "XAUUSD"):
        return name == CTRADER_DESCRIPTIONS["GOLD"] or gold_name(name)
    product = index_product(wanted)
    if product is None:
        return False
    return name == product.ctrader_description or index_name_matches(product, name)


def read_ctrader_day_high(handle, symbol) -> tuple[Decimal | None, str]:
    """READ-ONLY UIA (no click, focus or typing): the order panel's day High
    of `symbol`, only when the panel plainly shows that one product.
    Returns (price or None, what was seen)."""
    from pywinauto import Desktop
    from .uia_inventory import SYMBOL_DESCRIPTION_ID, fresh_controls
    root = Desktop(backend="uia").window(handle=int(handle))
    controls = fresh_controls(root, ("Text",), text_ids=(SYMBOL_DESCRIPTION_ID, CTRADER_HIGH_ID),
                              text_names=())
    return day_high_from_controls(controls, symbol)


def day_high_from_controls(controls, symbol) -> tuple[Decimal | None, str]:
    from .uia_inventory import SYMBOL_DESCRIPTION_ID
    names, highs = set(), set()
    for item in controls:
        if not item.is_visible():
            continue
        aid = str(item.element_info.automation_id)
        text = str(item.window_text() or "").strip()
        if aid == SYMBOL_DESCRIPTION_ID and text:
            names.add(text)
        elif aid == CTRADER_HIGH_ID and text:
            highs.add(text)
    if len(names) != 1 or not day_high_name_ok(symbol, next(iter(names))):
        shown = "、".join(sorted(names)) or "（看不到）"
        return None, f"cTrader 下單面板的商品是 {shown}"
    if len(highs) != 1:
        return None, "cTrader 下單面板看不到唯一的當日最高價"
    return parse_quote_text(next(iter(highs))), next(iter(names))


class LiveQuote:
    """Latest MT5 quote of one symbol, kept warm in the background.

    Uses the read-only MT5 sampler of price_gap (initialize / symbols_get /
    symbol_info_tick / shutdown in its own process; no order, no
    symbol_select). `factory=None` disables it (offscreen tests).
    """

    def __init__(self, factory=None, clock=time.time, monotonic=time.monotonic):
        self._factory = factory
        self._clock = clock
        self._monotonic = monotonic
        self._sampler = None
        self._symbol = ""
        self._started = -1e9

    def _alive(self) -> bool:
        sampler = self._sampler
        process = getattr(sampler, "_process", None)
        return process is not None and process.poll() is None

    def watch(self, symbol) -> None:
        """Keep quotes of `symbol` coming (restart on a new symbol or after
        MT5 was closed / opened)."""
        symbol = str(symbol or "").strip()
        if self._factory is None or not symbol:
            return
        since = self._monotonic() - self._started
        if symbol != self._symbol or (not self._alive() and since > QUOTE_RETRY_SECONDS):
            self.stop()
            self._symbol = symbol
            self._started = self._monotonic()
            self._sampler = self._factory(symbol)

    def price(self, symbol) -> Decimal | None:
        """The higher side (Ask) of a quote at most QUOTE_FRESH_SECONDS old."""
        self.watch(symbol)
        if str(symbol or "").strip() != self._symbol or self._sampler is None:
            return None
        rows = getattr(self._sampler, "rows", None) or []
        if not rows or self._clock() - rows[-1].get("t", 0) > QUOTE_FRESH_SECONDS:
            return None
        row = rows[-1]
        try:
            value = max(Decimal(str(row["bid"])), Decimal(str(row["ask"])))
        except (KeyError, InvalidOperation):
            return None
        return value if value.is_finite() and value > 0 else None

    def warming(self) -> bool:
        """The MT5 link was just started and may answer in a moment."""
        return (self._alive() and not self.error()
                and self._monotonic() - self._started < QUOTE_WARMUP_SECONDS)

    def error(self) -> str:
        return str(getattr(self._sampler, "error", "") or "")

    def stop(self) -> None:
        if self._sampler is not None:
            try:
                self._sampler.stop()
            except Exception:
                pass
        self._sampler = None


def mt5_quote_factory(symbol):
    from .price_gap import PriceGapSampler
    return PriceGapSampler(symbol, seconds=6 * 3600, keep=20, interval=QUOTE_INTERVAL)
