"""Plain faults of the look found in round 5 of the simulated-use runs
(2026-12-26): words that contradict each other, two notices on top of each
other, rows cut off, keys called by names they no longer have."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QRect, Qt
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication, QLabel

from trading_helper import gui, position_status as ps
from trading_helper.close_history import CloseHistory, history_widget
from trading_helper.live_pnl_view import LivePnlBar
from trading_helper.remote_mobile import ASSETS

from test_wrong_use_20261225 import WindowCase

LONG = "FundedNext_Stellar_2Step_200K_考試（第二階段過關）"


class HeldButNothingToDrawTests(WindowCase):
    """One side filled (or no live data yet): 「● 持倉中」 above, and the
    目前持倉 panel under it said 「目前沒有持倉」."""

    def test_the_panel_says_what_the_status_says(self):
        bar = LivePnlBar(compact=True)
        self.addCleanup(bar.deleteLater)
        for held, words in ((True, "持倉中，這裡沒有即時盈虧"), (None, "持倉未確認，請看平台"), (False, "目前沒有持倉")):
            bar.set_held(held)
            self.assertEqual(bar.empty_text, words)

    def test_on_the_main_window_and_the_side_panel(self):
        with patch("trading_helper.calendar_events.EconomicCalendar.refresh"):
            self.w.toggle_side_panel(True)
        self.addCleanup(self.w.toggle_side_panel, False)
        value = dict(held=True, word=ps.WORDS[True], color=ps.HELD_COLOR, ago="", clock="", at=None,
                     entry_at=time.time() - 20, entry_ago="20 秒", entered="21:44:14")
        with patch.object(ps, "status", return_value=value):
            self.w._refresh_position_status()
        self.assertIn("持倉中", self.w.position_status_label.text())
        self.assertEqual(self.w.live_pnl_bar.empty_text, "持倉中，這裡沒有即時盈虧")
        self.assertEqual(self.w.side_panel.live_bar.empty_text, "持倉中，這裡沒有即時盈虧")


class PhoneSaysTheSameTests(unittest.TestCase):
    """The phone's own picture and its lock-screen title."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.engine = QJSEngine()
        self.engine.evaluate('''
            var state = null, pip = {video: null};
            var navigator = {mediaSession: {metadata: null}};
            function MediaMetadata(value) { Object.assign(this, value); }
            var window = {MediaMetadata: MediaMetadata};
            function pipSilentSync() {}
            function pipActive() { return false; }
        ''')
        self.script = ASSETS["/app.js"][1]
        part = self.script[self.script.index("function pipArtProbe()"):self.script.index("function pipLiveEdge()")]
        loaded = self.engine.evaluate('"use strict";\n' + part)
        self.assertFalse(loaded.isError(), loaded.toString())

    def title(self, status):
        value = {"live_pnl": None, "live_profile": "Funded", "position_status": status}
        result = self.engine.evaluate("state=" + json.dumps(value) + ";pipMeta();")
        self.assertFalse(result.isError(), result.toString())
        return json.loads(self.engine.evaluate("JSON.stringify(navigator.mediaSession.metadata)").toString())["title"]

    def test_the_lock_screen_title(self):
        self.assertEqual(self.title({"held": True, "word": "持倉中"}), "持倉中，這裡沒有即時盈虧")
        self.assertEqual(self.title({"held": False, "word": "持倉未確認"}), "持倉未確認，請看平台")
        self.assertEqual(self.title({"held": False, "word": "沒有持倉"}), "目前沒有持倉")
        self.assertEqual(self.title(None), "目前沒有持倉")

    def test_the_picture_uses_the_same_words(self):
        self.assertIn('if(!m){tx(lpEmptyWord(),', self.script)
        self.assertNotIn('tx("目前沒有持倉"', self.script)

    def test_what_the_computer_sends_is_what_the_phone_reads(self):
        for held in (True, False, None):
            sent = ps.phone(dict(held=held, word=ps.WORDS[held], color="", at=None, clock=""))
            self.assertEqual((sent["held"], sent["word"]), (held is True, ps.WORDS[held]))

    def test_the_open_card_of_the_record_keeps_its_name_and_its_tag_apart(self):
        """(「第二個帳號持倉中」: the row was not laid out as the closed ones are)"""
        css = ASSETS["/app.css"][1] if "/app.css" in ASSETS else "".join(
            text for _kind, text in ASSETS.values() if isinstance(text, str))
        self.assertIn(".history-card .lc-head{display:flex;justify-content:space-between;align-items:center;gap:8px}",
                      css)


class TwoNoticesAtTheBottomOfTheScreenTests(unittest.TestCase):
    """The main window covered by the platforms: its 快訊 goes to the bottom
    middle of the screen - where the side panel's goes too. The later one
    was drawn over the last lines of the one still shown."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.addCleanup(gui._SCREEN_TOASTS.clear)
        gui._SCREEN_TOASTS.clear()

    def toast(self, rect, shown=True):
        label = QLabel("made up")
        label.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint)                 # as the real one
        self.addCleanup(label.deleteLater)
        label.setGeometry(QRect(*rect))
        if shown:
            label.show()
        return label

    def test_the_later_one_goes_above_the_one_still_shown(self):
        first = self.toast((793, 895, 334, 114))
        gui._clear_of_other_screen_toasts(first)
        self.assertEqual(first.geometry(), QRect(793, 895, 334, 114))          # alone: where it was put
        second = self.toast((786, 983, 348, 26))
        gui._clear_of_other_screen_toasts(second)
        self.assertFalse(second.geometry().intersects(first.geometry()))
        self.assertLess(second.geometry().bottom(), first.geometry().top())
        self.assertEqual(second.geometry().size(), QRect(786, 983, 348, 26).size())

    def test_one_that_is_gone_is_not_in_the_way(self):
        first = self.toast((793, 895, 334, 114))
        gui._clear_of_other_screen_toasts(first)
        first.hide()
        second = self.toast((786, 983, 348, 26))
        gui._clear_of_other_screen_toasts(second)
        self.assertEqual(second.geometry(), QRect(786, 983, 348, 26))

    def test_the_same_one_shown_again_stays(self):
        first = self.toast((793, 895, 334, 114))
        gui._clear_of_other_screen_toasts(first)
        gui._clear_of_other_screen_toasts(first)
        self.assertEqual(first.geometry(), QRect(793, 895, 334, 114))
        self.assertEqual(gui._SCREEN_TOASTS.count(first), 1)

    def test_a_deleted_one_is_forgotten(self):
        from shiboken6 import Shiboken
        gone = QLabel("gone")
        gui._clear_of_other_screen_toasts(gone)
        Shiboken.delete(gone)
        second = self.toast((786, 983, 348, 26))
        gui._clear_of_other_screen_toasts(second)
        self.assertEqual(gui._SCREEN_TOASTS, [second])


class RecordRowsKeepTheirRightEndTests(unittest.TestCase):
    """紀錄 at the smallest width: one long 方案 name made every row wider
    than the page - 「持倉中」 → 「持」, amounts and times cut."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def view(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = CloseHistory(Path(folder.name) / "history.json")
        now = time.time()
        for index, name in enumerate((LONG, "考試", LONG)):
            key = f"row-{index}"
            store.upsert(dict(close_id=key, profile=name, outcome="tp", side="external",
                              daily_pnl="-1234567.89", balance="1,234,567.89"))
            store._rows[key].update(entry_at=now - 9000 - index, recorded_at=now - 9000 - index,
                                    internal_closed_confirmed_at=now - 8000 - index)
        view = history_widget(store)
        from shiboken6 import Shiboken
        self.addCleanup(Shiboken.delete, view)
        view.refresh()
        return view

    def names(self, view):
        return [label for label in view.findChildren(QLabel) if type(label).__name__ == "RowName"]

    def test_the_name_gives_way_not_the_row(self):
        view = self.view()
        view.resize(988, 600)
        view.show()
        self.app.processEvents()
        rows = view.scroll.widget()
        self.assertLessEqual(rows.minimumSizeHint().width(), view.scroll.viewport().width())
        long_names = [label for label in self.names(view) if label.name == LONG]
        self.assertTrue(long_names)
        for label in long_names:
            self.assertEqual(label.toolTip(), LONG)                           # the whole name on hover
            self.assertLessEqual(label.minimumSizeHint().width(), 72)

    def test_cut_in_the_middle_when_there_is_no_room_and_whole_when_there_is(self):
        view = self.view()
        view.resize(1900, 600)
        view.show()                                                           # (showing it builds the rows again)
        self.app.processEvents()
        label = next(label for label in self.names(view) if label.name == LONG)
        self.assertEqual(label.text(), LONG)
        view.resize(988, 600)
        self.app.processEvents()
        label = next(label for label in self.names(view) if label.name == LONG)
        self.assertIn("…", label.text())
        self.assertTrue(label.text().startswith("Fu") and label.text().endswith("）"), label.text())

    def test_a_short_name_is_shown_as_it_is(self):
        label = next(label for label in self.names(self.view()) if label.name == "考試")
        self.assertEqual(label.text(), "考試")
        self.assertEqual(label.minimumSizeHint().width(), label.sizeHint().width())


class WordsOfWhatIsThereTests(WindowCase):
    def test_default_settings_do_not_list_tradingview_while_it_is_off(self):
        self.assertFalse(gui.TRADINGVIEW_ENABLED)
        before = json.dumps(self.w.store.data["platforms"]["TradingView"], sort_keys=True, default=str)
        dialog = gui.SettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual({platform for platform, _role in dialog.title_fields}, {"cTrader", "MT5"})
        self.assertEqual(set(dialog.open_panel_checks), {"cTrader", "MT5"})
        # what is saved for it stays as it is
        self.assertEqual(json.dumps(dialog.draft["platforms"]["TradingView"], sort_keys=True, default=str), before)

    def test_listed_again_when_it_is_switched_on(self):
        with patch.object(gui, "TRADINGVIEW_ENABLED", True):
            dialog = gui.SettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        self.assertIn(("TradingView", "internal"), dialog.title_fields)
        self.assertIn("TradingView", dialog.open_panel_checks)

    def help_text(self):
        from PySide6.QtWidgets import QTextBrowser
        shown = []
        with patch.object(gui.QDialog, "exec", lambda dialog: shown.append(
                dialog.findChild(QTextBrowser).toPlainText()) or 0):
            self.w.open_help()
        return shown[0]

    def test_help_calls_the_keys_by_their_names(self):
        text = self.help_text()
        self.assertEqual(self.w.reload_sheet_button.text(), "重新讀取")
        self.assertIn("按「重新讀取」核對方向", text)
        self.assertNotIn("「讀取試算表」核對", text)
        self.assertIn("打開試算表", text)
        self.assertNotIn("開啟試算表", text)
        self.assertNotIn("仍待實測", text)
        self.assertIn("勾選「同步」後，兩邊進場核對完會自動同步場外 SL／TP", text)
        self.assertEqual(self.w.auto_sync_sl_tp_after_entry.text(), "同步")
        self.assertNotIn("TradingView", text)


if __name__ == "__main__":
    unittest.main()
