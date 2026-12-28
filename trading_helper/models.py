from __future__ import annotations

from dataclasses import dataclass
import re
from decimal import Decimal, InvalidOperation


class ValidationError(ValueError):
    pass


class NothingWritten(ValidationError):
    """Refused before anything was sent to the sheet: no result to confirm."""


class InvalidInternalTakeProfit(ValidationError):
    def __init__(self, display_values: dict[str, object] | None = None) -> None:
        super().__init__("場內止盈點數必須大於零。\n請確認並修改場內餘額。")
        # Raw sheet values remain display-only; no executable instruction exists.
        self.display_values = dict(display_values or {})


def without_commas(text: object) -> str:
    """The commas between thousands taken out (50,000.00), and the $ of a
    cell shown as money ($50,000.00, -$120.00). Any other comma
    stays, so the text is no number: 「0,40」 of a sheet that writes the decimal
    point as a comma was 40 lots, and a typed 「-6,5」 was -65 points."""
    # (a bookkeeper's minus: ($120.00), $(120.00))
    text = re.sub(r"^\s*\$?\s*\(\s*\$?\s*([\d.,]+)\s*\)\s*$", r"-\1", str(text))
    text = re.sub(r"^(\s*[-+~]?\s*)(?:US|NT)?\$\s*(?=[-+]?[\d.])", r"\1", text)
    if "," in text and re.fullmatch(r"[^\d,.]*[1-9]\d{0,2}(?:,\d{2,3})*,\d{3}(?:\.\d*)?[^\d,.]*", text):
        return text.replace(",", "")
    return text


DECIMAL_COMMA_TEXT = ("這份試算表用逗號當小數點（例如 0,40），LAB 不會讀也不會寫。請打開試算表的「檔案 → 設定」，"
                      "把「語言代碼」改成「台灣」，等數字變成 0.40 這種寫法，再按「重新讀取」。")


def _decimal(
    value: object,
    label: str,
    *,
    allow_zero: bool = False,
    absolute: bool = False,
    allow_negative: bool = False,
) -> Decimal:
    try:
        number = Decimal(without_commas(value).strip())
    except (InvalidOperation, AttributeError):
        shown = str(value if value is not None else "").strip()
        now = f"（現在是「{shown[:20]}」）" if shown else "（現在是空的）"
        todo = ""
        if shown.startswith("#"):
            todo = "試算表那一格的公式壞了，請打開試算表修好，再按「重新讀取」。"
        elif shown.startswith(("載入中", "Loading")):
            todo = "試算表還在計算，等幾秒再按「重新讀取」。"
        elif "," in shown and not re.search(r"\d,\d{3}\D", shown):
            todo = "小數點要用「.」：請打開試算表的「檔案 → 設定」，把「語言代碼」改成「台灣」。"
        elif shown:
            todo = "請把那一格改成單純的數字，不要加文字或單位。"
        raise ValidationError(f"{label} 必須是數字{now}。{todo}") from None
    if absolute:
        number = abs(number)
    if (number < 0 and not allow_negative) or (number == 0 and not allow_zero):
        raise ValidationError(f"{label} 必須大於零。")
    return number


def _internal_take_profit(value: object, display_values: dict[str, object]) -> Decimal:
    number = _decimal(value, "場內止盈點數", allow_zero=True, allow_negative=True)
    if number <= 0:
        raise InvalidInternalTakeProfit(display_values)
    return number


# What the 方向 cell of the sheet may hold.
DIRECTIONS = {
    "BUY": "BUY", "LONG": "BUY", "多": "BUY", "做多": "BUY", "買": "BUY", "買入": "BUY",
    "SELL": "SELL", "SHORT": "SELL", "空": "SELL", "做空": "SELL", "賣": "SELL", "賣出": "SELL",
}


@dataclass(frozen=True)
class SideValues:
    lot: Decimal
    sl_points: Decimal
    tp_points: Decimal


@dataclass(frozen=True)
class TradeInstruction:
    source_row: int
    status: str
    symbol: str
    sheet_direction: str
    internal: SideValues
    external: SideValues
    estimated_price: Decimal | None
    point_size: Decimal
    price_digits: int
    internal_entry_price: Decimal | None = None
    final_external_sl_price: Decimal | None = None
    final_external_tp_price: Decimal | None = None
    daily_pnl: Decimal | None = None
    internal_balance: Decimal | None = None
    original_sl_points: Decimal | None = None
    expected_sl_points: Decimal | None = None
    expected_sl_percent: Decimal | None = None
    # 指數：試算表 運算區 B46 點數倍數（黃金與舊表 None＝1）。
    point_multiplier: Decimal | None = None
    # 非美元指數（GER40、JPN225）：試算表換成美元的每手每點金額
    # （運算區 B43 場內、B51 場外）。其他商品 None。
    internal_usd_per_point: Decimal | None = None
    external_usd_per_point: Decimal | None = None
    # 平台每手每點美元跟試算表不同（LAB 在平台上核對過、記在方案）時：
    # 平台自己的值，和換算前試算表的手數。其他情況 None（照試算表）。
    internal_platform_usd: Decimal | None = None
    external_platform_usd: Decimal | None = None
    internal_sheet_lot: Decimal | None = None
    external_sheet_lot: Decimal | None = None

    @property
    def internal_direction(self) -> str:
        return self.sheet_direction

    @property
    def external_direction(self) -> str:
        return "SELL" if self.sheet_direction == "BUY" else "BUY"

    @classmethod
    def from_mapping(cls, row_number: int, values: dict[str, object]) -> "TradeInstruction":
        raw_direction = str(values.get("direction", "")).strip()
        direction = DIRECTIONS.get(raw_direction.upper())
        if direction is None:
            now = f"「{raw_direction[:12]}」" if raw_direction else "空白"
            raise ValidationError(
                f"方向必須是 BUY／SELL、多／空，或做多／做空，試算表現在是{now}。"
                "如果貼的不是交易用的試算表，請到「編輯 → 試算表設定」換網址。"
            )
        symbol = str(values.get("symbol", "")).strip()
        if not symbol:
            raise ValidationError("商品代碼不可空白。")

        estimated_raw = str(values.get("estimated_price", "")).strip()
        entry_raw = str(values.get("internal_entry_price", "")).strip()
        final_sl_raw = str(values.get("final_external_sl_price", "")).strip()
        final_tp_raw = str(values.get("final_external_tp_price", "")).strip()
        daily_pnl_raw = str(values.get("daily_pnl", "")).strip()
        balance_raw = str(values.get("internal_balance", "")).strip()
        original_sl_points_raw = str(values.get("original_sl_points", "")).strip()
        expected_sl_points_raw = str(values.get("expected_sl_points", "")).strip()
        expected_sl_percent_raw = str(values.get("expected_sl_percent", "")).strip()
        multiplier_raw = str(values.get("point_multiplier", "") or "").strip()
        internal_usd_raw = str(values.get("internal_usd_per_point", "") or "").strip()
        external_usd_raw = str(values.get("external_usd_per_point", "") or "").strip()
        point_size_raw = values.get("point_size", "0.0001")
        digits_raw = str(values.get("price_digits", "5")).strip() or "5"

        return cls(
            source_row=row_number,
            status=str(values.get("status", "")).strip(),
            symbol=symbol,
            sheet_direction=direction,
            internal=SideValues(
                _decimal(values.get("internal_lot"), "場內手數"),
                _decimal(
                    values.get("internal_sl_points"),
                    "場內止損點數",
                    allow_negative=True,
                ),
                _internal_take_profit(values.get("internal_tp_points"),
                                      {**values, "direction": direction, "symbol": symbol}),
            ),
            external=SideValues(
                _decimal(values.get("external_lot"), "場外手數"),
                _decimal(
                    values.get("external_sl_points"),
                    "場外止損點數",
                    allow_negative=True,
                ),
                _decimal(values.get("external_tp_points"), "場外止盈點數"),
            ),
            estimated_price=_decimal(estimated_raw, "估算價格") if estimated_raw else None,
            point_size=_decimal(point_size_raw, "每點價格"),
            price_digits=int(digits_raw),
            internal_entry_price=_decimal(entry_raw, "Internal Entry Price") if entry_raw else None,
            final_external_sl_price=_decimal(final_sl_raw, "Final External SL price") if final_sl_raw else None,
            final_external_tp_price=_decimal(final_tp_raw, "Final External TP price") if final_tp_raw else None,
            daily_pnl=_decimal(
                daily_pnl_raw,
                "每日獲利/虧損",
                allow_zero=True,
                allow_negative=True,
            ) if daily_pnl_raw else None,
            internal_balance=_decimal(
                balance_raw,
                "場內餘額",
                allow_zero=True,
            ) if balance_raw else None,
            original_sl_points=_decimal(
                original_sl_points_raw,
                "原本止損點數",
                allow_zero=True,
                allow_negative=True,
            ) if original_sl_points_raw else None,
            expected_sl_points=_decimal(
                expected_sl_points_raw,
                "預期止損點",
                allow_zero=True,
                allow_negative=True,
            ) if expected_sl_points_raw else None,
            expected_sl_percent=_decimal(
                expected_sl_percent_raw,
                "預期止損%",
                allow_zero=True,
                allow_negative=True,
            ) if expected_sl_percent_raw else None,
            point_multiplier=_decimal(
                multiplier_raw, "點數倍數"
            ) if multiplier_raw else None,
            internal_usd_per_point=_decimal(
                internal_usd_raw, "場內每手每點美元"
            ) if internal_usd_raw else None,
            external_usd_per_point=_decimal(
                external_usd_raw, "場外每手每點美元"
            ) if external_usd_raw else None,
        )

    def estimated_prices(
        self,
        direction: str,
        side: SideValues,
        base_price: Decimal | None = None,
    ) -> tuple[Decimal, Decimal]:
        price = base_price if base_price is not None else self.estimated_price
        if price is None:
            raise ValidationError(
                "無法取得 MT5 目前價格，也沒有設定備用估算價格。"
            )
        # Sheet SL/TP values are price distances. cTrader converts them to
        # platform points separately; MT5 adds/subtracts them from Ask directly.
        sl_distance = abs(side.sl_points)
        tp_distance = side.tp_points
        if direction == "BUY":
            return price - sl_distance, price + tp_distance
        return price + sl_distance, price - tp_distance

    def format_price(self, value: Decimal) -> str:
        return f"{value:.{self.price_digits}f}"
