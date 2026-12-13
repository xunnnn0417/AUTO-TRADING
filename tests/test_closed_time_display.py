"""Confirmed internal closure time, D footer, and agreed direction colors."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
from trading_helper import gui, live_pnl_view as view
import test_compact_followup_controls as fixtures


class ClosedTimeTests(unittest.TestCase):
    def test_only_confirmed_timestamp_has_a_footer(self):
        self.assertEqual(view.closed_time_text({}), '')
        self.assertEqual(view.closed_time_text({'internal_closed_confirmed_at': float('nan')}), '')
        self.assertEqual(view.closed_time_text({'internal_closed_confirmed_at': 0}), '')

    def test_taipei_time_and_elapsed_are_consistent(self):
        at = 1796043940  # fixed fake sample, never a platform read
        text = view.closed_time_text({'internal_closed_confirmed_at': at}, now=at+138)
        self.assertIn('2 分 18 秒前', text)
        self.assertTrue(text.startswith('場內平倉確認 '))
        self.assertIn('1 小時 2 分前', view.closed_time_text({'internal_closed_confirmed_at': at}, now=at+3720))

    def test_higher_saturation_only_changes_side_tag_text(self):
        self.assertEqual(view.side_color('場外｜多'), '#68d994')
        self.assertEqual(view.side_color('場內｜空'), '#de7b8d')
        self.assertEqual(view.side_color('場內'), '#d8d2e6')
        self.assertEqual((view.EXT_GAIN, view.EXT_LOSS, view.TAG_BG), ('#55e597', '#ff6b74', '#2b2735'))


class ConfirmedEventTests(unittest.TestCase):
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def close(self, **fields):
        with patch.object(self.w, '_after_close_update'), patch.object(gui.QTimer, 'singleShot'):
            self.w._live_pnl_closed(dict(profile=self.w.profiles.active_name, ticket=7, outcome='tp', **fields))
        return self.w.after_close_card

    def test_external_close_does_not_claim_internal_close(self):
        self.assertNotIn('internal_closed_confirmed_at', self.close(side='external'))

    def test_internal_confirmation_is_kept_with_its_own_card_and_logged_once(self):
        with patch.object(self.w, 'log') as log:
            card = self.close(side='internal')
            at = card['internal_closed_confirmed_at']
            self.assertGreater(at, 0)
            self.close(side='internal')
        self.assertEqual(self.w.after_close_card['internal_closed_confirmed_at'], at)
        self.assertEqual(sum('場內平倉確認' in c.args[0] for c in log.call_args_list), 1)
        recorded = next(c.args[0] for c in log.call_args_list if '場內平倉確認' in c.args[0])
        self.assertRegex(recorded, r'確認時間：\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2}')

    def test_mt5_internal_confirmation_keeps_existing_result_side_semantics(self):
        card = self.close(internal_closed_confirmed_at=1796043940)
        self.assertEqual(card['side'], 'external')
        self.assertEqual(card['internal_closed_confirmed_at'], 1796043940)

    def test_native_footer_fits_pip_bar_and_updates_without_new_data(self):
        bar = view.LivePnlBar()
        bar.resize(332, 150)
        bar.set_closed(dict(profile='Preview', ticket=1, outcome='tp', side='internal',
                            internal_closed_confirmed_at=1796043940))
        self.assertTrue(bar._closed_clock.isActive())
        self.assertLessEqual(bar.height(), 164)  # server PiP has 164 pixels below its header
        bar.grab()
        bar.set_closed(None)
        self.assertFalse(bar._closed_clock.isActive())

    def test_sidebar_grows_only_for_confirmed_footer(self):
        from PySide6.QtCore import QPoint
        name = self.w.profiles.active_name
        card = self.close(side='internal')
        self.w._show_live_pnl(dict(profile=name, choices=[name], state=None))
        with patch('trading_helper.calendar_events.EconomicCalendar.refresh'):
            self.w.toggle_side_panel(True)
        panel = self.w.side_panel
        panel.live_button.setChecked(True)
        self.qtapp.processEvents()
        self.assertGreater(panel.live_flyout.height(), panel.LIVE_FLYOUT_HEIGHT)
        bottom = panel.live_bar.mapTo(panel.live_flyout, QPoint(0, panel.live_bar.height())).y()
        self.assertLessEqual(bottom + 10, panel.live_flyout.height())
        self.w._remove_after_close_card(card, 'offline test')
        self.w._refresh_after_close_card()
        self.qtapp.processEvents()
        self.assertEqual(panel.live_flyout.height(), panel.LIVE_FLYOUT_HEIGHT)


class MobileTimeParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_phone_uses_same_time_and_colors_as_qt(self):
        import json
        from PySide6.QtQml import QJSEngine
        from trading_helper.remote_mobile import ASSETS
        engine = QJSEngine()
        js = ASSETS['/app.js'][1]
        result = engine.evaluate(js[js.index('function lpSideColor('):js.index('function renderLivePick()')])
        self.assertFalse(result.isError(), result.toString())
        at = 1796043940
        for seconds in (0, 18, 138, 3720, 90000):
            card = {'internal_closed_confirmed_at': at}
            result = engine.evaluate('lpClosedTime('+json.dumps(card)+','+str(at+seconds)+')')
            self.assertFalse(result.isError(), result.toString())
            self.assertEqual(result.toString(), view.closed_time_text(card, now=at+seconds))
        self.assertEqual(engine.evaluate('lpSideColor("場外｜多")').toString(), view.SIDE_LONG)
        self.assertEqual(engine.evaluate('lpSideColor("場內｜空")').toString(), view.SIDE_SHORT)
