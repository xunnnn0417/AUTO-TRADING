"""Phone open is ready fast: a fresh verified sync is reused (A) and the
場內 balance is read alongside the sheet (B). Offline fakes only."""
from decimal import Decimal
from unittest.mock import patch
import time
import unittest

import test_compact_followup_controls as fixtures
import test_sheet_balance_sync as full_sync


class PhoneOpenFastSyncTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown
    prepare = full_sync.FullSyncTests.prepare
    readback = full_sync.FullSyncTests.readback
    ready = full_sync.FullSyncTests.ready

    def synced(self):
        """One verified sync that found nothing to change."""
        m = self.prepare()
        self.ready(m)
        m.use_platform_sample('50000')
        with patch.object(self.w, '_write_trade_parameter_values') as write:
            m.advance()
        write.assert_not_called()
        self.assertFalse(m.busy)
        return m

    def test_phone_open_right_after_a_verified_sync_is_ready_at_once(self):
        m = self.synced()
        self.w.request_full_refresh('phone')
        self.assertFalse(m.busy)
        self.w.request_full_refresh('main')      # the PC's own re-read always runs
        self.assertTrue(m.busy)
        m.finish()

    def test_trade_close_expiry_or_changed_values_sync_again(self):
        for change in ('trade', 'expired', 'values'):
            m = self.synced()
            if change == 'trade':
                m.invalidate()
            elif change == 'expired':
                at, key = m.fresh
                m.fresh = (at - m.FRESH_SECONDS - 1, key)
            else:
                from dataclasses import replace
                self.w.instruction = replace(self.w.instruction, internal_balance=Decimal('49000'))
            self.w.request_full_refresh('phone')
            self.assertTrue(m.busy, change)
            m.finish()

    def wait_prefetch(self, m):
        box = m.prefetch
        self.assertIsNotNone(box)
        deadline = time.monotonic() + 3
        while not box['done'] and time.monotonic() < deadline:
            time.sleep(0.01)

    def test_balance_read_alongside_the_sheet_is_used_without_a_second_read(self):
        m = self.prepare()
        m.PREFETCH = True
        with patch.object(self.w, '_read_internal_balance_value', return_value=Decimal('50000')) as reader, \
             patch.object(self.w, 'read_sheet'):
            self.w.request_full_refresh('phone')
            m.advance()                          # queued -> starting: both reads start
            self.wait_prefetch(m)
        reader.assert_called_once_with('cTrader')
        self.ready(m)
        with patch.object(self.w, 'read_internal_balance') as flag, \
             patch.object(self.w, '_write_trade_parameter_values') as write:
            m.advance()
        flag.assert_not_called()
        write.assert_not_called()
        self.assertFalse(m.busy)
        self.assertIn('皆無變動', self.w._balance_read_message)

    def test_failed_parallel_read_falls_back_to_the_normal_read(self):
        m = self.prepare()
        m.PREFETCH = True
        with patch.object(self.w, '_read_internal_balance_value', side_effect=RuntimeError('x')), \
             patch.object(self.w, 'read_sheet'):
            self.w.request_full_refresh('phone')
            m.advance()
            self.wait_prefetch(m)
        self.ready(m)
        with patch.object(self.w, 'read_internal_balance') as flag:
            m.advance()
        flag.assert_called_once_with('sync')
        m.finish()

    def test_parallel_read_still_running_is_waited_for(self):
        m = self.prepare()
        m.PREFETCH = True
        with patch.object(self.w, 'read_sheet'):
            self.w.request_full_refresh('phone')
            with patch.object(m, '_start_prefetch'):
                m.advance()
        m.prefetch = dict(platform='cTrader', context=self.w._balance_context(),
                          started=time.monotonic(), done=False, value=None)
        self.ready(m)
        with patch.object(self.w, 'read_internal_balance') as flag:
            m.advance()
        flag.assert_not_called()
        self.assertEqual(m.phase, 'ready')
        m.finish()


if __name__ == '__main__':
    unittest.main()
