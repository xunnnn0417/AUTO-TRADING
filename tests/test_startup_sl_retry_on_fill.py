"""After a restart there is no close card: a start-up SL preparation that did
not finish is run again when 填入 is pressed, instead of asking for a manual
預期止損點. Offline fakes only."""
from unittest.mock import patch
import unittest

from trading_helper import gui
from trading_helper.post_close_sl import preparation_scope, repeat_context
import test_close_lifecycle_0106 as lifecycle


class StartupPreparationRetryTests(unittest.TestCase):
    setUpClass = classmethod(lifecycle.fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = lifecycle.CloseLifecycleTests.setUp
    tearDown = lifecycle.CloseLifecycleTests.tearDown
    card = lifecycle.CloseLifecycleTests.card

    def failed_startup(self, unchanged=True):
        w = self.w
        self.card()
        w._close_followups.clear()
        name = w.profiles.active_name
        w.store.data['ui'].update(
            last_auto_entry_sl_context=repeat_context(name, w.store.data['sheet'].get('spreadsheet_url', ''),
                                                      w.instruction),
            last_auto_entry_sl_points='-8' if unchanged else '-12',
            last_auto_entry_sl_scope=preparation_scope(w.store.data))
        w._next_sl_sync_failures = {name: w._close_followup_context(name)}
        self.assertFalse(w._entry_sl_ready())
        return name

    def test_fill_runs_the_startup_preparation_again_then_continues(self):
        name = self.failed_startup()
        roles = ('internal', 'external')
        with patch.object(gui.QTimer, 'singleShot') as timer, \
             patch('trading_helper.gui.is_test_profile', return_value=False), \
             patch.object(gui, 'flash_toast') as toast, patch.object(gui.QMessageBox, 'information') as box:
            self.w._launch_fill(roles)
            job = self.w._next_sl_jobs[name]
            self.assertTrue(job['card']['preparation_only'])
            box.assert_not_called()
            toast.assert_called_once()
            self.w._next_sl_done(dict(job=job, kind='updated', value='-9'))
            then = timer.call_args.args[2]
            with patch.object(self.w, '_launch_fill') as fill:
                then()
        fill.assert_called_once_with(roles, sl_retried=True)
        self.assertTrue(self.w._entry_sl_ready())

    def test_tighter_sl_goes_straight_to_the_main_screens_question(self):
        """No automatic value exists: the old block is dropped and 填入 shows
        「確認止損與保證金」 instead of 「下一筆 SL 尚未準備完成」."""
        name = self.failed_startup()
        roles = ('internal', 'external')
        with patch.object(gui.QTimer, 'singleShot') as timer, \
             patch('trading_helper.gui.is_test_profile', return_value=False), \
             patch.object(gui, 'flash_toast'), patch.object(gui.QMessageBox, 'information') as box:
            self.w._launch_fill(roles)
            job = self.w._next_sl_jobs[name]
            self.w._next_sl_done(dict(job=job, kind='ask'))
            box.assert_not_called()
            with patch.object(self.w, '_launch_fill') as fill:
                timer.call_args.args[2]()
        fill.assert_called_once_with(roles, sl_retried=True)
        self.assertTrue(self.w._entry_sl_ready())
        self.assertNotIn(name, self.w._next_sl_sync_failures)

    def test_close_card_that_needs_asking_never_blocks_the_fill(self):
        card = self.card()
        card['next_sl_status'] = 'ask'
        self.assertTrue(self.w._entry_sl_ready())
        with patch('trading_helper.gui.is_test_profile', return_value=False):
            self.assertFalse(self.w._queue_next_sl(card, lambda: None))     # asked once, not prepared again

    def test_still_blocked_after_a_restart_says_why(self):
        name = self.failed_startup()
        with patch.object(gui.QTimer, 'singleShot'), \
             patch('trading_helper.gui.is_test_profile', return_value=False), patch.object(gui, 'flash_toast'):
            self.w._launch_fill(('internal', 'external'))
            self.w._next_sl_done(dict(job=self.w._next_sl_jobs[name], kind='waiting', reason='場內仍有持倉'))
        self.assertFalse(self.w._entry_sl_ready())
        self.assertIn('場內仍有持倉', self.w._next_sl_block_text())

    def test_side_panel_fill_is_still_a_side_panel_fill_after_preparing(self):
        self.failed_startup()
        self.w._side_fill_active = True
        with patch.object(gui.QTimer, 'singleShot') as timer, \
             patch('trading_helper.gui.is_test_profile', return_value=False), patch.object(gui, 'flash_toast'):
            self.w._launch_fill(('internal', 'external'))
            self.w._side_fill_active = False            # the press itself is over
            job = next(iter(self.w._next_sl_jobs.values()))
            self.w._next_sl_done(dict(job=job, kind='updated', value='-9'))
            seen = []
            with patch.object(self.w, '_launch_fill', side_effect=lambda *a, **k: seen.append(self.w._side_fill_active)):
                timer.call_args.args[2]()
        self.assertEqual(seen, [True])
        self.assertFalse(self.w._side_fill_active)

    def test_nothing_left_to_prepare_drops_the_old_block_and_fills(self):
        name = self.failed_startup(unchanged=False)     # value already changed since
        roles = ('internal',)
        with patch.object(gui.QTimer, 'singleShot') as timer, \
             patch('trading_helper.gui.is_test_profile', return_value=False), \
             patch.object(gui, 'flash_toast'), patch.object(gui.QMessageBox, 'information') as box:
            self.w._launch_fill(roles)
            box.assert_not_called()
            self.assertNotIn(name, self.w._next_sl_sync_failures)
            with patch.object(self.w, '_launch_fill') as fill:
                timer.call_args.args[2]()
        fill.assert_called_once_with(roles, sl_retried=True)


if __name__ == '__main__':
    unittest.main()
