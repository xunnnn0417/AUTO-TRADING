"""交易紀錄排序：持倉中永遠在最上面；其餘依進場時間（預設）或平倉時間，新到舊。
電腦和手機共用同一套排序。All data is isolated / in memory."""
import json
import tempfile
import time
import unittest
from pathlib import Path

from trading_helper.close_history import CloseHistory, close_time, sort_rows

import test_mobile_remote as fixtures


def rows():
    now = 1_800_000_000.0
    return [
        # 考試 opened first, closed last
        dict(id="exam", profile="考試", state="closed", outcome="tp", entry_at=now - 3000,
             recorded_at=now - 3000, internal_closed_confirmed_at=now - 100),
        # 真金 opened later, closed earlier
        dict(id="real", profile="真金", state="closed", outcome="sl", entry_at=now - 2000,
             recorded_at=now - 2000, internal_closed_confirmed_at=now - 1500),
        # 場外 closed only: no 場內 confirmation time, closed_at is the close
        dict(id="ext", profile="考試", state="closed", outcome="tp", entry_at=now - 5000,
             recorded_at=now - 5000, closed_at=now - 50),
        # 持倉中, the OLDEST entry of all
        dict(id="held", profile="考試", state="open", entry_at=now - 9000, recorded_at=now - 9000),
    ]


class SortRowsTests(unittest.TestCase):
    def test_entry_order_keeps_open_on_top(self):
        self.assertEqual([r["id"] for r in sort_rows(rows())], ["held", "real", "exam", "ext"])
        self.assertEqual([r["id"] for r in sort_rows(rows(), "entry")], ["held", "real", "exam", "ext"])

    def test_close_order_keeps_open_on_top(self):
        self.assertEqual([r["id"] for r in sort_rows(rows(), "close")], ["held", "ext", "exam", "real"])

    def test_close_time_uses_first_close_when_inside_not_confirmed(self):
        by_id = {r["id"]: r for r in rows()}
        self.assertEqual(close_time(by_id["ext"]), by_id["ext"]["closed_at"])
        self.assertEqual(close_time(by_id["exam"]), by_id["exam"]["internal_closed_confirmed_at"])
        self.assertEqual(close_time(dict(recorded_at=5.0)), 5.0)
        self.assertEqual(close_time({}), 0)


class HistoryPageSortTests(unittest.TestCase):
    def test_button_toggles_between_entry_and_close_time(self):
        from PySide6.QtWidgets import QApplication
        from trading_helper.close_history import history_widget
        QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = CloseHistory(Path(folder.name) / "history.json")
        now = time.time()
        store.upsert(dict(close_id="a", profile="考試", outcome="tp", side="external"))
        store._rows["a"].update(entry_at=now - 300, recorded_at=now - 300, internal_closed_confirmed_at=now - 10)
        store.upsert(dict(close_id="b", profile="真金", outcome="sl", side="internal"))
        store._rows["b"].update(entry_at=now - 200, recorded_at=now - 200, internal_closed_confirmed_at=now - 150)
        view = history_widget(store)
        # Delete the page here, not later from the garbage collector: freed
        # by gc (its cards' click lambdas point back at it) it corrupted the
        # heap and crashed the whole unittest run (GitHub, 2026-12-13).
        from shiboken6 import Shiboken
        self.addCleanup(Shiboken.delete, view)
        shown = []
        card = view._card
        view._card = lambda row, key, expanded: (shown.append(row["profile"]), card(row, key, expanded))[1]

        def order():
            shown.clear()
            view.refresh()
            return list(shown)

        self.assertIn("進場時間", view.sort_button.text())
        self.assertEqual(order(), ["真金", "考試"])         # newer 進場 first
        view.sort_button.click()
        self.assertIn("平倉時間", view.sort_button.text())
        self.assertEqual(order(), ["考試", "真金"])         # newer 平倉 first
        view.sort_button.click()
        self.assertIn("進場時間", view.sort_button.text())
        self.assertEqual(order(), ["真金", "考試"])


class HistorySortQueryTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.MobileTransportTests.setUpClass.__func__)
    setUp = fixtures.MobileTransportTests.setUp
    tearDown = fixtures.MobileTransportTests.tearDown
    http = fixtures.MobileTransportTests.http
    pair = fixtures.MobileTransportTests.pair

    def test_sort_is_accepted_and_bad_sort_rejected(self):
        seen = []
        self.server.history_page = lambda query: (seen.append(dict(query)), {"rows": [], "total": 0})[1]
        _, headers, _ = self.pair()
        headers = {'Cookie': headers['Set-Cookie'].split(';')[0]}
        status, _, raw = self.http(path='/api/history?tab=close&limit=25&offset=0&sort=close', headers=headers)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)['rows'], [])
        self.assertEqual(seen[-1]['sort'], 'close')
        self.assertEqual(self.http(path='/api/history?tab=close&sort=newest', headers=headers)[0], 400)


if __name__ == "__main__":
    unittest.main()
