from __future__ import annotations

import re
import time
from collections import Counter
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from .config import (
    ctrader_learned, ctrader_learned_key, ctrader_mode_for_profile,
    set_ctrader_learned,
)
from .models import SideValues, TradeInstruction
from .products import (
    gold_code,
    contract_record, platform_contract, foreign_money_reading, index_currency_block,
    index_product,
    learned_contract, lot_for_contract, same_contract, sheet_contract,
    usd_per_point, pickable_index_code, load_position_codes,
)
from .test_mode import active_test_symbol_override, effective_test_symbol
from .phase_timing_report import timed_call, timed_phase
from .uia_inventory import fresh_controls, ACCOUNT_ID
from .windows import (
    MODIFY_RETYPES,
    AutomationError,
    CalibrationMismatchError,
    EmergencyController,
    EmergencyStopped,
    WindowController,
    mt5_title_account,
    mt5_title_code,
)


Log = Callable[[str], None]

REQUIRED_POINTS = {
    "GooeyTrade": [
        "lot_input",
        "sl_checkbox",
        "sl_input",
        "tp_checkbox",
        "tp_input",
    ],
    "cTrader": [
        "lot_input",
        "sl_checkbox",
        "sl_input",
        "tp_checkbox",
        "tp_input",
    ],
    "MT5": ["lot_input", "sl_input", "tp_input"],
    "BYBIT MT5": ["lot_input", "sl_input", "tp_input"],
    "原版MT5": ["lot_input", "sl_input", "tp_input"],
}

MAX_MT5_QUOTE_SPREAD_RATIO = Decimal("0.01")
# More lots than this on one cTrader order: an unreadable money row is most
# likely the platform refusing the size (its per-order maximum).
LOT_LIMIT_HINT = Decimal("100")


def restore_dropped_thousands(bid: Decimal, ask: Decimal):
    """MT5 shows 「1 646.42」 with the 「1」 in a small font; OCR sometimes
    drops it on ONE side (seen: Bid 644.44 / Ask 1647.37). When only the
    thousands are missing, put back the other side's thousands - and only
    if Bid / Ask are then within 1 % of each other. Returns (bid, ask) or
    None when nothing is to restore."""
    def spread_ok(low: Decimal, high: Decimal) -> bool:
        low, high = min(low, high), max(low, high)
        return (high - low) / ((high + low) / 2) <= MAX_MT5_QUOTE_SPREAD_RATIO

    if spread_ok(bid, ask):
        return None
    bid_short = bid < ask
    short, long_ = (bid, ask) if bid_short else (ask, bid)
    if not (0 < short < 1000 <= long_):
        return None
    thousands = int(long_) // 1000 * 1000
    for prefix in (thousands, thousands - 1000):
        fixed = short + prefix
        if prefix > 0 and spread_ok(fixed, long_):
            return (fixed, ask) if bid_short else (bid, fixed)
    return None


def note_quote_quick(text: str) -> None:
    """Why an MT5 quick quote read failed, kept in diagnostics (tests stub it)."""
    try:
        from .config import APP_DIR
        with open(APP_DIR / "diagnostics" / "mt5-quote-quick.log", "a",
                  encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%m-%d %H:%M:%S')} {text}\n")
    except Exception:
        pass

TRADINGVIEW_REQUIRED_POINTS = [
    "auto_scale_button",
    "long_tool",
    "short_tool",
    "position_placement",
    "entry_input",
    "sl_input",
    "tp_input",
    "confirm_button",
]


# Seconds to wait for the MT5 order window after one New order click.
MT5_ORDER_WINDOW_WAIT = 8.0
# Pause after MT5 comes to the front, before New order is clicked.
MT5_FRONT_SETTLE = 0.35

class CTraderDecimalInputSuggestion(AutomationError):
    """Two confirmed truncated decimal writes; let GUI offer opt-in.

    The fill operation MUST stop here. No automatic mode change, retry,
    broker order submission, or cross-side continuation is performed.
    """
    def __init__(self, role_text: str, label: str, expected: str, actual: str):
        self.role_text = role_text
        self.label = label
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"{role_text} cTrader {label}連續兩次輸入小數後只保留整數部分："
            f"預期 {expected}、讀回 {actual}。已停止填寫。"
        )


class ContractConverted(AutomationError):
    """This platform's money per point per lot differs from the sheet's by a
    clean power of ten. The right one is remembered for this 方案 (and bound
    account); the lots must be made for it before anything is typed again.
    Raised before any order click - nothing was sent. The GUI rebuilds the
    instruction with the platform's lots and fills once more by itself."""

    def __init__(self, message: str, *, role: str, platform: str,
                 symbol: str, contract: Decimal, sheet_lot, lot):
        self.role, self.platform, self.symbol = role, platform, symbol
        self.contract, self.sheet_lot, self.lot = contract, sheet_lot, lot
        self.fill_request = None
        super().__init__(message)


class PlatformAutomation:
    def __init__(
        self,
        config: dict[str, Any],
        windows: WindowController,
        emergency: EmergencyController,
        log: Log,
        profile_name: str = "",
    ):
        self.profile_name = profile_name
        self.config = config
        self.windows = windows
        self.emergency = emergency
        self.log = log
        # Only a successful full-side UI readback can authorize a matching
        # final pre-click SL/TP comparison. A new fill attempt invalidates it.
        self._last_verified_fills: dict[tuple[str, str], dict[str, Any]] = {}
        # What a cTrader showed on screen for one symbol (its pip, an index's
        # full name), kept per 方案. The GUI sets learned_callback to store it
        # on its own thread; without one it goes straight into the config.
        self.learned_callback: Callable[[dict[str, str]], None] | None = None
        self._learned_session: dict[tuple[str, str], str] = {}
        # (platform, role) -> product the platform was switched to by a fill
        # (shown once with the entry result, then cleared).
        self.switched_products: dict[tuple[str, str], str] = {}
        # (platform, role) -> (cTrader window, product its order panel showed
        # at the last check): gold is not checked twice while unchanged.
        self.product_seen: dict[tuple[str, str], tuple] = {}
        # (platform, role) -> what the running fill's product check answered.
        self._product_checks: dict[tuple[str, str], str] = {}
        # A 場內 fill price -> the two brokers' price gap measured when that
        # position was entered (None: not kept). Set by the GUI.
        self.kept_index_offset: Callable[[str, Decimal, str], Decimal | None] | None = None

    @property
    def config(self) -> dict[str, Any]:
        return self._config

    @config.setter
    def config(self, config: dict[str, Any]) -> None:
        self._config = config           # another 方案, too: its cTrader codes
        load_position_codes(config)

    def _learned_key(self, kind, platform, role, symbol):
        return (kind, ctrader_learned_key(
            self.profile_name,
            self.config.get("sheet", {}).get("spreadsheet_url", ""),
            platform, role, symbol,
        ))

    def learned_ctrader(self, kind, platform, role, symbol) -> str:
        """A pip / full name confirmed on this side's screen before ("")."""
        key = self._learned_key(kind, platform, role, symbol)
        if key in self._learned_session:
            return self._learned_session[key]
        return ctrader_learned(
            self.config, self.profile_name, kind, platform, role, symbol
        )

    def _verified_contract(self, profile, platform, role, symbol) -> Decimal | None:
        """Money per point per lot checked earlier on this platform, for this
        方案 / side / symbol and the SAME bound account (else None)."""
        account = str((profile or {}).get("account_number", {}).get(role, "") or "")
        return learned_contract(
            self.learned_ctrader("contract", platform, role, symbol), account)

    def _remember_contract(self, profile, platform, role, symbol, value) -> None:
        known = self._verified_contract(profile, platform, role, symbol)
        if known is not None and known == Decimal(str(value)):
            return
        account = str((profile or {}).get("account_number", {}).get(role, "") or "")
        self.learn_ctrader("contract", platform, role, symbol,
                           contract_record(value, account))

    def _contract_differs(self, *, role, platform, role_text, instruction,
                          side, measured, size, profile, where) -> None:
        """The platform's money per point per lot is not the one these lots
        were made for (a value the platform itself confirmed): remember it
        and raise ContractConverted - the lots are remade for it and filled
        again (2026-12-10: adapt, do not stop). Stops only when no lot
        amount fits (it would be 0 lots or far off the sheet's money)."""
        symbol = instruction.symbol
        label = _product_label(symbol)
        currency = foreign_money_reading(symbol, measured, size)
        if currency:
            raise AutomationError(
                f"{role_text} {platform} {label}{where}每手每點 ${_money_text(measured)}"
                f"看起來是{currency}金額、不是美元，不能拿來換算；已停止，未送單。"
            )
        real = platform_contract(measured, size)
        if real is None:
            raise AutomationError(
                f"{role_text} {platform} {label}{where}讀到的每手每點金額不合理"
                f"（${_money_text(measured)}），已停止，未送單。"
            )
        sheet = sheet_contract(instruction, role)
        sheet_lot = getattr(instruction, f"{role}_sheet_lot", None) or side.lot
        lot = lot_for_contract(sheet_lot, sheet, real) if sheet else None
        if lot is None:
            raise AutomationError(
                f"{role_text} {platform} {label} 每手每點是 ${_money_text(real)}"
                f"（試算表用 ${_money_text(sheet)}），{_plain(sheet_lot)} 手換算後"
                "會小於 0.01 手或差太多；已停止，未送單。"
            )
        self._remember_contract(profile, platform, role, symbol, real)
        raise ContractConverted(
            f"{role_text} {platform} {label} 1 手每點是 ${_money_text(real)}，"
            f"試算表算的是 ${_money_text(sheet)}：手數 {_plain(sheet_lot)} → {_plain(lot)}"
            "（虧損金額跟試算表一樣），已記在這個方案。",
            role=role, platform=platform, symbol=str(symbol), contract=real,
            sheet_lot=sheet_lot, lot=lot,
        )

    def learn_ctrader(self, kind, platform, role, symbol, value) -> None:
        self._learned_session[
            self._learned_key(kind, platform, role, symbol)
        ] = str(value)
        callback = self.learned_callback
        if callback is None:
            set_ctrader_learned(
                self.config, self.profile_name, kind, platform, role,
                symbol, str(value),
            )
            return
        callback({
            "profile_name": self.profile_name,
            "sheet_url": self.config.get("sheet", {}).get(
                "spreadsheet_url", ""
            ),
            "kind": kind, "platform": platform, "role": role,
            "symbol": str(symbol).strip().upper(), "value": str(value),
        })

    def _mt5_product_ready(self, port, platform, role, main, role_text) -> None:
        """MT5 opens a new order on the chart in front. An order window left
        open on another product is closed (like its X: nothing is sent) and
        this product's chart is brought to the front. No chart for it: LAB
        opens one; when MT5 does not have the product, stop and say so."""
        symbol = port.switch_symbol()
        label = product_name(symbol)
        _, wrong = port.wrong_mt5_order_dialogs(platform, role)
        for dialog in wrong:
            self.windows.close_dialog(dialog.handle)
            self.log(f"{role_text} MT5 開著的訂單視窗是別的商品（{dialog.title}），已關掉，沒有下單。")
        switched = self.windows.mt5_show_chart(
            main, port.mt5_symbol_matcher(symbol),
            f"{role_text} MT5 沒有 {label} 的圖表，也沒辦法自動開一個；"
            f"請先在 MT5 開一個 {label} 圖表（任何週期都可以）。")
        if switched:
            self.log(f"{role_text} MT5 已切到 {switched} 圖表，新訂單會用這個商品。")
            self.switched_products[(platform, role)] = switched

    def _mt5_close_left_modify(self, main, side: str, keep: str = "") -> None:
        """A 「修改持倉」 window left open locks MT5 behind it: New Order and
        the position list do not answer. Closed first, nothing is changed."""
        close = getattr(self.windows, "mt5_close_left", None)
        if close is None or not isinstance(self.windows, WindowController):
            return
        if close(main, keep=keep):
            self.log(f"{side} MT5 的修改持倉視窗還開著，已先關掉（沒有改到任何東西）。")

    def _ctrader_product_ready(self, platform, role, window, symbol, role_text) -> str:
        """The order panel must show this product before anything is typed:
        "checked" (it did), "switched" (LAB picked it from the panel's
        product search and its full name then checked), "" (the product
        check is off). Never touches the chart (one-click buy / sell there)."""
        from .demo_broker_port import DemoUiBrokerPort, WrongProductError
        port = DemoUiBrokerPort(self, self.log)
        port.set_expected_symbol(symbol)
        target = port.switch_symbol()
        if not target:
            return ""
        if (index_product(target) is None
                and getattr(self, "product_seen", {}).get((platform, role)) == (window.handle, target)):
            # This window showed this product at the last check: no extra
            # UIA read (about 1 s). The name is read again with the filled
            # form (fill) and at Send. An index is always read: the panel
            # follows the chart he clicks, mostly back to gold.
            return "unchanged"
        controls = port._fresh_form_controls(window)
        try:
            port._verify_instrument(platform, role, window, _controls=controls)
            return "checked"
        except WrongProductError:
            pass
        label = product_name(target)
        self.log(f"{role_text} cTrader 下單面板不是 {label}，自動切換商品。")
        codes, index = port.ctrader_symbol_codes(platform, role, target), index_product(target)
        tried, others = "、".join(codes), []
        while codes:
            picked = self.windows.ctrader_pick_symbol(
                window, codes, near=_symbol_name_box(controls),
                like=(lambda code: pickable_index_code(code, index)) if index is not None else None)
            # Nothing picked: a slow cTrader may have taken the last click late.
            controls, other = self._ctrader_panel_after_pick(port, platform, role, window)
            if not other:
                if picked:
                    self.learn_ctrader("code", platform, role, target, picked)
                self.log(f"{role_text} cTrader 已切到 {picked or label}，商品名稱核對成功。")
                self.switched_products[(platform, role)] = picked or label
                return "switched"
            if not picked:
                break
            # This broker lists something else under that code: the next one.
            others += [other] if other not in others else []
            codes = codes[codes.index(picked) + 1:]
        why = (f"找到的是{'、'.join(others)}，LAB 不確定是不是 {label}" if others
               else f"用 {tried} 都搜尋不到")
        raise AutomationError(
            f"{role_text} cTrader 自動切換商品沒有成功（{why}）；"
            f"請在 cTrader 右邊下單面板手動選 {label}，再按一次。沒看到下單面板的話，先把它打開、"
            "停在「Market」分頁。自己選好了還是跳這個，請截圖給做這個程式的人。")

    def _ctrader_panel_after_pick(self, port, platform, role, window):
        """(the panel's fields, "" or 「the name」 of what is there instead).
        The panel redraws its name a moment after the pick."""
        from .demo_broker_port import WrongProductError
        deadline = time.monotonic() + 2.0
        while True:
            controls = port._fresh_form_controls(window)
            try:
                port._verify_instrument(platform, role, window, _controls=controls)
                return controls, ""
            except WrongProductError as exc:
                if time.monotonic() >= deadline:
                    shown = re.search("「[^」]+」", str(exc))
                    return controls, shown.group() if shown else "別的商品"
                time.sleep(0.25)

    def _ctrader_still_this_product(self, platform, role, window, symbol, batch) -> None:
        """The form just read back must be this product's, before its numbers
        are believed (a pip / money per lot remembered from another product's
        panel would remake the lots 100x). Uses the names of that same read;
        only a doubt is read again. WrongProductError: see fill."""
        texts = batch.get("panel_texts") if isinstance(batch, dict) else None
        if texts is None:
            return                               # an adapter without them
        from .demo_broker_port import DemoUiBrokerPort, WrongProductError
        port = DemoUiBrokerPort(self, self.log)
        port.set_expected_symbol(symbol)
        if not port.switch_symbol():
            return                               # the product check is off
        try:
            port._verify_instrument(platform, role, window, _controls=texts)
        except WrongProductError:
            port._verify_instrument(platform, role, window,
                                    _controls=port._fresh_form_controls(window))

    def _ctrader_on_other_product(self, platform, role, symbol, problem) -> bool:
        """Did this fill stop because cTrader's order panel had gone to another
        product (he clicked another chart since the last check)?"""
        from .demo_broker_port import DemoUiBrokerPort, WrongProductError
        checked = self._product_checks.get((platform, role), "")
        if not checked or isinstance(problem, (EmergencyStopped, ContractConverted)):
            return False
        if isinstance(problem, WrongProductError):
            return True
        if checked != "unchanged":
            return False                         # its name was read just before typing
        try:
            port = DemoUiBrokerPort(self, self.log)
            port.set_expected_symbol(symbol)
            window = self._window_for_point(
                self.config["platforms"][platform], role,
                self.config["platforms"][platform]["points"]["lot_input"])
            port._verify_instrument(platform, role, window,
                                    _controls=port._fresh_form_controls(window))
        except WrongProductError:
            return True
        except Exception:
            return False                         # the first reason is the one to show
        return False

    def fill(
        self,
        platform: str,
        role: str,
        instruction: TradeInstruction,
    ) -> None:
        """Type and read back one side; never sends. When cTrader's order panel
        turns out to show another product than at the last check, it is
        switched back and filled once more here - not by a second press."""
        self._product_checks.pop((platform, role), None)
        try:
            self._fill_side(platform, role, instruction)
            return
        except AutomationError as exc:
            if not self._ctrader_on_other_product(platform, role, instruction.symbol, exc):
                raise
        self.log(f"{'場內' if role == 'internal' else '場外'} {platform} 下單面板已經換成別的商品，"
                 "沒有送單；自動切回來重新填一次。")
        self._fill_side(platform, role, instruction)

    def _fill_side(
        self,
        platform: str,
        role: str,
        instruction: TradeInstruction,
    ) -> None:
        self.emergency.guard()
        self._last_verified_fills.pop((platform, role), None)
        self.switched_products.pop((platform, role), None)
        currency_block = index_currency_block(instruction)
        if currency_block:
            raise AutomationError(currency_block)
        profile = self.config["platforms"][platform]
        points = profile.get("points", {})
        required=list(REQUIRED_POINTS[platform])
        if _is_ctrader(platform):
            required.extend(("buy_button","sell_button"))
        missing = [name for name in required if name not in points]
        if missing:
            raise AutomationError(
                f"{platform} 尚未完成以下校準：{', '.join(missing)}"
            )
        if _is_mt5(platform):
            quote_keys = ("bid_price_left", "ask_price_right")
            present = [
                isinstance(points.get(key), dict) and bool(points[key])
                for key in quote_keys
            ]
            test_symbol = effective_test_symbol(instruction.symbol).strip().upper()
            if test_symbol in {"BTCUSD", "ETHUSD"} and not all(present):
                raise AutomationError(
                    f"LAB {test_symbol} 測試需要左右兩側報價校準；"
                    "不會使用單一舊校準點或表格估算價格代替。"
                )
            if any(present) and not all(present):
                missing_quotes = [
                    key for key, exists in zip(quote_keys, present) if not exists
                ]
                raise AutomationError(
                    "MT5 必須同時校準左側 Bid 與右側 Ask 報價；"
                    "目前缺少：" + "、".join(missing_quotes)
                )
        pattern = profile["window_title"][role]
        account = profile.get("account_number", {}).get(role, "")
        account_options = {"expected_account": account} if account else {}
        with timed_phase("定位平台主視窗", platform=platform, role=role):
            if _is_ctrader(platform) and isinstance(self.windows, WindowController):
                # Several cTrader windows: pick the one seen with the bound
                # account in the last minutes instead of reading every
                # window's account in the background (3-10 s). The account
                # is read again, fresh and in front, right below.
                from .windows import ACCOUNT_HINT_SECONDS, recent_display_account
                if account:
                    account_options["known_account"] = (
                        lambda handle: recent_display_account(handle, ACCOUNT_HINT_SECONDS))
                window = self.windows.find_calibrated_main(
                    pattern, points["lot_input"], platform=platform, **account_options
                )
            elif _is_mt5(platform) and isinstance(self.windows, WindowController):
                # A main-window calibration point lets the shared resolver
                # maximize/recheck the MT5 terminal before any modal is reused.
                main_point = next((
                    points[key]
                    for key in (
                        "new_order_button", "trade_tab", "positions_entry_price"
                    )
                    if isinstance(points.get(key), dict)
                ), None)
                if main_point is not None:
                    window = self.windows.find_calibrated_main(
                        pattern, main_point, platform=platform, **account_options
                    )
                else:
                    window = self.windows.find_broker_main(
                        pattern, platform=platform, **account_options
                    )
            else:
                window = self.windows.find(pattern)
        bound_window = window
        role_text = "場內" if role == "internal" else "場外"
        self.log(f"已找到{role_text} {platform} 視窗：{window.title}")
        if _is_ctrader(platform) and isinstance(self.windows, WindowController):
            window = bound_window = self._ctrader_to_front_first(
                platform, profile, role, window)
        if _is_ctrader(platform):
            with timed_phase("核對cTrader帳號", platform=platform, role=role):
                self._verify_ctrader_account(platform, profile, role, window)
            with timed_phase("切換cTrader持倉分頁", platform=platform, role=role):
                from .demo_broker_port import DemoUiBrokerPort
                DemoUiBrokerPort(self, self.log).refresh_ctrader_positions_tab(window)

        mt5_order_window = None
        should_open_panel = _is_mt5(platform) or profile.get(
            "open_panel_before_fill"
        )
        if _is_mt5(platform):
            # Reuse an already-open, independently verified native order modal.
            # Waiting for a foreground-window CHANGE falsely fails when
            # the same MT5 order window was open before this fill began.
            from .demo_broker_port import DemoUiBrokerPort
            port = DemoUiBrokerPort(self, self.log)
            port.set_expected_symbol(instruction.symbol)
            self._mt5_close_left_modify(bound_window, role_text)
            if isinstance(self.windows, WindowController) and port.switch_symbol():
                with timed_phase("核對MT5圖表商品", platform=platform, role=role):
                    self._mt5_product_ready(port, platform, role, bound_window, role_text)
            with timed_phase("尋找已開啟的MT5訂單視窗", platform=platform, role=role):
                _, mt5_order_window = port._form_window(
                    platform, role, allow_absent=True
                )
            if mt5_order_window is not None:
                self.log(
                    f"{role_text} {platform} 新訂單視窗已開啟，"
                    "沿用現有視窗，不重複點擊新訂單。"
                )
            else:
                if "new_order_button" not in points:
                    raise AutomationError(
                        f"{role_text} MT5 新訂單視窗未開啟且尚未校準新訂單按鈕。請到「編輯」按「校準 MT5」做 ①。"
                    )
                with timed_phase("開啟並確認MT5訂單視窗", platform=platform, role=role):
                    # Bring MT5 to the front first and give it a moment to
                    # draw (a just-opened terminal repaints slowly), so the
                    # New order click never lands while another window still
                    # shows there.
                    if isinstance(self.windows, WindowController):
                        bound_window = self.windows.focus(bound_window)
                        time.sleep(MT5_FRONT_SETTLE)
                    self.windows.click(bound_window, points["new_order_button"])
                    # A terminal that was just started opens its first order
                    # window slowly (seen: >2.5 s, warm ~1 s). Only re-read;
                    # New order is never clicked twice.
                    deadline = time.monotonic() + MT5_ORDER_WINDOW_WAIT
                    last_error = None
                    other_since = picked = None
                    while time.monotonic() < deadline:
                        self.emergency.guard()
                        try:
                            _, mt5_order_window = port._form_window(
                                platform, role, allow_absent=True
                            )
                        except AutomationError as exc:
                            # A newly created modal can initially have an
                            # incomplete title/geometry. Only repeat reads;
                            # never click New order a second time or fill an
                            # unverified/wrong-symbol dialog.
                            last_error = exc
                            mt5_order_window = None
                        if mt5_order_window is not None:
                            break
                        if last_error is not None and picked is None and isinstance(self.windows, WindowController):
                            # It is there, but not this product (its title
                            # may still be on its way): chosen once, looked
                            # for again only while nothing could be chosen.
                            other_since = other_since or time.monotonic()
                            if time.monotonic() - other_since >= 0.5:
                                other_since = time.monotonic()
                                picked = port.pick_mt5_order_symbol(platform, role) or None
                                if picked:
                                    self.log(f"{role_text} MT5 新訂單打開的是別的商品，已改選 {picked}。")
                                    self.switched_products[(platform, role)] = picked
                        time.sleep(0.05)
                    if mt5_order_window is None:
                        other = port.other_mt5_order_product(platform, role) if last_error is not None else ""
                        if other:
                            raise AutomationError(
                                f"{role_text} MT5 按新訂單打開的是 {other}，不是 {product_name(instruction.symbol)}，"
                                "沒辦法自動換過去，已停止，沒有下單。"
                                "請在 MT5 按 Ctrl+O 打開設定，「交易」那一頁的「交易品種」選「自動」"
                                "（英文是 Trade → Symbol → Automatic），再試一次。"
                            ) from last_error
                        raise AutomationError(
                            f"{role_text} MT5 點擊新訂單後未找到唯一、"
                            "商品與校準尺寸均符合的訂單視窗；"
                            "不以主視窗或過時標題代替，已停止填寫。"
                            "請在 MT5 按 F9 看新訂單會不會打開：打不開多半是還沒有商品圖表，"
                            "或用唯讀（投資者）密碼登入；打得開就到「編輯」重新校準 MT5 的 ①②。"
                        ) from last_error
            self.log(f"{role_text} {platform} 訂單視窗：{mt5_order_window.title}")
            if (isinstance(self.windows, WindowController)
                    and not active_test_symbol_override()):
                with timed_phase("唯讀核對MT5商品規格", platform=platform, role=role):
                    self._check_mt5_symbol_spec(
                        role_text, window, mt5_order_window, instruction,
                        getattr(instruction, role), role=role,
                        platform=platform, profile=profile,
                    )
        elif should_open_panel and "new_order_button" in points:
            panel_is_open = self.windows.point_window_exists(
                profile, role, points["lot_input"]
            )
            if panel_is_open:
                self.log(f"{platform} 下單面板已開啟，直接填入。")
            else:
                self.log(f"正在開啟 {platform} 下單面板。")
                opener_window = self._window_for_point(
                    profile, role, points["new_order_button"]
                )
                self.windows.click(opener_window, points["new_order_button"])
                self.windows.wait_for_point_window(
                    profile, role, points["lot_input"], timeout=3.0
                )

        product_checked = ""   # cTrader: the product checked (and switched) before typing
        side: SideValues = getattr(instruction, role)
        direction = (
            instruction.internal_direction
            if role == "internal"
            else instruction.external_direction
        )
        if _is_ctrader(platform):
            direction_point = (
                "buy_button" if direction == "BUY" else "sell_button"
            )
            if direction_point not in points:
                raise AutomationError(
                    "cTrader 尚未校準"
                    f"{'買入' if direction == 'BUY' else '賣出'}方向按鈕。"
                )
            direction_window = self._window_for_point(
                profile, role, points[direction_point]
            )
            # Every calibrated box below sits in cTrader's scrollable order
            # panel: put it back at the top first (a no-op when it is).
            panel_to_top = getattr(
                self.windows, "ctrader_order_panel_to_top", None
            )
            if panel_to_top is not None:
                with timed_phase(
                    "核對cTrader下單面板位置", platform=platform, role=role
                ):
                    if panel_to_top(direction_window, points[direction_point]):
                        self.log(
                            f"{role_text} cTrader 右邊下單面板被往下捲了，"
                            "已自動捲回最上面。"
                        )
            if isinstance(self.windows, WindowController):
                with timed_phase("核對cTrader下單商品", platform=platform, role=role):
                    product_checked = self._ctrader_product_ready(
                        platform, role, direction_window, instruction.symbol, role_text)
                self._product_checks[(platform, role)] = product_checked
                if product_checked == "switched" and panel_to_top is not None:
                    panel_to_top(direction_window, points[direction_point])
            self.log(
                f"正在選擇{role_text} cTrader "
                f"{'買入' if direction == 'BUY' else '賣出'}方向。"
            )
            with timed_phase("選擇cTrader進場方向", platform=platform, role=role):
                self.windows.click(direction_window, points[direction_point])
        current_price = None
        if _is_mt5(platform):
            bid_key, ask_key = "bid_price_left", "ask_price_right"
            if bid_key in points and ask_key in points:
                price_window = mt5_order_window or self._window_for_point(
                    profile, role, points[ask_key]
                )
                if (isinstance(self.windows, WindowController)
                        and mt5_order_window is not None):
                    with timed_phase("MT5 報價唯讀連線", platform=platform, role=role):
                        current_price = self._mt5_api_quote(
                            window, mt5_order_window, instruction, direction, role_text)
                if current_price is None:
                    with timed_phase("OCR讀取MT5左右報價", platform=platform, role=role):
                        current_price = self._read_mt5_quote_pair(
                            price_window,
                            points[bid_key],
                            points[ask_key],
                            instruction,
                            direction,
                            role_text,
                        )
            elif "ask_price" in points:
                # Compatibility path for non-BTC instructions using profiles
                # saved before separate Bid/Ask calibration was introduced.
                price_window = mt5_order_window or self._window_for_point(
                    profile, role, points["ask_price"]
                )
                current_price = self._read_mt5_reference_price(
                    price_window, points["ask_price"], instruction, role_text
                )
            elif instruction.estimated_price is None:
                raise AutomationError(
                    "MT5 尚未校準左右報價，也沒有設定備用估算價格。"
                )
            else:
                self.log(f"{role_text} MT5 的 Bid／Ask 還沒校準，這次的止損止盈用試算表的估算價格算。")
        if _is_mt5(platform):
            with timed_phase("填入MT5手數", platform=platform, role=role):
                self._fill_field(
                    profile,
                    role,
                    points,
                    role_text,
                    platform,
                    "lot_input",
                    "手數",
                    _plain(side.lot),
                    forced_window=mt5_order_window,
                )
        ctrader_uses_point_size = (
            self._ctrader_uses_point_size(platform, profile, role, points)
            if _is_ctrader(platform)
            else False
        )
        # cTrader: how many price units one typed pip is. A pip confirmed on
        # this side's screen earlier wins; else the input way as before.
        check_conversion = (
            _is_ctrader(platform) and not active_test_symbol_override()
        )
        default_pip = (
            instruction.point_size if ctrader_uses_point_size else Decimal(1)
        )
        learned_pip = (
            _positive_decimal(self.learned_ctrader(
                "pip", platform, role, instruction.symbol
            )) if check_conversion else None
        )
        values = self._field_values(
            platform,
            direction,
            side,
            instruction,
            current_price,
            ctrader_uses_point_size=ctrader_uses_point_size,
            ctrader_pip=learned_pip,
        )
        if (_is_ctrader(platform) and index_product(instruction.symbol) is not None
                and not product_checked):
            # The index pip is right only for GooeyTrade's own index: check
            # the open order's full name BEFORE typing any stop or target
            # (gold keeps its check at Send only, as before).
            from .demo_broker_port import DemoUiBrokerPort
            with timed_phase("核對cTrader指數商品", platform=platform, role=role):
                index_port = DemoUiBrokerPort(self, self.log)
                index_port.set_expected_symbol(instruction.symbol)
                # Same targeted UIA query as the final Send check (fast).
                index_port._verify_instrument(
                    platform, role, window,
                    _controls=index_port._fresh_form_controls(window),
                )
        if _is_ctrader(platform):
            with timed_phase("確認cTrader止損止盈勾選", platform=platform, role=role):
                self._ensure_ctrader_risk_fields(profile, role, points)
        for point_name, label, value in values:
            if _is_mt5(platform) and point_name == "lot_input":
                continue
            with timed_phase(
                f"填入欄位－{label}", platform=platform, role=role
            ):
                self._fill_field(
                    profile,
                    role,
                    points,
                    role_text,
                    platform,
                    point_name,
                    label,
                    value,
                    forced_window=mt5_order_window if _is_mt5(platform) else None,
                )
        with timed_phase("整側欄位讀回核對", platform=platform, role=role):
            try:
                batch = self._verify_filled_side(
                    profile, role, platform, role_text, points, window,
                    mt5_order_window, direction, values,
                )
            except CTraderDecimalInputSuggestion:
                # The box dropped the decimals. When the panel shows its own
                # pip, switch to it automatically (no question, no order);
                # otherwise ask as before.
                if not check_conversion:
                    raise
                batch = self._ctrader_snapshot_or_none(window, points)
                self._ctrader_still_this_product(
                    platform, role, window, instruction.symbol, batch)
                pip = self._ctrader_screen_pip(batch)
                if pip is None:
                    raise
                self.log(
                    f"{role_text} {platform} 止損欄位不收這種小數；平台上 1 pip＝"
                    f"{_plain(pip)} 價格，自動改用這個換算重填 SL/TP。"
                )
                values, batch = self._ctrader_refill_with_pip(
                    profile, role, platform, role_text, points, window,
                    direction, side, instruction, pip,
                )
        if check_conversion:
            with timed_phase("核對cTrader換算與金額", platform=platform, role=role):
                values, batch = self._ctrader_check_conversion(
                    profile, role, platform, role_text, points, window,
                    direction, side, instruction, values, batch,
                    assumed_pip=(
                        _positive_decimal(_ctrader_typed_pip(values, side))
                        or learned_pip or default_pip
                    ),
                    default_pip=default_pip,
                )
        verified_values = {
            key: self._normalize_numeric_input(value)
            for key, _label, value in values
        }
        self._last_verified_fills[(platform, role)] = {
            "direction": direction,
            # The test override changes only the instrument identity used by
            # the broker workflow. Lots, direction and SL/TP still come from
            # the original instruction and were read back above.
            "symbol": str(effective_test_symbol(instruction.symbol)).strip().upper(),
            "values": verified_values,
        }
        if isinstance(self.windows, WindowController):
            identity = self.windows.bound_broker_identity(bound_window)
            if isinstance(identity, tuple):
                self._last_verified_fills[(platform, role)]["main_window"] = identity
        self.log(f"{role_text} {platform} 欄位全部讀回核對正確，沒有送出訂單。")

    @staticmethod
    def _normalize_numeric_input(
        raw: str, expected: Decimal | None = None
    ) -> Decimal:
        """Compare numeric UIA values, honoring the expected decimal format."""
        value=str(raw).strip()
        value=value.replace("−","-").replace("\u00a0","")
        value=value.replace("\u202f","").replace(" ","").replace("'","")
        # Decimal comma: 0,74 -> 0.74. Thousands grouping: 4,117.46.
        if "," in value and "." in value:
            if value.rfind(",") > value.rfind("."):
                value=value.replace(".","").replace(",",".")
            else:
                value=value.replace(",","")
        elif "," in value:
            bits=value.split(",")
            if len(bits)==2 and len(bits[1])==3 and len(bits[0])>=1:
                # "0,740" is a decimal comma for some locale settings,
                # while "3,378" may be a thousands group. The known
                # expected numeric value disambiguates the two safely.
                decimal_form=Decimal(value.replace(",","."))
                if expected is not None and decimal_form==expected:
                    value=value.replace(",",".")
                else:
                    value="".join(bits)
            else:
                value=value.replace(",",".")
        try:
            result=Decimal(value)
        except (InvalidOperation,ValueError) as exc:
            raise AutomationError(
                f"讀回值「{raw}」不是可確認的純數字，已停止；不會猜測。"
            ) from exc
        if not result.is_finite():
            raise AutomationError("欄位讀回不是有效有限數字，已停止。")
        return result

    def _verify_filled_side(
        self,
        profile: dict[str, Any],
        role: str,
        platform: str,
        role_text: str,
        points: dict[str, dict[str, Any]],
        bound_window,
        mt5_order_window,
        direction: str,
        values: list[tuple[str,str,str]],
    ) -> dict[str, Any] | None:
        """Verify each side AFTER all initial writes, then repair mismatches.

        Each field is written at most THREE times TOTAL (initial + two
        repairs). UIA access failure != confirmed value mismatch; stop rather
        than risking blind repeat input or order clicks.
        """
        verification_started=time.perf_counter()
        attempts={key:1 for key,_,_ in values}
        expected={key:self._normalize_numeric_input(value)
                  for key,_,value in values}
        verified={}
        max_cycles=3*len(values)+1
        for _ in range(max_cycles):
            self.emergency.guard()
            # A native controller can read every UIA control once per
            # verification cycle. Old fakes/adapters retain the original
            # checked per-field readback as a compatibility fallback.
            batch=None
            if hasattr(self.windows,"read_fill_snapshot"):
                common_window=(
                    mt5_order_window if _is_mt5(platform) else bound_window
                )
                if common_window is None:
                    raise AutomationError(
                        f"{role_text} {platform} 找不到唯一的下單視窗，已停止。"
                    )
                try:
                    batch=self.windows.read_fill_snapshot(
                        common_window,points,ctrader=_is_ctrader(platform)
                    )
                except AutomationError as exc:
                    raise AutomationError(
                        f"{role_text} {platform} 整側 UIA 核對失敗：{exc}"
                        "。已停止，未重填。"
                    ) from exc
            if _is_ctrader(platform) and batch is None:
                actual_direction=self.windows.read_ctrader_direction(
                    bound_window,points
                )
                if actual_direction!=direction:
                    raise AutomationError(
                        f"{role_text} {platform} 方向錯誤：預期 {direction}，"
                        f"實際 {actual_direction}；已停止。"
                    )
                for name,label in (
                    ("sl_checkbox","止損"),("tp_checkbox","止盈")
                ):
                    checkbox_window=self._window_for_point(
                        profile,role,points[name]
                    )
                    if not self.windows.read_ctrader_checkbox_checked(
                        checkbox_window,points[name],name
                    ):
                        raise AutomationError(
                            f"{role_text} {platform} {label}勾選已關閉，"
                            "已停止；請重新檢查下單面板。"
                        )
            if _is_ctrader(platform) and batch is not None:
                if batch["direction"]!=direction:
                    raise AutomationError(
                        f"{role_text} {platform} 方向錯誤：預期 {direction}，"
                        f"實際 {batch['direction']}；已停止。"
                    )
                for name,label in (
                    ("sl_checkbox","止損"),("tp_checkbox","止盈")
                ):
                    if not batch["checks"].get(name,False):
                        raise AutomationError(
                            f"{role_text} {platform} {label}勾選已關閉，"
                            "已停止；請重新檢查下單面板。"
                        )
            mismatches=[]
            for point_name,label,value in values:
                self.emergency.guard()
                try:
                    if batch is not None:
                        readback=batch["values"][point_name]
                    else:
                        field_window=(mt5_order_window if _is_mt5(platform)
                                      else self._window_for_point(
                                          profile,role,points[point_name]
                                      ))
                        readback=self.windows.read_edit_value(
                            field_window,points[point_name]
                        )
                    observed=self._normalize_numeric_input(
                        readback,expected[point_name]
                    )
                except (AutomationError, KeyError, TypeError) as exc:
                    raise AutomationError(
                        f"{role_text} {platform} {label} 無法讀回確認：{exc}"
                        "。已停止；未執行重填。"
                    ) from exc
                if observed != expected[point_name]:
                    mismatches.append((point_name,label,value,readback))
                else:
                    verified[point_name]=readback
            if not mismatches:
                self.log(
                    f"{role_text} {platform} 單側核對耗時 "
                    f"{time.perf_counter()-verification_started:.2f} 秒；"
                    "全部必要欄位已重新讀回。"
                )
                self.log(
                    f"{role_text} {platform} 核對通過："
                    + "、".join(
                        f"{label}={verified[key]}"
                        for key,label,_ in values
                    )
                    + ("，方向與 SL/TP 勾選狀態正常"
                       if _is_ctrader(platform) else "")
                )
                return batch
            # Repair just ONE wrong field then reread the ENTIRE side: a
            # platform may recompute another field when this one changes.
            point_name,label,value,readback=mismatches[0]
            count=attempts[point_name]
            if (
                platform == "cTrader"
                and ctrader_mode_for_profile(self.config, self.profile_name)
                    == "native"
                and (self.config["platforms"].get(platform, {}).get("launch", {})
                     .get(role) or {}).get("kind") != "broker"
                and point_name in ("sl_input", "tp_input")
                and count >= 2
            ):
                # Suggest conversion ONLY for a verified fractional value
                # whose entire fractional part vanished on 2 writes.
                # Unreadable data, unrelated mismatches, MT5 and GooeyTrade
                # do not trigger the suggestion.
                target=expected[point_name]
                got=self._normalize_numeric_input(
                    readback, expected[point_name]
                )
                if (
                    target != target.to_integral_value()
                    and got == Decimal(int(target))
                ):
                    raise CTraderDecimalInputSuggestion(
                        role_text, label, value, readback
                    )
            if count>=3:
                raise AutomationError(
                    f"{role_text} {platform} {label} 核對失敗（三次填入）。"
                    f"預期 {value}，實際讀回「{readback}」。"
                    "已停止後續場別操作，未送出訂單。"
                )
            self.log(
                f"{role_text} {platform} {label} 不一致："
                f"預期 {value}、實際「{readback}」。"
                f"重新填入第 {count+1}/3 次，接著重查整側。"
            )
            self._fill_field(
                profile,role,points,role_text,platform,
                point_name,label,value,
                forced_window=(mt5_order_window if _is_mt5(platform) else None),
            )
            attempts[point_name]+=1
        raise AutomationError(
            f"{role_text} {platform} 多欄相互變動，三次修正內無法穩定確認，"
            "已停止；未送出訂單。"
        )

    def _fill_field(
        self,
        profile: dict[str, Any],
        role: str,
        points: dict[str, dict[str, Any]],
        role_text: str,
        platform: str,
        point_name: str,
        label: str,
        value: str,
        *,
        forced_window=None,
    ) -> None:
        self.emergency.guard()
        self.log(f"正在填入{role_text} {platform} 的{label}：{value}")
        field_window = forced_window or self._window_for_point(
            profile, role, points[point_name]
        )
        point = points[point_name]
        calibrated_size = (
            int(point.get("window_width", field_window.width)),
            int(point.get("window_height", field_window.height)),
        )
        current_size = (field_window.width, field_window.height)
        if calibrated_size != current_size:
            self.log(
                f"{label}校準尺寸為 {calibrated_size[0]}×{calibrated_size[1]}，"
                f"目前為 {current_size[0]}×{current_size[1]}。"
            )
        self.windows.click_and_type(field_window, point, value)

    @staticmethod
    def _mt5_price_point(role: str, direction: str) -> str:
        return "ask_price_right" if direction == "BUY" else "bid_price_left"

    def _read_mt5_quote_pair(
        self,
        window,
        bid_point: dict[str, float],
        ask_point: dict[str, float],
        instruction: TradeInstruction,
        direction: str,
        role_text: str,
    ) -> Decimal:
        symbol = effective_test_symbol(instruction.symbol).strip().upper()
        minimum = (
            Decimal("1000")
            if active_test_symbol_override() == symbol
            else None
        )
        last_error = None
        bid = ask = spread = None
        role = "internal" if role_text == "場內" else "external"
        for attempt in range(2):
            try:
                with timed_phase(
                    f"MT5 報價快速讀取第{attempt + 1}輪",
                    platform="MT5",role=role,
                ):
                    with timed_phase("MT5 Bid OCR",platform="MT5",role=role):
                        bid = self.windows.read_number(window, bid_point)
                    with timed_phase("MT5 Ask OCR",platform="MT5",role=role):
                        ask = self.windows.read_number(window, ask_point)
                if bid <= 0 or ask <= 0:
                    raise AutomationError(
                        f"左右報價無效（Bid {bid}、Ask {ask}）"
                    )
                restored = restore_dropped_thousands(bid, ask)
                if restored is not None:
                    note_quote_quick(f"第{attempt + 1}輪 補回千位數：Bid {bid}→{restored[0]}、"
                                     f"Ask {ask}→{restored[1]}")
                    self.log(f"{role_text} MT5 報價有一邊少讀了千位數（Bid {bid}／Ask {ask}），"
                             f"已依另一邊補回：Bid {restored[0]}／Ask {restored[1]}。")
                    bid, ask = restored
                if bid > ask:
                    inverted_mid = (bid + ask) / Decimal("2")
                    inverted_spread_ratio = (bid - ask) / inverted_mid
                    if inverted_spread_ratio > MAX_MT5_QUOTE_SPREAD_RATIO:
                        raise AutomationError(
                            f"Bid／Ask 順序顛倒且價差超過 1%（{bid}／{ask}）"
                        )
                    bid, ask = ask, bid
                    self.log(
                        f"{role_text} MT5 報價讀值順序顛倒，差距未超過 1%；"
                        f"已按低價 Bid {bid}／高價 Ask {ask} 使用。"
                    )
                spread = ask - bid
                mid = (ask + bid) / Decimal("2")
                if spread / mid > MAX_MT5_QUOTE_SPREAD_RATIO:
                    raise AutomationError(
                        f"Bid／Ask 價差超過 1%（{bid}／{ask}），"
                        "可能讀到截斷數字或校準位置不正確"
                    )
                if minimum is not None and min(bid, ask) < minimum:
                    raise AutomationError(
                        f"{symbol} 報價低於 LAB 測試下限 {minimum}（{bid}／{ask}）；"
                        "可能只讀到尾端數字"
                    )
                break
            except (AutomationError, InvalidOperation, TypeError, ValueError) as exc:
                last_error = exc
                # Why the quick read failed (shown in 操作紀錄): tells whether
                # the slow full OCR came from cut digits, a wrong spot, ...
                self.log(f"{role_text} MT5 報價快速讀取第{attempt + 1}輪沒過："
                         f"Bid {bid}、Ask {ask}；{exc}")
                # also kept on disk, so the slow cases can be studied
                note_quote_quick(f"第{attempt + 1}輪 Bid {bid!r} Ask {ask!r}：{exc}")
                candidate_reader = getattr(
                    self.windows, "read_number_candidates", None
                )
                # Try a second fresh, cheap read before the multi-crop OCR.
                # A transient quote frame must not force six seconds of
                # candidate scans when the next normal frame is readable.
                if attempt == 1 and callable(candidate_reader):
                    try:
                        with timed_phase(
                            "MT5 Bid 完整候選 OCR",platform="MT5",role=role,
                        ):
                            bid_candidates = candidate_reader(window, bid_point)
                        with timed_phase(
                            "MT5 Ask 完整候選 OCR",platform="MT5",role=role,
                        ):
                            ask_candidates = candidate_reader(window, ask_point)
                        bid_counts = Counter(bid_candidates)
                        ask_counts = Counter(ask_candidates)
                        valid_pairs = []
                        for candidate_bid, bid_count in bid_counts.items():
                            for candidate_ask, ask_count in ask_counts.items():
                                if (
                                    candidate_bid <= 0
                                    or candidate_ask <= candidate_bid
                                    or (minimum is not None and min(
                                        candidate_bid, candidate_ask
                                    ) < minimum)
                                ):
                                    continue
                                candidate_spread = candidate_ask-candidate_bid
                                candidate_mid = (
                                    candidate_ask+candidate_bid
                                )/Decimal("2")
                                if candidate_spread/candidate_mid > MAX_MT5_QUOTE_SPREAD_RATIO:
                                    continue
                                # A candidate must be seen in multiple OCR crops
                                # or preprocessing variants before it can repair
                                # a failed fast read.
                                if bid_count < 2 or ask_count < 2:
                                    continue
                                digits = (
                                    len(candidate_bid.as_tuple().digits)
                                    + len(candidate_ask.as_tuple().digits)
                                )
                                valid_pairs.append((
                                    bid_count+ask_count,
                                    digits,
                                    -(candidate_spread/candidate_mid),
                                    candidate_bid,
                                    candidate_ask,
                                    candidate_spread,
                                ))
                        if valid_pairs:
                            _, _, _, bid, ask, spread = max(valid_pairs)
                            self.log(
                                f"{role_text} MT5 報價經完整 OCR 候選交叉核對："
                                f"Bid {bid}／Ask {ask}，價差 {spread}。"
                            )
                            price_key = self._mt5_price_point(role_text, direction)
                            return ask if price_key == "ask_price_right" else bid
                    except Exception as candidate_exc:
                        last_error = AutomationError(
                            f"完整 OCR 候選讀取失敗：{candidate_exc}"
                        )
                if attempt == 0:
                    time.sleep(0.05)
        else:
            raise AutomationError(
                f"{role_text} MT5 報價連續 2 次未能可靠核對，已停止填寫。"
                f"最後結果：{last_error}。請確認商品與校準位置。"
            ) from last_error
        self.log(
            f"已交叉核對{role_text} MT5 報價：Bid {bid}／Ask {ask}，"
            f"價差 {spread}。"
        )
        price_key = self._mt5_price_point(role_text, direction)
        return ask if price_key == "ask_price_right" else bid

    def _mt5_api_quote(self, main_window, order_window, instruction,
                       direction, role_text):
        """Bid / Ask straight from the bound MT5 terminal's read-only
        connection: about 10 ms instead of 1.5-3 s of OCR, and no misread
        digits. Same checks as the OCR pair. None when it cannot be read:
        the OCR runs as before."""
        from .mt5_native_readonly import read_mt5_quote, terminal_path_for_window
        symbol = effective_test_symbol(instruction.symbol).strip().upper()
        try:
            account = mt5_title_account(getattr(main_window, "title", ""))
            if not account:
                raise AutomationError("主視窗標題看不到帳號")
            names = _mt5_symbol_candidates(getattr(order_window, "title", ""), symbol)
            if not names:
                raise AutomationError("訂單視窗標題看不到商品代碼")
            name, bid, ask = read_mt5_quote(
                terminal_path_for_window(main_window),
                *account, names,
            )
            if ask < bid:
                raise AutomationError(f"Bid {bid} 高於 Ask {ask}")
            spread = ask - bid
            if spread / ((ask + bid) / Decimal("2")) > MAX_MT5_QUOTE_SPREAD_RATIO:
                raise AutomationError(f"Bid／Ask 價差超過 1%（{bid}／{ask}）")
            if active_test_symbol_override() == symbol and bid < Decimal("1000"):
                raise AutomationError(f"{symbol} 報價低於 LAB 測試下限 1000（{bid}／{ask}）")
        except Exception as exc:
            self.log(f"{role_text} MT5 報價沒有從唯讀連線讀到（{exc}），改用畫面辨識。")
            return None
        self.log(f"已讀取{role_text} MT5 報價（唯讀連線 {name}）：Bid {bid}／Ask {ask}，"
                 f"價差 {spread}。")
        # Kept for the index price-gap at sync (its own spread is taken off).
        self.__dict__.setdefault("last_mt5_quotes", {})[
            "external" if "外" in str(role_text) else "internal"] = (bid, ask, time.time())
        price_key = self._mt5_price_point(role_text, direction)
        return ask if price_key == "ask_price_right" else bid

    @staticmethod
    def _allow_sheet_price_fallback(symbol: str) -> bool:
        original=str(symbol or "").strip().upper()
        return effective_test_symbol(original).strip().upper()==original

    def _read_mt5_reference_price(
        self, window, point: dict[str, float], instruction: TradeInstruction,
        role_text: str,
    ) -> Decimal:
        try:
            current_price=self.windows.read_number(window,point)
            self.log(f"已讀取{role_text} MT5 目前價格：{current_price}")
            return current_price
        except AutomationError as exc:
            if instruction.estimated_price is None:
                raise
            if not self._allow_sheet_price_fallback(instruction.symbol):
                raise AutomationError(
                    f"LAB {effective_test_symbol(instruction.symbol).strip().upper()} "
                    "測試讀不到 MT5 當前報價，已停止填入；"
                    "不會拿表格原商品的估算價格代替測試商品價格。"
                    "請重新校準 MT5 目前價格位置後再試。"
                ) from exc
            current_price=instruction.estimated_price
            self.log(
                f"{role_text} MT5 目前價格辨識失敗，"
                f"改用表格估算價格：{current_price}。原因：{exc}"
            )
            return current_price

    def _ensure_ctrader_risk_fields(
        self,
        profile: dict[str, Any],
        role: str,
        points: dict[str, dict[str, Any]],
    ) -> None:
        for point_name, label in (
            ("sl_checkbox", "止損"),
            ("tp_checkbox", "止盈"),
        ):
            checkbox_window = self._window_for_point(
                profile, role, points[point_name]
            )
            clicks = self.windows.refresh_checkbox_checked(
                checkbox_window, points[point_name], point_name
            )
            if clicks == 2:
                self.log(f"cTrader {label}原本已勾選，已關閉後重新打開。")
            else:
                self.log(f"cTrader {label}原本未勾選，已打開。")

    def _ctrader_to_front_first(self, platform, profile, role, window):
        """cTrader answers screen reads several times slower while it is in
        the background (seen: account 2-9 s behind, 0.3 s in front). When
        this window showed the bound account moments ago, bring it to the
        front BEFORE the fresh account check / tab switch; a wrong account
        seen lately stops here without touching the window. Nothing known
        lately: the old order (check first) is kept."""
        from .demo_broker_port import recent_ctrader
        from .windows import ACCOUNT_HINT_SECONDS, recent_display_account
        expected = "".join(re.findall(r"\d+", str(
            profile.get("account_number", {}).get(role, "")).strip()))
        handle = getattr(window, "handle", None)
        recent = recent_ctrader(handle, "account")
        if not recent and recent_display_account(handle, ACCOUNT_HINT_SECONDS) == expected:
            # The entry's own first check may take the account LAB's close
            # list saw and read nothing itself: that still counts here (it
            # did not, and the check then waited 14 s on a covered cTrader).
            recent = expected
        if not recent or not expected:
            return window
        if recent != expected:
            # Seen on another account lately. The person may have just been
            # told so and switched it back: read it now before refusing again
            # (it kept naming the old account for a minute, 2026-12-26).
            # Still another one, or nothing to read it with: refused as before.
            shown = self._read_ctrader_account(profile, role, window, expected)
            if shown != expected:
                raise AutomationError(_wrong_ctrader_account(role, shown or recent, expected))
        self.emergency.guard()
        try:
            with timed_phase("cTrader 先切到前景", platform=platform, role=role):
                return self.windows.focus(window)
        except AutomationError as exc:
            # Not in front: the steps below still work, only slower.
            self.log(f"cTrader 沒有先切到前景（{exc}），照原本順序繼續。")
            return window

    def _verify_ctrader_account(
        self,
        platform: str,
        profile: dict[str, Any],
        role: str,
        window,
    ) -> None:
        expected = str(
            profile.get("account_number", {}).get(role, "")
        ).strip()
        expected_digits = "".join(re.findall(r"\d+", expected))
        if not expected_digits:
            return
        detected = self._read_ctrader_account(profile, role, window, expected_digits)
        if detected is None:
            return
        if detected != expected_digits:
            raise AutomationError(_wrong_ctrader_account(role, detected, expected_digits))
        role_text = "場內" if role == "internal" else "場外"
        self.log(f"已確認{role_text} cTrader 帳號：{detected}")

    def _read_ctrader_account(self, profile, role, window, expected_digits):
        """The account this cTrader window shows now. None: nothing to read it
        with (the platform gives no answer and 帳號數字位置 is not calibrated).

        The platform's own answer needs no calibrated point: a 方案 bound to
        an account but without that point was not checked at all, and a fill
        went on in another account's window (2026-12-26)."""
        detected = None
        if isinstance(self.windows, WindowController):
            from pywinauto import Desktop
            try:
                nodes=fresh_controls(Desktop(backend="uia").window(handle=window.handle),
                                     ('Text',), text_ids=(ACCOUNT_ID,), text_names=())
                numbers=[str(n.window_text()).strip() for n in nodes
                         if str(n.element_info.automation_id)=="CTraderAccountNumberTextBlock_AId"
                         and n.is_visible()]
            except Exception:
                numbers=[]
            if len(numbers)>1:
                raise AutomationError("cTrader 帳號欄位不唯一，已停止填寫。")
            if len(numbers)==1 and numbers[0].isdigit() and len(numbers[0])>=5:
                detected=numbers[0]
        if detected is None:
            point = (profile.get("points") or {}).get("account_number")
            if not point:
                return None
            detected = self.windows.read_account_number(
                window, point, expected_digits=expected_digits
            )
        from .demo_broker_port import remember_ctrader
        # Remembered even when it is not the bound one: the next fill then
        # knows this window shows another account and picks the right one.
        remember_ctrader(getattr(window, "handle", None), account=detected)
        return detected

    def _window_for_point(
        self,
        profile: dict[str, Any],
        role: str,
        point: dict[str, Any],
    ):
        account = profile.get("account_number", {}).get(role, "")
        account_options = {"expected_account": account} if account else {}
        point_pattern = str(point.get("window_title", "")).strip()
        calibration_pattern = str(point.get("calibration_window_title", "")).strip()
        if profile is self.config["platforms"].get("TradingView"):
            patterns = [
                point_pattern,
                calibration_pattern,
                str(profile["window_title"][role]).strip(),
                r"/\s*常用$",
            ]
        elif profile is self.config["platforms"].get("MT5"):
            patterns = [
                point_pattern,
                calibration_pattern,
                str(profile["window_title"][role]).strip(),
            ]
        else:
            patterns = [str(profile["window_title"][role]).strip()]
        # The same calibrated MAIN selection is used by every cTrader
        # field, checkbox, post-entry SL/TP and price-read operation.
        # Never allow a same-title order or modify popup to impersonate it.
        if (
            isinstance(self.windows, WindowController)
            and (profile is self.config["platforms"].get("cTrader")
                 or profile is self.config["platforms"].get("GooeyTrade"))
        ):
            platform = (
                "GooeyTrade" if profile is self.config["platforms"].get("GooeyTrade")
                else "cTrader"
            )
            return self.windows.find_calibrated_main(
                str(profile["window_title"][role]), point, platform=platform,
                **account_options,
            )
        if (
            isinstance(self.windows, WindowController)
            and profile is self.config["platforms"].get("MT5")
            and any(
                point is profile.get("points", {}).get(key)
                for key in (
                    "new_order_button", "trade_tab", "positions_entry_price"
                )
            )
        ):
            return self.windows.find_calibrated_main(
                str(profile["window_title"][role]), point, platform="MT5",
                **account_options,
            )
        last_error: AutomationError | None = None
        for pattern in dict.fromkeys(value for value in patterns if value):
            try:
                matches = (
                    self.windows.find_all(pattern)
                    if hasattr(self.windows, "find_all")
                    else [self.windows.find(pattern)]
                )
                for window in matches:
                    if self._window_matches_role_binding(profile, role, window.title):
                        return window
                last_error = AutomationError(
                    f"Window matched {pattern}, but not the bound role."
                )
            except AutomationError as exc:
                last_error = exc
        if last_error is not None:
            raise last_error
        raise AutomationError("視窗標題規則不可空白。")

    def _window_matches_role_binding(
        self,
        profile: dict[str, Any],
        role: str,
        title: str,
    ) -> bool:
        platforms = self.config.get("platforms", {})
        if profile not in (
            platforms.get("cTrader"),
            platforms.get("GooeyTrade"),
        ):
            return True
        role_pattern = str(profile.get("window_title", {}).get(role, "")).strip()
        if "GooeyTrade" in role_pattern:
            return "GooeyTrade" in title
        if "cTrader" in role_pattern and "GooeyTrade" not in role_pattern:
            return "GooeyTrade" not in title
        return True

    def _field_values(
        self,
        platform: str,
        direction: str,
        side: SideValues,
        instruction: TradeInstruction,
        base_price: Decimal | None = None,
        *,
        ctrader_uses_point_size: bool = False,
        ctrader_pip: Decimal | None = None,
    ) -> list[tuple[str, str, str]]:
        if _is_ctrader(platform):
            # An index on any cTrader is checked AFTER typing: the panel's own
            # price rows show its pip (see _ctrader_check_conversion).
            if ctrader_pip is not None:
                sl_value = side.sl_points / ctrader_pip
                tp_value = side.tp_points / ctrader_pip
            elif ctrader_uses_point_size:
                sl_value = side.sl_points / instruction.point_size
                tp_value = side.tp_points / instruction.point_size
            else:
                sl_value = side.sl_points
                tp_value = side.tp_points
            return [
                ("lot_input", "手數", _plain(side.lot)),
                ("sl_input", "止損點數", _plain(sl_value)),
                ("tp_input", "止盈點數", _plain(tp_value)),
            ]
        sl_price, tp_price = instruction.estimated_prices(
            direction, side, base_price
        )
        return [
            ("lot_input", "手數", _plain(side.lot)),
            ("sl_input", "估算止損價", instruction.format_price(sl_price)),
            ("tp_input", "估算止盈價", instruction.format_price(tp_price)),
        ]

    def draw_tradingview(
        self,
        instruction: TradeInstruction,
        *,
        internal_platform: str,
        entry_price_override: Decimal | None = None,
        draw_internal: bool = False,
    ) -> None:
        self.emergency.guard()
        if entry_price_override is not None:
            entry_price = entry_price_override
            self.log(
                "使用手動場內實際進場價："
                f"{instruction.format_price(entry_price)}"
            )
        else:
            entry_price = self._read_internal_entry_price(
                instruction, internal_platform
            )
        tv_direction = (
            instruction.internal_direction
            if draw_internal
            else instruction.external_direction
        )
        tv_side = instruction.internal if draw_internal else instruction.external
        tv_side_label = "場內" if draw_internal else "場外"
        sl_price, tp_price = instruction.estimated_prices(
            tv_direction,
            tv_side,
            entry_price,
        )

        profile = self.config["platforms"]["TradingView"]
        points = profile.get("points", {})
        missing = [
            name for name in TRADINGVIEW_REQUIRED_POINTS if name not in points
        ]
        if missing:
            raise AutomationError(
                "TradingView 尚未完成以下校準："
                + ", ".join(missing)
            )

        tradingview_window = self._window_for_point(
            profile, "external", points["position_placement"]
        )
        self.windows.click(
            tradingview_window, points["position_placement"]
        )
        self.windows.wait(0.25)
        self.windows.hotkey(
            tradingview_window,
            "alt",
            "shift",
            "right",
            interval=0.08,
        )
        self.windows.wait(0.35)
        self.windows.hotkey(
            tradingview_window,
            "alt",
            "right",
            interval=0.08,
        )
        self.log("已用 Alt + Shift + → 前往 TradingView 最新價格。")
        self.windows.wait(1.0)
        self._click_profile_point(
            profile, "external", points["auto_scale_button"]
        )
        self.log("已開啟 TradingView 自動適應價格模式。")
        self.windows.wait(0.7)
        tool_name = (
            "long_tool"
            if tv_direction == "BUY"
            else "short_tool"
        )
        self._click_profile_point(profile, "external", points[tool_name])
        self._click_profile_point(
            profile, "external", points["position_placement"]
        )
        self.windows.wait(0.7)
        self.windows.double_click(
            self._window_for_point(
                profile, "external", points["position_placement"]
            ),
            points["position_placement"],
        )
        self.windows.wait(0.35)
        settings_window = self._window_for_point(
            profile, "external", points["entry_input"]
        )
        original_entry_price = self.windows.read_number(
            settings_window, points["entry_input"]
        )
        take_profit_is_valid = (
            tp_price > original_entry_price
            if tv_direction == "BUY"
            else tp_price < original_entry_price
        )
        if take_profit_is_valid:
            field_order = (
                ("tp_input", tp_price, "止盈"),
                ("entry_input", entry_price, "進場"),
                ("sl_input", sl_price, "止損"),
            )
        else:
            field_order = (
                ("sl_input", sl_price, "止損"),
                ("entry_input", entry_price, "進場"),
                ("tp_input", tp_price, "止盈"),
            )
        self.log(
            f"TradingView {tv_side_label}"
            f"{'多頭' if tv_direction == 'BUY' else '空頭'}，"
            "原始進場價："
            f"{instruction.format_price(original_entry_price)}；"
            f"將依序輸入 {' → '.join(label for _, _, label in field_order)}。"
        )
        for point_name, value, _ in field_order:
            self._fill_profile_point(
                profile,
                "external",
                points[point_name],
                instruction.format_price(value),
            )
        self._click_profile_point(
            profile, "external", points["confirm_button"]
        )
        self.windows.wait(0.35)
        self._click_profile_point(
            profile, "external", points["auto_scale_button"]
        )
        self.log("已關閉 TradingView 自動適應價格模式。")
        self.log(
            f"TradingView {tv_side_label}"
            f"{'多頭' if tv_direction == 'BUY' else '空頭'}"
            f"部位已繪製：進場 {instruction.format_price(entry_price)}，"
            f"止損 {instruction.format_price(sl_price)}，"
            f"止盈 {instruction.format_price(tp_price)}。"
        )

        self._add_tradingview_price_alerts(
            tradingview_window,
            instruction,
            tp_price,
            sl_price,
        )

    def _add_tradingview_price_alerts(
        self,
        tradingview_window: WindowInfo,
        instruction: TradeInstruction,
        tp_price: Decimal,
        sl_price: Decimal,
    ) -> None:
        for label, price in (("止盈", tp_price), ("止損", sl_price)):
            self.emergency.guard()
            self.windows.hotkey(
                tradingview_window,
                "alt",
                "a",
                interval=0.08,
            )
            self.windows.wait(0.35)
            text = instruction.format_price(price)
            self.windows.paste_text(tradingview_window, text)
            self.windows.wait(0.1)
            self.windows.press(tradingview_window, "enter")
            self.windows.wait(0.35)
            self.log(f"TradingView 已新增{label}價格鬧鐘：{text}")

    def _index_base(self, instruction, entry_price):
        """同步 by hand: an index's 場外 SL / TP move by the two brokers' gap
        measured when this position was entered (kept with the entry record,
        whatever its age), else one of the last hour; gold as always."""
        from .products import INDEX_OFFSET_REUSE_SECONDS, index_product
        self.index_gap_unknown = False
        if index_product(getattr(instruction, "symbol", "")) is None:
            return entry_price
        kept = getattr(self, "kept_index_offset", None)
        profile = str(getattr(self, "profile_name", "") or "")
        offset = kept(str(instruction.symbol), entry_price, profile) if kept is not None else None
        if offset is not None:
            self.log(f"指數兩家價差：用這筆進場時量到的 {offset:+.2f} 點移動場外 SL/TP。")
            return Decimal(str(entry_price)) + offset
        saved = (self.__dict__.get("index_offsets") or {}).get(
            str(instruction.symbol).upper())
        if (saved is None or time.time() - saved[1] > INDEX_OFFSET_REUSE_SECONDS
                or saved[2] != profile):
            self.index_gap_unknown = True
            self.log("指數兩家價差沒有最近的紀錄；場外 SL/TP 照場內成交價計算。")
            return entry_price
        self.log(f"指數兩家價差：用進場時量到的 {saved[0]:+.2f} 點移動場外 SL/TP。")
        return Decimal(str(entry_price)) + saved[0]

    def sync_external_sl_tp(
        self,
        instruction: TradeInstruction,
        *,
        internal_platform: str,
        external_platform: str,
        entry_price_override: Decimal | None = None,
        entered_internal: dict | None = None,
        remember_internal: Callable[[dict], None] | None = None,
        internal_left: Callable[[str], None] | None = None,
    ) -> dict[str, str] | None:
        """entered_internal: the 場內 SL/TP points LAB last set for this
        position and which position it is. remember_internal gets that record
        whenever it changes; internal_left is told when 場內 does not have the
        program's values and LAB cannot know why."""
        self.emergency.guard()
        self._internal_position_read = None
        entry_price = (
            entry_price_override
            if entry_price_override is not None
            else timed_call(
                "讀取場內成交價", self._read_internal_entry_price,
                instruction, internal_platform,
                platform=internal_platform, role="internal",
            )
        )
        # The program's values (e.g. 每日獲利/虧損) changed since 場內 was last
        # set: 場內 gets the new SL/TP first, then 場外 as always.
        # Anything else leaves 場內 alone (使用者 2026-12-18).
        internal_set = bool(
            entered_internal and internal_targets_changed(instruction, entered_internal)
            and self._update_internal_sl_tp(
                instruction, internal_platform, entered_internal, remember_internal))
        try:
            result = self._modify_external_sl_tp(instruction, external_platform, entry_price)
        except EmergencyStopped:
            raise
        except AutomationError as exc:
            if internal_set:
                note = "場內 SL/TP 已經是新的，場外還沒改好；請再按一次同步。"
                self.log(note)
                exc.args = (f"{note}\n原因：{exc}",)
            raise
        self.last_sync = dict(getattr(self, "last_sync", None) or {}, internal=internal_set)
        if result is None and not internal_set:
            if entry_price_override is not None and internal_left is not None:
                if not self._read_internal_after_typed_price(
                        internal_platform, entered_internal, entry_price, internal_left):
                    return result
            self._note_internal_position(
                instruction, entered_internal, remember_internal, internal_left)
        return result

    def _read_internal_after_typed_price(self, internal_platform, entered, price, left) -> bool:
        """同步 with a typed 進場價 never read 場內. 場外 is done: look at 場內
        once (read only), so an unknown position is recorded or told too.
        False when there is nothing more to compare."""
        if self._internal_position_read is not None:
            return True
        if entered and str(entered.get("entry") or "") and _same_number(entered["entry"], price):
            return False        # the recorded position, values unchanged
        from .demo_broker_port import DemoUiBrokerPort
        try:
            positions = timed_call(
                "讀取場內持倉", DemoUiBrokerPort(self, self.log).snapshot_positions,
                internal_platform, "internal", platform=internal_platform, role="internal")
        except EmergencyStopped:
            raise
        except Exception as exc:  # 場外 is already right: never report it as failed
            self.log(f"場內持倉沒有讀到：{exc}")
            positions = None
        if positions is not None and len(positions) == 1:
            self._internal_position_read = positions[0]
            return True
        count = "沒有讀到場內持倉" if not positions else f"場內有 {len(positions)} 筆持倉"
        message = f"這次只改了場外；{count}，不知道場內 SL/TP 對不對，請到場內平台核對。"
        self.log(message)
        left(message)
        return False

    def _note_internal_position(self, instruction, entered, remember, left) -> None:
        """場外 is done and 場內 was not touched. A position LAB has no record
        of (ordered by hand): from here on its program values are known, so a
        later change reaches 場內 too - only when 場內 really has them now."""
        position = getattr(self, "_internal_position_read", None)
        if position is None or is_entered_position(position, entered):
            return
        sl, tp = instruction.estimated_prices(
            instruction.internal_direction, instruction.internal, position.entry_price)
        # A market fill moves a little from the price the form was filled with.
        near = all(
            actual is not None and abs(actual - wanted) <= abs(points) * Decimal("0.03")
            for actual, wanted, points in (
                (position.sl, sl, instruction.internal.sl_points),
                (position.tp, tp, instruction.internal.tp_points)))
        if near:
            if remember is not None:
                remember(internal_record(instruction, position))
            return
        message = (
            "這次只改了場外；場內 SL/TP 跟程式數值不同，請到場內平台核對。\n"
            f"場內目前 SL {_plain_or_none(position.sl)}／TP {_plain_or_none(position.tp)}，"
            f"程式 SL {instruction.format_price(sl)}／TP {instruction.format_price(tp)}")
        self.log(message.replace("\n", " "))
        if left is not None:
            left(message)

    def _ctrader_row_now(self, platform, role, instruction, window, point):
        """Where the one position of this product, side and lots is in
        cTrader's list now (read only); None when there is not exactly one or
        it is not in sight."""
        from .auto_entry import same_symbol
        from .demo_broker_port import DemoUiBrokerPort
        side = instruction.external if role == "external" else instruction.internal
        direction = getattr(instruction, f"{role}_direction")
        port = DemoUiBrokerPort(self, self.log)
        try:
            found = [p for p in port.snapshot_positions(platform, role, _window=window)
                     if same_symbol(p.symbol, effective_test_symbol(instruction.symbol))
                     and str(p.direction).upper() == str(direction).upper()
                     and _decimal_close(p.volume, side.lot, Decimal("0.001"))]
        except EmergencyStopped:
            raise
        except Exception as exc:
            self.log(f"{platform} 持倉清單沒有讀到：{exc}")
            return None
        place = port._ctrader_row_places.get((role, found[0].ticket)) if len(found) == 1 else None
        now = self.windows.row_point_now(window, point, rect=place, otherwise=False) if place else None
        if now is not None:
            self.log(f"{platform} 持倉那一列的位置跟校準時不一樣，改用現在的位置。")
        return now

    def _modify_external_sl_tp(
        self, instruction: TradeInstruction, external_platform: str, entry_price: Decimal,
    ) -> dict[str, str] | None:
        sl_price, tp_price = instruction.estimated_prices(
            instruction.external_direction,
            instruction.external,
            self._index_base(instruction, entry_price),
        )
        # read_back: the new values were read from the position itself.
        self.last_sync = dict(sl=instruction.format_price(sl_price), tp=instruction.format_price(tp_price),
                              read_back=False)
        profile = self.config["platforms"][external_platform]
        points = profile.get("points", {})

        use_position_modify_flow = _uses_position_modify_flow(external_platform)
        if use_position_modify_flow:
            required = [
                "position_sl_input",
                "position_tp_input",
                "position_order_lot",
                "position_order_row",
            ]
            if _is_mt5(external_platform):
                required.append("position_order_lot_next")
        else:
            required = ["sl_input", "tp_input", "sl_checkbox", "tp_checkbox"]
        missing = [name for name in required if name not in points]
        if missing:
            raise AutomationError(
                f"場外 {external_platform} 的「③ 持倉列表」或「④ 修改視窗」還沒校準完，沒有同步。"
                f"請到「編輯」按「校準 {external_platform}」把紅點的欄位補上。"
            )

        modify_window = None
        bound_window = None
        if use_position_modify_flow:
            if isinstance(self.windows, WindowController):
                account = profile.get("account_number", {}).get("external", "")
                account_options = {"expected_account": account} if account else {}
                # timed_call keeps platform/role for its own report, so the
                # platform must be passed to the finder explicitly (it used
                # to fall back to "cTrader" and never found an MT5 window).
                bound_window = timed_call(
                    "定位場外主視窗",
                    lambda: self.windows.find_calibrated_main(
                        profile["window_title"]["external"],
                        points["position_order_row"], platform=external_platform,
                        **account_options),
                    platform=external_platform, role="external",
                )
            else:
                bound_window = timed_call(
                    "定位場外主視窗",
                    lambda: self.windows.find(profile["window_title"]["external"]),
                    platform=external_platform, role="external",
                )
            self.log(f"已找到場外 {external_platform} 視窗：{bound_window.title}")
            if _is_ctrader(external_platform):
                timed_call(
                    "核對 cTrader 帳戶", self._verify_ctrader_account,
                    external_platform, profile, "external", bound_window,
                    platform=external_platform, role="external",
                )
            if _is_mt5(external_platform):
                trade_tab = points.get("trade_tab")
                if trade_tab is not None:
                    self.log("正在切到 MT5 交易欄位。")
                    timed_call(
                        "切換 MT5 交易頁", self.windows.click,
                        bound_window, trade_tab,
                        platform=external_platform, role="external",
                    )
                    self.windows.wait(0.2)
                # MT5's calibrated lot coordinate can land on nearby table
                # values (e.g. profit) and OCR can return a plausible but
                # unrelated number. Use the read-only native position list
                # to match symbol, direction and volume, then correlate the
                # unique ticket to the visible Trade row before opening it.
                from .demo_broker_port import DemoUiBrokerPort
                native_port=DemoUiBrokerPort(self, self.log)
                matched_row, matched_position = timed_call(
                    "唯一辨識 MT5 場外持倉",
                    native_port.find_mt5_position_row,
                    external_platform, "external",
                    expected_symbol=effective_test_symbol(instruction.symbol),
                    expected_direction=instruction.external_direction,
                    expected_volume=instruction.external.lot,
                    window=bound_window,
                    platform=external_platform, role="external",
                )
                native_port.remember_verified_position_role(
                    external_platform,"external",matched_position
                )
                operation_points = points
                position_point = self._offset_position_point(
                    points["position_order_row"],
                    points["position_order_lot"],
                    points["position_order_lot_next"],
                    matched_row,
                )
                if isinstance(self.windows, WindowController):
                    position_point = self.windows.row_point_now(bound_window, position_point, matched_row)
                self.log(
                    f"MT5 唯讀持倉已唯一核對：單號 {matched_position.ticket}，"
                    f"{matched_position.symbol} {matched_position.direction} "
                    f"{_plain(matched_position.volume)} 手；"
                    "正在開啟該列修改視窗。"
                )
            else:
                # cTrader exposes a native Positions grid through UIA; retain
                # its platform-specific readback and calibration path.
                lot_window = bound_window
                operation_points = points
                try:
                    detected_lot = timed_call(
                        "讀取 cTrader 場外手數", self.windows.read_number_near,
                        lot_window, points["position_order_lot"],
                        instruction.external.lot,
                        platform=external_platform, role="external",
                    )
                except CalibrationMismatchError as exc:
                    raise CalibrationMismatchError(
                        f"場外 {external_platform} 持倉手數位置校準尺寸不符；"
                        f"不會把它當成手數不符處理。{exc}"
                    ) from exc
                except AutomationError:
                    detected_lot = None

                position_point = points["position_order_row"]
                same_lot = detected_lot is not None and _decimal_close(
                    detected_lot, instruction.external.lot, Decimal("0.001"))
                if not same_lot and isinstance(self.windows, WindowController):
                    # The list may have been dragged since the calibration.
                    position_point = self._ctrader_row_now(
                        external_platform, "external", instruction, bound_window, position_point)
                    same_lot = position_point is not None
                if not same_lot:
                    self.log(
                        f"{external_platform} 第一筆場外訂單手數不符合，"
                        "未開啟修改視窗；"
                        "已計算場外止盈止損價格供手動複製。"
                    )
                    return {
                        "entry": instruction.format_price(entry_price),
                        "sl": instruction.format_price(sl_price),
                        "tp": instruction.format_price(tp_price),
                        "expected_lot": _plain(instruction.external.lot),
                        "detected_lot": ""
                        if detected_lot is None
                        else _plain(detected_lot),
                    }
                self.log(
                    f"{external_platform} 場外持倉核對符合，"
                    "正在開啟持倉修改視窗。"
                )
            row_window = bound_window
            if _is_mt5(external_platform):
                self._mt5_close_left_modify(bound_window, "場外", str(matched_position.ticket))
            timed_call(
                "開啟場外持倉修改視窗", self.windows.double_click,
                row_window, position_point,
                platform=external_platform, role="external",
            )
            if isinstance(self.windows, WindowController):
                modify_window = timed_call(
                    "等待場外修改視窗", self.windows.wait_for_broker_modify,
                    row_window, external_platform, points["position_sl_input"], timeout=3.0,
                    platform=external_platform, role="external",
                )
            else:
                try:
                    modify_window = timed_call(
                        "等待場外修改視窗", self.windows.wait_for_active_window_change,
                        row_window, timeout=3.0,
                        platform=external_platform, role="external",
                    )
                except AutomationError:
                    self.log(
                        f"{external_platform} 修改視窗沒有自動切到最上層，"
                        "改用校準尺寸尋找並點擊輸入欄。"
                    )
                    modify_window = timed_call(
                        "尋找場外修改視窗", self.windows.wait_for_window_matching_point_size,
                        points["position_sl_input"], timeout=3.0,
                        exclude_handles={row_window.handle},
                        platform=external_platform, role="external",
                    )
                    timed_call(
                        "定位場外 SL 輸入欄", self.windows.click,
                        modify_window, points["position_sl_input"],
                        platform=external_platform, role="external",
                    )
                    modify_window = self.windows.active_window()
            self.log(
                f"已偵測到 {external_platform} 持倉修改視窗："
                f"{modify_window.title}"
            )
            values = (
                ("position_sl_input", "止損價格", instruction.format_price(sl_price)),
                ("position_tp_input", "止盈價格", instruction.format_price(tp_price)),
            )
        else:
            self._ensure_ctrader_risk_fields(profile, "external", points)
            external_values = self._field_values(
                external_platform,
                instruction.external_direction,
                instruction.external,
                instruction,
                ctrader_uses_point_size=self._ctrader_uses_point_size(
                    external_platform, profile, "external", points
                ),
            )
            values = (
                (
                    "sl_input",
                    "止損點數",
                    next(
                        value
                        for point_name, _, value in external_values
                        if point_name == "sl_input"
                    ),
                ),
                (
                    "tp_input",
                    "止盈點數",
                    next(
                        value
                        for point_name, _, value in external_values
                        if point_name == "tp_input"
                    ),
                ),
            )
            operation_points = points

        if use_position_modify_flow:
            self.log(
                f"場外 {external_platform} 預期止盈止損："
                f"SL {instruction.format_price(sl_price)}／TP {instruction.format_price(tp_price)}。"
            )
            current_values: dict[str, Decimal] = {}
            for point_name, label, value in values:
                raw = timed_call(
                    f"讀取場外{label}", self.windows.read_edit_value,
                    modify_window, operation_points[point_name],
                    platform=external_platform, role="external",
                )
                current_values[point_name] = self._normalize_numeric_input(
                    raw, Decimal(value)
                )

            if all(
                current_values[point_name] == Decimal(value)
                for point_name, _, value in values
            ):
                if _is_mt5(external_platform):
                    timed_call(
                        "核對場外持倉並關閉修改視窗",
                        native_port.verify_position_sl_tp,matched_position,
                        sl_price,tp_price,modify_window=modify_window,
                        platform=external_platform,role="external",
                    )
                    self.last_sync["read_back"] = True
                    return None
                self.last_sync["read_back"] = True      # its own edit window shows them
                self.emergency.guard()
                self.windows.press(modify_window, "esc")
                self.windows.wait_for_active_window_change(
                    modify_window, timeout=2.0
                )
                self.log(
                    f"場外 {external_platform} 的止盈止損已與目標相同；"
                    "不需送出，已關閉修改視窗。"
                )
                return None

            confirm_point = points.get("position_modify_confirm")
            if not confirm_point:
                self.emergency.guard()
                self.windows.press(modify_window, "esc")
                self.windows.wait_for_active_window_change(
                    modify_window, timeout=2.0
                )
                raise AutomationError(
                    f"場外 {external_platform} 缺少「套用持倉 SL／TP」校準；"
                    "未送出修改。"
                )

            for point_name, label, value in values:
                if current_values[point_name] == Decimal(value):
                    continue
                self.emergency.guard()
                self.log(f"正在填入場外 {external_platform} 的{label}：{value}")
                timed_call(
                    f"輸入場外{label}", self.windows.click_and_type,
                    modify_window, operation_points[point_name], value,
                    platform=external_platform, role="external",
                )
                raw = timed_call(
                    f"讀回場外{label}", self.windows.read_edit_value,
                    modify_window, operation_points[point_name],
                    platform=external_platform, role="external",
                )
                actual = self._normalize_numeric_input(raw, Decimal(value))
                for _ in range(MODIFY_RETYPES):
                    if actual == Decimal(value):
                        break
                    # Nothing is sent before it reads back right: fill again.
                    self.log(f"場外{label}讀回 {raw}，應為 {value}；重新輸入。")
                    self.windows.wait(0.3)
                    timed_call(
                        "改單價格重新輸入", self.windows.click_and_type,
                        modify_window, operation_points[point_name], value,
                        platform=external_platform, role="external",
                    )
                    raw = self.windows.read_edit_value(
                        modify_window, operation_points[point_name])
                    actual = self._normalize_numeric_input(raw, Decimal(value))
                if actual != Decimal(value):
                    self.emergency.guard()
                    self.windows.press(modify_window, "esc")
                    self.windows.wait_for_active_window_change(
                        modify_window, timeout=2.0
                    )
                    raise AutomationError(
                        f"場外 {external_platform} 的{label}欄位讀回 {raw}，"
                        f"與目標 {value} 不符；未送出。"
                    )

            self.emergency.guard()
            timed_call(
                "送出場外 SL/TP", self.windows.click,
                modify_window, confirm_point,
                platform=external_platform, role="external",
            )
            if _is_mt5(external_platform):
                timed_call(
                    "核對場外持倉並關閉修改視窗",
                    native_port.verify_position_sl_tp,matched_position,
                    sl_price,tp_price,modify_window=modify_window,
                    platform=external_platform,role="external",
                )
                self.last_sync["read_back"] = True
                return None
            unclosed = None
            try:
                timed_call(
                    "等待場外修改完成", self.windows.wait_for_active_window_change,
                    modify_window, timeout=2.0,
                    platform=external_platform, role="external",
                )
            except AutomationError as exc:
                unclosed = exc
            if self._ctrader_modify_left_open(modify_window):
                # cTrader can keep its edit window open after the change was
                # applied. Close it with ESC only once the position list
                # shows the new SL/TP (otherwise ESC could drop the change).
                if not self._position_shows_sl_tp(
                        external_platform, instruction, sl_price, tp_price):
                    raise AutomationError(
                        f"已按場外 {external_platform} 修改送出，但修改視窗仍未關閉，"
                        "持倉列也還看不到新的止盈止損；結果不明，請先核對持倉列，不要重複送出。"
                    ) from unclosed
                self.emergency.guard()
                self.windows.press(modify_window, "esc")
                self.log(f"場外 {external_platform} 持倉列已是新的止盈止損，已關閉留下的修改視窗。")
                self.last_sync["read_back"] = True
            elif unclosed is not None:
                raise AutomationError(
                    f"已按場外 {external_platform} 修改送出，但修改視窗仍未關閉；"
                    "結果不明，請先核對持倉列，不要重複送出。"
                ) from unclosed
            elif isinstance(self.windows, WindowController):
                # The window closes for a refused change too: only the position
                # list says whether it was taken (read only, nothing resent).
                self.last_sync["read_back"] = timed_call(
                    "讀回場外 SL/TP", self._position_shows_sl_tp,
                    external_platform, instruction, sl_price, tp_price,
                    platform=external_platform, role="external",
                )
            self.log(
                f"場外 {external_platform} 持倉止盈止損" + (
                    "已送出，持倉列已是新的數值。" if self.last_sync["read_back"] else
                    "已送出；修改視窗已關閉，請核對持倉列。")
            )
            return None

        for point_name, label, value in values:
            if modify_window is None:
                timed_call(
                    f"填入場外{label}", self._fill_field,
                    profile, "external", operation_points, "場外",
                    external_platform, point_name, label, value,
                    platform=external_platform, role="external",
                )
        self.log(
            f"場外 {external_platform} 止盈止損已填入："
            f"止損 {_plain(instruction.external.sl_points)} 點，"
            f"止盈 {_plain(instruction.external.tp_points)} 點。"
        )
        return None

    def _ctrader_modify_left_open(self, modify_window) -> bool:
        """True when the exact edit window is still there after confirm."""
        if not isinstance(self.windows, WindowController):
            return False
        try:
            return any(w.handle == modify_window.handle for w in self.windows.list_windows())
        except Exception:
            return False

    def _position_shows_sl_tp(self, platform, instruction, sl_price, tp_price) -> bool:
        """Read-only: the one 場外 position already shows the new SL/TP."""
        from .demo_broker_port import DemoUiBrokerPort
        port = DemoUiBrokerPort(self, self.log)
        target = (instruction.format_price(sl_price), instruction.format_price(tp_price))
        deadline = time.monotonic() + 6.0
        while True:
            self.emergency.guard()
            try:
                positions = port.snapshot_positions(platform, "external")
            except EmergencyStopped:
                raise
            except Exception:       # e.g. cTrader rebuilding its list: look again
                positions = ()
            if (len(positions) == 1 and positions[0].sl is not None and positions[0].tp is not None
                    and (instruction.format_price(positions[0].sl),
                         instruction.format_price(positions[0].tp)) == target):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.25)

    def _activate_mt5_trade_tab(
        self,
        profile: dict[str, Any],
        role: str,
        points: dict[str, dict[str, Any]],
    ) -> None:
        point = points.get("trade_tab")
        if point is None:
            return
        self.log("正在切到 MT5 交易欄位。")
        self._click_profile_point(profile, role, point)
        self.windows.wait(0.2)

    @staticmethod
    def _offset_position_point(
        point: dict[str, Any],
        first_row: dict[str, Any],
        next_row: dict[str, Any],
        row_index: int,
    ) -> dict[str, Any]:
        result = dict(point)
        if "y_px" in result and "y_px" in first_row and "y_px" in next_row:
            row_height_px = int(next_row["y_px"]) - int(first_row["y_px"])
            result["y_px"] = int(result["y_px"]) + row_height_px * row_index
        if "y" in result and "y" in first_row and "y" in next_row:
            row_height = float(next_row["y"]) - float(first_row["y"])
            result["y"] = float(result["y"]) + row_height * row_index
        return result

    def _update_internal_sl_tp(
        self, instruction: TradeInstruction, internal_platform: str,
        entered: dict, remember: Callable[[dict], None] | None = None,
    ) -> bool:
        """場內 SL/TP to the program's new values, read back, before 場外 is
        touched. True when 場內 has them now. False (場內 left alone) when the
        position on record is no longer there. Stops, 場外 untouched too, when
        it cannot be sure it is that one position."""
        from .auto_entry import same_symbol
        from .demo_broker_port import DemoUiBrokerPort
        port = DemoUiBrokerPort(self, self.log)
        positions = timed_call(
            "讀取場內持倉", port.snapshot_positions, internal_platform, "internal",
            platform=internal_platform, role="internal",
        )
        if positions is None or len(positions) > 1:
            count = "無法確認的" if positions is None else len(positions)
            raise AutomationError(
                f"場內 {internal_platform} 讀到 {count} 筆持倉，不是剛好一筆；"
                "場內和場外都沒有改。"
            )
        if not positions or not is_entered_position(positions[0], entered):
            self._internal_position_read = positions[0] if positions else None
            self.log("場內現在沒有 LAB 記下的那筆持倉，場內不改；只改場外。")
            return False
        position = positions[0]
        if (position.direction != instruction.internal_direction
                or not _decimal_close(position.volume, instruction.internal.lot, Decimal("0.001"))):
            raise AutomationError(
                f"場內持倉（{position.direction} {_plain(position.volume)} 手）跟表上"
                f"（{instruction.internal_direction} {_plain(instruction.internal.lot)} 手）不同；"
                "場內和場外都沒有改。"
            )
        if not same_symbol(position.symbol, effective_test_symbol(instruction.symbol)):
            raise AutomationError(
                f"場內持倉是 {position.symbol}，表上是 {instruction.symbol}；"
                "場內和場外都沒有改。"
            )
        expected = str(((self.config["platforms"].get(internal_platform) or {})
                        .get("account_number") or {}).get("internal", "")).strip()
        if expected and str(position.account_id) != expected:
            raise AutomationError("場內帳號跟綁定的不同；場內和場外都沒有改。")
        sl, tp = instruction.estimated_prices(
            instruction.internal_direction, instruction.internal, position.entry_price)
        shown = f"SL {instruction.format_price(sl)}／TP {instruction.format_price(tp)}"
        done = internal_record(instruction, position)
        if position.sl == sl and position.tp == tp:
            self.log(f"程式數值改過，場內已經是 {shown}，不用改；接著改場外。")
            if remember is not None:
                remember(done)
            return True
        port.remember_verified_position_role(internal_platform, "internal", position)
        if remember is not None:
            # Stopped half-way: the next 同步 must look at 場內 again.
            remember(dict(entered, pending=True))
        timed_call("場內改 SL/TP", port.set_position_sl_tp, position, sl, tp,
                   platform=internal_platform, role="internal")
        timed_call("場內核對 SL/TP", port.verify_position_sl_tp, position, sl, tp,
                   platform=internal_platform, role="internal")
        if remember is not None:
            remember(done)
        self.log(f"程式數值改過：場內已改成 {shown} 並讀回核對；接著改場外。")
        return True

    def _read_internal_entry_price(
        self,
        instruction: TradeInstruction,
        internal_platform: str,
    ) -> Decimal:
        internal_profile = self.config["platforms"][internal_platform]
        internal_points = internal_profile.get("points", {})
        entry_point = internal_points.get("positions_entry_price")
        if entry_point is None:
            raise AutomationError(
                f"{internal_platform} 尚未校準持倉成交價位置。請到「編輯」按「校準 {internal_platform}」，做「持倉列表」那一頁。"
            )
        try:
            entry_window = self._window_for_point(
                internal_profile, "internal", entry_point
            )
        except CalibrationMismatchError as exc:
            raise CalibrationMismatchError(
                f"場內 {internal_platform}「已進場持倉成交價」校準位置無法使用。"
                f"{exc}"
            ) from exc
        self.log(
            f"正在依場內平台選擇讀取視窗：{internal_platform}，"
            f"視窗：{entry_window.title}"
        )
        if isinstance(self.windows, WindowController):
            # Both platforms already have a read-only native position adapter.
            # Prefer its unique, matched row over waiting for an OCR tooltip.
            from .demo_broker_port import DemoUiBrokerPort
            from .auto_entry import AutoEntryWorkflow, DemoAccount
            try:
                positions=timed_call(
                    "原生讀取場內持倉",DemoUiBrokerPort(self,self.log).snapshot_positions,
                    internal_platform,"internal",_window=entry_window,
                    platform=internal_platform,role="internal",
                )
            except AutomationError as exc:
                self.log(f"場內原生讀取未完成，改用已校準位置：{exc}")
            else:
                if len(positions)!=1:
                    raise AutomationError("場內不是唯一一筆持倉，未同步；請先核對持倉。")
                position=positions[0]
                expected=str(internal_profile.get("account_number",{}).get("internal","")).strip()
                AutoEntryWorkflow._validate_position(
                    position,internal_platform,instruction.internal_direction,
                    instruction.internal.lot,
                    DemoAccount(internal_platform,expected or position.account_id,"",None,True),
                    effective_test_symbol(instruction.symbol),
                )
                self._internal_position_read = position
                self.log("已從唯一匹配的場內持倉讀取成交價，略過懸浮辨識等待。")
                return position.entry_price
        if _is_ctrader(internal_platform):
            self._verify_ctrader_account(
                internal_platform, internal_profile, "internal", entry_window
            )
            trade_tab = internal_points.get("trade_tab")
            if trade_tab is None:
                raise AutomationError(
                    f"{internal_platform} 請先校準交易頁面按鈕。"
                )
            calibrated_size = (
                int(trade_tab.get("window_width", 0)),
                int(trade_tab.get("window_height", 0)),
            )
            current_size = (entry_window.width, entry_window.height)
            tab_size_matches = (
                calibrated_size[0] > 0
                and calibrated_size[1] > 0
                and abs(calibrated_size[0] - current_size[0]) <= 2
                and abs(calibrated_size[1] - current_size[1]) <= 2
            )
            if tab_size_matches:
                self.log(f"正在切到場內 {internal_platform} 交易頁面。")
                self.windows.click(entry_window, trade_tab)
                self.windows.wait(0.2)
            else:
                # Manual sync can start while the cTrader Positions tab is
                # already visible. If only the old tab-switch point belongs
                # to a different window size, never click its stale pixel;
                # first verify the calibrated lot cell on the current view.
                lot_point = internal_points.get("position_order_lot")
                lot_size_matches = bool(
                    lot_point
                    and int(lot_point.get("window_width", 0)) > 0
                    and int(lot_point.get("window_height", 0)) > 0
                    and abs(int(lot_point["window_width"]) - current_size[0]) <= 2
                    and abs(int(lot_point["window_height"]) - current_size[1]) <= 2
                )
                if not lot_size_matches:
                    raise CalibrationMismatchError(
                        f"場內 {internal_platform} 的交易頁按鈕校準尺寸為 "
                        f"{calibrated_size[0]}×{calibrated_size[1]}，目前主視窗為 "
                        f"{current_size[0]}×{current_size[1]}；"
                        "手數位置也無法在目前尺寸下核對。未操作平台，"
                        "請只重新校準交易頁按鈕。"
                    )
                try:
                    visible_lot = self.windows.read_number_near(
                        entry_window, lot_point, instruction.internal.lot
                    )
                except AutomationError as exc:
                    raise CalibrationMismatchError(
                        f"場內 {internal_platform} 的交易頁按鈕校準尺寸為 "
                        f"{calibrated_size[0]}×{calibrated_size[1]}，目前主視窗為 "
                        f"{current_size[0]}×{current_size[1]}；"
                        "未點擊舊位置，也無法確認目前是否顯示持倉列表。"
                        "請切到持倉列表後重試，或只重新校準交易頁按鈕。"
                    ) from exc
                if not _decimal_close(
                    visible_lot, instruction.internal.lot, Decimal("0.001")
                ):
                    raise AutomationError(
                        f"場內 {internal_platform} 目前持倉列表讀到的手數為 "
                        f"{_plain(visible_lot)}，預期 "
                        f"{_plain(instruction.internal.lot)}；"
                        "無法確認成交價所在列，未繼續同步。"
                    )
                self.log(
                    f"場內 {internal_platform} 交易頁按鈕是舊尺寸校準，"
                    "未點擊；已在目前顯示的持倉列表核對手數後讀取成交價。"
                )
            entry_price = self.windows.read_hover_number(
                entry_window, entry_point
            )
        else:
            entry_price = self.windows.read_number(entry_window, entry_point)
        self.log(
            f"已讀取場內 {internal_platform} 實際進場價："
            f"{instruction.format_price(entry_price)}"
        )
        return entry_price

    def _click_profile_point(
        self,
        profile: dict[str, Any],
        role: str,
        point: dict[str, Any],
    ) -> None:
        self.windows.click(self._window_for_point(profile, role, point), point)

    def _fill_profile_point(
        self,
        profile: dict[str, Any],
        role: str,
        point: dict[str, Any],
        value: str,
    ) -> None:
        self.windows.click_and_type(
            self._window_for_point(profile, role, point),
            point,
            value,
        )

    def _ctrader_snapshot_or_none(self, window, points):
        """One extra READ-ONLY panel read; None when it cannot be taken."""
        if not hasattr(self.windows, "read_fill_snapshot"):
            return None
        try:
            return self.windows.read_fill_snapshot(window, points, ctrader=True)
        except AutomationError:
            return None

    def _ctrader_screen_pip(self, batch) -> Decimal | None:
        """The panel's own pip: SL-to-TP price gap / (SL pips + TP pips).

        None when the rows under the SL / TP boxes are not readable. A gap
        that fits no 0.0001 ... 100 pip stops instead of guessing.
        """
        rows = (batch or {}).get("risk_rows") if isinstance(batch, dict) else None
        if not rows:
            return None
        try:
            values = batch["values"]
            pips = (abs(self._normalize_numeric_input(values["sl_input"]))
                    + abs(self._normalize_numeric_input(values["tp_input"])))
            gap = abs(self._normalize_numeric_input(rows["tp_price"])
                      - self._normalize_numeric_input(rows["sl_price"]))
        except (AutomationError, KeyError, TypeError):
            return None
        if pips <= 0 or gap <= 0:
            return None
        raw = gap / pips
        for exponent in range(-5, 3):
            pip = Decimal(1).scaleb(exponent)
            if abs(raw / pip - 1) <= Decimal("0.2"):
                return pip
        raise AutomationError(
            f"cTrader 止損換算看不懂：每 1 pip 約 {raw:.6g} 價格，"
            "不是常見的 0.01／0.1／1；已停止，未送單。"
        )

    def _ctrader_refill_with_pip(
        self, profile, role, platform, role_text, points, window,
        direction, side, instruction, pip,
    ):
        """Retype ONLY SL / TP with this pip and verify the whole side again."""
        values = self._field_values(
            platform, direction, side, instruction, None, ctrader_pip=pip,
        )
        for point_name, label, value in values:
            if point_name == "lot_input":
                continue
            with timed_phase(f"重填欄位－{label}", platform=platform, role=role):
                self._fill_field(
                    profile, role, points, role_text, platform,
                    point_name, label, value,
                )
        batch = self._verify_filled_side(
            profile, role, platform, role_text, points, window, None,
            direction, values,
        )
        return values, batch

    def _ctrader_check_conversion(
        self, profile, role, platform, role_text, points, window,
        direction, side, instruction, values, batch, *,
        assumed_pip, default_pip,
    ):
        """After the typed numbers read back right: do they also MEAN the
        right distance and money on this cTrader? Fix the pip once by itself
        (remembered per 方案); stop on a money mismatch. Never sends."""
        index = index_product(instruction.symbol)
        self._ctrader_still_this_product(platform, role, window, instruction.symbol, batch)
        pip = self._ctrader_screen_pip(batch)
        if pip is None:
            remade_from = getattr(instruction, f"{role}_sheet_lot", None)
            if remade_from is not None:
                # Lots LAB remade for this platform are filled only with their
                # money on the screen, and the value they were made with is
                # not kept: an older version could remember another product's
                # (653 lots of gold, over the limit, so no money row - ever).
                self.learn_ctrader("contract", platform, role, instruction.symbol, "")
            if index is not None and side.lot > LOT_LIMIT_HINT:
                # Seen 2026-12-08: IC cTrader 日經 ¥1 per point needed 335
                # lots; the panel then shows no money row at all.
                raise AutomationError(
                    f"{role_text} {platform} 讀不到止損下面的價格／金額列；"
                    f"這次 {index.label} 要 {_plain(side.lot)} 手，很可能超過這個平台的單筆上限"
                    f"（平台不接受），已停止，未送單。這個方案的 {index.label} 不適合進場。"
                )
            if remade_from is not None:
                raise ContractConverted(
                    f"{role_text} {platform} 填 {_plain(side.lot)} 手時看不到止損金額，沒辦法確認；"
                    f"改回試算表的 {_plain(remade_from)} 手重新核對。",
                    role=role, platform=platform, symbol=str(instruction.symbol),
                    contract=sheet_contract(instruction, role),
                    sheet_lot=remade_from, lot=remade_from,
                )
            if index is not None:
                raise AutomationError(
                    f"{role_text} {platform} 讀不到止損下面的價格／金額列，"
                    f"無法確認 {index.label} 的換算；已停止，未送單。"
                )
            size = usd_per_point(instruction, role) or _contract_size(instruction.symbol)
            known = self._verified_contract(profile, platform, role, instruction.symbol)
            if known is None or size is None or not same_contract(known, size):
                raise AutomationError(
                    f"{role_text} {platform} 讀不到止損下面的價格／金額列；這個帳戶的"
                    f"{_product_label(instruction.symbol)}還沒核對過 1 pip 和每手金額，"
                    "第一次一定要核對才填，已停止，未送單。"
                    "請確認 cTrader 下單面板止損欄下方有顯示價格和金額。"
                )
            self.log(
                f"{role_text} {platform} 讀不到止損下面的價格列；這個帳戶的"
                f"{_product_label(instruction.symbol)}規格之前核對過，照原本方式。"
            )
            return values, batch
        if pip != assumed_pip:
            self.log(
                f"{role_text} {platform} 止損換算不對：這個平台 1 pip＝"
                f"{_plain(pip)} 價格（原本用 {_plain(assumed_pip)}），"
                f"自動改用 {_plain(pip)} 重填 SL/TP。"
            )
            values, batch = self._ctrader_refill_with_pip(
                profile, role, platform, role_text, points, window,
                direction, side, instruction, pip,
            )
            self._ctrader_still_this_product(platform, role, window, instruction.symbol, batch)
            if self._ctrader_screen_pip(batch) != pip:
                raise AutomationError(
                    f"{role_text} {platform} 改用新換算重填後仍對不上，"
                    "已停止，未送單。"
                )
        stored = _positive_decimal(
            self.learned_ctrader("pip", platform, role, instruction.symbol)
        )
        if (stored != pip) and (stored is not None or pip != default_pip):
            self.learn_ctrader("pip", platform, role, instruction.symbol,
                               _plain(pip))
            self.log(
                f"{role_text} {platform} {instruction.symbol} 1 pip＝"
                f"{_plain(pip)} 價格，已記到這個方案，下次直接用。"
            )
        self._ctrader_money_check(platform, role_text, side, instruction, batch,
                                  role=role, profile=profile)
        return values, batch

    def _ctrader_money_check(self, platform, role_text, side, instruction, batch,
                             *, role="", profile=None):
        """The panel's SL money must be distance x lots x contract (±5%).
        The contract is what these lots were made for: the platform's own
        when LAB converted them, else the sheet's (B43 / B51), else the
        built-in one (gold 100). A clean power-of-ten difference is
        remembered and raises ContractConverted; any other difference stops.
        Not readable: allowed only when this account's contract for this
        symbol was checked before - the first time always has to be."""
        size = usd_per_point(instruction, role) or _contract_size(instruction.symbol)
        if size is None:
            return
        label = _product_label(instruction.symbol)
        rows = batch.get("risk_rows") or {}
        account = _account_money(batch.get("account_text"))
        money = percent = None
        try:
            money = abs(self._normalize_numeric_input(rows["sl_money"]))
            percent = abs(self._normalize_numeric_input(rows["sl_percent"]))
        except (AutomationError, KeyError, TypeError):
            money = None
        if account is not None and not account[0]:
            raise AutomationError(
                f"{role_text} {platform} 帳戶不是美元，試算表的金額沒辦法核對，"
                "已停止，未送單。"
            )
        problem = ""
        if account is None or money is None:
            problem = "讀不到美元帳戶的止損金額"
        # The % box must agree with money / balance; otherwise the boxes are
        # not where expected - never trust a layout guess.
        elif abs(percent - money / account[1] * 100) > max(
            Decimal("0.02"), percent * Decimal("0.15")
        ):
            problem = "止損金額列無法確定"
        if problem:
            known = self._verified_contract(profile, platform, role, instruction.symbol)
            if known is None or not same_contract(known, size):
                raise AutomationError(
                    f"{role_text} {platform} {problem}；這個帳戶的{label}還沒核對過"
                    "每手金額，第一次一定要核對才填，已停止，未送單。"
                    "請確認 cTrader 下單面板止損欄下方有顯示價格、金額和 %。"
                )
            self.log(
                f"{role_text} {platform} {problem}；這個帳戶的{label}每手金額"
                "之前核對過，這次沒有另外核對。"
            )
            return
        distance = abs(side.sl_points)
        expected = distance * size * side.lot
        if abs(money - expected) > max(Decimal(1), expected * Decimal("0.05")):
            if distance <= 0 or side.lot <= 0:
                raise AutomationError(
                    f"{role_text} {platform} 止損金額不符：預期約 ${expected:,.2f}，"
                    f"平台顯示 ${money:,.2f}；已停止，未送單。"
                )
            self._contract_differs(
                role=role, platform=platform, role_text=role_text,
                instruction=instruction, side=side,
                measured=money / (distance * side.lot), size=size,
                profile=profile,
                where=f" 止損金額不符：平台顯示 ${money:,.2f}（{_plain(side.lot)} 手），",
            )
        self._remember_contract(profile, platform, role, instruction.symbol, size)
        self.log(
            f"{role_text} {platform} 止損金額核對通過：約 ${money:,.2f}。"
        )

    def _check_mt5_symbol_spec(
        self, role_text, main_window, order_window, instruction, side, *, role="",
        platform="MT5", profile=None,
    ) -> None:
        """READ-ONLY MT5 symbol spec (money per point, lot step / min / max)
        before any value is typed. A clean power-of-ten contract difference
        raises ContractConverted (lots remade, filled again); anything else
        wrong stops. Unreadable: allowed only when this account's contract for
        this symbol was checked before - the first time always has to be."""
        from .mt5_native_readonly import (
            _USD_LIKE, mt5_spec_problem, read_mt5_symbol_spec, terminal_path_for_window,
        )
        contract = usd_per_point(instruction, role) or _contract_size(instruction.symbol)
        label = _product_label(instruction.symbol)
        try:
            account = mt5_title_account(main_window.title)
            if not account:
                raise AutomationError("主視窗標題看不到帳號")
            names = _mt5_symbol_candidates(
                getattr(order_window, "title", ""), instruction.symbol
            )
            if not names:
                raise AutomationError("訂單視窗標題看不到商品代碼")
            spec = read_mt5_symbol_spec(
                terminal_path_for_window(main_window),
                *account, names,
            )
        except Exception as exc:
            known = self._verified_contract(profile, platform, role, instruction.symbol)
            if known is None or contract is None or not same_contract(known, contract):
                raise AutomationError(
                    f"{role_text} MT5 商品規格讀不到（{exc}）；這個帳戶的{label}"
                    "還沒核對過規格，第一次一定要核對才填，已停止，未送單。"
                ) from exc
            self.log(f"{role_text} MT5 商品規格讀不到（{exc}）；這個帳戶的{label}"
                     "規格之前核對過，這次沒有另外核對。")
            return
        if contract is not None:
            if spec.get("currency") not in _USD_LIKE:
                raise AutomationError(
                    f"{role_text} MT5 帳戶幣別是 {spec.get('currency') or '未知'}，"
                    "試算表的美元金額沒辦法核對，已停止，未送單。"
                )
            if spec["tick_size"] <= 0 or spec["tick_value"] <= 0:
                raise AutomationError(
                    f"{role_text} MT5 {spec['name']} 讀不到每點金額，已停止，未送單。")
            per_point = spec["tick_value"] / spec["tick_size"]
            if not same_contract(per_point, contract):
                self._contract_differs(
                    role=role, platform=platform, role_text=role_text,
                    instruction=instruction, side=side, measured=per_point,
                    size=contract, profile=profile, where=f"（MT5 {spec['name']}）",
                )
        problem = mt5_spec_problem(spec, lot=side.lot, contract=contract)
        if problem:
            raise AutomationError(f"{role_text} {problem}已停止，未送單。")
        if contract is not None:
            self._remember_contract(profile, platform, role, instruction.symbol, contract)

    def _ctrader_uses_point_size(
        self,
        platform: str,
        profile: dict[str, Any],
        role: str,
        points: dict[str, dict[str, Any]],
    ) -> bool:
        if platform == "GooeyTrade":
            return True
        # 券商版 cTrader (bound window started from e.g. GooeyTrade cTrader).
        if (profile.get("launch", {}).get(role) or {}).get("kind") == "broker":
            return True
        if platform == "cTrader" and ctrader_mode_for_profile(
            self.config, self.profile_name
        ) == "gooey":
            return True
        role_pattern = str(profile.get("window_title", {}).get(role, ""))
        return "GooeyTrade" in role_pattern

def _plain(value: Decimal) -> str:
    text = format(value, "f")
    if "." not in text:
        return text
    return text.rstrip("0").rstrip(".")


def _positive_decimal(value) -> Decimal | None:
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None
    return number if number.is_finite() and number > 0 else None


def _ctrader_typed_pip(values, side) -> Decimal | None:
    """The pip the typed SL stands for (sl points / typed pips), if any."""
    for key, _label, value in values:
        if key != "sl_input":
            continue
        try:
            typed = Decimal(str(value))
        except (InvalidOperation, ValueError):
            return None
        if typed == 0 or side.sl_points == 0:
            return None
        return abs(side.sl_points / typed)
    return None


_USD_MARKS = ("$", "US$", "USD")


def _contract_size(symbol) -> Decimal | None:
    from .random_targets import contract_size
    return contract_size(symbol)


def _product_label(symbol) -> str:
    index = index_product(symbol)
    return index.label if index is not None else "黃金"


def _money_text(value) -> str:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return str(value)
    if number >= 1:
        return f"{number:,.2f}".rstrip("0").rstrip(".")
    return format(number.normalize(), "f")


def _account_money(text) -> tuple[bool, Decimal] | None:
    """cTrader account line "$ 48 894.19 · 1:30" -> (is USD, balance).
    Lark cTrader 5.10 (2026-12-10) writes "$\u00a053\u00a0473.45 \u2022 1:30":
    any dot / bullet separates the leverage."""
    part = re.split(r"[\u00b7\u2022\u2219\u22c5|]", str(text or ""))[0].strip()
    if not part:
        return None
    mark = "".join(
        ch for ch in part
        if not (ch.isdigit() or ch in " .,\u00a0\u202f'-\u2212")
    )
    digits = "".join(
        ch for ch in part
        if ch.isdigit() or ch in ".,"
    )
    if "," in digits and "." in digits:
        digits = digits.replace(",", "")
    elif "," in digits:
        digits = digits.replace(",", ".")
    balance = _positive_decimal(digits)
    if balance is None:
        return None
    return mark.upper() in _USD_MARKS, balance


def _mt5_symbol_candidates(title, symbol) -> list[str]:
    """MT5 codes in the order window title that stand for this symbol."""
    wanted = str(symbol or "").strip().upper()
    index = index_product(wanted)
    found = []
    for token in re.findall(r"[A-Za-z0-9][A-Za-z0-9.+_#-]*", str(title or "")):
        upper = token.upper()
        if token[:3] != upper[:3] and (index is None or index_product(upper) is not index):
            # a description word ("Gold vs US Dollar"), not a code - but
            # Bybit writes the Nikkei code itself in mixed case (Nikkei225).
            continue
        if wanted in ("GOLD", "XAUUSD"):
            ok = upper == "GOLD" or upper.startswith("XAUUSD")
        elif index is not None:
            ok = index_product(upper) is index
        else:
            ok = upper == wanted or any(
                upper.startswith(wanted + s) for s in (".", "+", "-", "_")
            )
        if ok and token not in found:
            found.append(token)
    if wanted in ("GOLD", "XAUUSD"):
        # GOLD#, XAUUSD!, XAU/USD: the whole code as the title writes it.
        code = mt5_title_code(title)
        if gold_code(code) and code not in found:
            found.insert(0, code)
    elif index is not None:
        # #US30, .US500: that one, not the US30 listed beside it.
        code = (mt5_title_code(title).split() or [""])[0]
        if code[:1] in ("#", ".") and index_product(code) is index:
            found.insert(0, code)
    return found


def internal_targets_changed(instruction: TradeInstruction, entered: dict) -> bool:
    """True when the program's 場內 SL/TP points differ from the ones 場內 was
    last set to, or a change of 場內 did not finish (pending). A missing or
    unreadable record never changes 場內."""
    try:
        sl, tp, fill = (Decimal(str(entered[key])) for key in ("sl", "tp", "entry"))
    except (KeyError, TypeError, InvalidOperation):
        return False
    if not fill.is_finite():
        return False
    return bool(entered.get("pending")) or (
        instruction.internal.sl_points, instruction.internal.tp_points) != (sl, tp)


def is_entered_position(position, entered) -> bool:
    """Is this the position on record? Same fill price, and the same ticket
    when the record has one (records before 2026-12-21 do not)."""
    try:
        if Decimal(str(entered["entry"])) != position.entry_price:
            return False
    except (KeyError, TypeError, InvalidOperation):
        return False
    ticket = str(entered.get("ticket") or "").strip()
    return not ticket or ticket == str(position.ticket)


def internal_record(instruction: TradeInstruction, position) -> dict:
    """What 場內 is set to now, for the next 同步 SL/TP."""
    return dict(sl=str(instruction.internal.sl_points), tp=str(instruction.internal.tp_points),
                entry=str(position.entry_price), ticket=str(position.ticket))


def _same_number(first, second) -> bool:
    try:
        return Decimal(str(first)) == Decimal(str(second))
    except InvalidOperation:
        return False


def _plain_or_none(value) -> str:
    return "沒設" if value is None else _plain(value)


def _decimal_close(
    actual: Decimal,
    expected: Decimal,
    tolerance: Decimal,
) -> bool:
    return abs(actual - expected) <= tolerance


def _wrong_ctrader_account(role, shown, bound) -> str:
    """What to do is said too: the old 「請更改場內帳號」 did not say where."""
    side = "場內" if role == "internal" else "場外"
    return (f"{side} cTrader 帳號不符：目前偵測到 {shown}，綁定帳號是 {bound}。"
            f"請在 cTrader 換回 {bound}；要改用 {shown}，就到「編輯」重新綁定{side}視窗。")


def _is_ctrader(platform: str) -> bool:
    return platform in {"GooeyTrade", "cTrader"}


def _is_mt5(platform: str) -> bool:
    return platform in {"MT5", "BYBIT MT5", "原版MT5"}


def _uses_position_modify_flow(platform: str) -> bool:
    return _is_mt5(platform) or _is_ctrader(platform)


def product_name(symbol) -> str:
    """How LAB names a product to the user (日經 225, 黃金)."""
    symbol = str(symbol or "").strip().upper()
    index = index_product(symbol)
    if index is not None:
        return index.label
    return {"XAUUSD": "黃金", "GOLD": "黃金", "XAGUSD": "白銀", "SILVER": "白銀"}.get(symbol, symbol)


def _symbol_name_box(controls):
    """cTrader order panel's product name box among fresh controls (or None)."""
    for item in controls or ():
        try:
            if (str(item.element_info.automation_id).endswith(
                    "SymbolQuickInfoTemplates__TextBlock_Description_AId")
                    and item.is_visible()):
                return item
        except Exception:
            continue
    return None


def switched_products_line(switched: dict, platforms: dict) -> str:
    """One line for the entry result: which platform LAB switched, to what."""
    parts = []
    for role, side in (("internal", "場內"), ("external", "場外")):
        platform = platforms.get(role, "")
        code = switched.get((platform, role))
        if code:
            parts.append((f"{side} {platform}", code))
    if not parts:
        return ""
    if len({code for _, code in parts}) == 1:
        names = "、".join(name for name, _ in parts)
        return f"已自動切換商品：{names} {'都' if len(parts) > 1 else ''}改成 {parts[0][1]}"
    return "已自動切換商品：" + "、".join(f"{name} 改成 {code}" for name, code in parts)
