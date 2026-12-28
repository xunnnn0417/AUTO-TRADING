"""休市平倉 leaves out a 方案 whose platforms are not open, and a close the
helper made keeps MT5's own 本筆盈虧 for 場外. Offline fakes only."""
from datetime import timedelta
from types import SimpleNamespace as NS
from unittest.mock import patch
import time
import unittest

from trading_helper import gui
from trading_helper.close_selection import collect_close_profiles
from trading_helper.windows import AutomationError
import test_close_both as close_both_tests
import test_compact_followup_controls as fixtures

CONFIG = dict(ui=dict(internal_platform='cTrader', external_platform='MT5'))


def port_raising(errors):
    def snapshot(platform, role):
        raise errors[role]
    return NS(snapshot_positions=snapshot)


class NotOpenSidesTests(unittest.TestCase):
    def test_window_not_open_is_told_apart_from_other_read_failures(self):
        port = port_raising(dict(internal=AutomationError('No visible window matched: 測試'),
                                 external=AutomationError('MT5 綁定帳號對應 0 個主視窗。')))
        result = collect_close_profiles([('測試', CONFIG)], lambda *a: port)
        self.assertEqual(result['unknown'], ['測試'])
        self.assertEqual(result['unread_sides'], {'測試': ['場內', '場外']})
        self.assertEqual(result['not_open'], {'測試': ['場內', '場外']})
        port = port_raising(dict(internal=AutomationError('No visible window matched: 測試'),
                                 external=RuntimeError('讀取逾時')))
        result = collect_close_profiles([('測試', CONFIG)], lambda *a: port)
        self.assertEqual(result['not_open'], {'測試': ['場內']})


class RestCloseNotOpenTests(unittest.TestCase):
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown
    setUpClass = classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    _rest_due = close_both_tests.CloseBothConfirmationTests._rest_due
    _remember = close_both_tests.CloseBothConfirmationTests._remember

    def run_due(self, result):
        due = self._rest_due()
        self._remember(result)
        with patch.object(self.w, '_start_rest_close_countdown') as countdown, \
             patch('trading_helper.gui.flash_toast') as toast:
            self.w._check_rest_close(due + timedelta(seconds=5))
        return countdown, toast

    def test_plan_with_its_platforms_closed_is_left_out_and_said(self):
        name = self.w.profiles.active_name
        countdown, toast = self.run_due(dict(rows=[], unknown=[name], unread_sides={name: ['場內', '場外']},
                                             not_open={name: ['場內', '場外']}))
        countdown.assert_not_called()
        self.assertIn('平台沒開', toast.call_args.args[1])

    def test_settings_that_grow_wider_stay_on_the_screen(self):
        dialog = gui.RestCloseSettingsDialog(self.w)
        self.addCleanup(dialog.close)
        dialog.show()
        gui.QApplication.processEvents()
        area = dialog.screen().availableGeometry()
        dialog.move(area.right() + 1 - dialog.width(), dialog.y())
        dialog._choose_minutes(None)                        # 自訂
        for _ in range(4):
            gui.QApplication.processEvents()
        self.assertLessEqual(dialog.x() + dialog.width(), area.right() + 1)
        self.assertGreaterEqual(dialog.x(), area.left())

    def test_a_side_unread_for_another_reason_still_counts_down(self):
        name = self.w.profiles.active_name
        countdown, _toast = self.run_due(dict(rows=[], unknown=[name], unread_sides={name: ['場內', '場外']},
                                              not_open={name: ['場內']}))
        countdown.assert_called_once_with(schemes=[name])


class HelperCloseTradePnlTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    def helper_closing(self):
        w = self.w
        name = w.profiles.active_name
        w._close_both_at = time.monotonic()
        w._close_both_result_profiles = [name]
        w._close_both_closed_tickets = {(name, '777')}
        w._close_both_target_roles = {(name, '777'): 'external'}
        return name

    def event(self, name):
        return dict(ticket=777, profile=name, outcome=None, pnl={'external': (-1250.4, False)})

    def test_mt5_pnl_after_the_close_result_reaches_the_card(self):
        name = self.helper_closing()
        self.w._register_manual_closes(name + '｜場外 MT5：已平倉，並確認無剩餘持倉。', rest=True)
        with patch.object(self.w, '_after_close_update') as update:
            self.w._live_pnl_closed(self.event(name))
        update.assert_not_called()
        card = self.w._close_followup_card()
        self.assertEqual(card['pnl_external'], '-$1,250.40')
        self.assertEqual(self.w.close_history.rows()[0]['pnl_external'], '-$1,250.40')

    def test_mt5_pnl_before_the_close_result_is_kept_for_its_card(self):
        name = self.helper_closing()
        with patch.object(self.w, '_after_close_update'):
            self.w._live_pnl_closed(self.event(name))
        self.w._register_manual_closes(name + '｜場外 MT5：已平倉，並確認無剩餘持倉。', rest=True)
        self.assertEqual(self.w._close_followup_card()['pnl_external'], '-$1,250.40')

    def test_old_kept_pnl_is_not_used(self):
        name = self.helper_closing()
        self.w._pending_close_pnl = {name: (time.time() - 500, '777', {'external': (-5.0, False)})}
        self.w._register_manual_closes(name + '｜場外 MT5：已平倉，並確認無剩餘持倉。', rest=True)
        self.assertNotIn('pnl_external', self.w._close_followup_card())


if __name__ == '__main__':
    unittest.main()
