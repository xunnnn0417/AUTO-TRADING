from pathlib import Path
import tempfile,json,unittest


class CloseHistoryTests(unittest.TestCase):
    def test_late_read_updates_same_entry_and_keeps_first_confirmation(self):
        from trading_helper.close_history import CloseHistory
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'history.json';store=CloseHistory(path)
            card=dict(profile='A',ticket='T',side='internal',outcome='sl',close_id='unique',
                internal_closed_confirmed_at=100,balance_status='same')
            store.upsert(card)
            store.upsert({**card,'internal_closed_confirmed_at':200},balance='50,200.00',tp='接近 1 單結束')
            rows=CloseHistory(path).rows()
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]['internal_closed_confirmed_at'],100)
            self.assertEqual(rows[0]['balance'],'50,200.00')
            self.assertEqual(rows[0]['tp'],'接近 1 單結束')

    def test_private_bindings_and_journal_are_never_persisted_in_history(self):
        from trading_helper.close_history import CloseHistory
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'history.json';store=CloseHistory(path)
            store.upsert(dict(profile='A',ticket='T',close_id='id',followup_context=('secret',),
                expected_recovery_balance='private',outcome='closed'))
            text=path.read_text(encoding='utf-8')
            self.assertNotIn('secret',text);self.assertNotIn('private',text)

    def test_malformed_existing_history_is_preserved(self):
        from trading_helper.close_history import CloseHistory
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'history.json';path.write_text('bad data',encoding='utf-8')
            store=CloseHistory(path)
            with self.assertRaises(ValueError):store.upsert(dict(close_id='id',profile='A'))
            self.assertEqual(path.read_text(encoding='utf-8'),'bad data')

    def test_mixed_invalid_rows_are_not_silently_removed_from_existing_file(self):
        import json
        from trading_helper.close_history import CloseHistory
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'history.json';original=json.dumps(dict(version=1,rows=[dict(id='ok',recorded_at=1),dict(profile='missing-id')]))
            path.write_text(original,encoding='utf-8');store=CloseHistory(path)
            with self.assertRaises(ValueError):store.upsert(dict(close_id='new',profile='A'))
            self.assertEqual(path.read_text(encoding='utf-8'),original)
