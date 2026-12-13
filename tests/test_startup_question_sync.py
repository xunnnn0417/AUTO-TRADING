"""Start-up 「開啟平台」 question: the current 方案's sync goes on behind it
when its platforms are open already. Offline fakes only."""
from unittest.mock import patch
import unittest

from trading_helper import gui
import test_compact_followup_controls as fixtures
import test_sheet_balance_sync as full_sync

MODAL = 'trading_helper.sheet_balance_sync.QApplication.activeModalWidget'


class StartupQuestionSyncTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown
    prepare = full_sync.FullSyncTests.prepare
    readback = full_sync.FullSyncTests.readback
    ready = full_sync.FullSyncTests.ready

    def advance_with(self, modal, closed):
        m = self.prepare()
        self.ready(m)
        box = object()
        self.w._startup_open_box, self.w._startup_closed_profiles = box, set(closed)
        self.addCleanup(setattr, self.w, '_startup_open_box', None)
        with patch(MODAL, return_value=box if modal == 'question' else object()), \
             patch.object(self.w, 'read_internal_balance') as flag:
            m.advance()
        m.finish()
        return flag

    def test_open_platforms_sync_behind_the_question(self):
        self.advance_with('question', {'其他方案'}).assert_called_once_with('sync')

    def test_current_plan_not_open_waits_for_the_answer(self):
        self.advance_with('question', {self.w.profiles.active_name}).assert_not_called()

    def test_any_other_dialog_still_pauses_the_sync(self):
        self.advance_with('other', set()).assert_not_called()

    def test_next_sl_waits_until_the_question_is_closed(self):
        m = self.prepare()
        calls = []

        def answer(_box):
            self.assertIsNotNone(self.w._startup_open_box)
            m._prepare_sl()                    # the sync finished meanwhile
            self.assertEqual(calls, [])
            return 0

        with patch.object(self.w, '_prepare_sl_after_sync', side_effect=lambda: calls.append(1)), \
             patch.object(gui.QMessageBox, 'exec', answer):
            self.w._ask_open_platforms_at_start(['其他方案 的 cTrader'])
        self.assertEqual(calls, [1])
        self.assertIsNone(self.w._startup_open_box)


if __name__ == '__main__':
    unittest.main()
