"""填入 pressed: a platform that cannot be read (minimized cTrader) no longer
stops the next SL from being prepared; positions actually seen still do.
Offline fakes only."""
from types import SimpleNamespace as NS
from unittest.mock import patch
import unittest

from trading_helper import gui
from trading_helper.post_close_sl import prepare_next_sl
import test_close_lifecycle_0106 as lifecycle
from test_post_close_preparation import PostClosePreparationTests


class PrepareUnknownOkTests(unittest.TestCase):
    setup_case = PostClosePreparationTests.setup_case
    write = PostClosePreparationTests.write

    def unreadable(self, *_a):
        raise gui.AutomationError("cTrader 持倉分頁未確認（0 個可見清單），略過這次唯讀檢查。")

    def test_unreadable_platform_is_prepared_on_fill_only(self):
        for positions in (self.unreadable, lambda *a: None):
            card = self.setup_case()
            result = prepare_next_sl(self.reader, self.config, card, positions=positions,
                                     valid=lambda: True, unknown_ok=True)
            self.assertEqual(result['kind'], 'updated')
            self.assertEqual(len(self.writes), 1)
        card = self.setup_case()
        with self.assertRaises(gui.AutomationError):
            prepare_next_sl(self.reader, self.config, card, positions=self.unreadable, valid=lambda: True)
        self.assertEqual(self.writes, [])

    def test_positions_actually_seen_still_block_on_fill(self):
        card = self.setup_case()
        result = prepare_next_sl(self.reader, self.config, card, positions=lambda *a: (NS(ticket='old'),),
                                 valid=lambda: True, unknown_ok=True)
        self.assertEqual(result['kind'], 'waiting')
        self.assertEqual(self.writes, [])


class FillMarksJobTests(unittest.TestCase):
    setUpClass = classmethod(lifecycle.fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = lifecycle.CloseLifecycleTests.setUp
    tearDown = lifecycle.CloseLifecycleTests.tearDown
    card = lifecycle.CloseLifecycleTests.card

    def test_fill_marks_the_new_job_on_fill(self):
        card = self.card()
        card['next_sl_status'] = 'error'
        name = card['profile']
        with patch.object(gui.QTimer, 'singleShot'), \
             patch('trading_helper.gui.is_test_profile', return_value=False):
            self.assertTrue(self.w._prepare_sl_then(lambda: None, lambda: None))
        self.assertTrue(self.w._next_sl_jobs[name]['on_fill'])

    def test_a_job_already_reading_is_followed_by_a_fresh_fill(self):
        name = self.w.profiles.active_name
        after, again = (lambda: 'after'), (lambda: 'again')
        job = dict(card=dict(profile=name), phase='working')
        self.w._next_sl_jobs = {name: job}
        self.assertTrue(self.w._prepare_sl_then(after, again))
        self.assertIs(job['then'], again)
        job['on_fill'] = True
        self.assertTrue(self.w._prepare_sl_then(after, again))
        self.assertIs(job['then'], after)


if __name__ == '__main__':
    unittest.main()
