import unittest
from trading_helper.balance_audit import BalanceAudit, display


class BalanceAuditTests(unittest.TestCase):
    def setUp(self):
        self.now = 100
        self.audit = BalanceAudit(lambda: self.now)

    def test_same_values_are_new_read_evidence_but_another_context_is_unknown(self):
        self.audit.begin('a')
        self.audit.sample('a', '50000', '0', False)
        self.now = 120
        self.audit.begin('a')
        self.audit.sample('a', '50000', '0', False)
        self.assertEqual(self.audit.payload('a')['at'], 120)
        self.assertEqual(self.audit.payload('b')['state'], 'unknown')

    def test_pending_requires_matching_readback_and_failure_keeps_last_good_time(self):
        self.audit.sample('a', '50000', '0', False)
        self.now = 120
        self.audit.sample('a', '50010', '10', True)
        self.assertEqual(self.audit.payload('a')['state'], 'pending')
        self.assertFalse(self.audit.verify('a', '50010', '0'))
        self.assertTrue(self.audit.verify('a', '50010', '10'))
        self.now = 150
        self.audit.begin('a')
        self.audit.fail('a')
        self.assertEqual(self.audit.payload('a')['at'], 120)
        self.assertIn('上次成功', display(self.audit.payload('a'), 150)[0])

    def test_custom_values_or_drafts_do_not_reuse_green_platform_evidence(self):
        self.audit.sample('a', '50000', '0', False)
        self.assertEqual(self.audit.payload('a', ('50001','0'))['state'], 'changed')
        self.assertEqual(self.audit.payload('a', ('50000','0'), ['50002',''])['state'], 'draft')
        self.audit.sample('a','50000','0',False,baseline=False)
        self.assertEqual(self.audit.payload('a')['state'], 'baseline')
