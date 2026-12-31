"""兩邊平倉 / 休市平倉: exact clicks, profile selection, countdown window."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import itertools
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from trading_helper import close_both


class Abort:
    def guard(self):
        pass


class CloseCTraderTests(unittest.TestCase):
    def test_account_change_after_focus_prevents_any_close_click(self):
        clicks=[];verify=Mock(side_effect=[None,close_both.AutomationError('帳戶已變更')])
        with patch.object(close_both,'ctrader_close_all_state',return_value=((0,0,10,10),'Close 1')):
            with self.assertRaises(close_both.AutomationError):
                close_both.close_ctrader(Mock(),'main',{},list,lambda _:1,Abort(),
                    lambda *p:clicks.append(p),verify_account=verify)
        self.assertEqual(clicks,[])

    def test_account_change_at_final_confirmation_never_clicks_yes(self):
        clicks=[];verify=Mock(side_effect=[None,None,close_both.AutomationError('帳戶已變更')])
        with patch.object(close_both,'ctrader_close_all_state',return_value=((0,0,10,10),'Close 1')), \
             patch.object(close_both,'find_ctrader_confirmation',return_value={'yes':(20,20,30,30)}), \
             patch.object(close_both.time,'sleep'):
            with self.assertRaises(close_both.AutomationError):
                close_both.close_ctrader(Mock(),'main',{},list,lambda _:1,Abort(),
                    lambda *p:clicks.append(p),verify_account=verify)
        self.assertEqual(clicks,[(5,5)])

    def test_nothing_to_close_clicks_nothing(self):
        clicks = []
        with patch.object(close_both, "ctrader_close_all_state", return_value=((0, 0, 10, 10), "Nothing to close")):
            text = close_both.close_ctrader(Mock(), "main", {}, list, lambda h: 1, Abort(),
                                            lambda x, y: clicks.append((x, y)))
        self.assertEqual(clicks, [])
        self.assertIn("無持倉，已略過", text)

    def test_clicks_close_all_then_yes_and_verifies(self):
        clicks = []
        states = iter([((100, 100, 200, 120), "Close 2"),
                       ((100, 100, 200, 120), "Close 2"), (None, "Nothing to close")])
        with patch.object(close_both, "ctrader_close_all_state", side_effect=lambda w: next(states)), \
             patch.object(close_both, "find_ctrader_confirmation",
                          return_value={"yes": (300, 300, 340, 320), "cancel": None}), \
             patch.object(close_both.time, "sleep"):
            text = close_both.close_ctrader(Mock(), "main", {}, list, lambda h: 1, Abort(),
                                            lambda x, y: clicks.append((x, y)))
        self.assertEqual(clicks, [(150, 110), (320, 310)])
        self.assertIn("已平倉", text)


    def test_the_question_is_lifted_above_the_held_main_window_before_yes(self):
        """The main window really stays above everything since 2026-12-22: a
        question not tied to it would sit below, and Yes would miss it."""
        order = []
        states = iter([((100, 100, 200, 120), "Close 2"),
                       ((100, 100, 200, 120), "Close 2"), (None, "Nothing to close")])
        with patch.object(close_both, "ctrader_close_all_state", side_effect=lambda w: next(states)), \
             patch.object(close_both, "find_ctrader_confirmation",
                          return_value={"yes": (300, 300, 340, 320), "cancel": None, "window": 77}), \
             patch.object(close_both, "hold_on_top", side_effect=lambda handle: order.append(("lift", handle))), \
             patch.object(close_both.time, "sleep"):
            close_both.close_ctrader(Mock(), "main", {}, list, lambda h: 1, Abort(),
                                     lambda x, y: order.append((x, y)))
        self.assertEqual(order, [(150, 110), ("lift", 77), (320, 310)])

    def test_countdown_waits_before_the_final_yes_only(self):
        clicks, order = [], []
        states = iter([((100, 100, 200, 120), "Close 2"),
                       ((100, 100, 200, 120), "Close 2"), (None, "Nothing to close")])
        with patch.object(close_both, "ctrader_close_all_state", side_effect=lambda w: next(states)),              patch.object(close_both, "find_ctrader_confirmation",
                          return_value={"yes": (300, 300, 340, 320), "cancel": None}),              patch.object(close_both.time, "sleep"):
            close_both.close_ctrader(Mock(), "main", {}, list, lambda h: 1, Abort(),
                                     lambda x, y: (clicks.append((x, y)), order.append("click")),
                                     before_click=lambda: order.append("zero"))
        self.assertEqual(order, ["click", "zero", "click"])   # close-all, wait, yes


class CtraderNoButtonTests(unittest.TestCase):
    def test_no_readable_close_all_button_never_clicks_a_remembered_spot(self):
        clicks = []
        controller = Mock()
        with patch.object(close_both, "ctrader_close_all_state", return_value=(None, "Close 2")):
            text = close_both.close_ctrader(controller, "main", {"bulk_close_button": {"x": 1}}, list,
                                            lambda h: 1, Abort(), lambda x, y: clicks.append((x, y)))
        self.assertIn("需確認", text)
        self.assertEqual(clicks, [])
        controller.click.assert_not_called()


class CtraderPositionsTabTests(unittest.TestCase):
    def test_other_tab_open_switches_to_positions_then_closes(self):
        clicks = []
        states = iter([(None, ""), (None, ""), ((100, 100, 200, 120), "Close 2"),
                       (None, "Nothing to close")])
        with patch.object(close_both, "ctrader_close_all_state", side_effect=lambda w: next(states)),              patch.object(close_both, "select_ctrader_positions_tab", return_value=True) as tab,              patch.object(close_both, "find_ctrader_confirmation",
                          return_value={"yes": (300, 300, 340, 320), "cancel": None}),              patch.object(close_both.time, "sleep"):
            text = close_both.close_ctrader(Mock(), "main", {}, list, lambda h: 1, Abort(),
                                            lambda x, y: clicks.append((x, y)))
        tab.assert_called_once()
        self.assertEqual(clicks, [(150, 110), (320, 310)])
        self.assertIn("已平倉", text)

    def test_button_already_readable_does_not_touch_tabs(self):
        states = iter([((100, 100, 200, 120), "Close 2")] * 2 + [(None, "Nothing to close")])
        with patch.object(close_both, "ctrader_close_all_state", side_effect=lambda w: next(states)),              patch.object(close_both, "select_ctrader_positions_tab") as tab,              patch.object(close_both, "find_ctrader_confirmation",
                          return_value={"yes": (300, 300, 340, 320), "cancel": None}),              patch.object(close_both.time, "sleep"):
            close_both.close_ctrader(Mock(), "main", {}, list, lambda h: 1, Abort(), lambda x, y: None)
        tab.assert_not_called()


class CloseMt5Tests(unittest.TestCase):
    def test_greyed_item_means_no_positions_and_is_not_clicked(self):
        clicks, keys = [], []
        with patch.object(close_both, "open_mt5_context"), \
             patch.object(close_both, "hover_mt5_bulk_actions"), \
             patch.object(close_both, "find_mt5_menu_item", return_value=(10, 10, 50, 30)), \
             patch.object(close_both, "last_mt5_match_enabled", return_value=False):
            text = close_both.close_mt5(Mock(), "main", {"position_order_row": {"x": 1}}, lambda h: 1,
                                        Abort(), lambda x, y: clicks.append((x, y)), keys.append)
        self.assertEqual(clicks, [])
        self.assertEqual(keys, ["esc"] * 3)
        self.assertIn("無持倉，已略過", text)

    def test_greyed_item_after_seeing_positions_needs_a_check(self):
        # The read just before saw 2 positions: a greyed menu is NOT 「無持倉」.
        controller = Mock()
        with patch.object(close_both, "open_mt5_context"), \
             patch.object(close_both, "hover_mt5_bulk_actions"), \
             patch.object(close_both, "find_mt5_menu_item", return_value=(10, 10, 50, 30)), \
             patch.object(close_both, "last_mt5_match_enabled", return_value=False), \
             patch.object(close_both.time, "sleep"):
            text = close_both.close_mt5(controller, "main",
                                        {"position_order_row": {"x": 1}, "trade_tab": {"x": 2}},
                                        lambda h: 1, Abort(), lambda x, y: None, lambda k: None,
                                        read_positions=lambda: ["p1", "p2"])
        self.assertIn("需確認", text)
        self.assertIn("讀到 2 筆持倉", text)
        self.assertNotIn("無持倉", text)
        controller.click.assert_called_once_with(controller.focus.return_value, {"x": 2})   # 交易 tab first

    def test_clicks_close_all_item(self):
        clicks = []
        with patch.object(close_both, "open_mt5_context"), \
             patch.object(close_both, "hover_mt5_bulk_actions"), \
             patch.object(close_both, "find_mt5_menu_item", return_value=(10, 10, 50, 30)), \
             patch.object(close_both, "last_mt5_match_enabled", return_value=True):
            close_both.close_mt5(Mock(), "main", {"position_order_row": {"x": 1}}, lambda h: 1,
                                 Abort(), lambda x, y: clicks.append((x, y)), lambda k: None)
        self.assertEqual(clicks, [(30, 20)])

    def test_missing_calibration_is_reported(self):
        self.assertIn("全部平倉按鈕", close_both.missing_calibration("cTrader", {}))
        self.assertIn("持倉列表", close_both.missing_calibration("MT5", {}))
        self.assertEqual(close_both.missing_calibration("MT5", {"position_order_row": {"x": 1}}), "")


class RestCloseTimeTests(unittest.TestCase):
    def test_next_time_is_rest_start_minus_chosen_minutes(self):
        from trading_helper.gui import next_rest_close_time, rest_close_minutes
        data = {"ui": {"rest_close_minutes": 15}}
        self.assertEqual(rest_close_minutes(data), 15)
        self.assertEqual(rest_close_minutes({"ui": {"rest_close_minutes": 7}}), 7)      # custom
        self.assertEqual(rest_close_minutes({"ui": {"rest_close_minutes": 999}}), 15)   # out of range
        self.assertEqual(rest_close_minutes({}), 15)
        now = datetime(2026, 11, 24, 0, 0, tzinfo=timezone(timedelta(hours=8)))  # Tue 00:00 Taipei (winter)
        when = next_rest_close_time(data, now)
        self.assertEqual(when.astimezone(timezone(timedelta(hours=8))).strftime("%H:%M"), "05:45")



import test_compact_followup_controls as fixtures  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from trading_helper import gui  # noqa: E402


class CloseBothConfirmationTests(unittest.TestCase):
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def ready_plan(self):
        return patch.object(self.w, "_close_both_sides_plan",
                            return_value=([("internal", "場內", "cTrader", {}), ("external", "場外", "MT5", {})], []))

    def answer(self, *labels):
        """Each confirmation clicks the button with the given text (None = ✕)."""
        answers = iter(labels)

        def exec_(box):
            label = next(answers)
            box._clicked_button = next((b for b in box._buttons if b.text() == label), None)
            return 0
        return patch.object(gui.ThemedMessageBox, "exec", exec_)

    def loaded_selection(self):
        from trading_helper.close_selection import apply_selection
        w=self.w;box=w._close_selection_dialog;config=w._profile_config(w.profiles.active_name)
        sides=[dict(role=role,label=label,platform=platform,directions=['BUY' if role=='internal' else 'SELL'],account_key=(platform,'offline',''))
               for role,label,platform in [('internal','場內',w.internal_platform.currentText()),('external','場外',w.external_platform.currentText())]
               if platform in ('cTrader','MT5')]
        apply_selection(w,dict(box=box,day=w._trading_day_now(),rows=[dict(name=w.profiles.active_name,config=config,sides=sides,enabled=True,unread=[])],unknown=[]))
        QApplication.processEvents();return box

    def test_main_button_exists_and_needs_one_confirmation(self):
        self.assertEqual(self.w.close_both_button.text(),'兩邊平倉')
        with self.ready_plan(),patch.object(self.w,'_start') as start:
            self.w.close_both_sides();box=self.loaded_selection();box.reject()
            self.assertEqual([c.args[0] for c in start.call_args_list],['讀取平倉方案'])
            self.w.close_both_sides();box=self.loaded_selection();box.execute_button.click()
            self.assertEqual([c.args[0] for c in start.call_args_list],['讀取平倉方案','讀取平倉方案','兩邊平倉'])

    def test_other_device_or_none_side_is_left_out_of_the_plan(self):
        w = self.w
        w.store.data["platforms"]["cTrader"]["points"]["bulk_close_button"] = {"x": 1, "y": 1}
        w.internal_platform.setCurrentText("cTrader")
        for other in ("其他裝置", "無"):
            w.external_platform.setCurrentText(other)
            plan, problems = w._close_both_sides_plan()
            self.assertEqual([row[0] for row in plan], ["internal"], other)
            self.assertEqual(problems, [])

    def test_other_device_counts_down_none_closes_at_once(self):
        w=self.w;plan=([('internal','場內','cTrader',{})],[])
        w.internal_platform.setCurrentText('cTrader')
        for other,expected in [('其他裝置',w.entry_countdown_seconds()),('無',0)]:
            w.external_platform.setCurrentText(other)
            with patch.object(w,'_close_both_sides_plan',return_value=plan),patch.object(w,'_start') as start,patch.object(w,'_run_close_both') as run:
                w.close_both_sides();box=self.loaded_selection();box.execute_button.click()
                self.assertEqual(start.call_args.args[0],'兩邊平倉');start.call_args.args[1]()
                self.assertEqual(run.call_args.kwargs['countdown'],expected)

    def test_result_names_one_side_and_reaches_the_phone(self):
        w = self.w
        for sides, phone, title in ((1, True, "平倉結果"), (2, False, "兩邊平倉結果")):
            w._close_both_sides_shown, w._close_both_phone = sides, phone
            with patch.object(gui.ThemedMessageBox, "information") as info,                  patch.object(w, "_push_trade_message") as push, \
                 patch.object(w, "_balance_after_close_both"):
                w._show_close_both_result("場內 cTrader：已平倉，畫面顯示沒有持倉。")
                QApplication.processEvents()   # the balance read after it stays patched
                w._send_close_push()           # (told with the balance, or after 28 s)
            info.assert_not_called()
            push.assert_called_once()
            self.assertEqual(push.call_args.args[0], title)
            self.assertIn('場內已平倉',push.call_args.args[1])
            self.assertIn(title,w.balance_same_note['text'])
            self.assertTrue(w._entry_success_toast.isVisible())

    def test_nothing_to_close_never_counts_down(self):
        w = self.w
        plan = [("internal", "場內", "cTrader", {})]
        with patch.object(gui, "_bound_broker_main", return_value="main"),              patch.object(close_both, "ctrader_close_all_state", return_value=(None, "Nothing to close")),              patch.object(w, "_run_close_both_sides") as sides:
            with self.assertRaises(gui.AutomationError):
                w._run_close_both(plan, countdown=5)
        sides.assert_not_called()
        self.assertIsNone(w.entry_countdown_deadline)

    def test_countdown_clicks_at_zero(self):
        import time as _time
        w = self.w
        plan = [("internal", "場內", "cTrader", {})]
        seen = {}

        def sides(_plan, _results, before_click):
            seen["ready"] = _time.monotonic()
            before_click()
            seen["zero"] = _time.monotonic()
        with patch.object(gui, "_bound_broker_main", return_value="main"),              patch.object(close_both, "ctrader_close_all_state", return_value=(None, "Close 1")),              patch.object(w, "_run_close_both_sides", side_effect=sides),              patch.object(type(w), "ENTRY_CLICK_LEAD", 0.2):
            begun = _time.monotonic()
            w._run_close_both(plan, countdown=0.5)
        self.assertGreaterEqual(seen["zero"] - begun, 0.48)
        self.assertLess(seen["ready"] - begun, 0.45)        # prepared before zero
        self.assertIsNone(w.entry_countdown_deadline)

    def test_missing_calibration_stops_before_any_close(self):
        with patch.object(self.w,'_close_both_sides_plan',return_value=([],['場內：cTrader 還沒校準'])),patch.object(gui.ThemedMessageBox,'warning') as warning,patch.object(self.w,'_start') as start:
            self.w.close_both_sides();box=self.loaded_selection();box.execute_button.click()
            warning.assert_called_once()
            self.assertEqual([c.args[0] for c in start.call_args_list],['讀取平倉方案'])

    def test_rest_close_countdown_cancel_and_timeout(self):
        with self.answer("取消這次（30）"), patch.object(self.w, "run_rest_close") as close:
            self.w._start_rest_close_countdown()
        close.assert_not_called()

        def run_out(box):
            box._clicked_button = None
            return 1
        with patch.object(gui.ThemedMessageBox, "exec", run_out), \
             patch.object(self.w, "run_rest_close") as close:
            self.w._start_rest_close_countdown(seconds=0, schemes=["測試"])
        close.assert_called_once_with(["測試"])

    def test_settings_offer_15_30_45_60_and_custom(self):
        self.w.store.data["ui"]["rest_close_minutes"] = 20
        with patch.object(self.w, "save_config"):
            dialog = gui.RestCloseSettingsDialog(self.w)
            self.addCleanup(dialog.close)
            picker = dialog.minutes_picker
            labels = [a.text() for a in picker.actions_by_value.values()]
            self.assertEqual(labels, ["15 分鐘", "30 分鐘", "45 分鐘", "1 小時", "自訂"])
            self.assertEqual(picker.text(), "自訂")
            self.assertEqual(dialog.custom_input.text(), "20")
            # 「休市前 [20] 分鐘 · 下次 … 平倉」, no 「（台北）」.
            self.assertFalse(dialog.custom_before.isHidden())
            self.assertFalse(dialog.custom_after.isHidden())
            self.assertEqual(dialog.custom_input.alignment() & gui.Qt.AlignHCenter, gui.Qt.AlignHCenter)
            self.assertTrue(dialog.run_label.text().startswith("· 下次 "))
            self.assertNotIn("台北", dialog.run_label.text())
            picker.actions_by_value[45].trigger()
            self.assertEqual(self.w.store.data["ui"]["rest_close_minutes"], 20)   # not applied yet
            self.assertEqual(dialog.draft_minutes, 45)
            self.assertEqual(picker.text(), "45 分鐘")
            self.assertTrue(dialog.custom_input.isHidden())
            self.assertIn("下次", dialog.run_label.text())
            # Both pickers are the same arrow drop-down.
            self.assertIsInstance(dialog.countdown_picker, gui.SmallDisclosureButton)
            dialog.countdown_picker.actions_by_value[20].trigger()
            self.assertEqual(self.w.store.data["ui"]["entry_countdown_seconds"], 20)

    def test_custom_takes_minutes_or_a_clock_time(self):
        taipei = timezone(timedelta(hours=8))
        now = datetime(2026, 11, 25, 1, 0, tzinfo=taipei)    # winter rest 06:00
        self.assertEqual(gui.rest_close_minutes_from_text("20", now), 20)
        self.assertEqual(gui.rest_close_minutes_from_text("05:40", now), 20)
        self.assertEqual(gui.rest_close_minutes_from_text("05：15", now), 45)
        for bad in ("0", "241", "07:00", "abc", "25:00", ""):
            self.assertIsNone(gui.rest_close_minutes_from_text(bad, now), bad)
        self.w.store.data["ui"]["rest_close_minutes"] = 15
        with patch.object(self.w, "save_config"), \
             patch.object(gui, "rest_close_minutes_from_text", return_value=25):
            dialog = gui.RestCloseSettingsDialog(self.w)
            self.addCleanup(dialog.close)
            dialog.show()
            dialog.minutes_picker.actions_by_value[None].trigger()
            dialog.custom_input.setText("05:35")
            dialog._save_custom_text()
            dialog.draft_minutes = None
        self.assertEqual(dialog._shown_minutes(), 15)
        self.assertEqual(self.w.store.data["ui"]["rest_close_minutes"], 15)

    def test_a_time_after_that_nights_early_rest_is_refused(self):
        """12-24 the market rests at 02:45: 「03:00」 used to become 180 minutes
        (the usual 06:00) and that night everything was closed at 23:45."""
        taipei = timezone(timedelta(hours=8))
        now = datetime(2026, 12, 24, 22, 0, tzinfo=taipei)
        rests = gui.rest_starts_for({}, now)
        self.assertIn(datetime(2026, 12, 25, 2, 45, tzinfo=taipei), rests)
        for text in ("03:00", "05:40", "05：40", "02:45"):
            self.assertIsNone(gui.rest_close_minutes_from_text(text, now, rests), text)
            self.assertIn("12/25 是 02:45 休市", gui.rest_close_too_late(text, now, rests))
        for text, minutes in (("02:07", 38), ("20", 20), ("180", 180), ("23:45", 180)):
            self.assertEqual(gui.rest_close_minutes_from_text(text, now, rests), minutes, text)
            self.assertEqual(gui.rest_close_too_late(text, now, rests), "")
        # A usual night is as before, only the refusal says why.
        now = datetime(2026, 12, 28, 22, 0, tzinfo=taipei)
        rests = gui.rest_starts_for({}, now)
        for text, minutes in (("05:40", 20), ("02:00", 240), ("01:59", None), ("06:30", None)):
            self.assertEqual(gui.rest_close_minutes_from_text(text, now, rests), minutes, text)
        self.assertIn("12/29 是 06:00 休市，填 06:30 會來不及", gui.rest_close_too_late("06:30", now, rests))

    def test_the_settings_window_says_it_and_keeps_the_old_time(self):
        self.w.store.data["ui"]["rest_close_minutes"] = 20
        taipei = timezone(timedelta(hours=8))
        early = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(hours=3)
        if early.astimezone(taipei).date() != (early + timedelta(minutes=30)).astimezone(taipei).date():
            early -= timedelta(hours=1)                 # (run at 20:30-21:00: no rest starts just before midnight)
        late = f"{(early + timedelta(minutes=30)).astimezone(taipei):%H:%M}"
        with patch.object(self.w, "save_config") as saved, patch.object(gui, "rest_starts_for", return_value=[early]):
            dialog = gui.RestCloseSettingsDialog(self.w)
            self.addCleanup(dialog.close)
            dialog.show()
            dialog.minutes_picker.actions_by_value[None].trigger()
            for box, save in ((dialog.custom_input, dialog._save_custom_text), (dialog.time_input, dialog._save_custom_time)):
                dialog.custom_error.hide()
                box.setText(late)
                save()
                self.assertFalse(dialog.custom_error.isHidden())
                self.assertIn(f"填 {late} 會來不及平倉，沒有套用", dialog.custom_error.text())
                self.assertIsNone(dialog.draft_minutes)
            saved.assert_not_called()
        self.assertEqual(self.w.store.data["ui"]["rest_close_minutes"], 20)

    def test_custom_minutes_and_time_follow_each_other(self):
        self.w.store.data["ui"]["rest_close_minutes"] = 20
        when = datetime(2026, 12, 1, 5, 40, tzinfo=timezone(timedelta(hours=8)))
        with patch.object(self.w, "save_config"), \
             patch.object(gui, "next_rest_close_time",
                          side_effect=lambda data, _now: when + timedelta(
                              minutes=20 - data["ui"]["rest_close_minutes"])):
            dialog = gui.RestCloseSettingsDialog(self.w)
            self.addCleanup(dialog.close)
            self.assertFalse(dialog.time_input.isHidden())
            self.assertEqual(dialog.time_input.text(), "05:40")
            self.assertEqual(dialog.run_label.text(), "· 下次 12/01")
            dialog.custom_input.setText("30")
            dialog._save_custom_text()
            self.assertEqual(dialog.time_input.text(), "05:30")
            with patch.object(gui, "rest_close_minutes_from_text", return_value=45) as parse:
                dialog.time_input.setText("05:15")
                dialog._save_custom_time()
            parse.assert_called_once()
            self.assertEqual(dialog.draft_minutes, 45)
            self.assertEqual(dialog.custom_input.text(), "45")
            self.assertEqual(dialog.time_input.text(), "05:15")
            dialog.time_input.setText("20")             # not a time: nothing changes
            dialog._save_custom_time()
            self.assertFalse(dialog.custom_error.isHidden())
            self.assertEqual(dialog.draft_minutes, 45)
            self.assertEqual(self.w.store.data["ui"]["rest_close_minutes"], 20)
            # A preset hides both boxes.
            dialog.minutes_picker.actions_by_value[30].trigger()
            self.assertTrue(dialog.time_input.isHidden())
            dialog.draft_minutes = None

    def test_apply_the_time_to_ticked_or_all_schemes(self):
        active = self.w.profiles.active_name
        self.w.store.data["ui"].update(rest_close_minutes=20, rest_close_enabled=True)
        stored = self.w.profiles.data["profiles"]
        for name, on in (("甲", True), ("乙", False)):
            stored[name] = {"ui": {"rest_close_enabled": on, "rest_close_minutes": 60}}
            self.addCleanup(stored.pop, name, None)
        answers = []

        def answer(box):
            buttons = {b.text(): b for b in box._buttons}
            box._clicked_button = buttons.get(answers.pop(0)) if answers else None
            box.clickedButton = lambda: box._clicked_button
            return 0
        with patch.object(self.w.profiles, "names", return_value=[active, "甲", "乙"]), \
             patch.object(self.w.profiles, "load_profile", side_effect=lambda n: stored[n]), \
             patch.object(self.w.profiles, "save"), \
             patch.object(self.w, "save_config"), \
             patch.object(gui.ThemedMessageBox, "exec", answer):
            dialog = gui.RestCloseSettingsDialog(self.w)
            self.addCleanup(dialog.close)
            # One button, no drop-down: 乙 is not ticked → 「套用勾選項目」.
            self.assertIsInstance(dialog.apply_button, gui.QPushButton)
            self.assertEqual(dialog.apply_button.text(), "套用勾選項目")
            dialog.minutes_picker.actions_by_value[45].trigger()
            self.assertEqual(self.w.store.data["ui"]["rest_close_minutes"], 20)  # draft only
            answers.append("取消")
            dialog.apply_button.click()
            self.assertEqual(self.w.store.data["ui"]["rest_close_minutes"], 20)
            self.assertEqual(stored["甲"]["ui"]["rest_close_minutes"], 60)
            answers.append("套用")
            dialog.apply_button.click()
            self.assertEqual(self.w.store.data["ui"]["rest_close_minutes"], 45)   # this 方案 too
            self.assertEqual(stored["甲"]["ui"]["rest_close_minutes"], 45)
            self.assertEqual(stored["乙"]["ui"]["rest_close_minutes"], 60)       # not ticked
            self.assertIsNone(dialog.draft_minutes)
            # Every 方案 ticked → 「套用全部項目」.
            stored["乙"]["ui"]["rest_close_enabled"] = True
            dialog._refresh_next()
            self.assertEqual(dialog.apply_button.text(), "套用全部項目")

    def test_changed_time_shows_apply_dot_and_asks_before_closing(self):
        active = self.w.profiles.active_name
        self.w.store.data["ui"].update(rest_close_minutes=30, rest_close_enabled=True)
        stored = self.w.profiles.data["profiles"]
        stored["甲"] = {"ui": {"rest_close_enabled": True, "rest_close_minutes": 30}}
        self.addCleanup(stored.pop, "甲", None)
        answers, asked = [], []

        def answer(box):
            asked.append([b.text() for b in box._buttons])
            buttons = {b.text(): b for b in box._buttons}
            box._clicked_button = buttons.get(answers.pop(0)) if answers else None
            box.clickedButton = lambda: box._clicked_button
            return 0
        with patch.object(self.w.profiles, "names", return_value=[active, "甲"]), \
             patch.object(self.w.profiles, "load_profile", side_effect=lambda n: stored[n]), \
             patch.object(self.w.profiles, "save"), \
             patch.object(self.w, "save_config"), \
             patch.object(gui.ThemedMessageBox, "exec", answer):
            dialog = gui.RestCloseSettingsDialog(self.w)
            dialog.show()
            self.assertTrue(dialog.apply_dot.isHidden())
            dialog.minutes_picker.actions_by_value[45].trigger()
            self.assertFalse(dialog.apply_dot.isHidden())
            # Back to the saved time: nothing to apply.
            dialog.minutes_picker.actions_by_value[30].trigger()
            self.assertTrue(dialog.apply_dot.isHidden())
            dialog.minutes_picker.actions_by_value[45].trigger()
            # ✕ on 「還沒套用」: stay in 設定.
            answers.append(None)
            dialog.accept()
            self.assertEqual(asked, [["套用全部項目", "不套用"]])
            self.assertTrue(dialog.isVisible())
            # 「套用全部項目」 there: applied straight away (no second question), then closed.
            answers.append("套用全部項目")
            dialog.accept()
            self.assertEqual(len(asked), 2)
            self.assertEqual(self.w.store.data["ui"]["rest_close_minutes"], 45)
            self.assertEqual(stored["甲"]["ui"]["rest_close_minutes"], 45)
            self.assertFalse(dialog.isVisible())
            # 不套用: closed, nothing changed.
            dialog = gui.RestCloseSettingsDialog(self.w)
            dialog.show()
            dialog.minutes_picker.actions_by_value[15].trigger()
            answers.append("不套用")
            dialog.accept()
            self.assertFalse(dialog.isVisible())
            self.assertEqual(self.w.store.data["ui"]["rest_close_minutes"], 45)
            self.assertEqual(stored["甲"]["ui"]["rest_close_minutes"], 45)

    def test_every_scheme_is_listed_with_its_own_checkbox(self):
        active = self.w.profiles.active_name
        other = dict(self.w.store.data, ui=dict(self.w.store.data["ui"], rest_close_enabled=False,
                                                rest_close_minutes=30))
        self.w.profiles.data["profiles"]["別的方案"] = {"ui": {"rest_close_enabled": False}}
        self.addCleanup(self.w.profiles.data["profiles"].pop, "別的方案", None)
        with patch.object(self.w.profiles, "names", return_value=[active, "別的方案"]), \
             patch.object(self.w.profiles, "load_profile", return_value=other), \
             patch.object(self.w.profiles, "save") as saved, \
             patch.object(self.w, "save_config"), \
             patch.object(self.w, "_confirm_rest_close_enable", return_value=True):
            dialog = gui.RestCloseSettingsDialog(self.w)
            self.addCleanup(dialog.close)
            self.assertEqual(set(dialog.profile_checks), {active, "別的方案"})
            dialog.profile_checks["別的方案"].setChecked(True)
            saved.assert_called()
            self.assertTrue(self.w.profiles.data["profiles"]["別的方案"]["ui"]["rest_close_enabled"])
            # The open 方案 goes through the main-window checkbox.
            dialog.profile_checks[active].setChecked(True)
            self.assertTrue(self.w.rest_close_checkbox.isChecked())
            self.assertTrue(self.w.store.data["ui"]["rest_close_enabled"])
        self.w.store.data["ui"]["rest_close_enabled"] = False

    def test_rest_close_runs_once_and_only_in_its_window(self):
        self.w.store.data["ui"]["rest_close_enabled"] = True
        self.w.store.data["ui"]["rest_close_minutes"] = 10
        due = datetime(2026, 11, 25, 5, 50, tzinfo=timezone(timedelta(hours=8)))  # Wed, winter rest 06:00
        with patch.object(self.w, "_start_rest_close_countdown") as countdown:
            self.w._check_rest_close(due - timedelta(minutes=1))
            self.w._check_rest_close(due + timedelta(seconds=10))
            self.w._check_rest_close(due + timedelta(seconds=40))
            self.w._check_rest_close(due + timedelta(minutes=5))
        countdown.assert_called_once()
        self.w.store.data["ui"]["rest_close_enabled"] = False

    def test_cancelled_rest_close_runs_again_when_time_moved_later(self):
        # 「取消這次」, then the user moves the time 5 minutes later: that new
        # time still runs; the old time never runs twice.
        self.w.store.data["ui"]["rest_close_enabled"] = True
        self.w.store.data["ui"]["rest_close_minutes"] = 10
        due = datetime(2026, 11, 25, 5, 50, tzinfo=timezone(timedelta(hours=8)))
        with patch.object(self.w, "_start_rest_close_countdown") as countdown:
            self.w._check_rest_close(due + timedelta(seconds=5))
            self.assertEqual(countdown.call_count, 1)
            self.w.store.data["ui"]["rest_close_minutes"] = 5
            self.w._check_rest_close(due + timedelta(seconds=30))  # old time, same rest
            self.assertEqual(countdown.call_count, 1)
            self.w._check_rest_close(due + timedelta(minutes=5, seconds=5))
            self.assertEqual(countdown.call_count, 2)
            self.w._check_rest_close(due + timedelta(minutes=5, seconds=40))
            self.assertEqual(countdown.call_count, 2)
        self.w.store.data["ui"]["rest_close_enabled"] = False

    def _rest_due(self):
        from trading_helper.close_inventory import CloseInventory
        self.w._close_inventory = CloseInventory(self.w)       # never started: no reading
        self.addCleanup(lambda: delattr(self.w, "_close_inventory"))
        self.w.store.data["ui"]["rest_close_enabled"] = True
        self.w.store.data["ui"]["rest_close_minutes"] = 10
        self.addCleanup(lambda: self.w.store.data["ui"].__setitem__("rest_close_enabled", False))
        return datetime(2026, 11, 25, 5, 50, tzinfo=timezone(timedelta(hours=8)))

    def _remember(self, result):
        name = self.w.profiles.active_name
        self.w._close_inventory.cache.remember(
            name, self.w._profile_config(name), self.w._trading_day_now(), result)

    def test_rest_close_skips_countdown_when_known_to_hold_nothing(self):
        due = self._rest_due()
        self._remember(dict(rows=[], unknown=[]))
        with patch.object(self.w, "_start_rest_close_countdown") as countdown, \
             patch("trading_helper.gui.flash_toast") as toast:
            self.w._check_rest_close(due + timedelta(seconds=5))
        countdown.assert_not_called()
        self.assertIn("沒有持倉", toast.call_args.args[1])

    def test_rest_close_counts_down_when_holding_or_not_sure(self):
        due = self._rest_due()
        name = self.w.profiles.active_name
        self._remember(dict(rows=[dict(name=name, sides=[])], unknown=[]))
        with patch.object(self.w, "_start_rest_close_countdown") as countdown:
            self.w._check_rest_close(due + timedelta(seconds=5))
        countdown.assert_called_once_with(schemes=[name])
        # Not read lately: never assumed empty.
        self.w._close_inventory.cache.records.clear()
        self.w._rest_close_done.clear()
        with patch.object(self.w, "_start_rest_close_countdown") as countdown:
            self.w._check_rest_close(due + timedelta(seconds=5))
        countdown.assert_called_once()

    def test_positions_are_read_just_before_the_run_time(self):
        due = self._rest_due()
        inventory = self.w._close_inventory
        inventory.running, inventory.last_read = False, -1e9
        with patch.object(inventory, "tick") as tick, \
             patch.object(self.w, "_start_rest_close_countdown") as countdown:
            self.w._check_rest_close(due - timedelta(minutes=2))
            tick.assert_not_called()
            self.w._check_rest_close(due - timedelta(seconds=30))
        tick.assert_called_once_with(force=True)
        countdown.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class Mt5CloseReadbackTests(unittest.TestCase):
    def run_close(self, reads):
        reads = iter(reads)
        with patch.object(close_both, "open_mt5_context"), \
             patch.object(close_both, "hover_mt5_bulk_actions"), \
             patch.object(close_both, "find_mt5_menu_item", return_value=(10, 10, 50, 30)), \
             patch.object(close_both, "last_mt5_match_enabled", return_value=True), \
             patch.object(close_both.time, "sleep"), \
             patch.object(close_both.time, "monotonic", side_effect=itertools.count(0, 0.5)):
            return close_both.close_mt5(Mock(), "main", {"position_order_row": {"x": 1}}, lambda h: 1,
                                        Abort(), lambda x, y: None, lambda k: None,
                                        read_positions=lambda: next(reads))

    def test_empty_position_list_confirms_the_close(self):
        self.assertIn("已平倉", self.run_close([("p1",), ()]))

    def test_positions_still_open_are_reported(self):
        self.assertIn("還讀到 2 筆", self.run_close([("p1", "p2")] * 100))


class CloseBothButtonsLookTests(CloseBothConfirmationTests):
    def test_one_box_with_red_button_defaulting_to_cancel(self):
        with self.ready_plan(),patch.object(self.w,'_start') as start:
            self.w.close_both_sides();box=self.loaded_selection()
            buttons={b.text():b for b in box._buttons}
            self.assertTrue(buttons['立即兩邊平倉'].property('danger'))
            self.assertTrue(buttons['取消'].isDefault())
            buttons['取消'].click()
            self.assertEqual([c.args[0] for c in start.call_args_list],['讀取平倉方案'])


class MultiSchemeRestCloseTests(CloseBothConfirmationTests):
    def test_every_scheme_with_rest_close_on_runs_even_when_not_open(self):
        active = self.w.profiles.active_name
        other = dict(self.w.store.data, ui=dict(self.w.store.data["ui"], rest_close_enabled=True,
                                                rest_close_minutes=30))
        self.w.store.data["ui"]["rest_close_enabled"] = False
        with patch.object(self.w.profiles, "names", return_value=[active, "別的方案"]), \
             patch.object(self.w.profiles, "load_profile", return_value=other):
            schedule = self.w.rest_close_schedule()
            self.assertEqual([row[1] for row in schedule], ["別的方案"])
            due = schedule[0][0]
            with patch.object(self.w, "_start_rest_close_countdown") as countdown:
                self.w._check_rest_close(due + timedelta(seconds=5))
            countdown.assert_called_once_with(schemes=["別的方案"])

    def test_other_scheme_is_closed_with_its_own_bindings(self):
        other = dict(self.w.store.data, ui=dict(self.w.store.data["ui"], rest_close_enabled=True,
                                                rest_close_all={"internal": True, "external": False},
                                                internal_platform="cTrader"))
        with patch.object(self.w.profiles, "names", return_value=["別的方案"]), \
             patch.object(self.w.profiles, "load_profile", return_value=other), \
             patch.object(self.w, "_close_both_sides_plan",
                          return_value=([("internal", "場內", "cTrader", {})], [])) as plan, \
             patch.object(self.w, "_start") as start:
            self.w.run_rest_close(["別的方案"])
        self.assertIs(plan.call_args.kwargs["config"], other)
        start.assert_called_once()

    def test_rest_close_always_plans_both_sides(self):
        # An old one-sided choice no longer limits 休市平倉: both sides close.
        self.w.store.data["ui"]["rest_close_all"] = {"internal": False, "external": False}
        plan, _ = self.w._close_both_sides_plan(rest_scope=True)
        self.assertEqual([row[0] for row in plan], ["internal", "external"])

    def test_auto_adjust_sl_is_shared_by_all_schemes(self):
        with patch.object(self.w.profiles, "save"), patch.object(self.w, "save_config"), \
             patch.object(gui.ThemedMessageBox, "exec",
                          lambda box: setattr(box, "_clicked_button", box._buttons[-1]) or 0):
            self.w.auto_adjust_repeat_sl.setChecked(True)
        self.assertTrue(self.w.profiles.data["shared"]["auto_adjust_repeat_sl"])
        self.w.store.data["ui"]["auto_adjust_repeat_sl"] = False  # another 方案's old value
        self.w._apply_profile_ui()
        self.assertTrue(self.w.auto_adjust_repeat_sl.isChecked())
