"""休市前平倉 follows the sheet note 「關單時間:」 (備註 A28, 2026-12-19)."""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trading_helper import close_time_note as ctn  # noqa: E402

TPE = timezone(timedelta(hours=8))
URL = "https://docs.google.com/spreadsheets/d/SHEET_A/edit#gid=1"
CONFIG = {"sheet": {"spreadsheet_url": URL}, "ui": {"rest_close_minutes": 38, "rest_close_enabled": True}}
LARK_NOTE = ("方案:1-Step｜加購:無｜標的:黃金｜折扣碼:無\n"
             "可過夜 不可留週末｜關單時間:週六04:45(夏令03:45)\n每日重製時間:台灣06:00(夏令05:00)")


class ParseTests(unittest.TestCase):
    def test_the_fixed_forms(self):
        self.assertEqual(ctn.rule_text(LARK_NOTE), "週六04:45(夏令03:45)")
        lark = ctn.parse_rule("週六04:45(夏令03:45)")
        self.assertEqual(lark["exam"], lark["live"])
        self.assertEqual(lark["exam"], [(frozenset({5}), (4, 45), (3, 45))])
        self.assertEqual(ctn.parse_rule("無"), {"exam": [], "live": []})
        pips = ctn.parse_rule("考試無；真金每天05:45(夏令04:45)")
        self.assertEqual(pips["exam"], [])
        self.assertEqual(pips["live"], [(frozenset(range(7)), (5, 45), (4, 45))])
        days = ctn.parse_rule("週二至週五06:00(夏令05:00)、週六 04:45（夏令 03:45）")
        self.assertEqual([d for d, _, _ in days["exam"]], [frozenset({1, 2, 3, 4}), frozenset({5})])
        self.assertEqual(ctn.rule_text("關單時間：無"), "無")

    def test_not_the_format_is_none(self):
        for text in ("", "週六 3:45 a.m.", "週六04:45", "週六25:00(夏令03:45)", "考試無",
                     "考試無；考試週六04:45(夏令03:45)", "週五至週二06:00(夏令05:00)"):
            with self.subTest(text=text):
                self.assertIsNone(ctn.parse_rule(text))
        self.assertIsNone(ctn.rule_text("可以過夜但不建議\n週六 3:45 a.m.會自動關單"))

    def test_firm_close_only_moves_the_same_day_earlier(self):
        entries = ctn.parse_rule("週六04:45(夏令03:45)")["exam"]
        winter_sat = datetime(2027, 1, 9, 6, 0, tzinfo=TPE)
        moment, _ = ctn.firm_close(entries, winter_sat)
        self.assertEqual(moment, datetime(2027, 1, 9, 4, 45, tzinfo=TPE))
        summer_sat = datetime(2027, 6, 12, 5, 0, tzinfo=TPE)
        self.assertEqual(ctn.firm_close(entries, summer_sat)[0], datetime(2027, 6, 12, 3, 45, tzinfo=TPE))
        self.assertIsNone(ctn.firm_close(entries, datetime(2027, 1, 12, 6, 0, tzinfo=TPE)))   # 週二
        later = ctn.parse_rule("週六06:00(夏令05:00)")["exam"]                                # same as platform
        self.assertIsNone(ctn.firm_close(later, winter_sat))
        self.assertEqual(ctn.entry_label(entries[0], 5), "週六 04:45（夏令 03:45）")


class FakeReader:
    def __init__(self, tab="Lark Funding_一階段", stage="第一階段", note=LARK_NOTE, fail=False):
        self.tab, self.stage, self.note, self.fail, self.calls = tab, stage, note, fail, []

    def read_tabs_a1_values(self, config, tabs):
        self.calls.append(("tabs", dict(tabs)))
        if self.fail:
            raise RuntimeError("no network")
        return {"運算區": {"B1": self.tab, "B4": self.stage}}

    def read_a1_values(self, config, refs):
        self.calls.append((config.get("worksheet"), list(refs)))
        return {"A28": self.note}


class ReadTests(unittest.TestCase):
    def setUp(self):
        ctn.load(None)
        self.addCleanup(ctn.load, None)

    def test_reads_b1_b4_then_that_tabs_a28(self):
        reader = FakeReader()
        entry = ctn.read_note(reader, CONFIG["sheet"])
        self.assertEqual((entry["status"], entry["rule"], entry["tab"]), ("ok", "週六04:45(夏令03:45)", "Lark Funding_一階段"))
        self.assertEqual(reader.calls, [("tabs", {"運算區": ("B1", "B4")}), ("Lark Funding_一階段", ["A28"])])

    def test_missing_invalid_and_error(self):
        self.assertEqual(ctn.read_note(FakeReader(note="週六 3:45 a.m.會自動關單"), CONFIG["sheet"])["status"], "missing")
        self.assertEqual(ctn.read_note(FakeReader(note="｜關單時間:週六4點"), CONFIG["sheet"])["status"], "invalid")
        self.assertEqual(ctn.read_note(FakeReader(fail=True), CONFIG["sheet"])["status"], "error")
        self.assertEqual(ctn.read_note(FakeReader(tab=""), CONFIG["sheet"])["status"], "error")

    def test_stage_picks_exam_or_live(self):
        ctn.remember("SHEET_A", dict(status="ok", rule="考試無；真金每天05:45(夏令04:45)", stage="第一階段"))
        self.assertEqual(ctn.entries_for(CONFIG), [])
        ctn.remember("SHEET_A", dict(status="ok", rule="考試無；真金每天05:45(夏令04:45)", stage="真金階段(已出)"))
        self.assertEqual(len(ctn.entries_for(CONFIG)), 1)
        ctn.remember("SHEET_A", dict(status="missing", rule=None, stage="第一階段"))
        self.assertIsNone(ctn.entries_for(CONFIG))
        self.assertEqual(ctn.status_suffix(CONFIG), "備註沒寫關單時間")

    def test_saved_file_survives_a_restart(self):
        import tempfile
        path = Path(tempfile.mkdtemp()) / "close-time-notes.json"
        ctn.load(path)
        ctn.remember("SHEET_A", dict(status="ok", rule="週六04:45(夏令03:45)", stage="第一階段"))
        ctn.load(None)
        self.assertIsNone(ctn.note_for(CONFIG))
        ctn.load(path)
        self.assertEqual(ctn.note_for(CONFIG)["rule"], "週六04:45(夏令03:45)")


class KeepTests(unittest.TestCase):
    """One failed read, or a stage changed in the sheet, must not move the close."""
    RULE = "考試週六04:45(夏令03:45)；真金每天04:30(夏令03:30)"
    NOTE = "關單時間:" + RULE

    def setUp(self):
        import tempfile
        from types import SimpleNamespace as NS
        from trading_helper import gui
        self.gui, self.logs = gui, []
        self.path = Path(tempfile.mkdtemp()) / "n.json"
        ctn.load(self.path)
        self.addCleanup(ctn.load, None)
        self.asked = []
        App = gui.TradingHelperApp
        self.app = NS(log=self.logs.append, store=NS(data=CONFIG), profiles=NS(active_name="A"),
                      _refresh_close_notes=lambda names=None: self.asked.append(names),
                      _rest_close_schemes=lambda: [("A", CONFIG)])
        self.read = lambda reader: (setattr(self.app, "reader", reader),
                                    App._read_close_notes_now(self.app, [CONFIG["sheet"]]))
        self.seen = lambda tab, stage: App._close_note_stage_seen(
            self.app, {"運算區": {"B1": tab, "B4": stage}})
        self.fresh = lambda: App._keep_close_notes_fresh(self.app)

    def when(self):
        friday = datetime(2027, 6, 11, 12, 0, tzinfo=TPE)
        return self.gui.next_rest_close_time(CONFIG, friday).astimezone(TPE).strftime("%m/%d %H:%M")

    def test_a_failed_read_keeps_the_last_good_time_also_after_a_restart(self):
        self.read(FakeReader())
        good = self.when()
        self.assertEqual(good, "06/12 03:07")
        self.read(FakeReader(fail=True))
        self.read(FakeReader(fail=True))
        self.assertEqual((self.when(), ctn.status_suffix(CONFIG)), (good, "備註讀取失敗，先用上次的"))
        ctn.load(self.path)
        self.assertEqual(self.when(), good)
        self.assertTrue(any("先用上次的" in text for text in self.logs))
        self.read(FakeReader())
        self.assertEqual((self.when(), ctn.status_suffix(CONFIG)), (good, ""))

    def test_a_note_really_removed_is_still_followed(self):
        self.read(FakeReader())
        self.read(FakeReader(note="沒寫"))
        self.assertEqual((self.when(), ctn.status_suffix(CONFIG)), ("06/12 04:22", "備註沒寫關單時間"))

    def test_first_read_failing_is_an_error_until_it_works(self):
        self.read(FakeReader(fail=True))
        self.assertEqual(ctn.status_suffix(CONFIG), "備註讀取失敗")
        self.read(FakeReader())
        self.assertEqual(self.when(), "06/12 03:07")

    def test_the_stage_counts_as_soon_as_lab_reads_the_sheet(self):
        self.read(FakeReader(note=self.NOTE))
        self.assertEqual(self.when(), "06/12 03:07")
        self.seen("Lark Funding_一階段", "第一階段")
        self.assertEqual(self.asked, [])
        self.seen("Lark Funding_一階段", "真金階段")
        self.assertEqual((self.when(), self.asked), ("06/12 02:52", [["A"]]))
        self.seen("Lark Funding_一階段", "真金階段")
        self.assertEqual(len(self.asked), 1)
        for unread in ("", "#N/A", "Loading..."):                # cells not read: nothing
            self.seen("Lark Funding_一階段", unread)
            self.seen("", unread)
        self.assertEqual(self.when(), "06/12 02:52")

    def test_a_stalled_read_neither_holds_up_nor_undoes_a_later_one(self):
        import threading
        go, inside = threading.Event(), threading.Event()
        self.addCleanup(go.set)
        self.read(FakeReader(note=self.NOTE))

        class Stalled(FakeReader):
            def read_a1_values(reader, config, cells):
                inside.set()
                go.wait(10)
                return FakeReader.read_a1_values(reader, config, cells)
        stalled = threading.Thread(target=self.read, args=(Stalled(note=self.NOTE),), daemon=True)
        stalled.start()
        self.assertTrue(inside.wait(5))
        self.read(FakeReader(stage="真金階段", note=self.NOTE))          # not held up
        self.assertEqual(self.when(), "06/12 02:52")
        go.set()
        stalled.join(5)
        self.assertEqual(self.when(), "06/12 02:52")                     # the old answer is dropped

    def test_cells_still_calculating_are_a_failed_read(self):
        self.read(FakeReader(stage="真金階段", note=self.NOTE))
        for bad in ("#N/A", "Loading..."):
            self.read(FakeReader(stage=bad, note=self.NOTE))
            self.assertEqual((self.when(), ctn.status_suffix(CONFIG)), ("06/12 02:52", "備註讀取失敗，先用上次的"))

    def test_another_firm_tab_is_read_before_it_counts(self):
        self.read(FakeReader(note=self.NOTE))
        self.seen("別家_一階段", "真金階段")
        self.assertEqual((self.when(), self.asked), ("06/12 03:07", [["A"]]))
        self.read(FakeReader(tab="別家_一階段", stage="真金階段", note="關單時間:無"))
        self.assertEqual((self.when(), ctn.status_suffix(CONFIG)), ("06/12 04:22", ""))

    def test_read_again_now_and_then_and_soon_after_a_failure(self):
        from unittest.mock import patch
        clock = [1000.0]
        with patch.object(self.gui.time, "time", lambda: clock[0]):
            self.read(FakeReader())
            self.fresh()
            clock[0] += ctn.REREAD_SECONDS - 1
            self.fresh()
            self.assertEqual(self.asked, [])
            clock[0] += 1
            self.fresh()
            self.fresh()
            self.assertEqual(self.asked, [["A"]])
            self.read(FakeReader(fail=True))
            clock[0] += ctn.RETRY_SECONDS
            self.fresh()
            self.assertEqual(self.asked, [["A"], ["A"]])

    def test_the_timer_and_the_sheet_read_use_them(self):
        import inspect
        App = self.gui.TradingHelperApp
        self.assertIn("self._keep_close_notes_fresh()", inspect.getsource(App._check_rest_close))
        self.assertIn("self._close_note_stage_seen(values)", inspect.getsource(App._show_ruler_sheet))
        from trading_helper.progress_ruler import SHEET_NORMAL_TRADE_REFERENCES
        self.assertTrue({"B1", "B4"} <= set(SHEET_NORMAL_TRADE_REFERENCES["運算區"]))

    def test_a_close_the_evening_before_belongs_to_the_next_rest(self):
        friday_night = ctn.parse_rule("週五23:30(夏令22:30)")["exam"]
        rest = datetime(2027, 6, 12, 5, 0, tzinfo=TPE)
        self.assertEqual(ctn.firm_close(friday_night, rest)[0], datetime(2027, 6, 11, 22, 30, tzinfo=TPE))
        self.assertIsNone(ctn.firm_close(friday_night, rest - timedelta(days=1)))
        # A morning time is never taken from the day before (early US close at 01:00).
        morning = ctn.parse_rule("每天06:00(夏令04:45)")["exam"]
        self.assertIsNone(ctn.firm_close(morning, datetime(2027, 7, 6, 1, 0, tzinfo=TPE)))


class ScheduleTests(unittest.TestCase):
    """The real schedule functions every caller uses (timer, 齒輪, 手機)."""

    def setUp(self):
        ctn.load(None)
        self.addCleanup(ctn.load, None)
        from trading_helper import gui
        self.gui = gui

    def test_saturday_moves_to_38_minutes_before_the_note_time(self):
        ctn.remember("SHEET_A", dict(status="ok", rule="週六04:45(夏令03:45)", stage="第一階段"))
        friday = datetime(2027, 1, 8, 12, 0, tzinfo=TPE)
        when = self.gui.next_rest_close_time(CONFIG, friday)
        self.assertEqual(when, datetime(2027, 1, 9, 4, 7, tzinfo=TPE))
        self.assertEqual(self.gui.rest_close_suffix(CONFIG, friday, when), "依備註 04:45 調整")
        self.assertEqual(self.gui.rest_close_notice(CONFIG, friday),
                         "● 備註關單：週六 04:45（夏令 03:45），比平台休市 06:00 早，01/09 改在 04:07 平倉。")
        # Tuesday is untouched: 06:00 − 38 = 05:22, nothing after it.
        monday = datetime(2027, 1, 11, 12, 0, tzinfo=TPE)
        when = self.gui.next_rest_close_time(CONFIG, monday)
        self.assertEqual(when, datetime(2027, 1, 12, 5, 22, tzinfo=TPE))
        self.assertEqual(self.gui.rest_close_suffix(CONFIG, monday, when), "")
        self.assertEqual(self.gui.rest_close_notice(CONFIG, monday), "")

    def test_summer_uses_the_summer_time(self):
        ctn.remember("SHEET_A", dict(status="ok", rule="週六04:45(夏令03:45)", stage="第一階段"))
        friday = datetime(2027, 6, 11, 12, 0, tzinfo=TPE)
        self.assertEqual(self.gui.next_rest_close_time(CONFIG, friday), datetime(2027, 6, 12, 3, 7, tzinfo=TPE))

    def test_no_note_or_unread_keeps_the_platform_rest(self):
        friday = datetime(2027, 1, 8, 12, 0, tzinfo=TPE)
        self.assertEqual(self.gui.next_rest_close_time(CONFIG, friday), datetime(2027, 1, 9, 5, 22, tzinfo=TPE))
        self.assertEqual(self.gui.rest_close_suffix(CONFIG, friday, datetime(2027, 1, 9, 5, 22, tzinfo=TPE)), "")
        ctn.remember("SHEET_A", dict(status="missing", rule=None, stage="第一階段"))
        self.assertEqual(self.gui.next_rest_close_time(CONFIG, friday), datetime(2027, 1, 9, 5, 22, tzinfo=TPE))
        self.assertEqual(self.gui.rest_close_suffix(CONFIG, friday, datetime(2027, 1, 9, 5, 22, tzinfo=TPE)),
                         "備註沒寫關單時間")

    def test_typed_time_counts_from_the_moved_rest(self):
        ctn.remember("SHEET_A", dict(status="ok", rule="週六04:45(夏令03:45)", stage="第一階段"))
        friday = datetime(2027, 1, 8, 12, 0, tzinfo=TPE)
        starts = self.gui.rest_starts_for(CONFIG, friday)
        self.assertEqual(self.gui.rest_close_minutes_from_text("04:07", friday, starts), 38)

    def test_a_us_holiday_still_wins_when_it_is_earlier(self):
        # 2026-11-26 Thanksgiving: early close Taipei 11/27 03:00 (before 04:45 on Saturday anyway).
        ctn.remember("SHEET_A", dict(status="ok", rule="週六04:45(夏令03:45)", stage="第一階段"))
        now = datetime(2026, 11, 26, 20, tzinfo=TPE)
        plain = dict(CONFIG, sheet={"spreadsheet_url": "https://docs.google.com/spreadsheets/d/OTHER/edit"})
        self.assertEqual(self.gui.next_rest_close_time(CONFIG, now), self.gui.next_rest_close_time(plain, now))


class DialogAndPhoneTests(unittest.TestCase):
    setUpClass = classmethod(lambda cls: __import__("test_compact_followup_controls")
                             .CompactFollowUpControlsTests.setUpClass.__func__(cls))
    _base = __import__("test_compact_followup_controls").CompactFollowUpControlsTests

    def setUp(self):
        self._base.setUp(self)
        ctn.load(None)
        self.addCleanup(ctn.load, None)

    def tearDown(self):
        self._base.tearDown(self)

    def _frozen(self, when):
        """Patch the real schedule functions to one moment (the dialog and the
        phone ask datetime.now())."""
        from contextlib import ExitStack
        from unittest.mock import patch
        import trading_helper.gui as g
        stack = ExitStack()
        for name in ("rest_close_plan", "next_rest_close_time", "rest_close_notice"):
            real = getattr(g, name)
            stack.enter_context(patch.object(g, name, lambda data, now, _real=real: _real(data, when)))
        real_suffix = g.rest_close_suffix
        stack.enter_context(patch.object(g, "rest_close_suffix",
                                         lambda data, now, w: real_suffix(data, when, w)))
        return stack

    def _lark(self):
        self.w.store.data["sheet"]["spreadsheet_url"] = URL
        self.w.store.data["ui"].update(rest_close_enabled=True, rest_close_minutes=38)
        ctn.remember("SHEET_A", dict(status="ok", rule="週六04:45(夏令03:45)", stage="第一階段"))

    def test_gear_rows_and_notice_say_the_note(self):
        import trading_helper.gui as g
        self._lark()
        friday = datetime(2027, 1, 8, 12, 0, tzinfo=TPE)
        with self._frozen(friday):
            dialog = g.RestCloseSettingsDialog(self.w)
            texts = [w.text() for w in dialog.schedule_box.findChildren(g.QLabel)]
            self.assertTrue(any("01/09 04:07（休市前 38 分鐘）（依備註 04:45 調整）" in t for t in texts), texts)
            self.assertIn("備註關單：週六 04:45（夏令 03:45）", dialog.holiday_note.text())
            self.assertFalse(dialog.holiday_note.isHidden())
            rows = g.RestCloseSettingsDialog._profile_rows(dialog, friday)
            self.assertEqual(rows[0][5], "依備註 04:45 調整")
            dialog.deleteLater()

    def test_phone_settings_carry_the_same_words(self):
        from trading_helper.remote_ui import RemoteController
        self._lark()
        friday = datetime(2027, 1, 8, 12, 0, tzinfo=TPE)
        fake = type("C", (), {"app": self.w, "_rest_revision": lambda s: "r",
                              "_random_settings": lambda s: {}})()
        with self._frozen(friday):
            close = RemoteController._rest_settings(fake)["close"]
        self.assertIn("備註關單：週六 04:45（夏令 03:45）", close["note"])
        self.assertEqual(close["profiles"][0]["note"], "依備註 04:45 調整")
        source = (Path(__file__).resolve().parents[1] / "trading_helper" / "remote_mobile.py").read_text(encoding="utf-8")
        self.assertIn('<p id="rcNote" class="settings-warning"></p>', source)
        self.assertIn('$("rcNote").textContent=c.note||""', source)
        self.assertIn('(r.note?"（"+r.note+"）":"")', source)

    def _fired(self, start, end):
        """Every moment the REAL close timer starts a countdown (15 s ticks)."""
        from unittest.mock import patch
        fired, now = [], start
        self.w._rest_close_done.clear()
        with patch.object(self.w, "_rest_close_holding", side_effect=list), \
             patch.object(self.w, "_start_rest_close_countdown",
                          side_effect=lambda **kw: fired.append(now)):
            while now < end:
                self.w._check_rest_close(now)
                now += timedelta(seconds=15)
        return fired

    def test_the_close_timer_itself_fires_at_the_shown_time(self):
        # 2026-12-19: the 齒輪 said 04:07, but the timer still used the platform rest.
        self._lark()
        self.addCleanup(self.w.store.data["ui"].__setitem__, "rest_close_enabled", False)
        import trading_helper.gui as g
        for minutes, shown in ((38, (4, 7)), (17, (4, 28))):
            with self.subTest(minutes=minutes):
                self.w.store.data["ui"]["rest_close_minutes"] = minutes
                due = datetime(2027, 1, 9, *shown, tzinfo=TPE)
                self.assertEqual(g.next_rest_close_time(self.w.store.data, due - timedelta(hours=2)), due)
                self.assertEqual(self._fired(due - timedelta(minutes=30), datetime(2027, 1, 9, 6, 5, tzinfo=TPE)),
                                 [due])
        # Other days and sheets without the note keep the platform rest.
        self.w.store.data["ui"]["rest_close_minutes"] = 38
        tuesday = datetime(2027, 1, 12, 5, 22, tzinfo=TPE)
        self.assertEqual(self._fired(tuesday - timedelta(hours=2), tuesday + timedelta(minutes=40)), [tuesday])
        ctn.load(None)
        saturday = datetime(2027, 1, 9, 5, 22, tzinfo=TPE)
        self.assertEqual(self._fired(saturday - timedelta(hours=2), saturday + timedelta(minutes=40)), [saturday])

    def test_saving_sheet_settings_reads_the_note_again(self):
        from unittest.mock import patch
        from trading_helper import gui
        dialog = gui.SettingsDialog(self.w)
        with patch.object(self.w, "_refresh_close_notes") as refresh, \
             patch.object(self.w, "save_config"):
            dialog.save()
        refresh.assert_called_once_with([self.w.profiles.active_name])


if __name__ == "__main__":
    unittest.main()
