"""A page reload queues data sync without replacing any trade receipt."""
import unittest
from unittest.mock import patch
import test_mobile_remote as mobile


class MobileRefreshTests(unittest.TestCase):
    setUpClass = classmethod(mobile.MobileDesktopAdapterTests.setUpClass.__func__)
    setUp = mobile.MobileDesktopAdapterTests.setUp
    tearDown = mobile.MobileDesktopAdapterTests.tearDown
    command = mobile.MobileDesktopAdapterTests.command

    def test_refresh_during_busy_operation_keeps_the_trade_ledger(self):
        c = self.controller
        c.store.begin(self.device, 'a'*24, 'fill_both', 'offline-digest')
        self.w._active_tasks = 1
        with patch.object(self.w, 'request_full_refresh') as refresh:
            request = self.command('refresh_sheet')
        self.w._active_tasks = 0
        refresh.assert_called_once_with('phone')
        self.assertEqual(c.store.latest(self.device)['id'], 'a'*24)
        self.assertEqual(self.replies[-1]['type'], 'ack')
        with patch.object(self.w, 'request_full_refresh') as refresh:
            request['revision'] = -1  # lost acknowledgement, same page ID
            c._command(self.device, request)
        refresh.assert_not_called()
        self.assertEqual(self.replies[-1]['type'], 'ack')

    def test_stale_lease_or_extra_args_cannot_schedule_refresh(self):
        with patch.object(self.w, 'request_full_refresh') as refresh:
            self.command('refresh_sheet', lease='stale')
            self.assertEqual(self.replies[-1]['type'], 'rejected')
            self.command('refresh_sheet', {'trade': True})
            self.assertEqual(self.replies[-1]['type'], 'rejected')
        refresh.assert_not_called()

    def test_identifier_reuse_with_changed_args_is_rejected(self):
        with patch.object(self.w, 'request_full_refresh') as refresh:
            request = self.command('refresh_sheet')
            request['args'] = {'unexpected': True}
            self.controller._command(self.device, request)
        refresh.assert_called_once()
        self.assertEqual(self.replies[-1]['type'], 'rejected')
