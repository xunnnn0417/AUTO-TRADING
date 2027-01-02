"""What comes after a limit of 帳號進度 was reached: the key drawn in the ruler
(進下一階段／出金／改金額／換新帳號) and 「管理 → 帳號規模」.

Only the sheet, this 方案's settings and the 場內 balance (read only) are
touched. No order, close or SL/TP action is available here.
"""
import copy
import time
from dataclasses import replace
from decimal import Decimal

from .progress_ruler import account_end_mark, decimal_value, money
from .sheet_preferences import SIZE_SETTING, read_trade_settings, size_text, size_value, write_stage_and_size

NEXT, PAY, CHANGE, NEW = "進下一階段", "出金", "改金額", "換新帳號"
# 今天初始餘額 of a new account that is not bound yet belongs to this 「account」.
NEW_ACCOUNT = "新帳號"
PAY_WAITS, RESET_WAITS = "等待出金", "等待帳號重設"
NOT_READ = "試算表還沒讀到今日盈虧，不能確認今天的虧損。\n請先按「重新讀取」，再按一次。"
GREY, WHITE, CENT = "#a79fb8", "#eeeaf6", Decimal("0.01")
ASK_FOR = 180.0          # seconds a question waits until nothing else runs
LOOK_AGAIN = 1.5         # seconds after a write that was not read back


# ---- what this 方案 knows ----------------------------------------------------
def _ui(app) -> dict:
    data = getattr(getattr(app, "store", None), "data", None)
    ui = data.setdefault("ui", {}) if isinstance(data, dict) else {}
    return ui if isinstance(ui, dict) else {}


def _save(app) -> None:
    app.save_config()


def _same(one, other) -> bool:
    return one is not None and other is not None and abs(Decimal(str(one)) - Decimal(str(other))) < CENT


def payout_in(ui, account: str):
    """The payout that was recorded and is not confirmed yet, or None. One of
    another account than the one 場內 is bound to now does not count."""
    paid = ui.get("payout") if isinstance(ui, dict) else None
    if not isinstance(paid, dict):
        return None
    amount, before = decimal_value(paid.get("amount")), decimal_value(paid.get("before"))
    owner = str(paid.get("account") or "")
    if amount is None or before is None or not 0 < amount < before or (owner and account and owner != account):
        return None
    return {"amount": amount, "before": before, "after": before - amount,
            "asked": decimal_value(paid.get("asked", ""))}


def payout(app):
    ui = _ui(app)
    return payout_in(ui, app._internal_account()) if ui.get("payout") else None


def reset_in(ui, account: str):
    """帳號沒換: the size the firm is going to put the account back to, and
    the balance it had when that was said. None = nothing to wait for."""
    waits = ui.get("account_reset") if isinstance(ui, dict) else None
    if not isinstance(waits, dict):
        return None
    size, before = decimal_value(waits.get("size")), decimal_value(waits.get("before"))
    owner = str(waits.get("account") or "")
    if size is None or before is None or (owner and account and owner != account):
        return None
    return {"size": size, "before": before}


def account_reset(app):
    ui = _ui(app)
    return reset_in(ui, app._internal_account()) if ui.get("account_reset") else None


def _was_reset(waits, value) -> bool:
    """Nearer to the size than to the balance of before: the firm did it
    (still at 56,000 is not "traded down from" a size of 100,000)."""
    return abs(value - waits["size"]) < 1 or abs(value - waits["size"]) < abs(value - waits["before"])


def left_alone(app, value, config=None) -> str:
    """Whether this balance belongs to a payout ("payout") or a reset
    ("reset") the 方案 waits for: it is no loss of today and no result of a
    trade, and not written before that is confirmed. Every way LAB writes a
    balance by itself asks here first. config: another 方案's."""
    ui = _ui(app) if config is None else config.get("ui")
    if not isinstance(ui, dict) or not (ui.get("payout") or ui.get("account_reset")):
        return ""
    account = app._internal_account() if config is None else app._internal_account(config)
    paid, waits = payout_in(ui, account), reset_in(ui, account)
    if paid is not None:
        return "payout" if value < paid["before"] else ""
    return "reset" if waits is not None and _was_reset(waits, value) else ""


def trade_is_over(app) -> None:
    """The last trade is counted: the balance a payout, a reset or a new
    account starts from has it in. LAB looks at a balance for 30 minutes
    after a close, and took what came next for that trade's result."""
    name = app.profiles.active_name
    app.__dict__.get("_close_balance_watches", {}).pop(name, None)
    for card in (app._close_followup_card(), app._closed_result_card()):
        if card is not None:
            card.update(balance_recovery_pending=False, balance_may_move=False, expected_recovery_balance=None)


def follow_size(app) -> None:
    """The settings of the sheet were read: a size changed while the firm
    still has to reset the account is what it will be reset to."""
    size = size_value(getattr(getattr(app, "_trade_settings", None), "size", ""))
    if size is None or not _ui(app).get("account_reset"):
        return
    waits = account_reset(app)
    if waits is not None and waits["size"] != size:
        _ui(app)["account_reset"]["size"] = str(size)
        _save(app)


def waiting(app) -> str:
    """What this 方案 waits for before the next entry ("" = nothing)."""
    return PAY_WAITS if payout(app) is not None else RESET_WAITS if account_reset(app) is not None else ""


def _limits(app) -> dict:
    return (getattr(app, "ruler_sheet_values", None) or {}).get("運算區", {})


def _size(app):
    return size_value(_limits(app).get("B2")) or size_value(getattr(getattr(app, "_trade_settings", None), "size", ""))


def _stage(app) -> str:
    return str(getattr(getattr(app, "_trade_settings", None), "stage", "") or app.stage_selector.currentText()).strip()


def funded(app) -> bool:
    return _stage(app).startswith("真金")


def _bound_platform(app) -> str:
    """場內 on this computer, or "" (其他裝置／無)."""
    platform = app.internal_platform.currentText()
    return platform if platform in ("cTrader", "MT5") else ""


def _holding(app) -> bool:
    return (getattr(app, "position_status_value", None) or {}).get("held") is True


def _kept_loss(app, before):
    """Today's loss stays today's loss, also after a payout (每日最大虧損
    counts on); a profit does not. before = the balance without the payout.
    None = not known now (the sheet was not read)."""
    start = app._day_start_record()
    if start is not None and not app._manual_cash_today() and not app._day_start_of_other():
        return min(Decimal("0.00"), (Decimal(str(before)) - start[0]).quantize(CENT))
    if not app._manual_cash_today() and not app._day_marked("pnl_changed_day"):
        return Decimal("0.00")
    known = app._cash_reference_values()[1]
    return None if known is None else min(Decimal("0.00"), Decimal(str(known)).quantize(CENT))


# ---- the ruler ----------------------------------------------------------------
def ruler_state(app, calculate, source, *, balance, daily_pnl, drafts: bool):
    """calculate_ruler_from_sheet, and the limit that was reached."""
    kind = app._daily_end_kind(app._balance_range_warning_detail())
    paid, reset = payout(app), account_reset(app)
    app._ruler_end_waits = False
    if not kind and paid is None and reset is None:
        app._ruler_end_shown = None
        return calculate(source, balance=balance, daily_pnl=daily_pnl)
    key = (app._trade_settings_context()[:4], app._trading_day_now(), kind)
    manager = getattr(app, "_sheet_balance_sync_manager", None)
    if (paid is None and reset is None and manager is not None and getattr(app, "_ruler_end_shown", None) != key
            and (manager.busy or manager.will_check(app._trade_settings_context()))):
        # 今日盈虧 in the sheet may still be yesterday's: 場內餘額 is read first.
        app._ruler_end_waits = True
        state, _reason = calculate(source, balance=balance, daily_pnl=daily_pnl)
        return state, "" if state is not None else "正在核對場內餘額與今日盈虧"
    state, reason = calculate(source, balance=balance, daily_pnl=daily_pnl, over=True)
    if state is None or drafts:
        return state, reason
    if kind in ("profit", "loss"):          # (read before 運算區 was)
        mark = account_end_mark(kind, balance, _limits(app).get("F7"), _limits(app).get("B9"))
        kind = {"profit": "goal", "loss": "blown"}[kind] if mark else kind
    app._ruler_end_shown = key
    from .gui import is_test_profile
    real = funded(app)
    if paid is not None:
        end = ("waiting", f"扣款後從 {money(paid['after'])} 開始", CHANGE)
    elif reset is not None:
        end = ("reset", f"重設後從 {money(reset['size'])} 開始", "")
    elif kind == "goal":
        end = ("account_goal", "可以出金了" if real else "這個階段完成了", PAY if real else NEXT)
    elif kind == "blown":
        end = ("max_loss", "這個帳號結束了", NEW)
    else:
        end = ("today_goal" if kind == "profit" else "daily_loss", "下個交易日再繼續", "")
    if is_test_profile(app.profiles.active_name) and end[2] != CHANGE:
        end = (*end[:2], "")                # (its sheet is another 方案's)
    return replace(state, end=end[0], sub=end[1], key=end[2]), ""


# ---- the windows --------------------------------------------------------------
class Form:
    """One question with rows, on the computer and the phone. The phone draws
    the same rows itself from phone()."""

    def __init__(self, app, title, text, note, no, yes, *, icon=None, other=None):
        from PySide6.QtWidgets import QGridLayout, QLabel
        from . import gui
        self.app, self.gui, self.rows, self.checks = app, gui, [], []
        Box = gui.ThemedMessageBox
        self.box = box = Box(app)
        box.setWindowTitle(title)
        box.setIcon(icon or Box.Question)
        box.setText(text)
        box.setMinimumWidth(440)
        box.setProperty("phoneDialog", True)
        box.setProperty("noticeText", text)     # (the rows are sent on their own)
        box.phone_form, box.apply_phone = self.phone, self.apply_phone
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(9)
        self.grid.setContentsMargins(42, 2, 0, 2)
        self.grid.setColumnStretch(2, 1)
        box._auxiliary_layout.addLayout(self.grid)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet(f"color:{GREY};background:transparent;")
        self.note.setContentsMargins(42, 2, 0, 0)
        box._auxiliary_layout.addWidget(self.note)
        self.phone_note = ""
        self.set_note(note)
        self.other = box.addButton(other, Box.ActionRole) if other else None
        self.no = box.addButton(no, Box.RejectRole)
        self.yes = box.addButton(yes, Box.AcceptRole)
        box.setDefaultButton(self.yes)

    def set_note(self, text: str, phone: str = "") -> None:
        self.note.setText(text)
        self.note.setVisible(bool(text))
        self.phone_note = phone or text
        self.refit()

    def refit(self) -> None:
        from PySide6.QtCore import QTimer
        if self.box.isVisible():
            QTimer.singleShot(0, self.box, self.box._fit_height)

    def _add(self, label: str, *cells, phone=None):
        from PySide6.QtWidgets import QHBoxLayout, QLabel
        name = QLabel(label)
        name.setStyleSheet(f"color:{GREY};background:transparent;")
        row = self.grid.rowCount()
        self.grid.addWidget(name, row, 0)
        line = QHBoxLayout()
        line.setSpacing(9)
        for cell in cells:
            line.addWidget(cell)
        line.addStretch(1)
        self.grid.addLayout(line, row, 1, 1, 2)
        if phone is not None:
            self.rows.append({"label": label, **phone})
        return name

    def _text(self, text: str, color=WHITE, bold=True):
        from PySide6.QtWidgets import QLabel
        label = QLabel(text)
        label.setStyleSheet(f"color:{color};font-weight:{600 if bold else 400};background:transparent;")
        return label

    def number(self, label: str, value: str, side: str = ""):
        """A number in the same column as the amount box (centred like it)."""
        from PySide6.QtCore import Qt
        shown, beside = self._text(value), self._text(side, GREY, False)
        shown.setFixedWidth(118)
        shown.setAlignment(Qt.AlignCenter)
        shown.setContentsMargins(0, 0, 2, 0)
        self._add(label, shown, beside, phone=dict(kind="text", value=lambda: shown.text(), side=lambda: beside.text()))
        return shown, beside

    def change(self, label: str, old: str, new: str) -> None:
        self._add(label, self._text(old, GREY, False), self._text("→", GREY, False), self._text(new),
                  phone=dict(kind="text", value=f"{old} → {new}"))

    def text(self, label: str, value: str, side: str = "", *, phone_only=False) -> None:
        if phone_only:
            self.rows.append(dict(label=label, kind="text", value=value, side=side))
        else:
            self._add(label, self._text(value), *([self._text(side, GREY, False)] if side else []),
                      phone=dict(kind="text", value=value, side=side))

    def select(self, key: str, label: str, options, current: str, *, old: str = "", phone=True):
        combo = self.gui.ChevronCombo()
        combo.addItems(list(options))
        combo.setCurrentIndex(max(0, combo.findText(current)))
        combo.setFixedSize(132, 30)
        combo.setProperty("centerCurrentText", True)
        before = [self._text(old, GREY, False), self._text("→", GREY, False)] if old else []
        self._add(label, *before, combo, phone=dict(
            kind="select", key=key, options=list(options), value=combo.currentText,
            set=lambda text: combo.setCurrentIndex(combo.findText(text))) if phone else None)
        return combo

    def choice(self, key: str, label: str, options):
        """Radio buttons; a drop-down on the phone."""
        from PySide6.QtWidgets import QRadioButton
        buttons = [QRadioButton(text) for text in options]
        buttons[0].setChecked(True)
        self._add(label, *buttons, phone=dict(
            kind="select", key=key, options=list(options),
            value=lambda: next(b.text() for b in buttons if b.isChecked()),
            set=lambda text: next(b for b in buttons if b.text() == text).setChecked(True)))
        return buttons

    def phone(self) -> dict:
        rows = []
        for row in self.rows:
            rows.append({key: value() if callable(value) else value for key, value in row.items() if key != "set"})
        return {"rows": rows, "note": self.phone_note}

    def apply_phone(self, fields: dict) -> None:
        """What was chosen on the phone, put into this window; raises when it
        does not fit (nothing is pressed then)."""
        known = {row["key"]: row for row in self.rows if row.get("key")}
        if set(fields) - set(known) or any(not isinstance(v, str) or len(v) > 40 for v in fields.values()):
            raise ValueError("畫面已改變，請查看最新提示。")
        for key, text in fields.items():
            if "options" in known[key] and text not in known[key]["options"]:
                raise ValueError("選項已改變，請重新選擇。")
        before = {key: known[key]["value"]() for key in fields}
        for key, text in fields.items():
            known[key]["set"](text)
        if not self.yes.isEnabled():
            why = self.why_not() or "內容還不完整，請再看一次。"
            for key, text in before.items():
                known[key]["set"](text)
            raise ValueError(why)

    def why_not(self) -> str:
        return ""

    def run(self) -> str:
        """"yes" / "other" / "" (取消, closed)."""
        box = self.box
        try:
            box.exec()
            pressed = box.clickedButton()
            return "yes" if pressed is self.yes else "other" if pressed is not None and pressed is self.other else ""
        finally:
            box.close()
            box.deleteLater()


def _tell(app, title: str, text: str) -> None:
    from .gui import QMessageBox
    app._step_said = text.replace("\n", "")
    QMessageBox.information(app, title, text)


def _say(app, text: str, duration: int = 5000) -> None:
    """快訊, here and on the phone."""
    app._step_said = text.replace("\n", "")
    app.log(app._step_said)
    app._flash_with_phone(text, duration)


def _ready(app, title: str, *, no_position=True) -> bool:
    if app._active_tasks or app._cash_busy():
        _tell(app, "操作進行中", "請等目前的讀取或操作完成後，再按一次。")
        return False
    if no_position and _holding(app):
        _tell(app, title, "這個方案還有持倉，平倉後再按。")
        return False
    return True


def pressed(app, origin: str = "main") -> None:
    """The key in the ruler, on the main screen, the side panel or the phone."""
    key = getattr(getattr(app.account_ruler, "state", None), "key", "")
    action = {NEXT: next_stage, NEW: new_account, PAY: pay_out, CHANGE: pay_out}.get(key)
    if action is not None and _ready(app, key):
        action(app, origin)


# ---- 管理 → 帳號規模 -----------------------------------------------------------
def choose_size(app) -> None:
    settings = getattr(app, "_trade_settings", None)
    if settings is None:
        _tell(app, "帳號規模", "試算表還沒讀好，請先按「重新讀取」。")
        return
    if not settings.size_options:
        _tell(app, "帳號規模", "這份試算表的「場內倉位」沒有下拉選項，請直接到試算表修改。")
        return
    if payout(app) is not None:
        _tell(app, "帳號規模", "已記下一筆出金，規模先不能改。\n請等出金完成，或按「改金額」選「不出金了」，再來改。")
        return
    if not _ready(app, "帳號規模"):
        return
    context = app._trade_settings_context()
    form = Form(app, "帳號規模", "選好後會寫進試算表，再讀回確認。",
                "手數、每日虧損、最大虧損和目標會跟著重算。\n有持倉時不能改。", "取消", "更新",
                icon=_icon("Information"))
    size = form.select("size", "帳號規模", settings.size_options, settings.size)
    if form.run() != "yes" or size.currentText() == settings.size:
        return
    chosen = size.currentText()
    if context != app._trade_settings_context() or app._trade_settings != settings:
        _tell(app, "帳號規模", "試算表剛剛更新過，這次沒有改；請再選一次。")
        return
    if _ready(app, "帳號規模"):
        app._confirm_trade_setting(SIZE_SETTING, chosen)


def _icon(name: str):
    from .gui import ThemedMessageBox
    return getattr(ThemedMessageBox, name)


# ---- 進下一階段／換新帳號 -------------------------------------------------------
OTHER_ACCOUNT, SAME_ACCOUNT = "換成新帳號", "帳號沒換"
THIS_SHEET, OTHER_SHEET = "沿用目前這份", "換一份"


def _stage_and_size(app, form, stage: str, *, old: str = ""):
    settings = app._trade_settings
    stages = form.select("stage", "階段", settings.stage_options, stage, old=old)
    if settings.size_options:
        return stages, form.select("size", "帳號規模", settings.size_options, settings.size)
    size = _size(app)
    form.text("帳號規模", size_text(size) if size is not None else "—", "要改請到試算表")
    return stages, None


def _settings_known(app, title: str) -> bool:
    if getattr(app, "_trade_settings", None) is not None and _size(app) is not None:
        return True
    _tell(app, title, "階段和帳號規模還沒讀到，請先按「重新讀取」。")
    return False


def next_stage(app, origin: str) -> None:
    if not _settings_known(app, NEXT):
        return
    settings, here = app._trade_settings, _bound_platform(app)
    options, stage = list(settings.stage_options), settings.stage
    after = options.index(stage) + 1 if stage in options else 0
    tried = getattr(app, "_stage_tried", None)
    again = tried is not None and tried[:2] == (app.profiles.active_name, stage) and time.monotonic() < tried[2]
    if again:       # written last time and not read back: never one stage further
        after -= 1
    form = Form(app, NEXT, "上次寫進試算表後沒有讀回確認，請再確認一次。" if again
                else f"{stage}完成了，接著設定下一階段。", "", "先不要", "開始")
    stages, sizes = _stage_and_size(app, form, options[min(after, len(options) - 1)],
                                    old="" if again else stage)
    accounts = form.choice("account", "場內帳號", (OTHER_ACCOUNT, SAME_ACCOUNT)) if here else None

    def explain():
        if accounts is not None and accounts[1].isChecked():
            form.set_note("按「開始」：寫進試算表。考試商把餘額重設成帳號規模後，\n讀到餘額就從 0 開始算今日盈虧。",
                          "按「開始」會寫進試算表。考試商把餘額重設後，讀到就從 0 開始算今日盈虧。")
        else:
            form.set_note(*_new_account_notes("開始", here))
    if accounts is not None:
        accounts[1].toggled.connect(lambda _on: explain())
    explain()
    if form.run() == "yes":
        _start_account(app, origin, NEXT, stages.currentText(), sizes.currentText() if sizes else "",
                       same_account=accounts is not None and accounts[1].isChecked(), seen=settings)


def _new_account_notes(key: str, here: str):
    if not here:
        text = f"按「{key}」：寫進試算表，場內餘額從帳號規模開始。\n今日盈虧從 0 開始。"
        return text, text
    return (f"按「{key}」：寫進試算表，再帶你綁定新帳號、讀餘額。\n今日盈虧從 0 開始。",
            f"按「{key}」會寫進試算表。\n電腦綁定好之前，不能進場。")


def new_account(app, origin: str) -> None:
    from PySide6.QtWidgets import QLineEdit
    if not _settings_known(app, NEW):
        return
    settings, here = app._trade_settings, _bound_platform(app)
    balance, floor = app._cash_reference_values()[0], decimal_value(_limits(app).get("F7"))
    line = ""
    if balance is not None and floor is not None:
        line = f"\n場內餘額 {money(Decimal(str(balance)))}，{'低於' if balance < floor else '已到'}最大虧損 {money(floor)}。"
    form = Form(app, NEW, "這個帳號確定結束了嗎？" + line, "", "還沒結束", "開始換")
    form.set_note(*_new_account_notes("開始換", here))
    stages, sizes = _stage_and_size(app, form, settings.stage_options[0])
    sheets = form.select("sheet", "試算表", (THIS_SHEET, OTHER_SHEET), THIS_SHEET, phone=False)
    link = QLineEdit()
    link.setPlaceholderText("貼上新試算表的網址")
    link.setMinimumWidth(292)
    label = form._add("新的網址", link)
    wrong = form._text("", "#ffb8bc", False)
    wrong.setWordWrap(True)
    wrong.setFixedWidth(292)
    wrong_label = form._add("", wrong)
    if here:
        form.text("綁定新帳號", "要在電腦完成", phone_only=True)

    def check():
        other = sheets.currentText() == OTHER_SHEET
        problem = _link_problem(app, link.text()) if other else ""
        label.setVisible(other)
        link.setVisible(other)
        for part in (wrong, wrong_label):
            part.setVisible(bool(problem and link.text().strip()))
        wrong.setText(problem)
        form.yes.setEnabled(not problem)
        form.refit()
    form.why_not = lambda: "新的試算表網址要在電腦貼上。"
    sheets.currentTextChanged.connect(lambda _text: check())
    link.textChanged.connect(lambda _text: check())
    check()
    if form.run() != "yes":
        return
    url = link.text().strip() if sheets.currentText() == OTHER_SHEET else ""
    if url and not _own_tab(app, url):
        return
    _start_account(app, origin, NEW, stages.currentText(), sizes.currentText() if sizes else "", url=url, seen=settings)


def _link_problem(app, text: str) -> str:
    """Why this link cannot be used ("" = it can). The same rules as 試算表設定."""
    import re
    from .sheets import sheet_place
    text = text.strip()
    if not text:
        return "請貼上新試算表的網址。"
    if "/spreadsheets/d/e/" in text or "/pubhtml" in text:
        return "這是「發布到網路」的網址，LAB 讀不到；請從瀏覽器網址列複製。"
    if not re.search(r"docs\.google\.com/spreadsheets/d/[\w-]+", text):
        return "這不是 Google 試算表的網址。"
    if sheet_place(text) is None:
        return "網址少了分頁（結尾要有 gid=數字）；請打開計算分頁後，從網址列複製。"
    if sheet_place(text) == sheet_place(str(app.store.data["sheet"].get("spreadsheet_url", ""))):
        return "這就是目前這份試算表，不用換的話請選「沿用目前這份」。"
    return ""


def _own_tab(app, url: str) -> bool:
    from types import SimpleNamespace
    from .gui import QMessageBox, SettingsDialog
    shared = SettingsDialog._profiles_with_this_sheet(SimpleNamespace(app=app), url)
    return not shared or QMessageBox.question(
        app, "試算表網址",
        f"方案「{'」「'.join(shared)}」已經在用這份試算表的同一個分頁。\n"
        "兩個方案會讀寫同一組數值，場內餘額和每日盈虧會互相覆蓋；不同帳號請各用自己的分頁。\n仍要用這個網址嗎？",
        QMessageBox.Yes | QMessageBox.No, QMessageBox.No, yes_text="仍要使用", no_text="取消") == QMessageBox.Yes


def _start_account(app, origin, title, stage, size, *, url="", same_account=False, seen=None) -> None:
    """階段, 帳號規模 and (a new account) 場內餘額／今日盈虧 in one write, read
    back; only then is anything of this 方案 changed (see _account_started)."""
    from .sheets import plain_sheet_error, spreadsheet_gid_from_url
    if not _ready(app, title):
        return
    if app._trade_settings != seen:
        _tell(app, title, "試算表剛剛更新過，這次沒有寫入；請再按一次。")
        return
    before = app._cash_reference_values()[0]
    if same_account and before is None:
        _tell(app, title, "場內餘額還沒讀到，請先按「重新讀取」。")
        return
    name, sheet = app.profiles.active_name, copy.deepcopy(app.store.data["sheet"])
    if url:
        sheet.update(spreadsheet_url=url, gid=spreadsheet_gid_from_url(url), mode="service_account")
    value = size_value(size) if size else _size(app)
    context = app._trade_settings_context()
    job = {"job": "account", "title": title, "profile": name, "origin": origin, "stage": stage, "size": str(value),
           "url": url, "same_account": same_account, "before": str(before), "context": context}
    app._trade_settings_busy = True
    app._sheet_balance_sync().drop_held()
    app._refresh_trade_settings_enabled()
    app._set_parameter_write_busy(True)
    app.internal_platform.setEnabled(False)
    app.external_platform.setEnabled(False)

    def write(result):
        value = size_value(job["size"])
        if url and not size:
            # (its size cannot be chosen here: the new sheet's own counts)
            value = size_value(read_trade_settings(app.reader, sheet).size)
            if value is None:
                raise ValueError("新試算表的「場內倉位」讀不到帳號規模")
            result["size"] = str(value)
        if same_account:
            write_stage_and_size(app.reader, sheet, stage, size)
            return
        with app._cash_writing(name):
            row, balance, pnl = app._profile_sheet_cash(sheet)
            cells = app.reader.resolve_field_targets(sheet, ["internal_balance", "daily_pnl"], source_row=row)
            values = {"internal_balance": format(value, "f"), "daily_pnl": "0"}
            write_stage_and_size(app.reader, sheet, stage, size,
                                 {cells[field]: text for field, text in values.items()})
            # (the same two again: read back, and kept as written by LAB)
            app._write_cash(name, sheet, row, values, value=value, pnl=Decimal("0"), closed=False,
                            before=(balance, pnl), read_at=time.monotonic())

    def task():
        result = dict(job)
        try:
            try:
                write(result)
            except Exception:
                # Sent, and only the reading back failed (503)? Then it is
                # finished here: told to press again, it went on to the
                # stage after this one.
                time.sleep(LOOK_AGAIN)
                there = read_trade_settings(app.reader, sheet)
                if there.stage != stage or (size and size_value(there.size) != size_value(size)):
                    raise
                write(result)
        except Exception as exc:
            result["error"] = plain_sheet_error(exc)
        finally:
            app.signals.trade_settings_finished.emit()
        app.signals.account_step.emit(result)
    app._start("更新帳號設定", task, hide_during=False, pause_live=False)


def _account_started(app, result: dict) -> None:
    title = result["title"]
    app._stage_tried = ((result["profile"], result["stage"], time.monotonic() + 1800) if result.get("error") else None)
    if result.get("error"):
        _tell(app, title, f"試算表沒有更新完成：{result['error'].rstrip('。')}。\n"
                          "帳號綁定沒有改。請按「重新讀取」看目前的數值，再按一次。")
        return
    if result["context"] != app._trade_settings_context():
        _tell(app, title, f"試算表已更新，但方案「{result['profile']}」的設定剛剛改過；請切回去確認場內綁定。")
        return
    ui, value = _ui(app), Decimal(result["size"])
    here = _bound_platform(app)
    if result["same_account"]:
        ui["account_reset"] = {"size": result["size"], "before": result["before"], "account": app._internal_account()}
        ui.pop("payout", None)
        trade_is_over(app)
        _save(app)
        _say(app, f"已改成「{result['stage']}」。等考試商把餘額重設成 {money(value)}，讀到後會重新開始算。")
        app._sheet_balance_sync().request("main")
        return
    ui.pop("payout", None)
    ui.pop("account_reset", None)
    trade_is_over(app)
    if result["url"]:
        from .config import set_ctrader_mode_for_profile
        from .sheets import spreadsheet_gid_from_url
        app.store.data["sheet"].update(spreadsheet_url=result["url"], gid=spreadsheet_gid_from_url(result["url"]),
                                       mode="service_account")
        set_ctrader_mode_for_profile(app.store.data, result["profile"], "native")
    if here:
        # The account of before must never get the next order: 場內 is bound
        # again. What was calibrated stays.
        saved = app.store.data.setdefault("platforms", {}).setdefault(here, {})
        numbers = saved.get("account_number")
        if isinstance(numbers, dict) and str(numbers.get("internal", "") or "").strip():
            ui["new_number_wanted"] = True      # (see number_wanted)
        for field, empty in (("window_title", ""), ("window_bound", False), ("account_number", "")):
            if not isinstance(saved.get(field), dict):
                saved[field] = {}
            saved[field]["internal"] = empty
    app._end_manual_cash()
    app._record_day_start(result["profile"], value)
    if here:
        ui["day_start_balance"]["account"] = NEW_ACCOUNT
    app.save_config()
    app.automation.config = app.store.data
    app._note_cash_moved(result["profile"])
    app._refresh_calibration_badges()
    for key in ("internal_balance", "daily_pnl"):
        app.parameter_inputs[key].clear()
    if result["url"]:
        app._sheet_source_changed()
        app._refresh_close_notes([result["profile"]])
    else:
        app.read_sheet()
    if not here:
        _say(app, f"已換成新帳號：{result['stage']}，場內餘額 {money(value)}，今日盈虧 0.00。")
        return
    _say(app, f"已換成「{result['stage']}」，場內餘額 {money(value)}。"
              + ("接著綁定新的場內帳號。" if result["origin"] != "phone" else "接著到電腦綁定新的場內帳號，綁好才能進場。"), 6000)
    if result["origin"] != "phone":
        app.bind_role_window("internal")


def bound(app, role: str) -> None:
    """場內 was bound (again): a new account reads its balance at once."""
    if role == "internal" and never_read(app):
        app._sheet_balance_sync().request("main")


def number_wanted(app, role: str) -> bool:
    """場內 had a number LAB compared before every order. The new account is
    only bound with its number too: bound while cTrader was logged out, an
    order went to whichever account was logged in later - the old one."""
    return role == "internal" and _ui(app).get("new_number_wanted") is True


def never_read(app) -> bool:
    """換新帳號 was done, and no balance of the new account was read yet."""
    record = _ui(app).get("day_start_balance")
    return isinstance(record, dict) and record.get("account") == NEW_ACCOUNT


def start_is_size(app) -> bool:
    """今天初始餘額 is the 帳號規模 LAB put there for an account that was not
    bound yet, not another account's."""
    return never_read(app) and _ui(app)["day_start_balance"].get("day") == app._trading_day_now()


# ---- 出金 --------------------------------------------------------------------
def pay_out(app, origin: str) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QLineEdit, QPushButton
    paid, size = payout(app), _size(app)
    balance = paid["before"] if paid else app._cash_reference_values()[0]
    if paid and size is not None and size >= balance:
        size = paid["after"]            # (the sheet's size was changed since: 「不出金了」 must stay in reach)
    if balance is None or size is None or Decimal(str(balance)) <= size:
        _tell(app, PAY, "目前沒有可以出金的獲利，請先按「重新讀取」確認場內餘額。")
        return
    balance = Decimal(str(balance)).quantize(CENT)
    profit = balance - size
    account = app._internal_account()
    form = Form(app, PAY, "這次出金多少？", "這裡只記錄，出金要到考試商網站申請。\n按了先鎖住不能進場，下次下單時會問你。",
                "取消", "記下這筆", other="不出金了" if paid else None)
    form.number("場內餘額", money(balance))
    amount = QLineEdit(money(paid["amount"] if paid else profit))
    amount.setFixedSize(118, 30)
    amount.setAlignment(Qt.AlignCenter)
    amount.setStyleSheet("font-weight:600;")
    font = amount.font()
    font.setWeight(QFont.DemiBold)
    amount.setFont(font)
    everything = QPushButton("全部獲利")
    everything.setFixedHeight(30)
    everything.setAutoDefault(False)
    everything.setProperty("phoneHidden", True)     # (drawn in its row there)
    everything.clicked.connect(lambda: amount.setText(money(profit)))
    form._add("出金金額", amount, everything, phone=dict(
        kind="input", key="amount", value=amount.text, all=money(profit), all_text="全部獲利", set=amount.setText))
    left, beside = form.number("出金後餘額", "")
    form.rows[-1].update(calc=dict(balance=str(balance), size=str(size)))

    def typed():
        value = decimal_value(amount.text())
        return value if value is not None and 0 < value <= profit and value == value.quantize(CENT) else None

    def show():
        value = typed()
        form.yes.setEnabled(value is not None)
        after = None if value is None else balance - value
        left.setText("—" if after is None else money(after))
        beside.setText(f"最多 {money(profit)}" if after is None else "＝ 帳號規模" if after == size
                       else f"還留 {money(after - size)} 獲利")
    form.why_not = lambda: f"出金金額要大於 0，最多 {money(profit)}。"
    amount.textChanged.connect(lambda _text: show())
    show()
    answer = form.run()
    if not answer or account != app._internal_account():
        return
    ui = _ui(app)
    if answer == "other":
        ui.pop("payout", None)
        _save(app)
        _say(app, "已取消這筆出金，恢復原本的狀態。")
        app._refresh_ruler()
        return
    value = typed()
    ui["payout"] = {"amount": str(value), "before": str(balance), "account": account,
                    "at": time.strftime("%m/%d %H:%M")}
    trade_is_over(app)
    _save(app)
    app._refresh_ruler()
    if account and _bound_platform(app):
        # Pressed after the money had left already: nothing to wait for.
        _read_balance(app, "recorded")
    else:
        _say_recorded(app)


def _say_recorded(app) -> None:
    paid = payout(app)
    if paid is not None:
        _say(app, f"已記下出金 {money(paid['amount'])}，先鎖住不能進場。\n扣款後從 {money(paid['after'])} 重新開始。")


def _read_balance(app, job: str) -> None:
    """Reads the 場內 balance (read only) and goes on with it."""
    from .gui import plain_task_error
    name, platform, account = app.profiles.active_name, _bound_platform(app), app._internal_account()

    def task():
        result = {"job": job, "profile": name, "account": account}
        try:
            result["value"] = str(Decimal(str(app._read_internal_balance_value(platform))).quantize(CENT))
        except Exception as exc:
            result["error"] = plain_task_error(str(exc))
        app.signals.account_step.emit(result)
    app._start("確認帳號重設" if job == "reset" else "確認出金", task, hide_during=False, pause_live=False)


def ask_done(app, read=None) -> None:
    """「出金完成了嗎？」 read: the lower balance that was just read."""
    paid = payout(app)
    if paid is None or getattr(app, "_payout_asking", False):
        return
    loss = _kept_loss(app, paid["before"])
    if loss is None:
        _tell(app, PAY_WAITS, NOT_READ)
        return
    form = Form(app, "出金完成了嗎？", f"上次記了一筆出金 {money(paid['amount'])}，完成了嗎？",
                "按「完成了」只更新數字，不會進場；看過再按一次「填入兩邊」。", "還沒", "完成了")
    form.change("場內餘額", money(paid["before"]), money(paid["after"]))
    form.text("今日盈虧", f"{loss:,.2f}", "今天的虧損照算" if loss else "重新開始")
    app._payout_asking = True
    try:
        answer = form.run()
    finally:
        app._payout_asking = False
    if payout(app) != paid:
        return                      # (answered somewhere else, or another 方案)
    if answer != "yes":
        app._step_said = "還在等待出金，沒有進場。"
        app.log(app._step_said)
        if read is not None:        # this balance is not asked about again
            _ui(app)["payout"]["asked"] = str(read)
            _save(app)
        return
    if app._internal_account() and _bound_platform(app):
        _read_balance(app, "done")
    else:
        restart(app, paid["after"])     # (其他裝置: LAB cannot look)


def _balance_known(app, result: dict) -> None:
    """The 場內 balance after 「完成了」, or right after it was recorded."""
    from .gui import QMessageBox
    if result["profile"] != app.profiles.active_name or result["account"] != app._internal_account():
        return
    if result["job"] == "reset":
        _reset_known(app, result)
        return
    paid = payout(app)
    if paid is None:
        return
    asked = result["job"] == "done"
    if result.get("error"):
        app.log(f"出金：讀取場內餘額失敗：{result['error']}")
        if asked:
            _tell(app, PAY, f"讀不到場內餘額：{result['error'].rstrip('。')}。\n出金還沒確認，先繼續鎖住不能進場。")
        else:
            _say_recorded(app)
        return
    value = Decimal(result["value"])
    if _same(value, paid["after"]):
        restart(app, value)
    elif not asked:
        _say_recorded(app)          # (not taken off yet: asked at the next 填入兩邊)
    elif value > paid["before"] - CENT:
        _tell(app, PAY, f"平台的場內餘額還是 {money(value)}，出金還沒扣款。\n先繼續鎖住，扣款後再按一次。")
    elif QMessageBox.question(
            app, PAY, f"平台的場內餘額是 {money(value)}，跟記下的 {money(paid['after'])} 不一樣。\n"
            f"要以 {money(value)} 重新開始嗎？", QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            yes_text=f"以 {money(value)} 開始", no_text="還沒") == QMessageBox.Yes:
        if payout(app) == paid:
            restart(app, value)
    else:
        app._step_said = "還在等待出金，沒有進場。"


def _reset_known(app, result: dict) -> None:
    """「填入」 while the firm still has to reset the account: what the
    platform shows now decides."""
    from .gui import QMessageBox
    waits = account_reset(app)
    if waits is None:
        return
    if result.get("error"):
        app.log(f"等待帳號重設：讀取場內餘額失敗：{result['error']}")
        _tell(app, RESET_WAITS, f"讀不到場內餘額：{result['error'].rstrip('。')}。\n"
                                "還不知道帳號重設了沒，先繼續鎖住不能進場。")
        return
    value = Decimal(result["value"])
    if _was_reset(waits, value):
        _reset_read(app, value)
    elif QMessageBox.question(
            app, RESET_WAITS, f"平台的場內餘額還是 {money(value)}，考試商還沒重設成 {money(waits['size'])}。\n"
            "重設前先不進場。如果這個帳號不會重設，可以照目前的餘額繼續。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            yes_text="照目前餘額繼續", no_text="繼續等") == QMessageBox.Yes:
        if account_reset(app) == waits:
            _ui(app).pop("account_reset", None)
            _save(app)
            app._refresh_ruler()
            _say(app, "不再等帳號重設，照目前的餘額繼續。看過再按一次「填入兩邊」。", 6000)
    else:
        app._step_said = "還在等待帳號重設，沒有進場。"


def _reset_read(app, value) -> None:
    """The balance says the firm reset the account. Exactly the size: on it
    goes. Another one: there was a trade (or a fee) since - asked first."""
    from .gui import QMessageBox
    waits = account_reset(app)
    if waits is None or getattr(app, "_payout_asking", False):
        return
    size = waits["size"].quantize(CENT)
    if abs(value - size) < 1:
        restart(app, value, start=value)    # (the next stage counts anew)
        return
    app._payout_asking = True
    try:
        yes = QMessageBox.question(
            app, "帳號重設了嗎？", f"場內餘額從 {money(waits['before'])} 變成 {money(value)}，跟帳號規模 {money(size)} 不一樣。\n"
            f"已經重設的話，今天從 {money(size)} 開始算，今日盈虧是 {value - size:+,.2f}。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No, yes_text="已經重設", no_text="還沒") == QMessageBox.Yes
    finally:
        app._payout_asking = False
    if account_reset(app) != waits:
        return                          # (another 方案, or settled meanwhile)
    if yes:
        restart(app, value, start=size)
        return
    # A change of the account as it is: written the usual way, still waiting.
    app._step_said = "還在等待帳號重設，沒有進場。"
    _ui(app)["account_reset"]["before"] = str(value)
    _save(app)
    app._sheet_balance_sync().request("main")


def restart(app, value, start=None) -> None:
    """The account goes on from value, 今日盈虧 0 (a loss of today stays
    after a payout). start: what today began with, where that is known."""
    paid, waits = payout(app), account_reset(app)
    if paid is None and waits is None:
        return
    name, value = app.profiles.active_name, Decimal(str(value)).quantize(CENT)
    pnl = value - start if start is not None else _kept_loss(app, (paid or waits)["before"])
    if pnl is None:
        _tell(app, waiting(app), NOT_READ)
        return
    ui = _ui(app)
    ui.pop("payout", None)
    ui.pop("account_reset", None)
    trade_is_over(app)
    app._end_manual_cash()
    app._record_day_start(name, value - pnl)        # (saves the two above with it)
    app._settled(name)
    app._note_cash_moved(name)
    manager = getattr(app, "_sheet_balance_sync_manager", None)
    if manager is not None and manager.busy:
        manager.finish()
    for key in ("internal_balance", "daily_pnl"):
        app.parameter_inputs[key].clear()
    app._refresh_ruler()
    _say(app, f"從 {money(value)} 重新開始，今日盈虧 {pnl:,.2f}。看過再按一次「填入兩邊」。", 6000)
    app._update_cash_by_itself({"internal_balance": value, "daily_pnl": pnl})


def blocks_entry(app) -> bool:
    """「填入」 was pressed (any screen, two sides or one): with a payout
    recorded it only asks, and while the firm has to reset the account it
    only looks (the lots would come from the old balance). Nothing is filled
    in or sent this time."""
    waits = waiting(app)
    if not waits:
        return False
    app._step_said = f"還在{waits}，沒有進場。"
    if _ready(app, waits, no_position=False):
        if waits == PAY_WAITS:
            ask_done(app)
        elif _bound_platform(app):
            _read_balance(app, "reset")
        else:
            _ask_reset_done(app)
    app._side_fill_active = False       # (nothing of an entry goes on)
    return True


def refuses_entry(app, name: str) -> bool:
    """The last door, for an entry that did not come through 「填入」."""
    waits = "" if name in ("異常後平倉", "異常後補進", "測試場內關單", "測試場外關單") else waiting(app)
    if not waits:
        return False
    _tell(app, waits, ("已記下一筆出金，還沒確認完成" if waits == PAY_WAITS else "考試商還沒把帳號重設")
          + "，先鎖住不能進場。\n按「填入兩邊」可以確認。")
    return True


def _ask_reset_done(app) -> None:
    """(其他裝置: LAB cannot look at the balance.)"""
    from .gui import QMessageBox
    waits = account_reset(app)
    if QMessageBox.question(
            app, "帳號重設了嗎？", f"考試商把餘額重設成 {money(waits['size'])} 了嗎？\n"
            "按「已經重設」只更新數字，不會進場；看過再按一次「填入兩邊」。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No, yes_text="已經重設", no_text="還沒") == QMessageBox.Yes:
        if account_reset(app) == waits:
            restart(app, waits["size"], start=waits["size"].quantize(CENT))


def balance_read(app, value: Decimal, origin: str) -> bool:
    """A 場內 balance was read (by hand, or the check after a sheet read).
    True = it belongs to a payout or a reset: not written the usual way."""
    paid = payout(app)
    if paid is not None:
        if value > paid["before"] - CENT:
            return False
        text = "場內餘額變少了，等你確認是不是這筆出金，先不寫回。"
        if not _same(value, paid["asked"]):
            _ask_later(app, value)
    else:
        waits = account_reset(app)
        if waits is None or not _was_reset(waits, value):
            return False                # (not yet: the usual way, and on it waits)
        if abs(value - waits["size"]) < 1:
            text = f"帳號已經重設，從 {money(value)} 重新開始。"
            name = app.profiles.active_name
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, app, lambda: app.profiles.active_name == name and _reset_read(app, value))
        else:
            text = "場內餘額變了，等你確認帳號是不是已經重設，先不寫回。"
            _ask_later(app, value)
    app._balance_read_message = text
    app._set_balance_button_state("idle")
    app._cancel_balance_reentry()
    if origin == "sync":
        if paid is None:        # (「帳號目標已達成」 of before is over with it)
            app._sheet_balance_sync_manager.drop_held()
        app._sheet_balance_sync_manager.finish()
    app.log(text)
    return True


def _ask_later(app, value, until=None, name=None) -> None:
    """When nothing is running any more (a question in the middle of a read
    keeps 平倉 and 休市平倉 waiting for its answer)."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    if until is None:
        if getattr(app, "_payout_ask_waits", False):
            return
        app._payout_ask_waits, until, name = True, time.monotonic() + ASK_FOR, app.profiles.active_name
    # (another 方案 now: this balance is not its account's)
    due = app.profiles.active_name == name and left_alone(app, value)
    if not due or time.monotonic() > until:
        app._payout_ask_waits = False
        return
    if app._active_tasks or app._cash_busy() or QApplication.activeModalWidget() is not None:
        QTimer.singleShot(300, app, lambda: _ask_later(app, value, until, name))
        return
    app._payout_ask_waits = False
    if due == "payout":
        ask_done(app, value)
    else:
        _reset_read(app, value)


def result(app, data: dict) -> None:
    """(GUI thread) what a task of this module came back with."""
    (_account_started if data.get("job") == "account" else _balance_known)(app, data)
