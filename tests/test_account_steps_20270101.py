"""帳號進度到線之後（使用者 2027-01-01）：今日達標、每日虧滿、帳號過關／可以出金、
帳號爆掉的畫面，以及「進下一階段」「換新帳號」「出金」「帳號規模」。

Offline: a fake sheet and a fake balance. No window of a platform is used."""
import json
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from trading_helper import account_step as steps
from trading_helper import gui
from trading_helper.models import ValidationError
from trading_helper.sheet_preferences import read_trade_settings, write_stage_and_size, write_trade_setting
from test_auto_entry_state_machine import instruction
import test_new_account_same_profile_20261230 as base

D = Decimal
OLD, NEW = "11111", "22222"
STAGES = ("第一階段", "第二階段", "真金階段")
SIZES = ("10000", "25000", "50000", "100000")
LINK = "https://docs.google.com/spreadsheets/d/{}/edit?gid={}#gid={}"


class FullSheet(base.SizedSheet):
    """The sheet with its 階段 (A4) and 場內倉位 (B2) lists too."""

    def __init__(self, size, balance, pnl, stage="第一階段"):
        super().__init__(size, balance, pnl)
        self.stage, self.lists, self.broken = stage, 0, False
        self.ws = SimpleNamespace(id=42, title="主要計算區", spreadsheet=SimpleNamespace(
            fetch_sheet_metadata=self.metadata, values_get=self.options))

    def _open_gspread_worksheet(self, config):
        return self.ws

    def _run_gspread(self, operation):
        return operation()

    def metadata(self, params):
        def cell(row, col, text, condition):
            return {"startRow": row, "startColumn": col, "rowData": [{"values": [{
                "formattedValue": text, "userEnteredValue": {"stringValue": text},
                "dataValidation": {"condition": condition}}]}]}
        yes_no = {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": "是"}, {"userEnteredValue": "否"}]}
        listed = {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": s} for s in STAGES]}
        sizes = {"type": "ONE_OF_RANGE", "values": [{"userEnteredValue": "='運算區'!$G$2:$G"}]}
        return {"sheets": [{"properties": {"sheetId": 42}, "data": [
            cell(3, 0, self.stage, listed), cell(1, 2, "否", yes_no), cell(5, 1, "否", yes_no),
            cell(13, 4, "否", yes_no), cell(1, 1, f"{self.size:,}", sizes)]}]}

    def options(self, reference):
        assert reference == "'運算區'!$G$2:$G"
        self.lists += 1
        return {"values": [[size] for size in SIZES] + [[""]]}

    def resolve_field_targets(self, config, fields, source_row=None):
        return {field: {"internal_balance": "C6", "daily_pnl": "A6"}[field] for field in fields}

    def write_a1_values(self, config, values):
        if self.broken:
            raise ValidationError("離線")
        self.writes.append(dict(values))
        for cell, text in values.items():
            if cell == "A4":
                self.stage = text
            elif cell == "B2":
                self.size = D(text)
            else:
                self.cash[{"C6": "internal_balance", "A6": "daily_pnl"}[cell]] = text


class AccountSteps(unittest.TestCase):
    setUp = base.NewAccountTests.setUp
    tearDown = base.NewAccountTests.tearDown
    prepare = base.NewAccountTests.prepare
    run_until_idle = base.NewAccountTests.run_until_idle
    bind, ui = base.NewAccountTests.bind, base.NewAccountTests.ui

    @classmethod
    def setUpClass(cls):
        base.NewAccountTests.setUpClass.__func__(cls)

    # ---- helpers
    def begin(self, balance, pnl="0", *, size="50000", stage="第一階段", start=None, platform=None):
        """One 方案 on this sheet, read once. platform: what the broker shows."""
        sheet = FullSheet(size, balance, pnl, stage)
        w = self.prepare(sheet, balance=balance)
        w.store.data["sheet"].update(mode="service_account", data_layout="cells",
                                     spreadsheet_url=LINK.format("offline", 5, 5), gid="5")
        for left in ("day_start_balance", "day_start_others", "payout", "account_reset", "pnl_changed_day"):
            self.ui().pop(left, None)       # (of the one before, in a loop)
        self.bind(OLD)
        w._record_day_start(w.profiles.active_name, D(str(start if start is not None else D(balance) - D(pnl))))
        if D(pnl):
            w._mark_day("pnl_changed_day")
        self.platform, self.reads = D(str(platform or balance)), 0

        def value(_platform):
            self.reads += 1
            if isinstance(self.platform, Exception):
                raise self.platform
            return self.platform

        def read(origin="main"):
            w._balance_read_origin = origin
            w._apply_internal_balance_read(dict(platform="cTrader", value=str(value(None))))
        self.said, self.bound, self.asked = [], [], []
        for name, side in (("read_internal_balance", read), ("_read_internal_balance_value", value),
                           ("bind_role_window", lambda role: self.bound.append(role)),
                           ("_flash_with_phone", lambda text, *_a, **_k: self.said.append(text)),
                           ("_after_close_notice", lambda title, body, **_k: self.said.append(title))):
            p = patch.object(w, name, side_effect=side)
            p.start()
            self.addCleanup(p.stop)
        self.sheet = sheet
        w.read_sheet()
        self.run_until_idle()
        return w

    def answers(self, *script):
        """Each window of account_step: (answer, {key: what is chosen}). The
        rows are kept in self.asked as the phone gets them."""
        left = list(script)

        def run(form):
            self.asked.append((form.box.windowTitle(), form.box.property("noticeText"), form.phone()))
            self.assertTrue(left, f"沒料到的視窗：{form.box.windowTitle()}")
            answer, fields = left.pop(0)
            for key, text in fields.items():
                next(row for row in form.rows if row.get("key") == key)["set"](text)
            if answer == "yes":
                self.assertTrue(form.yes.isEnabled())
            form.box.deleteLater()
            return answer
        p = patch.object(steps.Form, "run", run)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(lambda: self.assertEqual(left, []))

    def end(self):
        state = self.w.account_ruler.state
        return None if state is None else (state.end, state.sub, state.key)

    def rows(self, index=-1):
        return {row["label"]: row for row in self.asked[index][2]["rows"]}

    # ---- what the ruler shows
    def test_each_limit_has_its_own_words_and_key(self):
        for stage, balance, pnl, end in (
                ("第一階段", "55000", "5000", ("today_goal", "下個交易日再繼續", "")),
                ("第一階段", "47500", "-2500", ("daily_loss", "下個交易日再繼續", "")),
                ("第一階段", "56000", "1000", ("account_goal", "這個階段完成了", "進下一階段")),
                ("真金階段", "56000", "1000", ("account_goal", "可以出金了", "出金")),
                ("真金階段(已出)", "56000", "1000", ("account_goal", "可以出金了", "出金")),
                ("第一階段", "43900", "-500", ("max_loss", "這個帳號結束了", "換新帳號")),
                ("第一階段", "50500", "500", ("", "", ""))):
            with self.subTest(stage=stage, balance=balance), patch(f"{__name__}.STAGES", (*STAGES, "真金階段(已出)")):
                w = self.begin(balance, pnl, stage=stage)
                self.assertEqual(self.end(), end)
                state = w.account_ruler.state
                self.assertEqual((state.balance, state.daily_pnl), (D(balance), D(pnl)))
                self.assertEqual(w.ruler_win_label.text().endswith("—"), bool(end[0]))
                self.assertEqual(w._balance_warning_active(), bool(end[0]))     # blocked as before

    def test_the_notice_says_which_one(self):
        for balance, pnl, title in (("55000", "5000", "今日獲利目標已達成"), ("47500", "-2500", "已達每日最大虧損限制"),
                                    ("56000", "1000", "帳號目標已達成"), ("43900", "-500", "已到帳號最大虧損")):
            with self.subTest(balance=balance):
                self.begin(balance, pnl)
                self.assertEqual(self.said, [title])

    def test_yesterdays_limit_never_shows_while_it_is_checked(self):
        """試算表還留著昨天的每日盈虧：核對完之前不能閃一下「今日目標達成」。"""
        seen = []
        real = gui.AccountRuler.set_state
        with patch.object(gui.AccountRuler, "set_state", lambda ruler, state, reason="": (
                seen.append((getattr(state, "end", None), reason)), real(ruler, state, reason))[1]):
            self.begin("55000", "5000", start="55000")       # (the new day started at 55,000)
        self.assertNotIn("today_goal", [end for end, _ in seen])
        self.assertIn((None, "正在核對場內餘額與今日盈虧"), seen)
        self.assertEqual(self.end(), ("", "", ""))
        self.assertEqual(self.sheet.cash["daily_pnl"], "0.00")

    def test_numbers_being_typed_take_the_words_away(self):
        w = self.begin("56000", "1000")
        w._ruler_confirmed_parameters["internal_balance"] = "52000"
        w._refresh_ruler()
        self.assertEqual(self.end(), ("", "", ""))

    def test_side_panel_shows_the_same_and_its_key_goes_the_same_way(self):
        w = self.begin("56000", "1000", stage="真金階段")
        from trading_helper.side_panel import SideQuickPanel
        panel = SideQuickPanel(w)
        self.addCleanup(panel.deleteLater)
        panel.sync_from_main()
        self.assertEqual(panel.ruler.state, w.account_ruler.state)
        with patch.object(steps, "pressed") as pressed:
            panel.ruler.key_pressed.emit()
            w.account_ruler.key_pressed.emit()
        self.assertEqual([call.args[1] for call in pressed.call_args_list], ["side", "main"])

    # ---- 帳號規模
    def test_sizes_are_read_once_and_written_alone(self):
        w = self.begin("50000")
        self.assertEqual(w._trade_settings.size, "50,000")
        self.assertEqual(w._trade_settings.size_options, ("10,000", "25,000", "50,000", "100,000"))
        self.assertEqual(self.sheet.lists, 1)
        self.answers(("yes", {"size": "100,000"}))
        steps.choose_size(w)
        self.run_until_idle()
        self.assertEqual(self.sheet.writes, [{"B2": "100000"}])
        self.assertEqual(w._trade_settings.size, "100,000")
        self.assertEqual(self.sheet.lists, 1)

    def test_same_size_or_cancel_writes_nothing(self):
        w = self.begin("50000")
        self.answers(("yes", {}), ("", {"size": "100,000"}))
        steps.choose_size(w)
        steps.choose_size(w)
        self.run_until_idle()
        self.assertEqual(self.sheet.writes, [])

    def test_size_is_refused_with_a_position_or_while_something_runs(self):
        w = self.begin("50000")
        for state in ("held", "busy"):
            with self.subTest(state=state):
                self.shown.clear()
                w.position_status_value = {"held": state == "held"}
                with patch.object(type(w), "_cash_busy", return_value=state == "busy"):
                    steps.choose_size(w)
                self.assertEqual(len(self.shown), 1)
        self.assertEqual((self.asked, self.sheet.writes), ([], []))

    def test_sheet_without_a_list_of_sizes_still_reads_stage_and_rules(self):
        sheet = FullSheet("50000", "50000", "0")
        with patch.object(sheet, "options", side_effect=RuntimeError("quota")):
            sheet.ws.spreadsheet.values_get = sheet.options
            settings = read_trade_settings(sheet, {"mode": "service_account", "data_layout": "cells"})
        self.assertEqual((settings.stage, settings.size, settings.size_options), ("第一階段", "50,000", ()))

    def test_size_that_is_not_offered_is_never_written(self):
        sheet, config = FullSheet("50000", "50000", "0"), {"mode": "service_account", "data_layout": "cells"}
        settings = read_trade_settings(sheet, config)
        for call in (lambda: write_trade_setting(sheet, config, settings, "B2", "75,000"),
                     lambda: write_stage_and_size(sheet, config, "第一階段", "75,000", {"C6": "75000"}),
                     lambda: write_stage_and_size(sheet, config, "第九階段", "50,000", {"C6": "50000"})):
            with self.assertRaises(ValidationError):
                call()
        self.assertEqual(sheet.writes, [])

    # ---- 換新帳號
    def unbound(self):
        saved = self.w.store.data["platforms"]["cTrader"]
        return (saved["window_title"]["internal"], saved["window_bound"]["internal"],
                saved["account_number"]["internal"]) == ("", False, "")

    def test_lost_account_is_replaced_and_has_to_be_bound_again(self):
        w = self.begin("43900", "-500")
        saved = w.store.data["platforms"]["cTrader"]
        saved.setdefault("window_title", {})["internal"] = "舊帳號"
        saved.setdefault("window_bound", {})["internal"] = True
        points = json.dumps(saved.get("points"), sort_keys=True)
        self.answers(("yes", {"stage": "第二階段", "size": "100,000"}))
        w.account_step_pressed("main")
        self.run_until_idle()
        title, text, form = self.asked[0]
        self.assertEqual(title, "換新帳號")
        self.assertIn("場內餘額 43,900.00，低於最大虧損 44,000.00。", text)
        self.assertEqual([row["label"] for row in form["rows"]], ["階段", "帳號規模", "綁定新帳號"])
        self.assertEqual(self.sheet.writes[0], {"A4": "第二階段", "B2": "100000", "C6": "100000", "A6": "0"})
        self.assertEqual(self.sheet.cash, {"internal_balance": "100000", "daily_pnl": "0"})
        self.assertTrue(self.unbound())
        self.assertEqual(json.dumps(saved.get("points"), sort_keys=True), points)       # calibration stays
        self.assertEqual(self.bound, ["internal"])
        self.assertEqual(self.end(), ("", "", ""))
        self.assertTrue(w._unbound_window_reason(("internal",), {"internal": "cTrader"}))

    def test_new_account_at_its_size_goes_on_without_a_question(self):
        w = self.begin("43900", "-500")
        self.answers(("yes", {}))
        w.account_step_pressed("main")
        self.run_until_idle()
        self.assertTrue(steps.start_is_size(w))
        self.bind(NEW)
        self.platform = D("50000")
        with patch.object(w, "_ask_new_account_day_start") as question:
            steps.bound(w, "internal")
            self.run_until_idle()
            w._offer_new_account_start()
        question.assert_not_called()
        self.assertEqual(self.ui()["day_start_balance"]["account"], f"cTrader {NEW}")
        self.assertEqual(w._day_start_record()[0], D("50000"))
        self.assertEqual(D(self.sheet.cash["daily_pnl"]), 0)
        self.assertIsNotNone(w._require_instruction())

    def test_new_account_at_another_balance_is_asked_about(self):
        w = self.begin("43900", "-500")
        self.answers(("yes", {}))
        w.account_step_pressed("main")
        self.run_until_idle()
        self.bind(NEW)
        self.platform = D("49200")
        with patch.object(w, "_offer_new_account_start"):
            steps.bound(w, "internal")
            self.run_until_idle()
        self.assertEqual(self.sheet.cash, {"internal_balance": "49200.00", "daily_pnl": "-800.00"})
        texts = []

        class Box(gui.ThemedMessageBox):
            def exec(self):
                texts.append(self._primary_text.text())
        with patch.object(gui, "QMessageBox", Box):
            w._offer_new_account_start()
            self.run_until_idle()
        self.assertEqual(len(texts), 1)
        self.assertIn("今天的初始餘額 50,000.00 是帳號規模。", texts[0])

    def test_failed_write_changes_nothing_here(self):
        w = self.begin("43900", "-500")
        before = json.dumps(w.store.data, sort_keys=True, default=str)
        self.sheet.broken = True
        self.answers(("yes", {"size": "100,000"}))
        w.account_step_pressed("main")
        self.run_until_idle()
        self.assertEqual(json.dumps(w.store.data, sort_keys=True, default=str), before)
        self.assertEqual(self.bound, [])
        self.assertIn("帳號綁定沒有改", self.shown[-1][1])
        self.assertEqual(self.sheet.cash, {"internal_balance": "43900", "daily_pnl": "-500"})
        self.assertFalse(w._trade_settings_busy)
        self.assertEqual(self.end()[2], "換新帳號")

    def test_cancel_changes_nothing(self):
        for balance, stage in (("43900", "第一階段"), ("56000", "第一階段"), ("56000", "真金階段")):
            with self.subTest(balance=balance, stage=stage):
                w = self.begin(balance, "-500" if balance < "5" else "500", stage=stage)
                before = json.dumps(w.store.data, sort_keys=True, default=str)
                self.answers(("", {}))
                w.account_step_pressed("main")
                self.run_until_idle()
                self.assertEqual(json.dumps(w.store.data, sort_keys=True, default=str), before)
                self.assertEqual(self.sheet.writes, [])

    def test_another_sheet_is_written_and_then_used(self):
        w = self.begin("43900", "-500")
        new, configs = LINK.format("other", 7, 7), []
        real = self.sheet.write_a1_values
        with patch.object(self.sheet, "write_a1_values", side_effect=lambda config, values: (
                configs.append((config["spreadsheet_url"], config["gid"])), real(config, values))):
            def run(form):
                combo = form.box.findChildren(gui.ChevronCombo)[-1]
                combo.setCurrentText(steps.OTHER_SHEET)
                self.assertFalse(form.yes.isEnabled())
                link = form.box.findChildren(gui.QLineEdit)[-1]
                for bad in ("abc", LINK.format("offline", 5, 5), "https://docs.google.com/spreadsheets/d/other/edit"):
                    link.setText(bad)
                    self.assertFalse(form.yes.isEnabled(), bad)
                with self.assertRaises(ValueError):         # (the phone cannot paste it)
                    form.apply_phone({})
                link.setText(new)
                self.assertTrue(form.yes.isEnabled())
                return "yes"
            with patch.object(steps.Form, "run", run):
                w.account_step_pressed("main")
            self.run_until_idle()
        self.assertEqual(configs, [(new, "7")])
        self.assertEqual((w.store.data["sheet"]["spreadsheet_url"], w.store.data["sheet"]["gid"]), (new, "7"))
        self.assertTrue(self.unbound())
        saved = w.profiles.load_profile(w.profiles.active_name)
        self.assertEqual(saved["sheet"]["spreadsheet_url"], new)

    def test_phone_press_leaves_the_binding_window_closed(self):
        w = self.begin("43900", "-500")
        self.answers(("yes", {}))
        w.account_step_pressed("phone")
        self.run_until_idle()
        self.assertTrue(self.unbound())
        self.assertEqual(self.bound, [])
        self.assertIn("接著到電腦綁定", self.said[-1])

    def test_other_device_inside_has_nothing_to_bind(self):
        w = self.begin("43900", "-500")
        w.internal_platform.setCurrentText(gui.SIDE_OTHER)
        self.run_until_idle()
        self.answers(("yes", {}))
        w.account_step_pressed("main")
        self.run_until_idle()
        self.assertEqual(self.sheet.cash, {"internal_balance": "50000", "daily_pnl": "0"})
        self.assertEqual(self.bound, [])
        self.assertNotIn("綁定新帳號", self.rows())

    # ---- 進下一階段
    def test_next_stage_with_a_new_account(self):
        w = self.begin("56000", "1000")
        self.answers(("yes", {}))
        w.account_step_pressed("main")
        self.run_until_idle()
        self.assertEqual(self.rows()["階段"]["value"], "第二階段")
        self.assertEqual(self.rows()["場內帳號"]["options"], ["換成新帳號", "帳號沒換"])
        self.assertEqual(self.sheet.writes[0], {"A4": "第二階段", "C6": "50000", "A6": "0"})
        self.assertTrue(self.unbound())

    def test_next_stage_with_the_same_account_waits_for_the_reset(self):
        w = self.begin("56000", "1000")
        self.answers(("yes", {"account": "帳號沒換"}))
        w.account_step_pressed("main")
        self.run_until_idle()
        self.assertEqual(self.sheet.writes, [{"A4": "第二階段"}])
        self.assertFalse(self.unbound())
        self.assertEqual(self.end(), ("reset", "重設後從 50,000.00 開始", ""))
        self.platform = D("50000")
        w.read_sheet()
        self.run_until_idle()
        self.assertEqual({key: D(text) for key, text in self.sheet.cash.items()},
                         {"internal_balance": D("50000"), "daily_pnl": D("0")})
        self.assertNotIn("account_reset", self.ui())
        self.assertEqual(w._day_start_record()[0], D("50000"))
        self.assertEqual(self.end(), ("", "", ""))

    def test_new_mt5_account_reads_its_balance_once_bound(self):
        """(its number is only in the bound title: it was taken for unbound)"""
        w = self.begin("43900", "-500")
        w.internal_platform.setCurrentText("MT5")
        w._save_bound_window("MT5", "internal", "11111 - Old - Demo")
        self.run_until_idle()
        self.answers(("yes", {}))
        self.reads = 0
        w.account_step_pressed("main")
        self.run_until_idle()
        self.assertEqual(self.reads, 0)
        w._save_bound_window("MT5", "internal", "22222 - New - Demo")
        self.platform = D("49200")
        with patch.object(w, "_offer_new_account_start"):
            steps.bound(w, "internal")
            self.run_until_idle()
        self.assertEqual(self.reads, 1)
        self.assertEqual(D(self.sheet.cash["internal_balance"]), D("49200"))
        self.assertEqual(D(self.sheet.cash["daily_pnl"]), D("-800"))

    def test_another_sheet_keeps_its_own_size(self):
        from dataclasses import replace
        w = self.begin("43900", "-500")
        w._trade_settings = replace(w._trade_settings, size_options=())     # (no list here: not chosen)
        self.sheet.size = D("100000")                                       # B2 of the new sheet

        def run(form):
            form.box.findChildren(gui.ChevronCombo)[-1].setCurrentText(steps.OTHER_SHEET)
            form.box.findChildren(gui.QLineEdit)[-1].setText(LINK.format("other", 7, 7))
            return "yes"
        with patch.object(steps.Form, "run", run):
            w.account_step_pressed("main")
        self.run_until_idle()
        self.assertEqual(self.sheet.writes[0]["C6"], "100000")
        self.assertNotIn("B2", self.sheet.writes[0])
        self.assertEqual(w._day_start_record()[0], D("100000"))

    def test_stage_change_after_the_list_of_sizes_did_not_load(self):
        from trading_helper.sheet_preferences import read_trade_settings, write_trade_setting
        sheet, config = FullSheet("50000", "50000", "0"), {"mode": "service_account", "data_layout": "cells"}
        with patch.object(sheet.ws.spreadsheet, "values_get", side_effect=RuntimeError("503")):
            seen = read_trade_settings(sheet, config)
        self.assertEqual(seen.size_options, ())
        write_trade_setting(sheet, config, seen, "A4", "第二階段")
        self.assertEqual(sheet.writes, [{"A4": "第二階段"}])

    # ---- 帳號沒換: waiting for the firm to reset it (review 2027-01-01)
    def same_account(self, **fields):
        w = self.begin("56000", "1000")
        self.answers(("yes", {"account": "帳號沒換", **fields}))
        w.account_step_pressed("main")
        self.run_until_idle()
        self.assertEqual(self.end()[0], "reset")
        self.sheet.writes.clear()
        return w

    def cash(self):
        return D(self.sheet.cash["internal_balance"]), D(self.sheet.cash["daily_pnl"])

    def test_a_bigger_size_still_waits_and_is_no_profit_of_today(self):
        w = self.same_account(size="100,000")
        self.assertIsNotNone(steps.account_reset(w))
        self.assertNotIn("已到帳號最大虧損", self.said)           # 56,000 is under the limit of a 100,000 account
        self.platform = D("100000")
        w.read_sheet()
        self.run_until_idle()
        self.assertEqual(self.cash(), (D("100000"), D("0")))
        self.assertIsNone(steps.account_reset(w))

    def test_reset_read_by_the_platform_opening_is_not_a_loss(self):
        """「開啟平台」 from another 方案 wrote 50,000 / −6,000 and locked the day."""
        for start_day in (None, "2026-12-31"):
            with self.subTest(start_day=start_day):
                w = self.same_account()
                name = w.profiles.active_name
                if start_day:
                    self.ui()["day_start_balance"]["day"] = start_day
                    self.ui().pop("pnl_changed_day", None)
                w.save_config()
                self.assertEqual(w._write_profile_balance(name, D("50000"))[0], "reset")
                item = {"profile": name, "value": "50000", "last": "56000", "pnl": "1000", "read_at": 0}
                for kind in ("reset", "active"):
                    self.assertEqual(w._day_start_offers([{**item, "kind": kind}]), ([], []))
                self.assertIn("等待帳號重設", w._platform_balance_lines([{**item, "kind": "reset"}], [])[0])
                self.assertEqual(self.sheet.writes, [])
                self.platform = D("50000")
                w.read_sheet()
                self.run_until_idle()
                self.assertEqual(self.cash(), (D("50000"), D("0")))

    def test_no_entry_while_the_reset_is_awaited(self):
        w = self.same_account()
        ran = []
        with patch.object(gui.QMessageBox, "question", return_value=gui.QMessageBox.No) as question, \
             patch.object(w, "_entry_sl_ready") as ready:
            for press in (w.fill_both, lambda: w.fill_role("internal"), lambda: w._launch_fill(("external",))):
                press()
                self.run_until_idle()
                ready.assert_not_called()
            self.assertEqual(question.call_count, 3)
            self.assertIn("還是 56,000.00", question.call_args.args[2])
        for name in ("填入兩邊", "重新進場", "倒數進場（場內）"):
            w._start(name, lambda: ran.append(name))
        self.run_until_idle()
        self.assertEqual((ran, w._active_tasks, self.sheet.writes), ([], 0, []))
        self.assertIsNotNone(steps.account_reset(w))
        self.assertFalse(steps.refuses_entry(w, "異常後平倉"))
        self.platform = D("50000")                              # the next press finds it done
        w.fill_both()
        self.run_until_idle()
        self.assertEqual(self.cash(), (D("50000"), D("0")))
        self.assertEqual(steps.waiting(w), "")

    def test_an_account_that_is_never_reset_can_go_on(self):
        w = self.same_account()
        with patch.object(gui.QMessageBox, "question", return_value=gui.QMessageBox.Yes):
            w.fill_both()
            self.run_until_idle()
        self.assertEqual((steps.waiting(w), self.sheet.writes), ("", []))
        self.assertEqual(self.cash(), (D("56000"), D("1000")))

    def test_platform_that_cannot_be_read_keeps_the_lock(self):
        w = self.same_account()
        self.platform = gui.AutomationError("離線")
        w.fill_both()
        self.run_until_idle()
        self.assertIn("讀不到場內餘額", self.shown[-1][1])
        self.assertEqual((steps.waiting(w), self.sheet.writes), ("等待帳號重設", []))

    def test_a_trade_after_the_reset_is_asked_about(self):
        for answer, cash in ((gui.QMessageBox.Yes, (D("49800"), D("-200"))), (gui.QMessageBox.No, (D("49800"), D("-5200")))):
            with self.subTest(cash=cash):
                w = self.same_account()
                self.platform = D("49800")
                with patch.object(gui.QMessageBox, "question", return_value=answer) as question:
                    w.read_sheet()
                    self.run_until_idle()
                    self.wait_for(lambda: question.call_count and self.cash() == cash)
                    self.run_until_idle()
                self.assertEqual(question.call_count, 1)
                self.assertIn("-200.00", question.call_args.args[2])
                self.assertEqual(self.cash(), cash)
                self.assertEqual(steps.account_reset(w) is None, answer == gui.QMessageBox.Yes)

    def test_a_size_put_right_while_waiting_is_what_it_is_reset_to(self):
        """(reset to 100,000 was counted as a profit of 45,000)"""
        w = self.same_account()
        self.answers(("yes", {"size": "100,000"}))
        steps.choose_size(w)
        self.run_until_idle()
        self.assertEqual(self.sheet.writes, [{"B2": "100000"}])
        self.assertEqual(self.end()[:2], ("reset", "重設後從 100,000.00 開始"))
        self.platform = D("100000")
        w.read_sheet()
        self.run_until_idle()
        self.assertEqual(self.cash(), (D("100000"), D("0")))

    def test_the_next_stage_counts_anew_also_after_a_loss_of_today(self):
        w = self.begin("56000", "-500")
        self.answers(("yes", {"account": "帳號沒換"}))
        w.account_step_pressed("main")
        self.run_until_idle()
        self.platform = D("50000")
        w.read_sheet()
        self.run_until_idle()
        self.assertEqual(self.cash(), (D("50000"), D("0")))

    def test_another_scheme_is_not_asked_about_this_balance(self):
        w = self.same_account()
        with patch.object(gui.QMessageBox, "question") as question, patch.object(w, "_cash_busy", return_value=True):
            steps._ask_later(w, D("49800"))
            self.assertTrue(w._payout_ask_waits)
            w.profiles.data["active"], here = "乙", w.profiles.active_name
            self.addCleanup(w.profiles.data.__setitem__, "active", here)
            self.wait_for(lambda: not w._payout_ask_waits)
            question.assert_not_called()

    def test_written_but_not_read_back_finishes_by_itself(self):
        """(told to press again, the window went one stage further: 真金階段)"""
        for fields, waits in (({"account": "帳號沒換"}, "等待帳號重設"), ({}, "")):
            with self.subTest(waits=waits):
                w = self.begin("56000", "1000")
                real, failed = self.sheet.ws.spreadsheet.fetch_sheet_metadata, []

                def metadata(params):
                    if self.sheet.writes and not failed:
                        failed.append(1)
                        raise gui.ValidationError("APIError: [503]")
                    return real(params)
                self.answers(("yes", fields))
                with patch.object(self.sheet.ws.spreadsheet, "fetch_sheet_metadata", metadata), \
                     patch.object(steps, "LOOK_AGAIN", 0):
                    w.account_step_pressed("main")
                    self.run_until_idle()
                self.assertEqual((failed, self.shown), ([1], []))
                self.assertEqual((w._trade_settings.stage, steps.waiting(w), self.unbound()), ("第二階段", waits, not waits))

    def test_pressed_again_after_a_failure_stays_at_that_stage(self):
        w = self.begin("56000", "1000")
        real, broken = self.sheet.ws.spreadsheet.fetch_sheet_metadata, [True]

        def metadata(params):
            if self.sheet.writes and broken:
                raise gui.ValidationError("APIError: [503]")
            return real(params)
        self.answers(("yes", {"account": "帳號沒換"}), ("yes", {"account": "帳號沒換"}))
        with patch.object(self.sheet.ws.spreadsheet, "fetch_sheet_metadata", metadata), \
             patch.object(steps, "LOOK_AGAIN", 0):
            w.account_step_pressed("main")
            self.run_until_idle()
            self.assertIn("沒有更新完成", self.shown[-1][1])
            broken.clear()
            w.read_sheet()
            self.run_until_idle()
            w.account_step_pressed("main")
            self.run_until_idle()
        self.assertIn("再確認一次", self.asked[-1][1])
        self.assertEqual(self.rows()["階段"]["value"], "第二階段")
        self.assertEqual((w._trade_settings.stage, steps.waiting(w)), ("第二階段", "等待帳號重設"))
        self.assertEqual(self.sheet.writes, [{"A4": "第二階段"}])

    # ---- 換新帳號, and the same login is bound again (the firm started it anew)
    def test_the_same_login_again_does_not_count_from_before(self):
        for balance, pnl in (("43900", "-500"), ("56000", "1000")):
            with self.subTest(balance=balance):
                w = self.begin(balance, pnl)
                self.answers(("yes", {}))
                w.account_step_pressed("main")
                self.run_until_idle()
                self.said.clear()
                self.bind(OLD)
                self.platform = D("50000")
                with patch.object(w, "_offer_new_account_start") as question:
                    steps.bound(w, "internal")
                    self.run_until_idle()
                    question.assert_not_called()
                self.assertEqual(self.cash(), (D("50000"), D("0")))
                self.assertEqual(self.end(), ("", "", ""))
                self.assertNotIn("今日獲利目標已達成", self.said)

    def bind_by_hand(self, number):
        """The program's own 「更改綁定」, one click on a cTrader window.
        number None: not readable (logged out). Returns what it says."""
        w = self.w
        gui.TradingHelperApp.bind_role_window(w, "internal")
        panel = w._window_binding_dialog
        read = dict(return_value=number) if number else dict(side_effect=gui.AutomationError("unreadable"))
        clicked = SimpleNamespace(handle=901, title="cTrader 5.12.11")
        with patch.object(w.windows, "read_ctrader_account", **read), \
             patch.object(w, "_wait_for_clicked_window", return_value=clicked), \
             patch.object(gui, "process_id_for_window", return_value=123), \
             patch.object(gui.platform_launch, "opened_as_admin", return_value=False), \
             patch.object(gui.platform_launch, "not_the_desktop_program", return_value=""), \
             patch.object(gui.time, "sleep"), patch.object(w, "_start", side_effect=lambda _n, task, **_k: task()):
            panel.findChild(gui.QPushButton, "windowBindingChangeButton").click()
            self.qtapp.processEvents()
        text = panel.findChild(gui.QLabel, "windowBindingResultLabel").text()
        panel.close()
        self.run_until_idle()
        return text

    def test_a_new_account_is_not_bound_without_its_number(self):
        """(bound while logged out, the next order was no longer compared:
        it went to whichever account was logged in, also the old one)"""
        for balance, pnl, answer in (("56000", "1000", {"stage": "第二階段"}), ("43900", "-500", {})):
            with self.subTest(balance=balance):
                w = self.begin(balance, pnl)
                w.store.data["platforms"]["cTrader"]["points"].pop("account_number", None)
                self.answers(("yes", answer))
                w.account_step_pressed("main")
                self.run_until_idle()
                w.save_config()
                w.store.data = w.profiles.load_profile(w.profiles.active_name)      # (LAB was restarted)
                self.platform = D("50000")
                said = self.bind_by_hand(None)
                self.assertIn("還沒讀到新帳號的號碼", said)
                saved = w.store.data["platforms"]["cTrader"]
                # (an empty title is loaded as the title LAB starts with)
                self.assertEqual((saved["window_bound"]["internal"], saved["account_number"]["internal"]), (False, ""))
                self.assertTrue(w._unbound_window_reason(("internal",), {"internal": "cTrader"}))
                self.assertIn("已更改完成", self.bind_by_hand("33333"))
                saved = w.store.data["platforms"]["cTrader"]
                self.assertEqual((saved["account_number"]["internal"], saved["window_bound"]["internal"]), ("33333", True))
                self.assertFalse(steps.number_wanted(w, "internal"))
                self.assertEqual(self.cash(), (D("50000"), D("0")))

    def test_a_new_account_of_mt5_bound_the_next_day_is_read(self):
        w = self.begin("43900", "-500")
        w.external_platform.setCurrentText("cTrader")
        w.internal_platform.setCurrentText("MT5")
        w._save_bound_window("MT5", "internal", "11111 - Old - Demo")
        w._record_day_start(w.profiles.active_name, D("44400"))
        w.read_sheet()
        self.run_until_idle()
        self.answers(("yes", {}))
        w.account_step_pressed("main")
        self.run_until_idle()
        self.ui()["day_start_balance"]["day"] = self.ui()["pnl_changed_day"] = "2026-12-20"
        w._save_bound_window("MT5", "internal", "22222 - New - Demo")
        self.platform = D("50000")
        steps.bound(w, "internal")
        self.run_until_idle()
        self.assertNotIn("請先完成場內帳號綁定", w._balance_read_message)
        self.assertFalse(steps.never_read(w))
        self.assertEqual(self.cash(), (D("50000"), D("0")))

    def test_the_goal_of_before_is_not_told_after_the_reset(self):
        w = self.same_account()
        self.ui()["day_start_balance"]["day"] = self.ui()["pnl_changed_day"] = "2026-12-20"
        w._daily_end_shown = set()
        self.said.clear()
        self.platform = D("50000")
        w.read_sheet()
        self.run_until_idle()
        self.assertEqual(self.cash(), (D("50000"), D("0")))
        self.assertNotIn("帳號目標已達成", self.said)
        self.assertEqual(len([text for text in self.said if "重新開始" in text]), 1)

    def test_bound_without_a_number_says_what_is_missing(self):
        w = self.begin("43900", "-500")
        self.answers(("yes", {}))
        w.account_step_pressed("main")
        self.run_until_idle()
        saved = w.store.data["platforms"]["cTrader"]
        saved["window_title"]["internal"], saved["window_bound"]["internal"] = "cTrader", True
        steps.bound(w, "internal")
        self.run_until_idle()
        self.assertIn("請先完成場內帳號綁定", w._balance_read_message)

    # ---- only one side was entered, and the account is at a limit meanwhile
    def incident(self, action, item):
        """One side left open: its 「平掉場內」／「補進場外」 was pressed."""
        w, ran = self.w, []
        request = dict(item=item, profile_name=w.profiles.active_name,
                       sheet_url=w.store.data["sheet"]["spreadsheet_url"].strip(),
                       internal_platform=w.internal_platform.currentText(),
                       external_platform=w.external_platform.currentText(), symbol=item.symbol,
                       account_ids={"internal": "111111", "external": "222222"},
                       confirmed_role="internal", confirmed_ticket="T-1")
        shown = len(self.shown)
        with patch.object(w, "_execute_user_approved_incident_action",
                          side_effect=lambda act, info: ran.append((act, info["confirmed_ticket"], info["item"]))):
            w._start_user_approved_incident_action(action, request)
            self.run_until_idle()
        return ran, self.shown[shown:]

    def test_the_side_left_open_is_closed_also_at_a_limit(self):
        """(refused with 「進場資料已改變」／「帳號目標已達成」: nothing was closed)"""
        opened = instruction()
        for balance, pnl in (("56000", "1000"), ("43900", "-500"), ("50500", "1520"), ("50000", "0")):
            with self.subTest(balance=balance):
                w = self.begin(balance, pnl)
                self.assertEqual(self.incident("close", opened), ([("close", "T-1", opened)], []))
                ran, shown = self.incident("reenter", opened)       # (that one is an entry)
                self.assertEqual((ran, len(shown)), ([], 1))
                with patch.object(w, "_trade_settings_busy", True):
                    self.assertEqual(self.incident("close", opened), ([("close", "T-1", opened)], []))

    def test_a_fill_that_still_waits_does_not_start_after_this_close(self):
        """(both sides are empty then: it went on and entered again)"""
        w, opened = self.begin("50000", "0"), instruction()
        w._fill_waiting_for_sheet = {"sheet_ready": False}
        try:
            ran, shown = self.incident("close", opened)
        finally:
            w._fill_waiting_for_sheet = None
        self.assertEqual(ran, [])
        self.assertIn("這次沒有平倉", shown[0][1])
        token = w._margin_wait_token = object()                     # waits for a price
        w._balance_reentry_pending = {"context": None}
        self.assertEqual(self.incident("close", opened), ([("close", "T-1", opened)], []))
        self.assertIsNone(w._balance_reentry_pending)
        with patch.object(w, "_start_fill_worker") as fill:
            w._resume_margin_wait(token, w._trade_settings_context(), ("internal", "external"), {}, 0.0)
            fill.assert_not_called()

    def test_the_close_still_belongs_to_this_scheme_and_its_platforms(self):
        w = self.begin("56000", "1000")
        for change in (lambda: w.external_platform.setCurrentText("其他裝置"),
                       lambda: w.store.data["sheet"].update(spreadsheet_url="https://example.invalid/other")):
            request = dict(item=instruction(), profile_name=w.profiles.active_name,
                           sheet_url=w.store.data["sheet"]["spreadsheet_url"].strip(),
                           internal_platform=w.internal_platform.currentText(),
                           external_platform=w.external_platform.currentText(), symbol=instruction().symbol,
                           account_ids={"internal": "111111", "external": "222222"},
                           confirmed_role="internal", confirmed_ticket="T-1")
            change()
            with patch.object(w, "_execute_user_approved_incident_action") as execute:
                w._start_user_approved_incident_action("close", request)
                self.run_until_idle()
                execute.assert_not_called()
            self.assertIn("本次未平倉或補進", self.shown[-1][1])

    # ---- a trade closed just before: LAB looks at the balance for 30 minutes
    def closed_trade(self, w):
        """The balance with this trade was in the sheet already: LAB goes on looking."""
        name = w.profiles.active_name
        card = {"profile": name, "ticket": "1", "outcome": "tp", "close_id": "c1",
                "followup_context": w._close_followup_context(name), "internal_closed_confirmed_at": 1.0}
        w._close_followups = {name: card}
        for key, value in (("SAME_BALANCE_GAP_MS", 5), ("CLOSE_BALANCE_WATCH_GAP_MS", 40)):
            p = patch.object(type(w), key, value)
            p.start()
            self.addCleanup(p.stop)
        w._after_close_update()
        self.wait_for(lambda: name in w.__dict__.get("_close_balance_watches", {}))
        self.run_until_idle()
        return card

    def test_money_taken_off_is_not_the_result_of_the_trade_before(self):
        """(46,000 / −4,000 and 「已達每日最大虧損限制」, nothing pressed)"""
        for start, answer, after in (
                (dict(balance="51520", pnl="1520", stage="真金階段", size="46000"), {}, "46000"),
                (dict(balance="56000", pnl="1000"), {"account": "帳號沒換"}, "50000")):
            with self.subTest(after=after):
                w = self.begin(**start)
                card = self.closed_trade(w)
                self.assertTrue(card["balance_recovery_pending"])
                self.answers(("yes", answer))
                w.account_step_pressed("main")
                self.run_until_idle()
                self.assertFalse(card["balance_recovery_pending"])
                stood, self.platform = self.cash(), D(after)
                end = gui.time.monotonic() + .4
                while gui.time.monotonic() < end:
                    self.qtapp.processEvents()
                self.assertEqual(self.cash(), stood)
                self.assertNotIn("已達每日最大虧損限制", self.said)
                self.assertTrue(steps.waiting(w))

    def test_a_read_after_a_close_leaves_it_too(self):
        w = self.begin("51520", "1520", stage="真金階段", size="46000")
        self.answers(("yes", {}), ("", {}))
        self.pay()
        w._balance_read_origin = "auto"
        w._apply_internal_balance_read(dict(platform="cTrader", value="46000"))
        self.run_until_idle()
        self.assertEqual(self.asked[-1][0], "出金完成了嗎？")
        self.assertEqual(self.cash(), (D("51520"), D("1520")))
        # and while another 方案 is on the screen
        name, told = w.profiles.active_name, []
        w.save_config()
        with patch.object(w, "_read_profile_balance", return_value=D("46000")), \
             patch.object(type(w), "SAME_BALANCE_RETRIES", 0):
            w.signals.after_close_background.connect(told.append)
            w._after_close_background_task(name, w.profiles.load_profile(name), "cTrader", "")
            self.run_until_idle()
        self.assertEqual(told[-1]["kind"], "left")
        self.assertEqual((self.cash(), self.sheet.writes), ((D("51520"), D("1520")), []))

    def test_size_stays_while_a_payout_waits(self):
        w = self.begin("51520", "1520", stage="真金階段", size="46000")
        self.answers(("yes", {}), ("other", {}))
        self.pay()
        steps.choose_size(w)
        self.assertIn("規模先不能改", self.shown[-1][1])
        self.assertEqual(self.sheet.writes, [])
        self.sheet.size = D("100000")                           # changed in Google Sheets itself
        w.read_sheet()
        self.run_until_idle()
        self.pay()                                              # 不出金了
        self.assertEqual(steps.waiting(w), "")

    # ---- 出金
    def pay(self, amount=None):
        self.w.account_step_pressed("main")
        self.run_until_idle()

    def test_payout_is_recorded_and_locks_every_entry(self):
        w = self.begin("51520", "1520", stage="真金階段", size="46000")
        self.assertEqual(self.end()[2], "出金")
        self.answers(("yes", {}), ("", {}), ("", {}), ("", {}))
        self.pay()
        rows = self.rows()
        self.assertEqual([rows[k]["value"] for k in ("場內餘額", "出金金額", "出金後餘額")],
                         ["51,520.00", "5,520.00", "46,000.00"])
        self.assertEqual(rows["出金後餘額"]["side"], "＝ 帳號規模")
        self.assertEqual(self.end(), ("waiting", "扣款後從 46,000.00 開始", "改金額"))
        self.assertEqual(self.sheet.writes, [])
        kept = w.profiles.load_profile(w.profiles.active_name)["ui"]["payout"]
        self.assertEqual((kept["amount"], kept["before"]), ("5520.00", "51520.00"))
        with patch.object(w, "_start") as start, patch.object(w, "_entry_sl_ready") as ready:
            w.fill_both()
            w.fill_role("internal")
            w._launch_fill(("external",))
            start.assert_not_called()
            ready.assert_not_called()
        self.assertEqual([title for title, _text, _form in self.asked[1:]], ["出金完成了嗎？"] * 3)
        self.assertIsNotNone(steps.payout(w))

    def test_entries_that_skip_the_button_are_refused_too(self):
        w = self.begin("51520", "1520", stage="真金階段", size="46000")
        self.answers(("yes", {}))
        self.pay()
        ran = []
        for name in ("填入兩邊", "填入場內", "重新進場", "重新確認進場", "倒數進場（場內）"):
            w._start(name, lambda: ran.append(name))
        self.run_until_idle()
        self.assertEqual(ran, [])
        self.assertEqual(w._active_tasks, 0)
        self.assertFalse(w._fill_task_lock.locked())
        self.assertFalse(steps.refuses_entry(w, "異常後平倉"))        # a close is never blocked

    def test_done_starts_again_from_the_size(self):
        w = self.begin("51520", "1520", stage="真金階段", size="46000")
        self.answers(("yes", {}), ("yes", {}))
        self.pay()
        self.platform = D("46000")
        w.fill_both()
        self.run_until_idle()
        self.assertEqual({key: D(text) for key, text in self.sheet.cash.items()},
                         {"internal_balance": D("46000"), "daily_pnl": D("0")})
        self.assertIsNone(steps.payout(w))
        self.assertEqual(w._day_start_record()[0], D("46000"))
        self.assertEqual(self.end(), ("", "", ""))
        self.assertEqual(w._active_tasks, 0)
        self.assertIn("重新開始", "".join(self.said))

    def test_done_but_not_taken_off_yet_keeps_the_lock(self):
        w = self.begin("51520", "1520", stage="真金階段", size="46000")
        self.answers(("yes", {}), ("yes", {}), ("yes", {}))
        self.pay()
        for platform, words in ((D("51520"), "還沒扣款"), (gui.AutomationError("離線"), "讀不到場內餘額")):
            self.platform = platform
            w.fill_both()
            self.run_until_idle()
            self.assertIn(words, self.shown[-1][1])
            self.assertIsNotNone(steps.payout(w))
        self.assertEqual(self.sheet.writes, [])

    def test_another_amount_is_asked_once(self):
        for answer, left in ((gui.QMessageBox.No, True), (gui.QMessageBox.Yes, False)):
            with self.subTest(left=left):
                w = self.begin("51520", "1520", stage="真金階段", size="46000")
                self.answers(("yes", {}), ("yes", {}))
                self.pay()
                self.platform = D("47000")
                with patch.object(gui.QMessageBox, "question", return_value=answer) as question:
                    w.fill_both()
                    self.run_until_idle()
                self.assertEqual(question.call_count, 1)
                self.assertEqual(steps.payout(w) is not None, left)
                self.assertEqual(D(self.sheet.cash["internal_balance"]), D("51520" if left else "47000"))

    def test_money_gone_before_the_key_was_pressed_needs_no_waiting(self):
        w = self.begin("51520", "1520", stage="真金階段", size="46000")
        self.platform = D("46000")
        self.answers(("yes", {}))
        self.pay()
        self.assertIsNone(steps.payout(w))
        self.assertEqual(D(self.sheet.cash["internal_balance"]), D("46000"))
        self.assertEqual(self.end(), ("", "", ""))
        self.assertEqual(len(self.said), 2, self.said)          # (達標, 重新開始)

    def test_balance_that_drops_asks_only_about_the_payout(self):
        """隔天讀到餘額少了：只問「出金完成了嗎？」，不再問初始餘額；回答前不寫回。"""
        w = self.begin("51520", "1520", stage="真金階段", size="46000")
        self.answers(("yes", {}), ("", {}), ("yes", {}))
        self.pay()
        self.ui().pop("day_start_balance")                      # the next trading day
        self.ui().pop("pnl_changed_day", None)
        self.platform = D("46000")
        with patch.object(w, "_ask_overnight_day_start") as overnight:
            w.read_sheet()
            self.run_until_idle()
            self.wait_for(lambda: len(self.asked) == 2)
            self.assertEqual(self.asked[-1][0], "出金完成了嗎？")
            self.assertEqual(self.sheet.writes, [])
            w.read_sheet()                                      # 「還沒」: the same balance is not asked again
            self.run_until_idle()
            self.assertEqual(len(self.asked), 2)
            w.fill_both()                                       # only an entry does
            self.run_until_idle()
        overnight.assert_not_called()
        self.assertEqual({key: D(text) for key, text in self.sheet.cash.items()},
                         {"internal_balance": D("46000"), "daily_pnl": D("0")})
        self.assertEqual(w._day_start_record()[0], D("46000"))

    def wait_for(self, done, timeout=5):
        end = gui.time.monotonic() + timeout
        while not done() and gui.time.monotonic() < end:
            self.qtapp.processEvents()
            gui.time.sleep(0.01)
        self.assertTrue(done())

    def test_a_loss_of_today_stays_after_the_payout(self):
        w = self.begin("51520", "-400", stage="真金階段", size="46000")
        self.answers(("yes", {}), ("yes", {}))
        self.pay()
        self.platform = D("46000")
        w.fill_both()
        self.run_until_idle()
        self.assertEqual({key: D(text) for key, text in self.sheet.cash.items()},
                         {"internal_balance": D("46000"), "daily_pnl": D("-400")})
        self.assertEqual(w._day_start_record()[0], D("46400"))

    def test_a_loss_of_today_is_kept_over_the_goal_and_without_a_sheet_read(self):
        """(over the goal the day is never marked; after a 503 nothing is known
        of the sheet: the loss of 400 was gone both times)"""
        w = self.begin("51520", "-400", stage="真金階段", size="46000")
        self.ui().pop("pnl_changed_day", None)
        self.answers(("yes", {}), ("yes", {}))
        self.pay()
        with patch.object(w, "_cash_reference_values", return_value=(None, None)):
            self.assertEqual(steps._kept_loss(w, D("51520")), D("-400"))
            self.ui()["pnl_changed_day"] = w._trading_day_now()
            kept = self.ui().pop("day_start_balance")
            self.assertIsNone(steps._kept_loss(w, D("51520")))
            steps.ask_done(w)                                   # not known: read first
            self.assertIn("重新讀取", self.shown[-1][1])
            self.assertIsNotNone(steps.payout(w))
        self.ui()["day_start_balance"] = kept
        self.platform = D("46000")
        w.fill_both()
        self.run_until_idle()
        self.assertEqual(self.cash(), (D("46000"), D("-400")))

    def test_amount_can_be_changed_or_taken_back(self):
        w = self.begin("51520", "1520", stage="真金階段", size="46000")
        self.answers(("yes", {"amount": "1,000"}), ("yes", {"amount": "2000.5"}), ("other", {}))
        self.pay()
        self.assertEqual(self.end()[1], "扣款後從 50,520.00 開始")
        self.pay()
        self.assertEqual(self.end()[1], "扣款後從 49,519.50 開始")
        self.assertEqual(self.rows()["出金金額"]["value"], "1,000.00")
        self.pay()
        self.assertEqual(self.end(), ("account_goal", "可以出金了", "出金"))
        self.assertIsNone(steps.payout(w))

    def test_wrong_amounts_cannot_be_recorded(self):
        w = self.begin("51520", "1520", stage="真金階段", size="46000")

        def run(form):
            for text in ("", "0", "-5", "5520.01", "abc", "nan", "1.234"):
                with self.assertRaises(ValueError, msg=text):
                    form.apply_phone({"amount": text})
                self.assertEqual(self.asked_rows(form)["出金金額"]["value"], "5,520.00")    # (as before)
                form.box.findChildren(gui.QLineEdit)[0].setText(text)       # typed on the computer
                self.assertFalse(form.yes.isEnabled(), text)
                self.assertEqual(self.asked_rows(form)["出金後餘額"]["side"], "最多 5,520.00")
                form.apply_phone({"amount": "5,520.00"})
            form.apply_phone({"amount": "5,000"})
            self.assertEqual(self.asked_rows(form)["出金後餘額"]["side"], "還留 520.00 獲利")
            for fields in ({"other": "1"}, {"amount": 5}, {"amount": "1" * 41}):
                with self.assertRaises(ValueError):
                    form.apply_phone(fields)
            return ""
        with patch.object(steps.Form, "run", run):
            w.account_step_pressed("main")
        self.assertIsNone(steps.payout(w))

    def asked_rows(self, form):
        return {row["label"]: row for row in form.phone()["rows"]}

    def test_payout_belongs_to_its_account_and_its_profile(self):
        w = self.begin("51520", "1520", stage="真金階段", size="46000")
        self.answers(("yes", {}))
        self.pay()
        self.bind(NEW)
        self.assertIsNone(steps.payout(w))
        self.assertFalse(steps.blocks_entry(w))
        self.bind(OLD)
        self.assertIsNotNone(steps.payout(w))
        config = w.profiles.load_profile(w.profiles.active_name)
        w.profiles.create("另一個", config)
        other = w.profiles.load_profile("另一個")
        self.assertIsNone(steps.payout_in(other.get("ui"), ""), "新方案不能帶著別人的出金")

    def test_balance_of_another_profile_is_left_for_its_payout(self):
        w = self.begin("51520", "1520", stage="真金階段", size="46000")
        self.answers(("yes", {}))
        self.pay()
        name = w.profiles.active_name
        for value, kind in ((D("46000"), "payout"), (D("51520"), False)):
            self.assertEqual(w._write_profile_balance(name, value)[0], kind)
        self.assertEqual(self.sheet.writes, [])
        lines = w._platform_balance_lines([{"profile": name, "value": "46000", "kind": "payout"}], [])
        self.assertIn("等待出金", lines[0])
        item = {"profile": name, "value": "46000", "kind": "active", "last": "51520"}
        self.ui().pop("day_start_balance")
        self.assertEqual(w._day_start_offers([item]), ([], []))

    # ---- the real window
    def test_real_window_answers(self):
        w = self.begin("51520", "1520", stage="真金階段", size="46000")
        for press, answer in (("記下這筆", "yes"), ("取消", ""), (None, "")):
            form = steps.Form(w, "出金", "x", "note", "取消", "記下這筆")

            def act():
                button = next((b for b in form.box._buttons if b.text() == press), None)
                button.click() if button is not None else form.box.reject()
            QTimer.singleShot(0, form.box, act)
            self.assertEqual(form.run(), answer)
        self.assertIsNone(QApplication.activeModalWidget())


if __name__ == "__main__":
    unittest.main()
