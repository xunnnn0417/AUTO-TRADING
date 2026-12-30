"""P2 read-only calibration inventory for existing cTrader and MT5 targets.

Inspect a currently OPEN target window. Never focus, click, type, submit an
order, move the cursor, save settings, or assume a suggested target is proven.
Users must explicitly accept/recalibrate in a later, independently reviewed step.
"""
from __future__ import annotations

import ctypes
import re
import time
from dataclasses import dataclass, field
from typing import Iterable

EDIT = frozenset({"Edit", "Spinner", "ComboBox"})
BUTTON = frozenset({"Button"})
CHECKBOX = frozenset({"CheckBox"})
TAB = frozenset({"TabItem"})
TEXT = frozenset({"Text", "Static"})

# Roles are restricted by UIA type. Matching visible names alone is insufficient:
# a text label named "Buy" cannot be used as a buy-button location.
RULES: dict[str, tuple[frozenset[str], str]] = {
    "lot_input": (EDIT, r"(?:quantityorvolumetextbox|\blots?\b|\bvolume\b|\bquantity\b|手數|手数|交易量)"),
    "sl_input": (EDIT, r"(?:stop.?loss|\bsl\b|止損|止损)"),
    "tp_input": (EDIT, r"(?:take.?profit|\btp\b|止盈)"),
    "position_sl_input": (EDIT, r"(?:stop.?loss|\bsl\b|止損|止损)"),
    "position_tp_input": (EDIT, r"(?:take.?profit|\btp\b|止盈)"),
    "sl_checkbox": (CHECKBOX, r"(?:stop.?loss|\bsl\b|止損|止损)"),
    "tp_checkbox": (CHECKBOX, r"(?:take.?profit|\btp\b|止盈)"),
    "buy_button": (BUTTON, r"(?:\bbuy\b|買入|买入)"),
    "sell_button": (BUTTON, r"(?:\bsell\b|賣出|卖出)"),
    "new_order_button": (BUTTON, r"(?:new.?order|新訂單|新订单)"),
    "trade_tab": (TAB, r"(?:\btrade\b|交易)"),
    "ask_price": (TEXT, r"(?:\bask\b|askprice)"),
    "bid_price_left": (TEXT, r"(?:\bbid\b|bidprice|賣價|卖价)"),
    "ask_price_right": (TEXT, r"(?:\bask\b|askprice|買價|买价)"),
    # Submission controls require *additional* trade-dialog context below.
    # A direction RadioButton or New Order launcher is never a submit target.
    "order_submit_button": (BUTTON, r"(?:place|submit|send|execute|confirm).{0,35}(?:market)?order|(?:market)?order.{0,30}(?:place|submit|send|execute|confirm)"),
    "order_submit_buy": (BUTTON, r"(?:buy\s+by\s+market|buyby(?:market|button)|marketbuybutton)"),
    "order_submit_sell": (BUTTON, r"(?:sell\s+by\s+market|sellby(?:market|button)|marketsellbutton)"),
    "position_modify_confirm": (BUTTON, r"(?:confirm|apply|save|submit|update|modify)"),
}
_COMPILED = {key: re.compile(expr, re.I) for key, (_, expr) in RULES.items()}
_POSITION = re.compile(r"(?:position|modify|orderedit|持倉|持仓|修改)", re.I)

# These UI positions are not guaranteed to expose a safe, unambiguous UIA role.
# They remain part of the complete inventory but require manual verification.
MANUAL_REASONS = {
    "account_number": "帳號顯示可能包含敏感資料；暫不推測位置",
    "positions_entry_price": "目前屬 OCR／持倉讀值流程，不能只用文字標籤認定",
    "position_order_lot": "持倉列表中可能有多筆訂單，不能隨意選第一個文字",
    "position_order_row": "雙擊目標必須確認是哪一筆持倉，不能自行推測",
}

@dataclass(frozen=True)
class Control:
    kind: str
    name: str
    automation_id: str
    rect: tuple[int, int, int, int]
    enabled: bool = True
    visible: bool = True
    ancestors: tuple[str, ...] = ()

ORDER_KEYS_NOT_SEEN = (
    "認不出紅色 Sell、藍色 Buy 兩個送單鍵；請先在 MT5 按 F9 打開新訂單視窗，"
    "類型選「市場執行」，兩個鍵要看得到而且不是灰色，再尋找一次"
    "（灰色代表休市，或用投資者密碼登入，換個開盤中的商品也可以；"
    "上面沒有報價數字代表 MT5 沒連線，先看它右下角的連線狀態）"
)

# What to do on the platform when a field was not found: the search's own
# reasons are written for whoever repairs it (「唯一可辨識的 UIA 目標」).
CT_ENGLISH = "cTrader 要用英文介面（左下角 Settings → Application → General，Language 選 English）"
CT_OPEN_PANEL = "沒有那個面板就按 Ctrl+S"
_CT_PANEL = f"右邊的下單面板要打開（{CT_OPEN_PANEL}）、停在「Market」分頁，止損和止盈都要勾起來、展開"
_CT_GREY = "（按鈕是灰的代表休市或唯讀帳號，換一個開盤中的商品再尋找）"
_CT_LIST = "下面要停在「Positions」（沒有持倉也可以，兩筆以上認不出來），欄名要看得到（在欄名上按右鍵可以勾）："
_CT_MODIFY = "先雙擊持倉的 TP 打開修改視窗，裡面的 Stop loss 和 Take profit 1 都要勾起來。都勾了還是找不到：" + CT_ENGLISH
_MT5_ORDER = "先在 MT5 按 F9 打開「新訂單」視窗，類型選「市場執行」"
_MT5_LIST = "MT5 最下面停在「交易」分頁（沒有就按 Ctrl+T）；沒有持倉也可以，兩筆以上或有掛單就認不出來"
_MT5_MODIFY = ("先雙擊持倉「止損（S/L）」那一格打開修改視窗，再尋找一次；"
               "視窗裡的「類型」要是「修改持倉」（Modify Position），不是就關掉，雙擊的位置要在那一格上")
_CLOSE_KEY = "按這一欄的「手動擷取欄位」，再把游標停在持倉那一列最右邊的平倉按鈕上（不會點擊、不會平倉）"
MT5_LANGUAGE = "MT5 的語言要用中文或英文（檢視 View → Languages）"
HOW_TO_SHOW = {
    True: {
        "account_number": "把 cTrader 視窗最大化，右上角的帳號號碼要看得到",
        **dict.fromkeys(("lot_input", "sl_checkbox", "sl_input", "tp_checkbox", "tp_input"), _CT_PANEL),
        **dict.fromkeys(("buy_button", "sell_button"), _CT_PANEL + _CT_GREY),
        "order_submit_button": _CT_PANEL + "，最下面的「Place order」要看得到" + _CT_GREY,
        "positions_entry_price": _CT_LIST + "Entry price",
        "position_order_lot": _CT_LIST + "Quantity",
        "position_order_row": _CT_LIST + "TP",
        "position_close_button": _CLOSE_KEY,
        **dict.fromkeys(("position_sl_input", "position_tp_input", "position_modify_confirm"), _CT_MODIFY),
    },
    False: {
        "new_order_button": "MT5 上面的工具列要看得到「新訂單」：把視窗拉寬，還是沒有就到「檢視 → 工具列」打開「標準」；"
                            "看得到但是灰的，代表用唯讀密碼登入，要用交易密碼登入。" + MT5_LANGUAGE,
        "trade_tab": "MT5 最下面要看得到「交易、敞口、歷史」那一排分頁；沒有就按 Ctrl+T",
        "position_close_button": _CLOSE_KEY,
        **dict.fromkeys(("lot_input", "sl_input", "tp_input"), _MT5_ORDER),
        **dict.fromkeys(("bid_price_left", "ask_price_right"), _MT5_ORDER + "，兩個大的報價數字要看得到"),
        **dict.fromkeys(("order_submit_buy", "order_submit_sell"), ORDER_KEYS_NOT_SEEN),
        **dict.fromkeys(("positions_entry_price", "position_order_lot", "position_order_row"), _MT5_LIST),
        **dict.fromkeys(("position_sl_input", "position_tp_input", "position_modify_confirm"), _MT5_MODIFY),
    },
}
# Any product's price: 4100.32, EURUSD 1.08452, US30 42650 or 42,650.
_QUOTE = re.compile(r"(?<![\d.,])(?:\d{1,3}(?:[ ,]\d{3})+|\d{1,7})(?:[.,]\d{1,6})(?!\d)"
                    r"|(?<![\d.,])(?:\d{1,3}(?:[ ,]\d{3})+|\d{4,7})(?![\d.,])")
_FOR_REPAIR = re.compile(r"UIA|AutomationId|候選|人工|手動校準|OCR|不能|唯一")


@dataclass(frozen=True)
class Candidate:
    key: str
    rect: tuple[int, int, int, int]
    evidence: str

@dataclass
class ScanReport:
    platform: str
    targets: tuple[tuple[str, str], ...]
    scanned: int = 0
    candidates: dict[str, Candidate] = field(default_factory=dict)
    reasons: dict[str, str] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()

    def how_to(self, key: str) -> str:
        """What the user can do about a field that was not found."""
        reason = self.reasons.get(key, "")
        if reason and not _FOR_REPAIR.search(reason):
            return reason
        return HOW_TO_SHOW[self.platform == "cTrader"].get(key, "") or reason or "請讓這個欄位出現在畫面上，再尋找一次"

    def plain_text(self) -> str:
        """Found / not found in the user's words, before the details."""
        found = [label for key, label in self.targets if key in self.candidates]
        missing = [(key, label) for key, label in self.targets if key not in self.candidates]
        lines = [f"找到 {len(found)} 個：" + ("、".join(found) if found else "沒有")]
        if missing:
            lines += ["", f"還沒找到 {len(missing)} 個："]
            steps: dict[str, list[str]] = {}
            for key, label in missing:
                steps.setdefault(self.how_to(key), []).append(label)
            for step, labels in steps.items():
                lines += ["・" + "、".join(labels), f"　　怎麼做：{step}"]
        if self.warnings:
            lines += ["", "注意：" + "；".join(self.warnings)]
        return "\n".join(lines)

    def as_text(self) -> str:
        lines = [
            self.plain_text(),
            "",
            "",
            "──── 以下是細節，還是找不到時截圖給幫你處理的人看 ────",
            f"{self.platform}｜完整校準項目唯讀掃描（未儲存、未填值、未下單）",
            f"已檢查 UIA 控制項：{self.scanned} 個",
            f"找到單一候選：{len(self.candidates)}/{len(self.targets)}；均尚未人工確認",
            "掃描只涵蓋目前已開啟的視窗；其他畫面仍需要切換後重掃。",
            "",
        ]
        for i, (key, label) in enumerate(self.targets, 1):
            match = self.candidates.get(key)
            if match:
                x1, y1, x2, y2 = match.rect
                lines.append(
                    f"{i:02}. {label} [{key}]\n"
                    f"    單一候選（未確認）：中心點 {(x1+x2)//2}, {(y1+y2)//2}；{match.evidence}"
                )
            else:
                lines.append(f"{i:02}. {label} [{key}]\n    未確認：{self.reasons.get(key, '目前視窗沒有唯一可辨識的 UIA 目標')}")
        if self.warnings:
            lines.extend(["", "掃描警示：", *[f"- {x}" for x in self.warnings]])
        lines.extend(["", "單純掃描與預覽不會覆寫既有校準；看過黃色框、按「全選並儲存」才會存。"])
        return "\n".join(lines)

def _inside(rect: tuple[int, int, int, int], bounds: tuple[int, int, int, int]) -> bool:
    l, t, r, b = rect
    wl, wt, wr, wb = bounds
    return (
        r - l >= 8 and b - t >= 8 and r - l <= 3000 and b - t <= 3000
        and wl <= l < r <= wr and wt <= t < b <= wb
    )

def _is_position(control: Control) -> bool:
    # Only the immediate control's UIA identity and nearer ancestors are useful.
    # A generic top-level "Positions" window name is not a reliable distinction.
    identity = control.name + " " + control.automation_id + " " + " ".join(control.ancestors[:3])
    return bool(_POSITION.search(identity))

def _ctrader_order_suggestions(controls: list[Control]) -> dict[str, Candidate]:
    """Read-only candidates from an open cTrader market-order panel."""
    def unique(kind: str, aid: str, predicate=lambda c: True) -> Control | None:
        hits = [c for c in controls if c.kind == kind
                and c.automation_id == aid and predicate(c)]
        return hits[0] if len(hits) == 1 else None

    volume = unique("Edit", "QuantityOrVolumeTextBox_AId",
                    lambda c: not _is_position(c))
    if volume is None:
        return {}
    vl, vt, vr, vb = volume.rect
    result = {"lot_input": Candidate("lot_input", volume.rect,
              "cTrader 下單區 QuantityOrVolumeTextBox_AId；僅候選，未儲存")}

    for key, aid in (("buy_button", "AspNewMarketOrderBuyButton_AId"),
                     ("sell_button", "AspNewMarketOrderSellButton_AId")):
        button = unique("RadioButton", aid, lambda c:
            any("AspNewMarketOrderControl_AId" in p for p in c.ancestors)
            and 0 <= vt - c.rect[3] <= 220
            and abs((c.rect[0] + c.rect[2]) // 2 - (vl + vr) // 2) <= 400)
        if button:
            result[key] = Candidate(key, button.rect,
                         f"cTrader 下單區 RadioButton {aid}；僅候選")

    stop = unique("CheckBox", "CheckBoxStopLoss_AId", lambda c:
        0 <= c.rect[1] - vb <= 100 and abs(c.rect[0] - vl) <= 150)
    if stop is None:
        return result
    take = unique("CheckBox", "CheckBoxTakeProfit_AId", lambda c:
        abs(c.rect[1] - stop.rect[1]) <= 12
        and 30 <= c.rect[0] - stop.rect[0] <= 600)
    if take is None:
        return result

    for key, checkbox in (("sl_checkbox", stop), ("tp_checkbox", take)):
        result[key] = Candidate(key, checkbox.rect,
                      f"cTrader 與手數欄同一訂單區的 {checkbox.automation_id}；僅候選")

    for key, checkbox in (("sl_input", stop), ("tp_input", take)):
        l, t, r, b = checkbox.rect
        nearby = sorted((
            (c.rect[1] - b, c) for c in controls
            if c.kind == "Edit" and c.automation_id == "SpinnerContent_AId"
            # (its box is only as wide as its number: a single digit is < 20)
            and min(r, c.rect[2]) - max(l, c.rect[0]) >= min(20, c.rect[2] - c.rect[0])
            and 4 <= c.rect[1] - b <= 60
        ), key=lambda item: item[0])
        if nearby and (len(nearby) == 1 or nearby[1][0] - nearby[0][0] >= 12):
            result[key] = Candidate(key, nearby[0][1].rect,
                          "低信度：同列 SL/TP 勾選框下方最近的 SpinnerContent_AId；"
                          "須確認是點數而非預估價格")
    return result


def _ctrader_submit_suggestion(controls: list[Control]) -> Candidate | None:
    """Locate cTrader's *actual* Place order button; never click.

    Verified from a read-only UIA traversal on the user's cTrader:
    Button Orders_Create_MarketOrderPlaceButtonControl__Button_NewOrdersWindowPlaceOrder_AId
      -> Custom AspPlaceOrderButton_AId
      -> Custom PropertySectionView_AId.
    cTrader 5.12.11: Button Button_PlaceOrder_AId -> Custom Button_PlaceOrder_AId
      -> Custom PropertySectionView_AId (uia_inventory.PLACE_ORDER_TARGETS).
    The controls for BUY/SELL direction live elsewhere in
    AspNewMarketOrderControl_AId and are RadioButtons, not this submit action.
    """
    volume = [
        c for c in controls
        if c.kind == "Edit" and c.automation_id == "QuantityOrVolumeTextBox_AId"
        and "AspNewMarketOrderControl_AId" in " ".join(c.ancestors[:4])
    ]
    if len(volume) != 1:
        return None
    from .uia_inventory import PLACE_ORDER_TARGETS
    vl, vt, vr, vb = volume[0].rect
    valid = [
        c for c in controls
        if c.kind == "Button"
        and c.automation_id in PLACE_ORDER_TARGETS
        and PLACE_ORDER_TARGETS[c.automation_id][0] in " ".join(c.ancestors[:2])
        and "PropertySectionView_AId" in " ".join(c.ancestors[:4])
        and 50 <= c.rect[1] - vb <= 650
        and abs((c.rect[0] + c.rect[2] - vl - vr) // 2) <= 500
    ]
    if len(valid) != 1:
        return None
    return Candidate(
        "order_submit_button", valid[0].rect,
        f"cTrader 唯一送單 Button：{valid[0].automation_id}；"
        f"父層 {PLACE_ORDER_TARGETS[valid[0].automation_id][0]}；僅候選，未點擊、未儲存",
    )


def _mt5_main_new_order_suggestion(
    controls: list[Control],
    bounds: tuple[int, int, int, int],
) -> tuple[Candidate | None, str]:
    """Identify the top-toolbar MT5 New Order launcher; never click it.

    On the user's current MT5 the visible toolbar New Order is a UIA
    MenuItem rather than Button. Only an exact named, unique toolbar item
    in the top portion of the bound main window is eligible.
    """
    left, top, right, bottom = bounds
    toolbar_limit = top + min(180, max(90, int((bottom-top)*.23)))
    found = [
        c for c in controls
        if c.kind in {"MenuItem", "Button"}
        and c.enabled and c.visible and _inside(c.rect, bounds)
        and re.search(r"new[\s-]*order|新訂單|新订单", c.name + " " + c.automation_id, re.I)
        and c.rect[1] < toolbar_limit and not _is_position(c)
    ]
    if len(found) == 1:
        candidate = found[0]
        return Candidate(
            "new_order_button", candidate.rect,
            f"MT5 主視窗頂部 {candidate.kind} 新訂單；唯讀候選，未點擊",
        ), ""
    if len(found) > 1:
        return None, f"同時找到 {len(found)} 個新訂單候選，無法唯一確認"
    return None, "找不到主視窗頂部的唯一新訂單 Button／MenuItem；請保持 MT5 主視窗可見"


def _mt5_trade_tab(controls: list[Control]) -> Candidate | None:
    """The 「交易」 tab of the Toolbox (工具箱), never clicked here.

    In Chinese 市場報價 (Market Watch) has the tabs 「交易品種」 and 「交易」 too,
    so with that window open there were three 「交易」 and none was taken
    (使用者 2026-12-28: found on his computer, not on others'). Only in the
    Toolbox is the next tab 「敞口」 or 「歷史」. When those are out of sight, a
    lone 「交易」 counts only without any tab of 市場報價 to be seen.
    """
    def name(control: Control) -> str:
        return re.sub(r"[\s\u200b\d]+$", "", control.name).strip().casefold()

    tabs = [c for c in controls if c.kind == "TabItem"]
    found = {
        tab.rect: tab for tab in tabs if name(tab) in {"trade", "交易"}
        and any(name(other) in {"exposure", "敞口", "history", "歷史", "历史"}
                and abs(other.rect[1] - tab.rect[1]) <= 6
                and abs(other.rect[0] - tab.rect[2]) <= 8 for other in tabs)
    }
    if not found and not any(re.match(
            r"symbols|details|trading|ticks|交易品|詳細|详细|報價|报价", name(tab)) for tab in tabs):
        found = {tab.rect: tab for tab in tabs if name(tab) in {"trade", "交易"}}
    if len(found) != 1:
        return None
    return Candidate("trade_tab", next(iter(found)), "MT5 工具箱最左邊的「交易」分頁；僅候選，未點擊")


def _mt5_order_dialog_labeled_edits(
    controls: list[Control],
) -> dict[str, Candidate]:
    """Conservative low-confidence suggestions for unnamed MT5 Edit fields.

    Some localized MT5 order dialogs expose an adjacent Text label but no
    AutomationId on the actual input. Use a field only when precisely one
    labeled text and one same-row, right-hand Edit match. The user MUST
    preview and manually tick the suggestion before it may be saved.
    """
    names = {
        "lot_input": r"^(?:volume|lots?|quantity|交易量|手數|手数)\s*[:：]?$",
        "sl_input": r"^(?:stop\s*loss|s\s*/\s*l|止損|止损)\s*[:：]?$",
        "tp_input": r"^(?:take\s*profit|t\s*/\s*p|止盈)\s*[:：]?$",
    }
    suggested = {}
    for key, pattern in names.items():
        labels = [c for c in controls if c.kind in {"Text", "Static"}
                  and re.search(pattern, c.name.strip(), re.I)
                  and not _is_position(c)]
        if len(labels) != 1:
            continue
        label = labels[0]
        l,t,r,b = label.rect
        center_y = (t+b)/2
        adjacent = [
            c for c in controls
            if c.kind in EDIT and not _is_position(c)
            and 0 <= c.rect[0]-r <= 380
            and abs((c.rect[1]+c.rect[3])/2-center_y) <= 12
            and c.rect[2]-c.rect[0] >= 24
        ]
        if len(adjacent) == 1:
            suggested[key] = Candidate(
                key, adjacent[0].rect,
                "低信度：MT5 下單視窗同列欄位標籤 + 唯一輸入框；"
                "需看黃色框人工確認，才可儲存",
            )
    return suggested


def _mt5_market_submit_suggestions(controls: list[Control]) -> dict[str, Candidate]:
    """Only a paired, uniquely named BUY and SELL in the order dialog.

    The MT5 dialog can expose just "Buy"/"Sell" or include a live quote
    after the control name. Do not confuse these with text labels or a
    main-window market shortcut. These remain UNSAVED preview candidates.
    """
    expressions = {
        "order_submit_buy": r"^(?:buy(?:\s+by\s+market)?|market\s+buy|市價買入|買入市價|市价买入|买入市价)(?:\s+[0-9][0-9,.]*)?$",
        "order_submit_sell": r"^(?:sell(?:\s+by\s+market)?|market\s+sell|市價賣出|賣出市價|市价卖出|卖出市价)(?:\s+[0-9][0-9,.]*)?$",
    }
    found = {
        key: [
            c for c in controls
            if c.kind == "Button" and not _is_position(c)
            and re.fullmatch(pattern, c.name.strip(), re.I)
        ] for key, pattern in expressions.items()
    }
    if any(len(hits) != 1 for hits in found.values()):
        return {}
    buy=found["order_submit_buy"][0]
    sell=found["order_submit_sell"][0]
    if abs((buy.rect[1]+buy.rect[3])-(sell.rect[1]+sell.rect[3])) > 44:
        return {}
    if buy.rect == sell.rect:
        return {}
    return {
        key: Candidate(key,hits[0].rect,
                       "低信度：MT5 下單視窗唯一成對的市價買賣 Button；"
                       "僅黃框候選，絕不自動點擊")
        for key,hits in found.items()
    }


def _mt5_current_price_suggestion(controls: list[Control]) -> Candidate | None:
    """Find the legacy single quote label, not an empty 'Price:' label.

    Kept for older non-BTC profiles. BTCUSD testing requires separate Bid
    and Ask targets.
    """
    labels = []
    for c in controls:
        if c.kind not in {"Text", "Static"} or _is_position(c):
            continue
        text = (c.name + " " + c.automation_id).strip()
        if (re.search(r"\b(?:ask|current\s*price|market\s*price)\b|目前價格|當前價格|当前价格",text,re.I)
                and _QUOTE.search(c.name)):
            labels.append(c)
    if len(labels) != 1:
        return None
    return Candidate(
        "ask_price",labels[0].rect,
        "低信度：MT5 舊式單一報價參考標籤；僅供黃框預覽",
    )

def _mt5_bid_ask_suggestion(
    controls: list[Control], key: str,
) -> Candidate | None:
    if key == "bid_price_left":
        role = re.compile(r"(?:\bbid\b|bidprice|賣價|卖价)", re.I)
        label = "左側 Bid"
    elif key == "ask_price_right":
        role = re.compile(r"(?:\bask\b|askprice|買價|买价)", re.I)
        label = "右側 Ask"
    else:
        return None
    labels = []
    for control in controls:
        if control.kind not in {"Text", "Static"} or _is_position(control):
            continue
        identity = (control.name + " " + control.automation_id).strip()
        if role.search(identity) and _QUOTE.search(control.name):
            labels.append(control)
    if len(labels) != 1:
        return None
    return Candidate(
        key, labels[0].rect,
        f"低信度：MT5 唯一顯示數字的{label}標籤；僅供黃框預覽",
    )

def _modify_confirmation_suggestion(controls: list[Control]) -> Candidate | None:
    """Never mistake the 'open modify window' row button for final confirmation."""
    hits = []
    for c in controls:
        if c.kind != "Button":
            continue
        context = " ".join(c.ancestors[:4])
        if not re.search(r"position.*modif|modif.*position|positionedit|edit.*position|order.?modify|modify.?order", context, re.I):
            continue
        identity = c.name + " " + c.automation_id
        if re.search(r"cancel|close|remove|delete|reset|open", identity, re.I):
            continue
        # MT5 sometimes labels the *final* action simply "Modify".
        # Accept that label only inside an explicitly identified modify dialog.
        final_modify = (
            c.name.strip().casefold() in {"modify", "修改"}
            and re.search(r"order.?modify|modify.?order|modif(?:y|ication).*position|position.*modif", context, re.I)
        )
        if re.search(r"confirm|apply|save|submit|update", identity, re.I) or final_modify:
            hits.append(c)
    if len(hits) != 1:
        return None
    c = hits[0]
    return Candidate("position_modify_confirm", c.rect,
        f"已開啟持倉修改區內的 Button {_safe_id(c.automation_id)}；套用修改候選（未點擊）")


def _ctrader_account_number_target(
    controls: list[Control],
    bounds: tuple[int, int, int, int],
) -> Candidate | None:
    """Find the number *display*, not the account selector button or account value.

    Never expose the number itself. Require the exact WPF AutomationId and
    parent identity as observed from the authorized cTrader window.
    """
    left, top, right, bottom = bounds
    width, height = right - left, bottom - top
    matches = [
        ctrl for ctrl in controls
        if ctrl.kind == "Text"
        and ctrl.automation_id == "CTraderAccountNumberTextBlock_AId"
        and "CTraderAccountSelectorButton_AId" in " ".join(ctrl.ancestors[:3])
        and ctrl.rect[0] >= left + int(width * .52)
        and ctrl.rect[1] <= top + int(height * .17)
        and ctrl.rect[2] <= right
    ]
    if len(matches) != 1:
        return None
    return Candidate(
        "account_number", matches[0].rect,
        "cTrader 右上角帳號選單中的 CTraderAccountNumberTextBlock_AId；"
        "未讀取或顯示帳號數字，仍須人工確認",
    )


def match_all(
    platform: str,
    targets: Iterable[tuple[str, str]],
    controls: Iterable[Control],
    bounds: tuple[int, int, int, int],
) -> ScanReport:
    """Conservative read-only classification of all original calibration targets."""
    inventory = tuple(targets)
    result = ScanReport(platform, inventory)
    controls = [c for c in controls if c.enabled and c.visible and _inside(c.rect, bounds)]
    for key, label in inventory:
        if key in MANUAL_REASONS:
            result.reasons[key] = MANUAL_REASONS[key]
            continue
        rule = RULES.get(key)
        if not rule:
            result.reasons[key] = "尚無可靠的 UIA 類型及識別規則；保留手動校準"
            continue
        types, _ = rule
        matches = []
        for ctrl in controls:
            if ctrl.kind not in types:
                continue
            identity = ctrl.name + " " + ctrl.automation_id
            if not _COMPILED[key].search(identity):
                continue
            position = _is_position(ctrl)
            if key.startswith("position_") and not position:
                continue
            if key in {"lot_input", "sl_input", "tp_input"} and position:
                continue
            # For the value-only label "Ask", require a more specific UIA id.
            if key in {"ask_price", "ask_price_right"} and not re.search(
                r"ask", ctrl.automation_id, re.I
            ):
                continue
            if key == "bid_price_left" and not re.search(
                r"bid", ctrl.automation_id, re.I
            ):
                continue
            evidence = (
                f"UIA AutomationId={_safe_id(ctrl.automation_id)} / {ctrl.kind}"
                if ctrl.automation_id else
                f"UIA 可見名稱符合「{label}」的候選 / {ctrl.kind}"
            )
            if (platform == "cTrader" and key in {"buy_button", "sell_button"}
                    and not ctrl.automation_id.startswith("AspNewMarketOrder")):
                # Never by name alone: with the order pane closed, the chart's
                # own quick trade Buy / Sell keys (one click = one order)
                # were taken for the direction keys.
                continue
            matches.append(Candidate(key, ctrl.rect, evidence))
        if len(matches) == 1:
            result.candidates[key] = matches[0]
        elif len(matches) > 1:
            result.reasons[key] = f"出現 {len(matches)} 個候選，無法唯一判斷；不自動選取"
        else:
            result.reasons[key] = "目前視窗未找到符合角色與 UIA 類型的唯一控制項"
    if platform == "cTrader" and any(
        c.automation_id == "QuantityOrVolumeTextBox_AId" for c in controls
    ):
        # For the known cTrader order pane, do not fall back to potentially
        # ambiguous generic names for these seven related controls.
        specialized = _ctrader_order_suggestions(controls)
        for key in ("lot_input", "sl_checkbox", "tp_checkbox", "sl_input",
                    "tp_input", "buy_button", "sell_button"):
            if key in dict(inventory):
                result.candidates.pop(key, None)
                result.reasons[key] = "此訂單面板的 UIA 識別或相對位置未能唯一確認"
        for key, candidate in specialized.items():
            if key in dict(inventory):
                result.candidates[key] = candidate
                result.reasons.pop(key, None)
    # Distinguish final trade submission from direction toggles. Never use a
    # generic nearby button or a price/position-area row as a fallback.
    if platform == "cTrader" and "order_submit_button" in dict(inventory):
        result.candidates.pop("order_submit_button", None)
        candidate = _ctrader_submit_suggestion(controls)
        if candidate:
            result.candidates["order_submit_button"] = candidate
            result.reasons.pop("order_submit_button", None)
        else:
            result.reasons["order_submit_button"] = (
                "目前未看到可唯一驗證的 cTrader 真正送單 Button（方向切換鍵不算）"
            )
    if platform in {"MT5", "BYBIT MT5", "原版MT5"}:
        if "new_order_button" in dict(inventory):
            result.candidates.pop("new_order_button", None)
            candidate, reason = _mt5_main_new_order_suggestion(controls, bounds)
            if candidate is not None:
                result.candidates["new_order_button"] = candidate
                result.reasons.pop("new_order_button", None)
            else:
                result.reasons["new_order_button"] = reason
        if "trade_tab" in dict(inventory):
            # Never the one by name alone: that can be a tab of 市場報價.
            result.candidates.pop("trade_tab", None)
            tab = _mt5_trade_tab(controls)
            if tab is not None:
                result.candidates["trade_tab"] = tab
                result.reasons.pop("trade_tab", None)
            else:
                result.reasons["trade_tab"] = (
                    "認不出 MT5 最下面「交易、敞口、歷史」那一排分頁；"
                    "沒有那一排就在 MT5 按 Ctrl+T，有的話把它拉寬到看得見這三個，再尋找一次"
                )
        if "ask_price" in dict(inventory) and "ask_price" not in result.candidates:
            current_price=_mt5_current_price_suggestion(controls)
            if current_price is not None:
                result.candidates["ask_price"]=current_price
                result.reasons.pop("ask_price",None)
        for key in ("bid_price_left", "ask_price_right"):
            if key in dict(inventory) and key not in result.candidates:
                quote = _mt5_bid_ask_suggestion(controls, key)
                if quote is not None:
                    result.candidates[key] = quote
                    result.reasons.pop(key, None)
        # In the separate MT5 order dialog, localized input fields can
        # have an empty UIA name. Offer only uniquely adjacent labeled edits,
        # as explicitly LOW CONFIDENCE yellow-box preview candidates.
        for key, candidate in _mt5_order_dialog_labeled_edits(controls).items():
            if (key in dict(inventory) and key not in result.candidates
                    and not result.reasons.get(key, "").startswith("出現 ")):
                result.candidates[key] = candidate
                result.reasons.pop(key, None)
        suggested = _mt5_market_submit_suggestions(controls)
        for key in ("order_submit_buy", "order_submit_sell"):
            if key not in dict(inventory):
                continue
            result.candidates.pop(key, None)
            if key in suggested:
                result.candidates[key] = suggested[key]
                result.reasons.pop(key, None)
            else:
                result.reasons[key] = ORDER_KEYS_NOT_SEEN
    if "position_modify_confirm" in dict(inventory):
        result.candidates.pop("position_modify_confirm", None)
        match = _modify_confirmation_suggestion(controls)
        if match:
            result.candidates["position_modify_confirm"] = match
            result.reasons.pop("position_modify_confirm", None)
        else:
            result.reasons["position_modify_confirm"] = "未看到已開啟的持倉修改視窗內唯一確認鍵；不猜測"
    if platform == "cTrader" and "account_number" in dict(inventory):
        account_target = _ctrader_account_number_target(controls, bounds)
        if account_target is not None:
            result.candidates["account_number"] = account_target
            result.reasons.pop("account_number", None)
        else:
            result.reasons["account_number"] = (
                "未能唯一確認右上角 CTraderAccountNumberTextBlock_AId"
            )
    # Never assign the same UIA rectangle to multiple roles.
    seen: dict[tuple[int, int, int, int], str] = {}
    for key, candidate in list(result.candidates.items()):
        if candidate.rect in seen:
            other = seen.pop(candidate.rect)
            result.candidates.pop(key, None)
            result.candidates.pop(other, None)
            for conflict in (key, other):
                result.reasons[conflict] = "多個校準角色共用相同 UIA 外框，辨識有歧義"
        else:
            seen[candidate.rect] = key
    return result

def _safe_id(value: str) -> str:
    return re.sub(r"\d{4,}", "[digits]", str(value or ""))[:90]

def _resolve_mt5_capture_origin(
    image_size: tuple[int, int],
    window_bounds: tuple[int, int, int, int],
    client_size: tuple[int, int],
    client_origin: tuple[int, int],
) -> tuple[int, int] | None:
    """Map Pillow screenshot pixels to absolute desktop coordinates.

    On Windows ImageGrab.grab(window=HWND) may return only CLIENT pixels;
    the UIA window bounds include the title bar. Ignoring this shifts every
    yellow rectangle upward by the nonclient title-bar height (~36px).
    Fail closed if neither capture geometry is confirmed.
    """
    w, h = image_size
    left, top, right, bottom = window_bounds
    if abs(w - client_size[0]) <= 2 and abs(h - client_size[1]) <= 2:
        return client_origin
    if abs(w - (right-left)) <= 2 and abs(h - (bottom-top)) <= 2:
        return (left, top)
    return None


def _mt5_client_geometry(handle: int) -> tuple[tuple[int,int],tuple[int,int]]:
    from ctypes import wintypes
    client = wintypes.RECT()
    origin = wintypes.POINT(0, 0)
    user32 = ctypes.windll.user32
    if not user32.GetClientRect(handle, ctypes.byref(client)):
        raise RuntimeError("讀取 MT5 訂單視窗用戶區尺寸失敗")
    if not user32.ClientToScreen(handle, ctypes.byref(origin)):
        raise RuntimeError("無法取得 MT5 訂單視窗用戶區的實際螢幕座標")
    return (client.right-client.left,client.bottom-client.top),(origin.x,origin.y)


def inspect_all_targets(
    handle: int,
    platform: str,
    targets: Iterable[tuple[str, str]],
    max_elements: int = 1200,
    timeout: float = 12.0,
    scan_related: bool = True,
) -> ScanReport:
    """Scan an existing visible window's UIA tree, without any input or write.

    MT5 submit/modify buttons may live in separately opened dialog windows.
    Optionally inspect only already-visible sibling broker windows of the same
    PID, never opening them or activating another program.
    """
    targets = tuple(targets)
    empty = ScanReport(platform, targets)
    if not isinstance(handle, int) or handle <= 0:
        raise ValueError("交易平台視窗識別碼無效")
    if platform not in {"cTrader", "MT5", "BYBIT MT5", "原版MT5"}:
        raise ValueError("目前完整掃描原型只支援 cTrader 和 MT5 系列")
    if ctypes.windll.user32.IsIconic(handle):
        empty.warnings = ("交易平台已最小化；請先開啟要校準的畫面，再執行掃描",)
        return empty
    from pywinauto import Desktop
    win = Desktop(backend="uia").window(handle=handle)
    root = win.element_info
    r = root.rectangle
    bounds = (int(r.left), int(r.top), int(r.right), int(r.bottom))
    start = time.monotonic()
    pending = [(root, 0, ())]
    # A long 市場報價 list used up the whole limit before the tabs were read.
    # The toolbar button and the tab are never inside a list.
    skipped = ({"List", "DataGrid", "Table", "Tree"} if platform != "cTrader" and targets
               and {key for key, _ in targets} <= {"new_order_button", "trade_tab"} else ())
    observed: list[Control] = []
    count = 0
    while pending and count < max_elements and time.monotonic() - start < timeout:
        info, depth, ancestors = pending.pop()
        count += 1
        try:
            rect = info.rectangle
            title = str(info.name or "")
            automation_id = str(info.automation_id or "")
            kind = str(info.control_type or "")
            observed.append(Control(
                kind, title, automation_id,
                (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)),
                bool(info.enabled), bool(info.visible), ancestors,
            ))
            if depth < 9 and kind not in skipped:
                parent_identity = (title + " " + automation_id)[:100]
                children = info.children()
                pending.extend((child, depth + 1, (parent_identity,) + ancestors[:2]) for child in children)
        except Exception:
            continue
    report = match_all(platform, targets, observed, bounds)
    report.scanned = count
    # MT5 sometimes draws the live quote and both market buttons as pixels,
    # with no usable UIA element. An optional SCREENSHOT-ONLY fallback
    # proposes low-confidence visual regions; all must still pass the
    # normal yellow-outline preview and explicit manual save.
    requested = {key for key, _ in targets}
    missed = requested.intersection({
        "ask_price", "bid_price_left", "ask_price_right",
        "order_submit_buy", "order_submit_sell",
    }).difference(report.candidates)
    if (platform in {"MT5", "BYBIT MT5", "原版MT5"} and missed
            and re.search(r"order|訂單|订单|下單", str(win.window_text()), re.I)):
        try:
            from PIL import ImageGrab
            from .mt5_visual_scan import describe_order_dialog, detect_order_dialog_regions
            # Window-only grab: Pillow may capture just CLIENT contents.
            # Determine the real origin of those pixels; do NOT incorrectly
            # add the UIA whole-window top (includes title bar).
            try:
                screenshot = ImageGrab.grab(window=handle)
                client_size, client_origin = _mt5_client_geometry(handle)
                capture_origin = _resolve_mt5_capture_origin(
                    screenshot.size, bounds, client_size, client_origin,
                )
            except (TypeError, OSError):
                screenshot = ImageGrab.grab(bbox=bounds, all_screens=True)
                capture_origin = bounds[:2]
            if capture_origin is None:
                report.warnings += (
                    "MT5 截圖範圍與視窗尺寸不符，這次不能儲存。把「新訂單」視窗關掉，按 F9 重開，再尋找一次。",
                )
            else:
                candidates = detect_order_dialog_regions(screenshot)
                for key in missed:
                    visual_rect = candidates.get(key)
                    if visual_rect is None:
                        continue
                    xa,ya,xb,yb = visual_rect
                    candidate = Candidate(
                        key,
                        (xa + capture_origin[0], ya + capture_origin[1],
                         xb + capture_origin[0], yb + capture_origin[1]),
                        "低信度：MT5 紅 Sell／藍 Buy 報價對的"
                        "用戶區座標已對齊候選；仍須黃框人工核對（從未點擊）",
                    )
                    report.candidates[key] = candidate
                    report.reasons.pop(key, None)
                if not candidates:
                    seen = describe_order_dialog(screenshot)
                    for key in missed:
                        report.reasons[key] = f"{ORDER_KEYS_NOT_SEEN}（{seen}）"
                # A LOW-CONFIDENCE visual match is still a valid PREVIEW
                # candidate, not a scan failure. Keep the caution in each
                # candidate's evidence (and checkbox label), NOT in warnings:
                # the preview dialog intentionally blocks selection whenever
                # report.warnings is non-empty. Real capture/geometry errors
                # remain in warnings and continue to block saving.
        except Exception:
            report.warnings += (
                "畫面擷取不可用，保留手動校準，不會猜測任何按鈕位置。",
            )
    keys = {"order_submit_buy", "order_submit_sell"}
    if keys <= requested and not keys & set(report.candidates):
        # Without the two market keys it may be the 「掛單」 page of the same
        # window: its 交易量 / 止損 / 止盈 are in other places, and saving
        # them would type into the wrong boxes of a market order.
        for key in ("lot_input", "sl_input", "tp_input"):
            if report.candidates.pop(key, None) is not None:
                report.reasons[key] = report.how_to("order_submit_buy")
    if pending:
        report.warnings = ("畫面上的東西太多，沒有讀完，這次不能儲存。關掉用不到的圖表，再尋找一次",)
    if scan_related and platform in {"MT5", "BYBIT MT5", "原版MT5", "cTrader"}:
        related_keys = {
            "order_submit_buy", "order_submit_sell", "order_submit_button",
            "position_modify_confirm",
        }
        remaining = tuple((key,label) for key,label in targets if key in related_keys)
        if remaining:
            try:
                process_id = int(root.process_id)
                # Only current PID, already-open visible *dialog* windows.
                # Never inspect unrelated windows or activate broker controls.
                for sibling in Desktop(backend="uia").windows(process=process_id):
                    if sibling.handle == handle:
                        continue
                    if not ctypes.windll.user32.IsWindowVisible(sibling.handle):
                        continue
                    if ctypes.windll.user32.IsIconic(sibling.handle):
                        continue
                    title = str(sibling.window_text() or "")
                    if not re.search(r"(?:\border\b|modify|position|下單|交易|修改)", title, re.I):
                        continue
                    extra = inspect_all_targets(
                        int(sibling.handle), platform, remaining,
                        max_elements=600, timeout=5.0, scan_related=False,
                    )
                    report.scanned += extra.scanned
                    for key, candidate in extra.candidates.items():
                        if key in report.candidates:
                            report.candidates.pop(key, None)
                            report.reasons[key] = "多個可見視窗都出現符合條件的按鈕；拒絕自動挑選"
                        elif not report.reasons.get(key, "").startswith("多個可見視窗"):
                            report.candidates[key] = candidate
                            report.reasons.pop(key, None)
            except Exception:
                report.warnings += ("額外下單／修改視窗的唯讀檢查不可用；請開啟視窗後手動校準",)
    return report
