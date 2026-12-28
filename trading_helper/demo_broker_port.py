"""GUI-controlled execution port with strict readback guards.

No orders are performed during imports, tests, construction or inspection.
Only a user-initiated "fill both" may reach submit_once. Every account must
be reverified immediately before ONE click. The command is NEVER retried on
timeout/uncertainty. Position reading is required both before and after the
click; missing/multiple/unknown IDs fail closed.
"""
from __future__ import annotations

import hashlib
import os
import re
import time
from dataclasses import replace
from decimal import Decimal, InvalidOperation

from .auto_entry import DemoAccount, Position, same_symbol
from .products import (
    INDEX_PRODUCTS, gold_code, gold_name, index_name_matches, index_product, ordinary_code,
    position_symbol, remember_position_code,
)
from .test_mode import effective_test_symbol
from .phase_timing_report import timed_call, timed_phase
from .windows import (
    AutomationError, EmergencyStopped, MODIFY_RETYPES, WindowInfo, WindowController,
    mt5_title_account, mt5_title_code, mt5_title_is_gold, windows_scale,
)
from .uia_inventory import (
    fresh_controls, ACCOUNT_ID, PLACE_ORDER_ID, PLACE_ORDER_IDS, PLACE_ORDER_TARGETS,
    QUANTITY_UNIT_ID, SYMBOL_DESCRIPTION_ID,
)

CTRADER_DESCRIPTIONS = {
    "GOLD": "Gold vs US Dollar", "XAUUSD": "Gold vs US Dollar",
    "XAGUSD": "Silver vs US Dollar", "SILVER": "Silver vs US Dollar",
    "EURUSD": "Euro vs US Dollar", "BTCUSD": "Bitcoin vs US Dollar",
    "ETHUSD": "Ethereum vs US Dollar",
    # Indices: GooeyTrade's own full names (another broker's name is
    # confirmed once by its keywords and remembered per 方案).
    **{code: product.ctrader_description
       for code, product in INDEX_PRODUCTS.items()
       if product.ctrader_description},
}


# What a cTrader window showed lately (account number, how many positions),
# by window handle - from any read, e.g. the 15 s background close list.
# Only used to decide the ORDER of steps (bring cTrader to the front first:
# a background cTrader answers screen reads several times slower); every
# action still re-reads the account fresh before it clicks or types.
RECENT_SECONDS = 60.0
_RECENT_CTRADER: dict = {}


def _digits(text) -> str:
    return "".join(ch for ch in str(text or "") if ch.isdigit())


def remember_ctrader(handle, **values) -> None:
    try:
        handle = int(handle)
    except (TypeError, ValueError):
        return
    if not handle:
        return
    now = time.monotonic()
    entry = _RECENT_CTRADER.setdefault(handle, {})
    for key, value in values.items():
        entry[key] = (value, now)
    if "account" in values:
        from .windows import note_display_account
        note_display_account(handle, values["account"])


def recent_ctrader(handle, key, max_age=RECENT_SECONDS):
    """The value read lately for this window, None when unknown / too old."""
    try:
        value, at = _RECENT_CTRADER.get(int(handle), {})[key]
    except (KeyError, TypeError, ValueError):
        return None
    return value if 0 <= time.monotonic() - at <= max_age else None


def recent_account(handle):
    """The account seen on this cTrader window within a minute, by any read."""
    from .windows import recent_display_account
    return recent_ctrader(handle, "account") or recent_display_account(handle, RECENT_SECONDS)


def recent_ctrader_has_position(handle, expected_account) -> bool:
    """Seen lately: this window shows the bound account AND holds a position."""
    expected = _digits(expected_account)
    return bool(expected and recent_ctrader(handle, "account") == expected
                and (recent_ctrader(handle, "positions") or 0) > 0)


class WrongProductError(AutomationError):
    """The platform shows another product: LAB can switch it, then check again."""


def auto_entry_points_needed(platform, direction, needs_modify) -> list:
    """The calibration an automatic entry needs on one side. One list for the
    check before Send and for the page, which says so before a form is
    touched (it used to be found only after both forms were filled)."""
    required=[
        "lot_input","sl_input","tp_input",
        ("order_submit_buy" if direction=="BUY"
         else "order_submit_sell")
        if "MT5" in platform.upper() else "order_submit_button",
    ]
    if needs_modify:
        required.extend((
            "position_order_row","position_sl_input",
            "position_tp_input","position_modify_confirm",
        ))
    return required


def calibration_point_usable(point) -> bool:
    """A saved calibration point with every number it needs."""
    return bool(point) and isinstance(point,dict) and all(
        isinstance(point.get(k),(int,float)) and
        point[k]>=0
        for k in ("x_px","y_px","window_width","window_height")
    ) and bool(point["window_width"]) and bool(point["window_height"])


class DemoUiBrokerPort:
    def __init__(self, automation, log, *, draw_internal=False):
        self.automation=automation
        self.log=log
        self.draw_internal=draw_internal
        # How many times a send key was about to be pressed, counted BEFORE
        # the press (submit_once). An entry that stops with this number
        # unchanged pressed no send key at all; auto_entry reads it.
        self.click_attempts=0
        # A position ticket is assigned its role only after the matching
        # new position has been confirmed. Never infer role from the
        # same broker window's possibly shared title binding.
        # Ticket values can overlap across two separate brokers.
        self._ticket_role: dict[tuple[str, str], str] = {}
        # (platform, role): the product whose full name the order panel showed
        # at the last check - the one right before Send.
        self._named: dict[tuple[str, str], str] = {}
        # ticket -> the position's code as cTrader writes it.
        self._shown_codes: dict[str, str] = {}
        self._pending_modify_windows: dict[tuple[str, str], object] = {}
        # role: the MT5 order window the last order was sent from.
        self._sent_order_windows: dict[str, object] = {}
        # The row each new position was confirmed with (full read, SL/TP
        # columns included) and when: the 場內 SL/TP check right after
        # may use it instead of reading the whole list again.
        self._fill_reads: dict[tuple[str, str], tuple[Position, float]] = {}
        self._account_binding: dict[tuple[str, str], DemoAccount] = {}
        self._expected_accounts: dict[tuple[str,str],DemoAccount] = {}
        self._expected_symbol: str | None = None
        # Explicit, process-scoped LAB test override. It changes only which
        # instrument the order window is checked against; all account,
        # ownership, calibration, field-readback and submit guards remain.
        requested_override = str(os.environ.get(
            "TRADING_HELPER_TEST_SYMBOL_OVERRIDE", ""
        )).strip().upper()
        self._test_symbol_override = (
            requested_override
            if requested_override in {"BTCUSD", "ETHUSD"}
            else ""
        )
        self._test_symbol_override_notice_logged = False
        self._skip_symbol_check_for_test = (
            self._test_symbol_override in {"BTCUSD", "ETHUSD"}
            and str(os.environ.get(
                "TRADING_HELPER_TEST_SKIP_SYMBOL_CHECK", ""
            )).strip() == "1"
        )
        self._symbol_skip_notice_logged = False
        # Local performance telemetry only. No accounts, quantities or
        # trading data are logged; this never changes order-click behavior.
        self.submit_phase_timings: dict[str, dict[str, float]] = {}

    def prove_terminal_rejection(self, platform: str, role: str,
                                 attempt_key: str, account_id: str,
                                 symbol: str):
        # No authenticated, correlated broker order status/history is
        # exposed by the current GUI-only adapter. An empty Positions grid
        # or timeout is NOT a definitive rejection. Fail closed.
        return None

    def remember_verified_position_role(
        self, platform: str, role: str, position: Position
    ) -> None:
        """Local bookkeeping after a separately verified read-only fill."""
        if (role not in ("internal","external")
            or position.platform != platform or not position.ticket):
            raise AutomationError("成交持倉與場別不一致，拒絕修改止盈止損。")
        expected=self._account_binding.get((platform,role))
        if expected is None or expected.account_id != position.account_id:
            raise AutomationError("持倉帳戶與已核對帳戶不一致。")
        key=(platform,position.ticket)
        current=self._ticket_role.get(key)
        if current is not None and current!=role:
            raise AutomationError("同一持倉在兩邊場別的對應關係矛盾。")
        self._ticket_role[key]=role

    def set_expected_symbol(self, symbol: str) -> None:
        self._expected_symbol=str(symbol or "").strip().upper()

    def _fresh_form_controls(self, window):
        from pywinauto import Desktop
        symbol = self._test_symbol_override or self._expected_symbol
        description = CTRADER_DESCRIPTIONS.get(symbol)
        text_ids = (ACCOUNT_ID, QUANTITY_UNIT_ID)
        if index_product(symbol) is not None or gold_code(symbol):
            # Its full name differs per broker: read the name box.
            text_ids += (SYMBOL_DESCRIPTION_ID,)
        return fresh_controls(Desktop(backend='uia').window(handle=window.handle),
                              text_ids=text_ids, text_names=(description,),
                              button_ids=PLACE_ORDER_IDS)

    def _learned_name(self, platform, role, symbol) -> str:
        reader = getattr(self.automation, "learned_ctrader", None)
        if reader is None:
            return ""
        value = reader("name", platform, role, symbol)
        return value if isinstance(value, str) else ""

    def _learn_name(self, platform, role, symbol, name) -> None:
        writer = getattr(self.automation, "learn_ctrader", None)
        if writer is not None:
            writer("name", platform, role, symbol, name)

    def set_expected_accounts(
        self, accounts: dict[tuple[str,str],DemoAccount]
    ) -> None:
        """Require every fresh account read to match an earlier preflight."""
        self._expected_accounts=dict(accounts)

    def _verify_instrument(
        self, platform: str, role: str, win, *, _controls=None
    ) -> None:
        expected=self._expected_symbol
        if not expected:
            raise AutomationError("沒有可信的本次商品代碼，禁止送單。")
        verification_symbol = expected
        if self._test_symbol_override:
            verification_symbol = self._test_symbol_override
            if not self._test_symbol_override_notice_logged:
                self.log(
                    f"LAB 測試模式：本次訂單視窗商品依 "
                    f"{verification_symbol} 核對，略過訊號商品 "
                    f"{expected} 的一致性檢查。"
                )
                self._test_symbol_override_notice_logged = True
        supported_test_platform = (
            str(platform).strip().casefold() in {"mt5", "ctrader"}
        )
        if self._skip_symbol_check_for_test and supported_test_platform:
            if not self._symbol_skip_notice_logged:
                self.log(
                    f"LAB {verification_symbol} 假日測試：暫時略過 MT5 與 cTrader "
                    "下單視窗的商品名稱核對。完成測試後請關閉測試開關。"
                )
                self._symbol_skip_notice_logged = True
            return
        # Instrument identity MUST match the actual order pane now open,
        # not merely a chart seen earlier or the spreadsheet label. A
        # temporary LAB test override deliberately substitutes an explicit
        # test ticker for the spreadsheet symbol, while still requiring the
        # live order pane to match that ticker.
        if "MT5" in platform.upper():
            if not self.mt5_symbol_matcher(verification_symbol)(win.title):
                raise WrongProductError(
                    f"MT5 訂單商品與試算表 {expected} 未核對成功。"
                )
            return
        from pywinauto import Desktop
        wanted=CTRADER_DESCRIPTIONS.get(verification_symbol)
        index=index_product(verification_symbol)
        if not wanted and index is None:
            raise AutomationError(
                f"cTrader 尚未驗證 {verification_symbol} 商品描述欄位，拒絕送單。"
            )
        if _controls is None:
            info=Desktop(backend="uia").window(handle=win.handle)
            controls=info.descendants(control_type="Text")
        else:
            controls=_controls
        self._verify_ctrader_unit(controls)
        panel=self._panel_names(controls,win)
        names=[name for name,at_top in panel if at_top]
        if index is None:
            gold=gold_code(verification_symbol)
            matches=([name for name in names if name==wanted]
                     or [name for name in names if gold and gold_name(name)])
            if len(matches)!=1:
                self._raise_if_panel_moved(panel)
                self._seen(platform,role,win,"")
                shown=[name for name in names if name]
                raise WrongProductError(
                    f"cTrader 目前開單商品不是唯一的 {wanted}"
                    +(f"（現在顯示「{shown[0]}」）" if len(shown)==1 else "")
                    +"，禁止送單。"
                )
            self._seen(platform,role,win,verification_symbol)
            return
        # Index: GooeyTrade's own name, a name this 方案 confirmed before,
        # or - the first time - a name that plainly says this index.
        accepted={name for name in (
            wanted, self._learned_name(platform,role,verification_symbol)
        ) if name}
        if sum(1 for name in names if name in accepted)==1:
            self._seen(platform,role,win,verification_symbol)
            return
        shown=[name for name in names if name]
        if len(shown)==1 and index_name_matches(index,shown[0]):
            self._learn_name(platform,role,verification_symbol,shown[0])
            self.log(
                f"cTrader 商品名稱「{shown[0]}」第一次出現，判定是 "
                f"{index.label}，已記到這個方案。"
            )
            self._seen(platform,role,win,verification_symbol)
            return
        if not shown:
            self._raise_if_panel_moved(panel)
        seen=f"「{shown[0]}」" if len(shown)==1 else ""
        self._seen(platform,role,win,"")
        raise WrongProductError(
            f"cTrader 目前開單商品{seen}不是 {index.label}，禁止送單。"
        )

    def _seen(self, platform, role, win, symbol) -> None:
        """Which product this cTrader window's order panel showed at its last
        check ("" = another one): the fill skips the extra check before
        typing while nothing changed; the check at Send stays."""
        self._named[(platform,role)]=symbol
        seen=getattr(self.automation,"product_seen",None)
        if isinstance(seen,dict):
            seen[(platform,role)]=(getattr(win,"handle",None),symbol)

    @staticmethod
    def mt5_symbol_matcher(verification_symbol):
        """text -> does it name this product (an MT5 order title, or a
        chart's product 「XAUUSD+」)."""
        index=index_product(verification_symbol)
        accepted=(
            ("XAUUSD",) if verification_symbol in ("GOLD","XAUUSD")
            else ("XAGUSD",) if verification_symbol in ("SILVER","XAGUSD")
            else index.codes if index is not None
            else (verification_symbol,)
        )
        # Index codes end in digits: NAS100 must not match NAS1000.
        tail=r"(?![A-Z0-9])" if index is not None else r"(?![A-Z])"
        patterns=[re.compile(r"(?<![A-Z])"+re.escape(s)+tail) for s in accepted]
        gold=gold_code(verification_symbol)
        # An index by its code only: a fund's or a future's description says
        # 「SPDR S&P500 ETF」, 「NAS100 future」 too.
        read=mt5_title_code if index is not None else (lambda text: text)
        sure=lambda text: any(p.search(str(read(text) or "").upper()) for p in patterns)
        matches=lambda text: sure(text) or (gold and mt5_title_is_gold(text))
        # With charts of several, XAUUSD+ is taken before XAUUSDm, and one
        # called GOLD (at some brokers a mining share) last.
        # An index's less usual codes (NDX100) only when no usual one is there.
        usual=[re.compile(r"(?<![A-Z])"+re.escape(s)+tail) for s in index.aliases] if index is not None else None
        matches.rank=lambda text: (
            0 if usual is not None and any(p.search(mt5_title_code(text).upper()) for p in usual)
            else 2 if usual is not None
            else 0 if sure(text) and (not gold or gold_code(mt5_title_code(text)))
            else 1 if mt5_title_code(text).upper().startswith("XAUUSD") else 2)
        matches.ordinary=lambda code: ordinary_code(code,verification_symbol)
        return matches

    def _stop_if_not_known_after(self, platform, win) -> None:
        """Before anything is sent: MT5 lists the new position under this very
        code (XAUUSD_SB). One LAB would not take for this product there would
        leave one side in and the other's SL/TP not synced."""
        symbol=self.switch_symbol()
        code=(mt5_title_code(getattr(win,"title","")).split() or [""])[0]
        if (symbol and "MT5" in platform.upper()
                and self.mt5_symbol_matcher(symbol)(code) and not same_symbol(code,symbol)):
            raise WrongProductError(
                f"LAB 還不認得這個 MT5 的商品代碼「{code}」，已停止，未送單。"
                "請把這個代碼告訴做這個程式的人。"
            )

    def switch_symbol(self):
        """The product this fill must show, for switching; "" when the
        product check is off (LAB holiday test) - then nothing is switched."""
        if self._skip_symbol_check_for_test:
            return ""
        return self._test_symbol_override or self._expected_symbol

    def ctrader_symbol_codes(self, platform, role, symbol):
        """What to type in cTrader's product search, in order: the code this
        方案 picked before, the one its position was shown under (chosen by
        hand: NDX), then the usual codes (IC: JP225, Lark: JPN225)."""
        index=index_product(symbol)
        usual=(("XAUUSD","GOLD") if symbol in ("GOLD","XAUUSD")
               else ("XAGUSD",) if symbol in ("SILVER","XAGUSD")
               else (*index.aliases,*index.more[:4]) if index is not None else (symbol,))
        reader=getattr(self.automation,"learned_ctrader",None)
        learned=[reader(kind,platform,role,symbol) for kind in ("code","held")] if reader is not None else []
        codes=[]
        for code in (*learned,*usual):
            code=str(code or "").strip().upper()
            if code and code not in codes:
                codes.append(code)
        return codes

    def wrong_mt5_order_dialogs(self, platform, role):
        """MT5 order windows of this account that show another product."""
        profile,main=self._bound(platform,role)
        wrong=[]
        for candidate in self.automation.windows.list_windows():
            if candidate.handle==main.handle or not re.match(
                r"^(?:Order|訂單|订单)\s*[:：]\s*",str(candidate.title or ""),re.IGNORECASE):
                continue
            if not self._mt5_owned_order_dialog(main.handle,candidate.handle):
                continue
            try:
                self._verify_instrument(platform,role,candidate)
            except WrongProductError:
                wrong.append(candidate)
            except AutomationError:
                continue
        return main,wrong

    def pick_mt5_order_symbol(self, platform, role) -> str:
        """The one open New Order window shows another product: choose this
        one in it. "" when that cannot be done; its title is checked by the
        caller as ever."""
        symbol=self.switch_symbol()
        main,wrong=self.wrong_mt5_order_dialogs(platform,role)
        if not symbol or len(wrong)!=1:
            return ""
        windows=self.automation.windows
        # The very code of the chart in front (just checked): what New Order
        # would have opened with.
        return windows.mt5_pick_order_symbol(
            wrong[0].handle,self.mt5_symbol_matcher(symbol),windows.mt5_front_chart(main))

    def other_mt5_order_product(self, platform, role) -> str:
        """The product of the one open order window that is not this one's."""
        if not isinstance(self.automation.windows,WindowController) or not self.switch_symbol():
            return ""
        _,wrong=self.wrong_mt5_order_dialogs(platform,role)
        return mt5_title_code(wrong[0].title) if len(wrong)==1 else ""

    @staticmethod
    def _panel_name_area(win):
        """Where this cTrader window's order panel shows its product name:
        (its column from, the window's middle, top from, top to). Measured
        on a full-screen window at 125 %: the panel is the last 529 px, the
        name 154-289 px below the top. Follows the window's place, its size
        and Windows' scaling (fixed screen pixels refused gold on a laptop,
        a 4K screen and a second monitor)."""
        try:
            left,top,right=(int(getattr(win,side)) for side in ("left","top","right"))
        except (AttributeError,TypeError,ValueError):
            return 1400,1400,145,280
        if right-left<400:
            return 1400,1400,145,280
        k=windows_scale(getattr(win,"handle",0),default=1.25)/1.25
        return right-529*k,(left+right)/2,top+154*k,top+289*k

    @classmethod
    def _panel_names(cls, controls, win) -> list:
        """(name, is it where the panel's top puts it) of every product name
        box in the order panel's column; a wider panel's one only when that
        column has none."""
        column,middle,top_from,top_to=cls._panel_name_area(win)
        panel,wider,out_of_sight=[],[],False
        for item in controls:
            if (str(item.element_info.control_type)!="Text"
                    or not str(item.element_info.automation_id).endswith(
                        "SymbolQuickInfoTemplates__TextBlock_Description_AId")):
                continue
            rect=item.rectangle()
            if not item.is_visible():
                out_of_sight=(out_of_sight or rect.left>=column
                              or rect.left==rect.right)     # scrolled away: no place
                continue
            entry=(str(item.window_text()).strip(),top_from<=rect.top<=top_to)
            if rect.left>=column:
                panel.append(entry)
            elif rect.left>=middle:
                wider.append(entry)
        # The panel is there, its name scrolled away: another box is not it.
        return panel or ([] if out_of_sight else wider)

    @staticmethod
    def _verify_ctrader_unit(controls) -> None:
        """The lots LAB types must be counted as lots there: with cTrader set
        to Units the same number is another amount."""
        for item in controls:
            if (str(item.element_info.control_type)!="Text"
                    or str(item.element_info.automation_id)!=QUANTITY_UNIT_ID
                    or not item.is_visible()):
                continue
            unit=str(item.window_text()).strip()
            if unit and unit.casefold() not in ("lot","lots","手","手數","手数"):
                raise AutomationError(
                    f"cTrader 的數量單位是「{unit}」，不是 Lots，已停止，未送單。"
                    "請到 cTrader 左下角 Settings → Application → Assets，"
                    "把交易單位改成 Lots 再試。"
                )

    @staticmethod
    def _raise_if_panel_moved(panel) -> None:
        """The name box IS there, just not where the order panel's top puts
        it (the panel was scrolled): say so instead of 'wrong product'."""
        if any(name and at_top for name,at_top in panel):
            return                      # a name is at the top: another product
        if not any(name and not at_top for name,at_top in panel):
            return
        raise AutomationError(
            "cTrader 右邊下單面板的位置跟校準時不一樣（可能被往下捲了），"
            "看不到商品名稱；已停止，未送單。請把下單面板捲回最上面再試。"
        )

    def _bind_verified_account(
        self, platform: str, role: str, account: DemoAccount
    ) -> DemoAccount:
        key=(platform,role)
        expected=self._expected_accounts.get(key)
        if expected is not None and expected!=account:
            raise AutomationError(
                f"{role} {platform} 交易帳戶在填表前後不同，"
                "已停止送單；請重新核對帳號和持倉。"
            )
        previous=self._account_binding.get(key)
        if previous is not None and previous!=account:
            raise AutomationError(
                f"{role} {platform} 交易帳戶在執行期間被切換，"
                "已停止送單；請重新檢查帳號和持倉。"
            )
        self._account_binding[key]=account
        return account

    def put_back_minimized(self):
        """Re-minimize every window restore_minimized opened for a read."""
        for handle in self.__dict__.pop("_restored_for_reading", []):
            try:
                self.automation.windows.minimize_quietly(handle)
            except Exception:
                pass

    def _bound(self, platform, role):
        profile=self.automation.config["platforms"][platform]
        pattern=profile["window_title"][role]
        account=profile.get("account_number",{}).get(role,"")
        account_options={"expected_account":account} if account else {}
        if (getattr(self, "view_only", False)
                and isinstance(self.automation.windows, WindowController)):
            # Read-only checks never restore or maximize either platform.
            # The bound account is checked even with one window open.
            window=self.automation.windows.find_broker_main_for_display(
                pattern,platform=platform,**account_options,
            )
            if "MT5" not in platform.upper() and self.automation.windows.is_minimized(window.handle):
                if not getattr(self, "restore_minimized", False):
                    raise AutomationError("cTrader 縮小中，略過這次讀取。")
                # A check that must not be skipped (close confirmation, next
                # SL): show it without focus, read, then minimize it again.
                window=self.automation.windows.show_for_reading(window)
                self.__dict__.setdefault("_restored_for_reading", []).append(window.handle)
            return profile,window
        if (platform in ("cTrader", "GooeyTrade")
                and isinstance(self.automation.windows, WindowController)):
            # Production entrypoints all share WindowController's
            # calibrated MAIN HWND resolver. Fake adapters keep the older
            # shape to preserve offline compatibility without OS windows.
            # The fill's first check may pick the window by an account seen
            # lately: the fill re-checks it fresh, in front, before typing.
            if (account and getattr(self,"prefer_recent_account",False)
                    and profile.get("points",{}).get("account_number")):
                account_options["known_account"]=recent_account
            return profile,self.automation.windows.find_calibrated_main(
                pattern,profile.get("points",{}).get("lot_input",{}),
                platform=platform,**account_options,
            )
        if "MT5" in platform.upper() and isinstance(self.automation.windows, WindowController):
            return profile,self.automation.windows.find_broker_main(
                pattern,platform=platform,**account_options,
            )
        window=self.automation.windows.find(pattern)
        if "MT5" not in platform.upper() and isinstance(window, WindowInfo):
            # A cTrader popup and the REAL trading window can have the
            # same title. EnumWindows returns the popup first while it is
            # foremost; re-reading the popup will NEVER reveal an account.
            # The user's existing lot-input calibration uniquely identifies
            # the full-size main window without an expensive UIA rescan.
            point=profile.get("points",{}).get("lot_input",{})
            width=int(point.get("window_width",0))
            height=int(point.get("window_height",0))
            if width>0 and height>0 and (
                abs(window.width-width)>2 or abs(window.height-height)>2
            ):
                candidates=self.automation.windows.find_all(pattern)
                matches=[
                    candidate for candidate in candidates
                    if isinstance(candidate,WindowInfo)
                    and abs(candidate.width-width)<=2
                    and abs(candidate.height-height)<=2
                ]
                if len(matches)!=1:
                    raise AutomationError(
                        "cTrader 標題相符但校準尺寸無唯一主視窗"
                        f"（符合 {len(matches)} 個），不操作。"
                    )
                window=matches[0]
                self.log(
                    "cTrader 偵測到同名對話視窗；已選回唯一"
                    "符合校準尺寸的主交易視窗。"
                )
        return profile,window

    @staticmethod
    def _decimal(raw, *, empty_ok=False):
        text=str(raw or "").strip().replace("\u00a0","").replace(" ","")
        if text in ("","—","–","-","N/A"):
            if empty_ok:return None
            raise AutomationError("MT5 持倉數值空白，不可推測。")
        if text.count(",") and text.count("."):
            # 4,101.45 - or 4.101,45 as some Windows regions write it.
            text=(text.replace(".","").replace(",",".")
                  if text.rfind(",")>text.rfind(".") else text.replace(",",""))
        elif text.count(",")==1 and "." not in text:
            first,last=text.split(",")
            text=text.replace(",", "." if len(last)!=3 else "")
        try:
            result=Decimal(text)
        except (ValueError,InvalidOperation) as exc:
            raise AutomationError(f"MT5 持倉數值不可辨識：{raw!r}") from exc
        if not result.is_finite():
            raise AutomationError("MT5 持倉數值不是有限數。")
        return result

    @classmethod
    def _ctrader_quantity_lots(cls, raw) -> Decimal:
        """Read cTrader's quantity as LOTS, not as a raw numeric UI label.

        cTrader native Positions UIA currently renders e.g. "0.74 Lots".
        The known trailing 'Lot'/'Lots' token is a display unit, not part
        of the amount. Don't change the price/SL/TP numeric parser.
        """
        value = str(raw or "").strip().replace("\u00a0", " ")
        match = re.fullmatch(
            r"(?P<number>[+-]?[\d., ]+)\s+Lots?",
            value, re.IGNORECASE,
        )
        if match is not None:
            value = match.group("number").strip()
        # Treat a clearly formatted European grouped amount 1.000,25
        # as 1000.25, not 1.00025. Unknown mixed-separator formats must
        # stop rather than silently change a trading volume.
        cleaned = value.replace(" ", "")
        if "." in cleaned and "," in cleaned:
            if cleaned.rfind(",") > cleaned.rfind("."):
                if not re.fullmatch(r"[+-]?\d{1,3}(?:\.\d{3})+,\d+", cleaned):
                    raise AutomationError(
                        f"cTrader Lots 手數格式不明：{raw!r}"
                    )
                value = cleaned.replace(".", "").replace(",", ".")
            elif not re.fullmatch(
                r"[+-]?\d{1,3}(?:,\d{3})+\.\d+", cleaned
            ):
                raise AutomationError(
                    f"cTrader Lots 手數格式不明：{raw!r}"
                )
        number = cls._decimal(value)
        if number <= 0:
            raise AutomationError(
                f"cTrader 持倉 Lots 手數非正數，無法確認：{raw!r}"
            )
        return number

    @staticmethod
    def _side(raw):
        text=str(raw).strip().casefold()
        if text in ("buy","long","買入","多"):return "BUY"
        if text in ("sell","short","賣出","空"):return "SELL"
        raise AutomationError(f"持倉方向無法可靠辨識：{raw!r}")

    def ctrader_to_front(self, platform: str, role: str) -> None:
        """Put the bound cTrader in front BEFORE its account / position checks
        (one-side entry, and the position read right before a two-sided send).
        A background cTrader answers each read in seconds
        (seen: 26 s for the account alone, nothing on screen meanwhile), one
        in front in a moment. The window is picked by the account seen on it
        lately, like a fill; the account is read fresh right after, and the
        fill checks it again before typing. Last seen with another account,
        or Windows refuses the switch: the checks simply run as before."""
        if ("MT5" in platform.upper()
                or not isinstance(self.automation.windows, WindowController)):
            return
        profile=self.automation.config["platforms"][platform]
        points=profile.get("points",{})
        account=profile.get("account_number",{}).get(role,"")
        if not account or not points.get("account_number") or not points.get("lot_input"):
            return          # the fill could not re-check the account in front
        from .windows import ACCOUNT_HINT_SECONDS, recent_display_account
        seen=lambda handle: recent_display_account(handle,ACCOUNT_HINT_SECONDS)
        window=self.automation.windows.find_calibrated_main(
            profile["window_title"][role],points["lot_input"],
            platform=platform,expected_account=account,known_account=seen,
        )
        if seen(window.handle) not in (None,_digits(account)):
            return          # the only cTrader open shows another account
        try:
            with timed_phase("cTrader 先切到前景",platform=platform,role=role):
                self.automation.windows.focus(window)
        except EmergencyStopped:
            raise
        except AutomationError as exc:
            self.log(f"cTrader 沒有先切到前景（{exc}），照原本順序核對。")

    def inspect_account(
        self, platform: str, role: str, *, _controls=None, _window=None
    ) -> DemoAccount:
        if _window is None:
            profile,window=self._bound(platform,role)
        else:
            window=_window
        title=str(window.title or "")
        if "MT5" not in platform.upper():
            self._last_ctrader_handle=getattr(window,"handle",None)
            recent=(recent_account(self._last_ctrader_handle)
                    if getattr(self,"prefer_recent_account",False) else None)
            if recent:
                # Read moments ago (e.g. by the background close list): no
                # slow read of a background window; the fill re-checks the
                # account fresh, in front, before typing anything.
                return self._bind_verified_account(
                    platform,role,DemoAccount(platform,recent,"",None,True))
        if "MT5" in platform.upper():
            shown=mt5_title_account(title)
            if not shown:
                raise AutomationError(
                    f"{role} MT5 視窗未確認帳號和伺服器，禁止送單。"
                )
            return self._bind_verified_account(
                platform,role,DemoAccount(platform,*shown,None,True)
            )
        from pywinauto import Desktop
        try:
            # The unique account number is the cTrader identity source. Do not
            # read account-type labels; they are not part of account identity.
            attempts = 1 if _controls is not None else 3
            incomplete_reason = "帳戶資訊尚未完整"
            for attempt in range(attempts):
                elements=(
                    list(_controls) if _controls is not None
                    else fresh_controls(Desktop(backend="uia").window(
                        handle=window.handle
                    ), ('Text',), text_ids=(ACCOUNT_ID,), text_names=())
                )
                number_nodes=[e for e in elements if
                    str(e.element_info.automation_id)==
                    "CTraderAccountNumberTextBlock_AId" and e.is_visible()]
                if len(number_nodes)>1:
                    raise AutomationError(
                        "cTrader 帳號欄位不唯一，無法安全辨識帳戶。"
                    )

                if not number_nodes:
                    incomplete_reason="帳號欄位尚未讀到"
                else:
                    number=str(number_nodes[0].window_text()).strip()
                    if not number.isdigit() or len(number)<5:
                        incomplete_reason="帳號文字尚未完整讀到"
                    else:
                        remember_ctrader(window.handle,account=number)
                        return self._bind_verified_account(
                            platform,role,
                            DemoAccount(
                                platform,number,"",None,True
                            )
                        )

                if attempt+1 < attempts:
                    self.log(
                        "cTrader 帳戶唯讀辨識資訊未完整 "
                        f"({incomplete_reason})，短暫重讀 "
                        f"{attempt+2}/{attempts}。"
                    )
                    time.sleep(0.12)
            raise AutomationError(
                f"cTrader 無法讀取完整帳戶資訊：{incomplete_reason}；"
                "請確認主視窗已載入並重新綁定。"
            )
        except AutomationError:
            raise
        except Exception as exc:
            raise AutomationError(f"cTrader 帳戶唯讀驗證失敗：{exc}") from exc

    def _ctrader_grid(self, platform, role):
        from pywinauto import Desktop
        _,win=self._bound(platform,role)
        def visible_grids():
            root=Desktop(backend="uia").window(handle=win.handle)
            return [g for g in root.descendants(control_type="DataGrid") if
                    g.is_visible() and
                    str(g.element_info.automation_id)=="PositionListDataGrid_AId"]
        grids=visible_grids()
        if (not grids and getattr(self,"view_only",False)
                and getattr(self,"restore_minimized",False)
                and self._ctrader_nothing_to_close(platform,role)):
            # No position at all: cTrader shows no Positions list. Do not
            # flip its Orders / Positions tabs for nothing (after a 方案
            # switch that looked like LAB taking cTrader over, and the slow
            # re-reads below kept LAB busy).
            raise AutomationError("cTrader 沒有持倉（全部平倉按鈕顯示 Nothing to close）。")
        if (not grids and getattr(self,"view_only",False)
                and getattr(self,"restore_minimized",False)):
            # A check that must not be skipped (close confirmation, next SL)
            # while cTrader shows History / Orders: select the Positions tab
            # (a tab select only, no focus), then read again. Just restored
            # from minimized, Positions may already be selected but its list
            # not rebuilt: Orders -> Positions once forces it. Tabs found
            # before the window was minimized can be stale: look them up again.
            for _attempt in range(2):
                try:
                    tabs=self.find_ctrader_tabs(win.handle)
                    if tabs is None:
                        time.sleep(0.5)
                        continue
                    from .windows import note_window_touch
                    note_window_touch(f"cTrader 切 Orders→Positions 分頁來唯讀（{win.handle}）")
                    tabs[0].select()
                    time.sleep(0.3)
                    tabs[1].select()
                    # At most about 3 s: each look at a background cTrader
                    # can itself take seconds (was 12 looks: up to a minute).
                    waited=time.monotonic()+3.0
                    while time.monotonic()<waited:
                        time.sleep(0.25)
                        grids=visible_grids()
                        if grids:break
                    if grids:break
                except Exception:
                    pass
                type(self)._ctrader_tabs.pop(int(win.handle),None)
        if len(grids)!=1 and getattr(self,"view_only",False):
            raise AutomationError(f"cTrader 持倉分頁未確認（{len(grids)} 個可見清單），略過這次唯讀檢查。")
        if len(grids)!=1:
            # Entry preflight runs BEFORE fill restores the platform. A tab
            # toggle on a minimized/background window may expose no grid.
            # Restore this exact bound window first; never touch order controls.
            windows=getattr(self.automation,"windows",None)
            emergency=getattr(self.automation,"emergency",None)
            if emergency is not None:emergency.guard()
            if windows is not None:
                self.log(f"cTrader {role} 持倉預檢：可見清單 {len(grids)}，先啟用綁定視窗並重讀 Positions。")
                windows.focus(win)
            self.refresh_ctrader_positions_tab(win)
            for attempt in range(3):
                if emergency is not None:emergency.guard()
                grids=visible_grids()
                if len(grids)==1:break
                if attempt<2:time.sleep(0.12)
        if len(grids)!=1:
            raise AutomationError(f"cTrader Positions 持倉清單未確認（{len(grids)} 個可見清單）。"
                                  "請確認該平台的 Positions 持倉面板已展開，再核對實際持倉。")
        return grids[0]

    _ctrader_tabs: dict = {}

    @classmethod
    def find_ctrader_tabs(cls, handle):
        """Read-only lookup of the Orders / Positions tabs (about 2 s), kept
        per window. Done in the background at start-up, so the switch while
        filling only takes about 0.25 s."""
        tabs=cls._ctrader_tabs.get(int(handle))
        if tabs is not None:
            return tabs
        from pywinauto import Desktop
        root=Desktop(backend="uia").window(handle=int(handle))
        found={str(t.element_info.automation_id):t
               for t in root.descendants(control_type="TabItem")}
        tabs=(found.get("PendingOrdersTab_AId"),found.get("PositionsTab_AId"))
        if None in tabs:
            return None
        cls._ctrader_tabs[int(handle)]=tabs
        return tabs

    def refresh_ctrader_positions_tab(self, window) -> None:
        """While 填入場內 has cTrader in front: Orders -> Positions once
        (view only), so Windows can read the Positions list later and the
        read before sending never has to touch cTrader. Tabs are found once
        per window and reused; never raises (the read before sending still
        refuses to trade when the list is not readable)."""
        try:
            handle=int(window.handle)
        except Exception:
            return
        # Toggle, then confirm the Positions list is really readable. If not,
        # find the tabs again and toggle once more with longer waits (cTrader
        # sometimes needs more than 0.12 s to rebuild the list).
        for gap,settle in ((0.12,0.0),(0.5,1.0)):
            try:
                tabs=self.find_ctrader_tabs(handle)
                # Just restored / maximized: cTrader may not have built its
                # bottom panel yet. Wait up to 2.5 s for the tabs instead of
                # giving up without switching.
                waited=time.monotonic()+2.5
                while tabs is None and time.monotonic()<waited:
                    if self._ctrader_grid_readable(handle):
                        return
                    time.sleep(0.3)
                    tabs=self.find_ctrader_tabs(handle)
                if tabs is None:
                    self.log("cTrader 找不到 Orders／Positions 分頁（等了 2.5 秒）。")
                    break
                orders,positions=tabs
                orders.select()
                time.sleep(gap)
                positions.select()
                if settle:
                    time.sleep(settle)
            except Exception:
                type(self)._ctrader_tabs.pop(handle,None)  # stale: find again
                continue
            if self._ctrader_grid_readable(handle):
                return
            type(self)._ctrader_tabs.pop(handle,None)
        try:
            self.log(
                "提醒：cTrader Positions 持倉表仍讀不到，進場前會停止。"
                "請在 cTrader 手動點一次 Orders 再點回 Positions；"
                "仍不行請重開該 cTrader。"
            )
        except Exception:
            pass

    @staticmethod
    def _ctrader_grid_readable(handle) -> bool:
        try:
            from pywinauto import Desktop
            root=Desktop(backend="uia").window(handle=int(handle))
            return sum(
                1 for g in root.descendants(control_type="DataGrid")
                if g.is_visible() and
                str(g.element_info.automation_id)=="PositionListDataGrid_AId"
            )==1
        except Exception:
            return False

    def _ctrader_nothing_to_close(self, platform, role) -> bool:
        """READ ONLY: the bound account's close-all button says it has no
        position at all ('Nothing to close'). False when unsure."""
        try:
            from .bulk_close_calibration import ctrader_close_all_state
            from .close_both import NOTHING_TO_CLOSE
            _,win=self._bound(platform,role)
            rect,caption=ctrader_close_all_state(win)
            return rect is not None and bool(NOTHING_TO_CLOSE.search(caption or ""))
        except Exception:
            return False

    CTRADER_COLUMNS=("symbol","quantity","direction","entry price",
                     "sl","tp","created (utc+0)")

    def _ctrader_columns(self, grid, *, empty=False) -> dict:
        """{column: its place} of the position list; refuses, saying what to
        change in cTrader, when one that is needed is not shown."""
        seen_names=[]
        def read_headers():
            found_headers={}
            seen_names.clear()
            for h in grid.descendants(control_type="HeaderItem"):
                name=str(h.window_text()).strip().casefold()
                seen_names.append(name)
                # The header carries the time zone cTrader is set to; with
                # e.g. UTC+8 every position was refused as unreadable.
                if re.fullmatch(r"created \(utc[^)]*\)",name):
                    name="created (utc+0)"
                if name in self.CTRADER_COLUMNS:
                    if name in found_headers:raise AutomationError(
                        f"cTrader 持倉表欄名重複：{name}"
                    )
                    found_headers[name]=h.rectangle()
            return found_headers
        # Right after a new position appears cTrader may rebuild the list and
        # briefly expose it without some column headers: re-read (read only)
        # for up to ~1.5 s before refusing.
        headers=read_headers()
        deadline=time.monotonic()+1.5
        while any(k not in headers for k in self.CTRADER_COLUMNS) and time.monotonic()<deadline:
            if empty and not any(seen_names):
                return headers          # no list, no column names: nothing to judge
            time.sleep(0.25)
            headers=read_headers()
        if empty and not any(seen_names):
            return headers
        missing=[k for k in self.CTRADER_COLUMNS if k not in headers]
        if missing:
            if any("\u4e00"<=c<="\u9fff" for name in seen_names for c in name):
                raise AutomationError(
                    "cTrader 現在是中文介面，LAB 認不出持倉的欄位；"
                    "請在 cTrader 的設定把語言（Language）改成 English 再試。")
            raise AutomationError(
                "cTrader 持倉清單必要欄名缺失（"+"、".join(missing)+"），拒絕辨識成交。"
                "請在 cTrader 持倉清單的任一個欄名上按右鍵，把這些欄位勾起來。")
        return headers

    def _ctrader_positions(self, platform, role, account):
        try:
            grid=self._ctrader_grid(platform,role)
        except AutomationError:
            # With no position at all cTrader shows no Positions list, only
            # its close-all button says 'Nothing to close': a read-only check
            # takes that as "none" (else a closed 單邊 position never ends).
            if getattr(self,"view_only",False) and self._ctrader_nothing_to_close(platform,role):
                return ()
            raise
        rows=timed_call("cTrader持倉列讀取",self._ctrader_rows,grid,
                        platform=platform,role=role)
        if not rows:
            if self._before_order:
                # A column that cannot be read would only show once the
                # first order is in (one side open). Never after an order:
                # there an empty list only means "not yet".
                try:
                    self._ctrader_columns(grid,empty=True)
                except AutomationError:
                    raise
                except Exception:       # being redrawn: nothing to judge
                    pass
            return ()
        row_count=int(grid.iface_grid.CurrentRowCount)
        if row_count != len(rows):
            raise AutomationError("cTrader 持倉表在讀取中更新，請重新核對持倉。")
        headers=self._ctrader_columns(grid)
        required=self.CTRADER_COLUMNS
        found=[]
        shown=self._shown_codes={**getattr(self,"_shown_codes",{})}
        places=self._ctrader_row_places={
            key:place for key,place in getattr(self,"_ctrader_row_places",{}).items() if key[0]!=role}
        try:
            seen=grid.rectangle()
            left,edge,right=int(seen.left),int(seen.bottom),int(seen.right)
        except Exception:                   # only the places are not known then
            left=right=edge=-1
        for row in rows:
            rr=row.rectangle()
            children=row.descendants()
            # Cache geometry once; repeatedly querying UIA per column is slow.
            child_geometry=[]
            for node in children:
                try:
                    child_geometry.append((
                        node,
                        str(node.element_info.control_type),
                        node.rectangle(),
                    ))
                except Exception:
                    continue
            values={}
            for name in required:
                h=headers[name]
                texts=[]
                for node,control_type,rect in child_geometry:
                    try:
                        center=(rect.left+rect.right)//2
                        if (control_type=="Text"
                            and h.left<=center<=h.right
                            and rr.top<=rect.top and rect.bottom<=rr.bottom):
                            val=str(node.window_text()).strip()
                            if val:texts.append(val)
                    except Exception:
                        continue
                if len(texts)!=1:
                    raise AutomationError(
                        f"cTrader {name} 欄沒有唯一原生讀值（{len(texts)}）。"
                    )
                values[name]=texts[0]
            created=values["created (utc+0)"]
            if not created or len(created)<6:
                raise AutomationError("cTrader 持倉建立時間無法確認。")
            ticket=hashlib.sha256(
                (account.account_id+"|"+values["symbol"]+"|"+
                 values["direction"]+"|"+created).encode("utf-8")
            ).hexdigest()[:20]
            h=headers["tp"]
            place=(max(rr.left,h.left,left),rr.top,min(rr.right,h.right,right),rr.bottom)
            # The whole line, and its TP cell not scrolled out sideways: past
            # the list's edge lies the order panel.
            if rr.top>=h.bottom-2 and rr.bottom<=edge+2 and place[2]-place[0]>=20:
                places[(role,ticket)]=place
            shown[ticket]=values["symbol"]
            found.append(Position(
                ticket,account.account_id,platform,position_symbol(values["symbol"]),
                self._side(values["direction"]),
                self._ctrader_quantity_lots(values["quantity"]),
                self._decimal(values["entry price"]),
                self._decimal(values["sl"],empty_ok=True),
                self._decimal(values["tp"],empty_ok=True),
            ))
        if int(grid.iface_grid.CurrentRowCount) != row_count:
            raise AutomationError("cTrader 持倉表在讀取中更新，請重新核對持倉。")
        tickets=[p.ticket for p in found]
        if len(tickets)!=len(set(tickets)):
            raise AutomationError("cTrader 唯一持倉識別碼重複，拒絕進場。")
        return tuple(found)

    @staticmethod
    def _ctrader_native_row(grid, index):
        """Read a row through GridPattern when the visual tree omits it."""
        from pywinauto.controls.uiawrapper import UIAWrapper
        from pywinauto.uia_element_info import UIAElementInfo
        cell=grid.iface_grid.GetItem(index,0)
        node=UIAWrapper(UIAElementInfo(cell))
        for _ in range(4):
            if node.element_info.control_type in ("DataItem","ListItem"):
                return node
            node=node.parent()
        raise AutomationError("cTrader 原生持倉列無法定位。")

    def _ctrader_rows(self, grid):
        rows=grid.descendants(control_type="DataItem")
        # A hidden zero-size DataItem can be a cTrader empty-grid placeholder.
        # Never treat a virtualized or unreadable real row as empty.
        ghosts=bool(rows)
        for row in rows:
            try:
                rect=row.rectangle()
                if (row.is_visible() or rect.right>rect.left
                        or rect.bottom>rect.top):
                    ghosts=False
                    break
            except Exception:
                ghosts=False
                break
        try:
            count=int(grid.iface_grid.CurrentRowCount)
        except Exception as exc:
            raise AutomationError("cTrader 持倉表列數讀取失敗；目前持倉狀態未知。") from exc
        if count == len(rows) and rows and not ghosts:
            return rows
        if count == 0 and (ghosts or not rows):
            try:
                count=int(grid.iface_grid.CurrentRowCount)
                time.sleep(0.1)
                count2=int(grid.iface_grid.CurrentRowCount)
                any_text=any(
                    str(node.window_text()).strip()
                    for row in rows
                    for node in row.descendants(control_type="Text")
                )
            except Exception as exc:
                raise AutomationError(
                    "cTrader 持倉表列數讀取失敗；目前持倉狀態未知。"
                ) from exc
            if count==count2==0 and not any_text:
                return []
        # One short refresh covers the UI tree changing while a fill arrives.
        self.automation.emergency.guard()
        time.sleep(0.1)
        refreshed=grid.descendants(control_type="DataItem")
        count=int(grid.iface_grid.CurrentRowCount)
        if (count > 0 and count == len(refreshed)
                and all(row.is_visible() for row in refreshed)):
            return refreshed
        if 0 < count <= 100:
            try:
                native=[timed_call("cTrader原生持倉補讀",self._ctrader_native_row,grid,i)
                        for i in range(count)]
                if int(grid.iface_grid.CurrentRowCount)==count:
                    self.log(f"cTrader 畫面列舉漏列，改用原生表格讀回 {count} 筆持倉。")
                    return native
            except Exception as exc:
                self.log(f"cTrader 原生持倉列讀取失敗：{type(exc).__name__}。")
        raise AutomationError(
            f"cTrader 持倉表資料列與原生列數不一致（畫面 {len(refreshed)}／原生 {count}）；"
            "持倉讀取失敗，目前持倉狀態未知；不能據此判定未進場。"
        )

    def _mt5_position_rows(
        self, platform, role, account, *, window=None, allow_blank_rows=False
    ):
        from pywinauto import Desktop
        if window is None:
            _,win=self._bound(platform,role)
        else:
            win=window
        window=Desktop(backend="win32").window(handle=win.handle)
        views=[w for w in window.descendants()
               if w.class_name()=="SysListView32" and w.control_id()==10328
               and w.is_visible()]
        if len(views)!=1:
            raise AutomationError("MT5 Trade 分頁持倉表未顯示或不唯一。")
        view=views[0]
        if len(view.columns())<9:
            raise AutomationError("MT5 持倉表欄位不足，拒絕讀取。")
        positions=[]
        blank_rows=0
        row_count=view.item_count()
        if row_count<=0:
            raise AutomationError(
                "MT5 Trade 清單沒有可定位的持倉列；未修改止盈止損。"
            )
        for i in range(row_count):
            cols=[str(view.get_item(i,j).text() or "").strip() for j in range(9)]
            if not any(cols):
                blank_rows+=1
                continue
            ticket=cols[1]
            if not ticket.isdigit() or len(ticket)<5:
                raise AutomationError(
                    "MT5 持倉表含非訂單列，無法確定是否切在 Trade 分頁。"
                )
            positions.append((i,Position(
                ticket,account.account_id,platform,cols[0],
                # MT5 Win32 ListView has an undisplayed subitem #2:
                # ticket=1, time=3, type=4, volume=5, entry=6,
                # SL=7, TP=8. Do not assume visual column index==subitem.
                self._side(cols[4]),
                self._decimal(cols[5]),
                self._decimal(cols[6]),
                self._decimal(cols[7],empty_ok=True),
                self._decimal(cols[8],empty_ok=True),
            )))
        # On some MT5 terminals, virtual/owner-drawn Win32 ListView
        # items report blank text even when the on-screen Trade tab has
        # a position. Multiple unreadable items are UNKNOWN, not 0 orders.
        if blank_rows>1 and not positions and not allow_blank_rows:
            raise AutomationError(
                "MT5 Trade 清單回傳多筆空白虛擬列，無法證明空倉；"
                "禁止將持倉數誤判為 0，請確認交易分頁與持倉。"
            )
        tickets=[position.ticket for _,position in positions]
        if len(set(tickets))!=len(positions):
            raise AutomationError("MT5 持倉表有重複訂單編號。")
        return tuple(positions)

    def _mt5_positions(self, platform, role, account, *, window=None):
        return tuple(
            position
            for _,position in self._mt5_position_rows(
                platform,role,account,window=window
            )
        )

    def find_mt5_position_row(
        self, platform, role, *, expected_symbol, expected_direction,
        expected_volume, window,
    ):
        """Match one verified native position to its exact visible MT5 row."""
        account=self.inspect_account(platform,role,_window=window)
        native_positions=self.snapshot_positions(
            platform,role,_window=window,allow_pending_orders=False
        )
        expected_symbol=str(expected_symbol or "").strip().upper()
        aliases={
            "GOLD":{"GOLD","XAUUSD"},
            "XAUUSD":{"GOLD","XAUUSD"},
            "SILVER":{"SILVER","XAGUSD"},
            "XAGUSD":{"SILVER","XAGUSD"},
        }
        index=index_product(expected_symbol)
        accepted=aliases.get(
            expected_symbol,
            set(index.codes) if index is not None else {expected_symbol},
        )

        def same_symbol(actual):
            actual=str(actual or "").strip().upper()
            if gold_code(expected_symbol) and gold_code(actual):
                return True
            if index is not None:
                return index_product(actual) is index
            return any(
                actual==candidate or any(
                    actual.startswith(candidate+suffix)
                    for suffix in ("+", ".", "_", "-")
                )
                for candidate in accepted
            )

        matched=[
            position for position in native_positions
            if same_symbol(position.symbol)
            and position.direction.upper()==str(expected_direction).upper()
            and abs(position.volume-expected_volume)<=Decimal("0.001")
        ]
        if len(matched)!=1:
            nearby=[
                position for position in native_positions
                if same_symbol(position.symbol)
            ]
            observed=(
                "；同商品持倉：" + "、".join(
                    f"{position.symbol} {position.direction} "
                    f"{position.volume} 手（單號 {position.ticket}）"
                    for position in nearby[:5]
                )
                if nearby else "；唯讀資料沒有同商品持倉"
            )
            raise AutomationError(
                "MT5 唯讀持倉核對未找到唯一目標："
                f"商品 {expected_symbol}、方向 {expected_direction}、"
                f"手數 {expected_volume}；符合筆數 {len(matched)}"
                f"{observed}。"
                "未修改止盈止損。"
            )
        partial_memory_read=False
        try:
            visible_rows=self._mt5_position_rows(
                platform,role,account,window=window,allow_blank_rows=True
            )
        except OSError as exc:
            if getattr(exc,"winerror",None)!=299:
                raise
            # Win32 ListView text is read from another process. Windows can
            # return ERROR_PARTIAL_COPY (299) intermittently even when the
            # native MT5 read-only snapshot above has already verified the
            # target position. Keep the calibrated first-row fallback below,
            # but only when that snapshot proves there is exactly one
            # position and no pending orders.
            partial_memory_read=True
            visible_rows=()
            self.log(
                "MT5 清單讀取遇到 WinError 299；改用唯讀持倉資料判斷是否可安全定位。"
            )
        row_indices=[
            index for index,position in visible_rows
            if position.ticket==matched[0].ticket
        ]
        if not visible_rows and len(native_positions)==1:
            # With no pending orders and exactly one native open position,
            # the only Trade row is the calibrated first row. This fallback
            # is deliberately unavailable when another position could be
            # mistaken for the target.
            if not partial_memory_read:
                self.log(
                    "MT5 清單列文字空白；唯讀資料只確認到一筆持倉，"
                    "改用已校準的第一列。"
                )
            return 0,matched[0]
        if len(row_indices)!=1:
            if not visible_rows:
                if partial_memory_read:
                    raise AutomationError(
                        "MT5 清單讀取不完整，唯讀資料有多筆持倉，"
                        "無法安全定位目標列；未修改止盈止損。"
                    )
                raise AutomationError(
                    "MT5 清單列文字空白，且有多筆持倉，"
                    "無法安全對應目標列；未修改止盈止損。"
                )
            raise AutomationError(
                "MT5 唯讀資料已找到目標持倉，但畫面沒有唯一相同單號；"
                "未修改止盈止損。"
            )
        return row_indices[0],matched[0]

    _before_order=False

    def snapshot_before_order(self, platform, role) -> tuple[Position,...]:
        """The read before the first order: also stops when the list, empty
        now, would not be readable once a position is in it."""
        self._before_order=True
        try:
            return self.snapshot_positions(platform,role)
        finally:
            self._before_order=False

    def snapshot_positions(
        self, platform, role, *, _window=None, allow_pending_orders=False
    ) -> tuple[Position,...]:
        account=self.inspect_account(platform,role,_window=_window)
        if "MT5" in platform.upper():
            if _window is None:
                _,window=self._bound(platform,role)
            else:
                window=_window
            from .mt5_native_readonly import (
                snapshot_mt5_account,terminal_path_for_window,
            )
            terminal_path=terminal_path_for_window(window)
            return snapshot_mt5_account(
                account,
                terminal_path=terminal_path,
                allow_pending_orders=allow_pending_orders,
            )
        positions=self._ctrader_positions(platform,role,account)
        remember_ctrader(getattr(self,"_last_ctrader_handle",None),positions=len(positions))
        return positions

    @staticmethod
    def _mt5_owned_order_dialog(main_handle: int, dialog_handle: int) -> bool:
        """Require the actual native MT5 modal, owned by the bound terminal."""
        try:
            import win32gui
            import win32process
            return (
                win32gui.GetClassName(dialog_handle) == "#32770"
                and win32gui.GetWindow(dialog_handle, 4) == main_handle
                and win32process.GetWindowThreadProcessId(dialog_handle)[1]
                    == win32process.GetWindowThreadProcessId(main_handle)[1]
            )
        except Exception:
            return False

    def _form_window(self, platform,role, *, allow_absent=False):
        profile,main=self._bound(platform,role)
        filled=getattr(self.automation,"_last_verified_fills",{})
        identity=filled.get((platform,role),{}).get("main_window") if isinstance(filled,dict) else None
        if identity is not None and isinstance(self.automation.windows, WindowController):
            current=(main.handle,self.automation.windows._window_pid(main.handle))
            if current!=identity:
                raise AutomationError("填入後平台視窗已更換，請重新填入並核對；未送單。")
        if "MT5" not in platform.upper():
            return profile,main
        point=profile.get("points",{}).get("lot_input")
        if not point:
            raise AutomationError("MT5 未校準手數欄位。")
        width=int(point.get("window_width",0))
        height=int(point.get("window_height",0))
        if width<=0 or height<=0:
            raise AutomationError("MT5 訂單視窗的校準尺寸無效。")
        # The saved order title may contain a broker-specific suffix (+)
        # or an older translated description. Never fall back to the
        # terminal's MAIN HWND just because that outdated regex fails.
        # A true MT5 order dialog is an owned native #32770 modal.
        matches=[]
        wrong_sizes=[]
        owned_order_dialogs=[]
        for candidate in self.automation.windows.list_windows():
            if candidate.handle==main.handle:
                continue
            if not re.match(
                r"^(?:Order|訂單|订单)\s*[:：]\s*",
                str(candidate.title or ""),re.IGNORECASE
            ):
                continue
            if not self._mt5_owned_order_dialog(
                main.handle,candidate.handle
            ):
                continue
            owned_order_dialogs.append(candidate)
            try:
                self._verify_instrument(platform,role,candidate)
            except AutomationError:
                continue
            if (abs(candidate.width-width)>2 or
                    abs(candidate.height-height)>2):
                wrong_sizes.append((candidate.width,candidate.height))
                continue
            matches.append(candidate)
        # A missing dialog is an expected condition during the initial
        # prefill check. An existing wrong-symbol/wrong-size/ambiguous
        # dialog is NOT missing: fail closed instead of opening another.
        if allow_absent and not owned_order_dialogs:
            return profile,None
        if len(matches)!=1:
            extra=(
                f"；找到的視窗尺寸為 {wrong_sizes}，校準為 {width}x{height}，"
                "請把訂單視窗關掉再試，還是一樣就到「編輯」重新校準 MT5 的 ②"
                if wrong_sizes else ""
            )
            raise AutomationError(
                f"MT5 沒有找到唯一、同帳戶主視窗持有且商品吻合的"
                f"訂單對話框（符合 {len(matches)} 個）{extra}。"
                "不使用主視窗代替，未送出訂單。"
            )
        return profile,matches[0]

    def validate_auto_entry_capabilities(
        self, internal_platform: str, external_platform: str,
        internal_direction: str, external_direction: str,
        *, sync_sl_tp: bool, draw_tv: bool
    ) -> None:
        """All configurable post-entry prerequisites checked before Send.

        This validation is read-only; it does not click any broker action.
        Requiring the MODIFY calibration in advance avoids opening the
        internal leg only to discover the intended SL/TP workflow cannot run.
        """
        for platform,role,direction,needs_modify in (
            (internal_platform,"internal",internal_direction,
             "MT5" in internal_platform.upper()),
            (external_platform,"external",external_direction,sync_sl_tp),
        ):
            profile=self.automation.config["platforms"][platform]
            points=profile.get("points",{})
            required=auto_entry_points_needed(platform,direction,needs_modify)
            missing=[]
            malformed=[]
            for key in required:
                point=points.get(key)
                if not point:
                    missing.append(key)
                    continue
                if not calibration_point_usable(point):
                    malformed.append(key)
            if missing or malformed:
                raise AutomationError(
                    f"{role} {platform} 自動進場預檢未通過："
                    f"缺校準 {', '.join(missing) or '無'}；"
                    f"座標不完整 {', '.join(malformed) or '無'}。"
                    "請先完成校準後重新執行，未送出任何訂單。"
                )
        if draw_tv:
            if not sync_sl_tp:
                raise AutomationError("先同步 SL/TP 才能自動畫 TV。")
            tv=self.automation.config.get("platforms",{}).get("TradingView")
            if not tv or not tv.get("points"):
                raise AutomationError(
                    "選了自動畫 TV，但 TradingView 尚未校準，"
                    "本次不允許自動送單。"
                )
            try:
                self.automation.windows.find(
                    tv["window_title"]["internal"]
                )
            except Exception as exc:
                raise AutomationError(
                    f"無法在進場前確認 TradingView 視窗：{exc}"
                ) from exc

    def verify_order_form(
        self, platform,role,direction,lot, *,
        _controls=None, _window=None
    ) -> None:
        if _controls is None and "MT5" not in platform.upper():
            # One CURRENT inventory covers account, instrument and inputs.
            # The final click still obtains its own independent inventory.
            from pywinauto import Desktop
            _, _window = self._form_window(platform, role)
            self.automation.emergency.guard()
            self.automation.windows.focus(_window)
            try:
                _controls = self._fresh_form_controls(_window)
            except Exception as exc:
                raise AutomationError("cTrader 表單讀取失敗，未送單。") from exc
            if not isinstance(_controls, list) or not _controls:
                raise AutomationError("cTrader 表單尚未讀取完整，未送單。")
        verified_fills=getattr(self.automation,"_last_verified_fills",None)
        expected_form=None
        if isinstance(verified_fills,dict):
            expected_form=verified_fills.get((platform,role))
            expected_values=(
                expected_form.get("values")
                if isinstance(expected_form,dict) else None
            )
            if (not isinstance(expected_form,dict)
                or expected_form.get("direction")!=direction
                or str(expected_form.get("symbol","")).upper()!=
                   str(self._expected_symbol or "").upper()
                or not isinstance(expected_values,dict)
                or expected_values.get("lot_input")!=lot):
                raise AutomationError(
                    f"{role} {platform} 沒有對應本次已核對的方向、商品與手數，"
                    "禁止送單。"
                )
        # Normal preflight takes independent fresh inventories. Only the
        # final cTrader pre-click path supplies one new shared inventory.
        if _controls is None:
            self.inspect_account(platform,role)
        else:
            self.inspect_account(
                platform,role,_controls=_controls,_window=_window
            )
        profile,win=(
            self._form_window(platform,role) if _window is None
            else (self.automation.config["platforms"][platform],_window)
        )
        self._verify_instrument(
            platform,role,win,_controls=_controls
        )
        self._stop_if_not_known_after(platform,win)
        points=profile.get("points",{})
        try:
            kwargs=(
                {"_controls":_controls} if _controls is not None else {}
            )
            snap=self.automation.windows.read_fill_snapshot(
                win,points,ctrader="MT5" not in platform.upper(),
                **kwargs
            )
            observed=self.automation._normalize_numeric_input(
                snap["values"]["lot_input"],lot
            )
        except Exception as exc:
            raise AutomationError(f"{role} {platform} 送單前表單讀回失敗：{exc}") from exc
        if observed!=lot:
            raise AutomationError(
                f"{role} {platform} 手數被改動：預期 {lot}、實際 {observed}。"
            )
        for key in ("sl_input","tp_input"):
            previous=(
                expected_values.get(key)
                if expected_form is not None else None
            )
            number=self.automation._normalize_numeric_input(
                snap["values"][key], previous
            )
            if expected_form is not None:
                if not isinstance(previous,Decimal) or number!=previous:
                    raise AutomationError(
                        f"{role} {platform} {key} 在填入完成後被改動："
                        f"本次核對值 {previous}、送單前 {number}；不送單。"
                    )
            if ("MT5" in platform.upper() and number<=0) or (
                "MT5" not in platform.upper() and number==0
            ):
                # cTrader's Stop-loss points may legitimately be signed
                # (e.g. -527); MT5 SL/TP are absolute positive prices.
                raise AutomationError(
                    f"{role} {key} 沒有有效數值，禁止送單。"
                )
        if "MT5" not in platform.upper():
            if snap["direction"]!=direction:
                raise AutomationError("cTrader 買賣方向和試算表不一致。")
            if not all(snap["checks"].get(k) for k in
                       ("sl_checkbox","tp_checkbox")):
                raise AutomationError("cTrader SL／TP 有未勾選項目。")

    def prepare_reentry(self, platform, role, instruction):
        """Open/reuse the order form and establish fresh ordinary fill evidence."""
        self.set_expected_symbol(effective_test_symbol(instruction.symbol))
        self.automation.fill(platform,role,instruction)

    def submit_once(
        self,platform,role,direction,lot,key,submit_deadline=None,
        before_click=None,dry_run=False,
    ):
        """dry_run: every check below, but stop before the click (used right
        after a countdown entry's fill, so a problem shows up at 填入, not at
        zero). The real call still repeats all checks fresh."""
        verified_fills=getattr(self.automation,"_last_verified_fills",None)
        expected=(
            verified_fills.get((platform,role))
            if isinstance(verified_fills,dict) else None
        )
        if expected is None:
            raise AutomationError(
                f"{role} {platform} 缺少本次填值的完整讀回證據，禁止送單。"
            )
        # Fresh verify_order_form already calls inspect_account internally.
        # Do not enumerate the same cTrader account controls a second time;
        # keep the independent FULL fresh pre-click form readback unchanged.
        timestamps={"start":time.perf_counter()}
        # Store the live dict immediately so failures during UIA / image
        # inspection still leave useful elapsed-time diagnostics.
        self.submit_phase_timings[role]=timestamps
        controls=None
        if "MT5" not in platform.upper():
            # One fresh UIA inventory is shared by the final account,
            # instrument, form and Place order checks. Earlier preflight
            # evidence is never reused for a click.
            profile,win=self._form_window(platform,role)
            timestamps["window_bound"]=time.perf_counter()
            self.automation.emergency.guard()
            self.automation.windows.focus(win)
            try:
                from pywinauto import Desktop
                timestamps["uia_inventory_started"]=time.perf_counter()
                controls=self._fresh_form_controls(win)
            except Exception as exc:
                raise AutomationError(
                    "cTrader 送單前無法安全讀取原生 UIA 清單；未送單。"
                ) from exc
            if not isinstance(controls,list) or not controls:
                raise AutomationError(
                    "cTrader 最終送單前無法取得完整 UIA 控制項清單，"
                    "已停止且不送單。"
                )
            timestamps["uia_inventory_returned"]=time.perf_counter()
            self.automation.emergency.guard()
            timestamps["form_check_started"]=time.perf_counter()
            self.verify_order_form(
                platform,role,direction,lot,
                _controls=controls,_window=win,
            )
            timestamps["form_verified"]=time.perf_counter()
        else:
            timestamps["form_check_started"]=time.perf_counter()
            self.verify_order_form(platform,role,direction,lot)
            timestamps["form_verified"]=time.perf_counter()
            profile,win=self._form_window(platform,role)
            timestamps["window_bound"]=time.perf_counter()
        points=profile["points"]
        click_point=None
        timestamps["submit_target_started"]=time.perf_counter()
        if "MT5" in platform.upper():
            point_key=("order_submit_buy" if direction=="BUY"
                       else "order_submit_sell")
            point=points.get(point_key)
            if not point:
                raise AutomationError("MT5 沒有人工確認過的市價送單校準位置。")
            # Recheck actual red Sell / blue Buy geometry, regardless
            # of platform locale, before trusting a saved mouse position.
            from PIL import ImageGrab
            from .mt5_visual_scan import detect_order_dialog_regions
            from .calibration_scan import (
                _mt5_client_geometry,_resolve_mt5_capture_origin
            )
            image=ImageGrab.grab(window=win.handle)
            size,origin=_mt5_client_geometry(win.handle)
            rect=(win.left,win.top,win.left+win.width,win.top+win.height)
            source=_resolve_mt5_capture_origin(image.size,rect,size,origin)
            if source is None:
                raise AutomationError("MT5 截圖座標未對齊，拒絕送單。")
            regions=detect_order_dialog_regions(image)
            bounds=regions.get(point_key)
            if not bounds:
                raise AutomationError("MT5 找不到唯一紅／藍送單鍵，拒絕送單。")
            x,y=self.automation.windows.screen_point(win,point)
            xa,ya,xb,yb=bounds
            if not (xa+source[0]<=x<=xb+source[0] and
                    ya+source[1]<=y<=yb+source[1]):
                raise AutomationError("MT5 校準位置不在當前送單鍵內，拒絕送單。")
        else:
            point=points.get("order_submit_button")
            if not point:
                raise AutomationError("cTrader 尚未人工校準真正的 Place order。")
            buttons=[b for b in controls
                if str(b.element_info.control_type)=="Button"
                and str(b.element_info.automation_id) in PLACE_ORDER_TARGETS
                and b.is_visible() and b.is_enabled()
            ]
            if len(buttons)!=1:
                raise AutomationError("cTrader 找不到唯一 Place order 按鈕。")
            button=buttons[0]
            # Check the native UIA hierarchy to prevent confusing the
            # real order submission with a direction/new-order control.
            parent=button
            ancestors=[]
            try:
                for _ in range(2):
                    parent=parent.parent()
                    ancestors.append(str(parent.element_info.automation_id))
            except Exception as exc:
                raise AutomationError(
                    f"cTrader 送單鍵父層無法驗證：{exc}"
                ) from exc
            if tuple(ancestors)!=PLACE_ORDER_TARGETS[
                    str(button.element_info.automation_id)]:
                raise AutomationError("cTrader 送單鍵不在已確認的下單面板內。")
            if str(button.element_info.automation_id)!=PLACE_ORDER_ID:
                # The old id itself named the MARKET order button; the
                # cTrader 5.12.11 one does not. Same panel (parent above):
                # the Market tab selected and its market-order form shown.
                try:
                    kids=parent.children()
                    market=[k for k in kids if str(k.element_info.automation_id)
                            =="AspSymbolMarketTab_AId"]
                    form=[k for k in kids if str(k.element_info.automation_id)
                          =="AspNewMarketOrderControl_AId" and k.is_visible()]
                    is_market=(len(market)==1 and bool(market[0].is_selected())
                               and len(form)==1)
                except Exception as exc:
                    raise AutomationError(
                        f"cTrader 下單面板分頁無法驗證：{exc}"
                    ) from exc
                if not is_market:
                    raise AutomationError(
                        "cTrader 下單面板不是市價單（Market）分頁，未送單。"
                    )
            rect=button.rectangle()
            x,y=self.automation.windows.screen_point(win,point)
            if rect.left<=x<=rect.right and rect.top<=y<=rect.bottom:
                click_point=point
            else:
                # SL/TP fields may expand vertically after calibration.
                # Allow ONLY a small vertical movement of this exact
                # uniquely identified native button, never a distant
                # or horizontally displaced unrelated control.
                vertical_gap=max(rect.top-y,y-rect.bottom,0)
                if not (rect.left<=x<=rect.right and vertical_gap<=200):
                    raise AutomationError(
                        "cTrader 送單鍵已偏離校準區域（距離"
                        f" {vertical_gap}px），為安全起見未送單；"
                        "請重新校準真正的 Place order。"
                    )
                center_x=(rect.left+rect.right)//2
                center_y=(rect.top+rect.bottom)//2
                click_point=self.automation.windows.relative_point(
                    win,center_x,center_y
                )
                self.log(
                    "cTrader SL/TP 面板改變了送單鍵位置；"
                    f"已從校準點 ({x},{y}) 對準唯一原生 Place order"
                    f" 中心 ({center_x},{center_y})，不改寫校準。"
                )
        timestamps["submit_target_verified"]=time.perf_counter()
        self.automation.emergency.guard()
        if dry_run:
            return
        if submit_deadline is not None:
            remaining=(submit_deadline-time.monotonic())*1000
            timestamps["deadline_remaining_ms"]=remaining
            if remaining<=0:
                timestamps["deadline_expired"]=time.perf_counter()
                self.submit_phase_timings[role]=timestamps
                raise AutomationError(
                    "15 秒補進時限已過；已在送單前停止，未點擊送單鍵。"
                )
        if before_click is not None:
            # Countdown entry: every fresh check above is done; wait here
            # for zero (ESC / right-click / phone stop still cancel).
            before_click()
            self.automation.emergency.guard()
        # Counted before anything that leads to the press (see __init__).
        self.click_attempts=getattr(self,"click_attempts",0)+1
        # 開始進場: from this click to the end the user can no longer stop it.
        # Something over the button: the first order (nothing sent yet) and one
        # with a time limit are given up soon; the second one waits longer,
        # or the first would stay alone.
        windows=self.automation.windows
        short=getattr(windows,"COVER_WAIT_SECONDS",5.0)
        if submit_deadline is not None:
            short=max(0.0,min(short,submit_deadline-time.monotonic()))
        elif getattr(self.automation.emergency,"committed",False) is True:
            short=None
        commit=getattr(self.automation.emergency,"commit",None)
        if callable(commit):
            commit()
        # The ONLY broker order submission click in this module.
        # Never retry it in case of timeout or uncertain acknowledgement.
        timestamps["click_started"]=time.perf_counter()
        windows.cover_seconds=short
        if "MT5" in platform.upper():
            self._sent_order_windows[role]=win
        try:
            windows.click(win,click_point or point)
        finally:
            windows.cover_seconds=None
        timestamps["click_returned"]=time.perf_counter()
        self.submit_phase_timings[role]=timestamps

    def _close_left_order_window(self, platform, role):
        """After a confirmed fill. With 「一鍵交易」 off (how MT5 is installed)
        the order window stays open with the result on it. It is modal: the
        position list behind it could not be used to change SL/TP, and the
        next entry would find it instead of a new one. Only the very window
        this order was sent from is closed, like its X: nothing is sent."""
        sent=self._sent_order_windows.get(role)
        if sent is None:
            return
        closed=True
        try:
            import win32gui
            if not win32gui.IsWindow(sent.handle):
                return                       # closed by itself (一鍵交易 on)
            _,main=self._bound(platform,role)
            if not self._mt5_owned_order_dialog(main.handle,sent.handle):
                return
            closed=self.automation.windows.close_left_dialog(sent.handle)
        except Exception as exc:             # the fill stays confirmed
            closed=False
            self.log(f"{platform} 下單後留下的視窗沒辦法關掉（{exc}），請手動關掉。")
            return
        finally:
            if closed:                       # else asked again before SL/TP
                self._sent_order_windows.pop(role,None)
        self.log(f"{platform} 下單後留下的結果視窗已關閉。" if closed
                 else f"{platform} 下單後留下的視窗關不掉，請手動關掉。")

    def _snapshot_positions_for_fill_confirmation(self, platform, role):
        if "MT5" in platform.upper():
            # Preflight snapshots still reject every pending order. After our
            # single submit, however, a transient pending state must not abort
            # the 15-second read-only check before an open position appears.
            # Never infer a fill or rejection from the pending order itself.
            return self.snapshot_positions(
                platform,role,allow_pending_orders=True
            )
        return self.snapshot_positions(platform, role)

    def as_ordered(self,platform,role,position,direction,volume):
        """The one position that is new after LAB's own order. cTrader shows it
        under a code only; when LAB does not know that code, the full name
        checked right before Send says what it is, and the code is learned."""
        wanted=self._named.get((platform,role),"")
        if ("MT5" in platform.upper() or not wanted
                or position.direction!=direction or position.volume!=volume):
            return position
        # As cTrader writes it: known from another 方案, it is kept for this one too.
        code=self._shown_codes.get(position.ticket,position.symbol)
        if same_symbol(code,wanted) or not remember_position_code(code,wanted):
            return position
        reader=getattr(self.automation,"learned_ctrader",None)
        if reader is not None and reader("held",platform,role,wanted)!=code:
            self.automation.learn_ctrader("held",platform,role,wanted,code)
            self.log(f"cTrader 把這個商品的持倉寫成「{code}」，已記住。")
        return replace(position,symbol=position_symbol(code))

    def confirm_new_position(self,platform,role,baseline,direction,volume,account_id):
        previous={p.ticket for p in baseline}
        deadline=time.monotonic()+15
        metrics={"confirm_snapshot_count":0,
                 "confirm_snapshot_total_ms":0.0,
                 "confirm_snapshot_max_ms":0.0}
        self.submit_phase_timings.setdefault(role,{}).update(metrics)
        try:
            while True:
                self.automation.emergency.guard()
                read_started=time.perf_counter()
                read_at=time.monotonic()      # when this read began
                metrics["confirm_snapshot_count"]+=1
                try:
                    observed=self._snapshot_positions_for_fill_confirmation(
                        platform,role
                    )
                finally:
                    read_ms=(time.perf_counter()-read_started)*1000
                    metrics["confirm_snapshot_total_ms"]+=read_ms
                    metrics["confirm_snapshot_max_ms"]=max(
                        metrics["confirm_snapshot_max_ms"],read_ms
                    )
                    self.submit_phase_timings.setdefault(role,{}).update(metrics)
                newer=[p for p in observed if p.ticket not in previous]
                if len(newer)==1 and len(observed)==len(baseline)+1:
                    self.remember_verified_position_role(
                        platform,role,newer[0]
                    )
                    newer=[self.as_ordered(platform,role,newer[0],direction,volume)]
                    if role=="internal" and "MT5" not in platform.upper():
                        # cTrader 場內 only: its fill read is the same full
                        # read as the check's (MT5's allows pending orders).
                        self._fill_reads[(platform,newer[0].ticket)]=(
                            newer[0],read_at)
                    self._close_left_order_window(platform,role)
                    return newer[0]
                if len(newer)>1 or len(observed)<len(baseline):
                    raise AutomationError("持倉變化不只一筆，無法確認唯一成交。")
                if time.monotonic()>=deadline:
                    raise AutomationError(
                        "送單後 15 秒內未確認唯一新持倉，禁止再次送單。"
                    )
                time.sleep(0.3)
        finally:
            self.submit_phase_timings.setdefault(role,{}).update(metrics)

    # How old the confirming read may be to stand in for a fresh one.
    FILL_READ_REUSE_SECONDS=3.0

    @staticmethod
    def _protection_problem(row):
        if row.sl is None or row.tp is None or row.sl<=0 or row.tp<=0:
            return "場內持倉沒有有效 SL／TP，停止場外進場。"
        if (row.direction=="BUY" and
            not (row.sl<row.entry_price<row.tp)) or (
            row.direction=="SELL" and
            not (row.tp<row.entry_price<row.sl)):
            return "場內持倉 SL／TP 方向不合理。"
        return None

    def verify_internal_protection(self,pos,sl_points,tp_points):
        # The fill was confirmed moments ago from a full read of the list
        # (this exact ticket, SL/TP columns included). If that row already
        # shows a valid SL/TP and nothing modified it since, it is the same
        # evidence a second read would give: skip the ~1 s re-read. Any
        # doubt (old, missing, not valid yet) -> the fresh read as before.
        cached=self._fill_reads.pop((pos.platform,pos.ticket),None)
        if (cached is not None
                and time.monotonic()-cached[1]<=self.FILL_READ_REUSE_SECONDS
                # The very row the caller confirmed with: after a re-read
                # (e.g. the first row was refused) the caller holds another
                # Position, and only a fresh read may judge it.
                and cached[0]==pos
                and self._protection_problem(cached[0]) is None):
            self.log("場內 SL／TP 已在成交讀回時確認，不再重讀持倉清單。")
            return
        after=self.snapshot_positions(pos.platform,"internal")
        selected=[p for p in after if p.ticket==pos.ticket]
        if len(selected)!=1:
            raise AutomationError("場內持倉在核對 SL／TP 時不存在或不唯一。")
        problem=self._protection_problem(selected[0])
        if problem:
            raise AutomationError(problem)

    def set_position_sl_tp(self,pos,sl,tp):
        role=self._ticket_role.get((pos.platform,pos.ticket))
        if role not in ("internal","external"):
            raise AutomationError("缺少經過成交確認的持倉場別，拒絕修改。")
        # Its SL/TP is about to change: the confirming read is stale now.
        self._fill_reads.pop((pos.platform,pos.ticket),None)
        with timed_phase("改單前讀持倉",platform=pos.platform,role=role):
            positions=self.snapshot_positions(pos.platform,role)
        if len(positions)!=1 or positions[0].ticket!=pos.ticket:
            raise AutomationError("修改前無法唯一確認要修改的 Demo 持倉。")
        current=positions[0]
        self.log(
            f"{pos.platform} SL/TP：目前 {current.sl}／{current.tp}，"
            f"預期 {sl}／{tp}。"
        )
        if pos.platform == "MT5" and current.sl == sl and current.tp == tp:
            self.log("MT5 持倉止盈止損已與預期相同，不需重複修改。")
            return
        self._close_left_order_window(pos.platform,role)
        profile,win=self._bound(pos.platform,role)
        if "MT5" in pos.platform.upper() and isinstance(self.automation.windows,WindowController):
            if self.automation.windows.mt5_close_left(win,keep=pos.ticket):
                self.log("MT5 開著另一筆的修改持倉視窗，已先關掉（沒有改到任何東西）。")
        points=profile.get("points",{})
        required=("position_order_row","position_sl_input",
                  "position_tp_input","position_modify_confirm")
        missing=[k for k in required if k not in points]
        if missing:
            raise AutomationError(
                f"{pos.platform} 修改持倉前缺少校準：{', '.join(missing)}"
            )
        if "MT5" in pos.platform.upper() and points.get("trade_tab"):
            # 工具箱 may be on 歷史: the position row is only on 「交易」.
            self.log("正在切到 MT5 交易分頁。")
            with timed_phase("改單切交易分頁",platform=pos.platform,role=role):
                self.automation.windows.click(win,points["trade_tab"])
                getattr(self.automation.windows,"wait",time.sleep)(0.2)
        row_point=points["position_order_row"]
        if isinstance(self.automation.windows,WindowController):
            # The list may have been dragged since the calibration.
            place=getattr(self,"_ctrader_row_places",{}).get((role,pos.ticket))
            if place is not None or "MT5" in pos.platform.upper():
                row_point=self.automation.windows.row_point_now(win,row_point,rect=place)
            if row_point is not points["position_order_row"]:
                self.log(f"{pos.platform} 持倉那一列的位置跟校準時不一樣，改用現在的位置。")
        with timed_phase("開啟改單視窗",platform=pos.platform,role=role):
            self.automation.windows.double_click(
                win,row_point
            )
            if isinstance(self.automation.windows, WindowController):
                modify=self.automation.windows.wait_for_broker_modify(
                    win,pos.platform,points["position_sl_input"],timeout=3.0
                )
            else:
                try:
                    modify=self.automation.windows.wait_for_active_window_change(
                        win,timeout=3.0
                    )
                except AutomationError:
                    modify=self.automation.windows.wait_for_window_matching_point_size(
                        points["position_sl_input"],timeout=3.0,
                        exclude_handles={win.handle},
                    )
        for key,value in (
            ("position_sl_input",sl),("position_tp_input",tp)
        ):
            self.automation.emergency.guard()
            text=str(value)

            def type_and_read():
                self.automation.windows.click_and_type(
                    modify,points[key],text
                )
                read=self.automation.windows.read_edit_value(
                    modify,points[key]
                )
                return read,self.automation._normalize_numeric_input(read,value)

            with timed_phase("改單填入"+("止損" if key=="position_sl_input" else "止盈"),
                             platform=pos.platform,role=role):
                readback,actual=type_and_read()
            for _ in range(MODIFY_RETYPES):
                if actual==value:
                    break
                # The typing did not land (the box still shows the old
                # price). Nothing is sent before it reads back right, so
                # filling the box again is safe; the order is not resent.
                self.log(f"{key} 讀回 {readback}，應為 {value}；重新輸入。")
                getattr(self.automation.windows,"wait",time.sleep)(0.3)
                with timed_phase("改單價格重新輸入",platform=pos.platform,role=role):
                    readback,actual=type_and_read()
            if actual!=value:
                raise AutomationError(
                    f"{key} 修改框讀回 {readback} 與目標 {value} 不符，"
                    "拒絕按確認。"
                )
        self.automation.emergency.guard()
        with timed_phase("改單按確認",platform=pos.platform,role=role):
            self.automation.windows.click(modify,points["position_modify_confirm"])
        if pos.platform == "MT5":
            self._pending_modify_windows[(pos.platform,pos.ticket)]=modify

    def verify_position_sl_tp(self,pos,sl,tp,*,modify_window=None):
        role=self._ticket_role.get((pos.platform,pos.ticket))
        if role not in ("internal","external"):
            raise AutomationError("缺少經過成交確認的持倉場別，拒絕讀回。")
        deadline=time.monotonic()+8
        while True:
            self.automation.emergency.guard()
            positions=self.snapshot_positions(pos.platform,role)
            matching=[p for p in positions if p.ticket==pos.ticket]
            if len(matching)!=1:
                raise AutomationError("SL／TP 修改後無法唯一確認原持倉。")
            current=matching[0]
            if (current.account_id != pos.account_id
                    or current.symbol != pos.symbol
                    or current.direction != pos.direction
                    or current.volume != pos.volume):
                raise AutomationError("SL／TP 核對時持倉資料已改變，已停止。")
            if current.sl==sl and current.tp==tp:
                self.log(f"{pos.platform} 持倉已讀回核對：SL {sl}／TP {tp}。")
                pending=self._pending_modify_windows.pop((pos.platform,pos.ticket),None)
                modify_window=modify_window or pending
                if pos.platform == "MT5" and modify_window is not None:
                    self._dismiss_verified_modify_window(modify_window)
                return
            if time.monotonic()>deadline:
                raise AutomationError(
                    "SL／TP 修改送出後，無法從持倉清單確認新價格。"
                )
            time.sleep(0.25)

    def _dismiss_verified_modify_window(self, window):
        """Dismiss only the exact modification window after position readback."""
        windows=self.automation.windows
        if not any(w.handle == window.handle for w in windows.list_windows()):
            return
        self.automation.emergency.guard()
        try:
            windows.press(window,"esc")
        except EmergencyStopped:
            raise
        except AutomationError:
            # MT5 closes this window by itself after a change. When it went in
            # this very moment there is nothing left to close: 7 of 465 entries
            # were told as 「同步未完成」 for it, SL／TP being right already.
            if any(w.handle == window.handle for w in windows.list_windows()):
                raise
            return
        deadline=time.monotonic()+1.0
        while any(w.handle == window.handle for w in windows.list_windows()):
            self.automation.emergency.guard()
            if time.monotonic() >= deadline:
                raise AutomationError("止盈止損已核對，但修改視窗未關閉，請手動關閉。")
            time.sleep(0.05)
        self.log("止盈止損已符合預期，已關閉留下的 MT5 修改視窗。")

    def close_position_once(self, pos: Position, role: str) -> tuple[Position, ...]:
        """Close the one position there and verify that ticket exits: with the
        platform's own 全關 (close_whole_side, given by LAB's window), else with
        a close control calibrated earlier."""
        if role not in ("internal", "external"):
            raise AutomationError("平倉場別無效，未操作。")
        self.automation.emergency.guard()
        account = self.inspect_account(pos.platform, role)
        if (not account.verified or account.platform!=pos.platform
                or account.account_id != pos.account_id):
            raise AutomationError("平倉前交易帳戶身分不符，未操作。")
        self.remember_verified_position_role(pos.platform, role, pos)
        before = self.snapshot_for_close(pos.platform, role)
        if len(before) != 1 or before[0].ticket != pos.ticket:
            raise AutomationError(
                "平倉前持倉不再是唯一且相同的訂單；未點擊平倉。"
            )
        told = self.close_whole_side(pos, role) if self.close_whole_side is not None else ""
        if "沒有平倉" in told:
            raise AutomationError(told)
        if "已略過" in told:
            # Nothing was pressed: a list just being refreshed is empty for a
            # moment, that is no proof that this position is gone.
            raise AutomationError(
                f"要按平倉的時候 {pos.platform} 剛好讀不到這筆持倉，沒有按平倉；"
                f"可能它剛好自己結束了，也可能清單還在更新，請到 {pos.platform} 看一下。")
        if not told:
            self._press_saved_close_button(pos, role)
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            self.automation.emergency.guard()
            current = self.snapshot_for_close(
                pos.platform, role, deadline=deadline
            )
            if not any(item.ticket == pos.ticket for item in current):
                if current:
                    raise AutomationError(
                        "指定持倉已消失，但持倉清單出現其他訂單；"
                        "停止後續動作並人工核對。"
                    )
                return current
            if len(current) != 1:
                raise AutomationError(
                    "平倉後持倉清單變成多筆或身分改變；停止重試。"
                )
            time.sleep(0.25)
        raise AutomationError(
            (told.rstrip("。") + "；" if told else "已按一次平倉，但")
            + "15 秒內仍無法確認指定持倉消失；不會再次點擊。"
        )

    close_whole_side = None     # (position, role) -> result text, "" = not calibrated

    def _press_saved_close_button(self, pos, role) -> None:
        profile, window = self._bound(pos.platform, role)
        point = profile.get("points", {}).get("position_close_button")
        if not isinstance(point, dict) or not point:
            from .close_both import missing_calibration
            why = missing_calibration(pos.platform, profile.get("points", {})) or f"{pos.platform} 的平倉還沒校準。"
            raise AutomationError(
                f"{why}沒有按平倉，請自己到 {pos.platform} 平倉；"
                f"之後要讓 LAB 平，先到「編輯」按「校準 {pos.platform}」補上。"
            )
        # Fail before clicking if the terminal window no longer matches the
        # geometry used when the user captured the yellow preview.
        place = self.automation.windows.screen_point(window, point)
        self.automation.emergency.guard()
        # Pointed at by hand: the chart's Buy or 「新訂單」 could be saved here.
        from .bulk_close_calibration import close_button_problem
        problem = close_button_problem(window.handle, pos.platform, *place)
        if problem:
            raise AutomationError(
                f"沒有按平倉：校準的{problem}請自己到 {pos.platform} 平倉，"
                "再到「編輯」重新校準「全關」那一頁。")
        self.automation.windows.click(window, point)

    def snapshot_for_close(self, platform, role, *, deadline=None):
        """Only reread a still-processing market request; never click twice."""
        from .mt5_native_readonly import MarketOrderInProgress
        deadline = time.monotonic()+15.0 if deadline is None else deadline
        while True:
            self.automation.emergency.guard()
            try:
                return self.snapshot_positions(platform, role)
            except MarketOrderInProgress:
                if time.monotonic() >= deadline:
                    raise
                self.log("MT5 市價委託仍在處理，等待持倉更新；不會重複點擊。")
                time.sleep(0.15)

    def draw_tradingview(self,instruction,internal_platform,entry,draw_internal):
        self.automation.draw_tradingview(
            instruction,internal_platform=internal_platform,
            entry_price_override=entry,draw_internal=draw_internal
        )

