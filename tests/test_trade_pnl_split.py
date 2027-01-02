"""本筆盈虧 per side (場內 / 場外) on the closed card, notice and 交易紀錄.
Display only: nothing here touches a platform."""
import tempfile
import time
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace as NS

from trading_helper import trade_pnl


class TradePnlTextTests(unittest.TestCase):
    def test_money_and_estimate_text(self):
        self.assertEqual(trade_pnl.amount_text(1262.5), "+$1,262.50")
        self.assertEqual(trade_pnl.amount_text(Decimal("-1240")), "-$1,240.00")
        self.assertEqual(trade_pnl.amount_text(1260, approx=True), "約 +$1,260.00")
        self.assertEqual(trade_pnl.amount_text(None), "")

    def test_balance_change_needs_two_different_balances(self):
        self.assertEqual(trade_pnl.balance_change("$100,000.00", "$98,760.00"), Decimal("-1240.00"))
        self.assertIsNone(trade_pnl.balance_change("$100,000.00", "100000"))   # not updated yet
        self.assertIsNone(trade_pnl.balance_change(None, "98,760"))

    def test_mt5_realized_sums_every_deal_of_the_position(self):
        deals = [NS(entry=0, profit=0.0, commission=-3.5, swap=0.0, fee=0.0),
                 NS(entry=1, profit=1270.0, commission=-3.5, swap=-0.5, fee=0.0)]
        self.assertEqual(trade_pnl.mt5_realized(deals), 1262.5)
        self.assertIsNone(trade_pnl.mt5_realized([NS(entry=0, profit=5.0)]))   # no exit deal
        self.assertIsNone(trade_pnl.mt5_realized([NS(entry=1)]))               # no amounts

    def test_an_estimate_never_replaces_an_exact_amount(self):
        card = {}
        trade_pnl.apply_event(card, {"internal": (-1240, False), "external": (1260, True)})
        trade_pnl.apply_event(card, {"internal": (-1250, True)})
        self.assertEqual(card, {"pnl_internal": "-$1,240.00", "pnl_external": "約 +$1,260.00"})
        trade_pnl.apply_event(card, {"external": (1262.5, False)})
        self.assertEqual(card["pnl_external"], "+$1,262.50")

    def test_notice_line(self):
        self.assertEqual(trade_pnl.notice_line({"pnl_internal": "-$1,240.00", "pnl_external": "約 +$1,260.00"}),
                         "本筆盈虧：場內 -$1,240.00｜場外 約 +$1,260.00")
        self.assertEqual(trade_pnl.notice_line({"pnl_external": "+$1.00"}), "本筆盈虧：場內 —｜場外 +$1.00")
        self.assertEqual(trade_pnl.notice_line({}), "")
        self.assertEqual(trade_pnl.notice_line(None), "")

    def test_notice_colors_the_amounts(self):
        from trading_helper.trade_notice import colored_body, GAIN, LOSS
        html = colored_body("本筆盈虧：場內 -$1,240.00｜場外 約 +$1,260.00")
        self.assertIn(f'color:{LOSS}">-$1,240.00', html)
        self.assertIn(f'color:{GAIN}">+$1,260.00', html)


class Mt5CloseEventTests(unittest.TestCase):
    def setUp(self):
        from trading_helper.live_pnl import LivePnlMonitor
        self.closed = []
        self.mon = LivePnlMonitor(lambda: None, lambda _v: None, closed=self.closed.append)
        self.deals = []
        self.mt = NS(positions=[NS(ticket=7)], account=NS(login=1, server="S"),
                     history_deals_get=lambda position: self.deals)
        self.mt.account_info = lambda: self.mt.account
        self.mt.positions_get = lambda: self.mt.positions
        self.mt.initialize = lambda **_k: True
        self.entry = {"profile": "測試", "terminal": "T1", "mt5_role": "external",
                      "account": NS(account_id="1", server="S")}
        self.mon._read_account(self.mt, self.entry)
        self.mt.positions = []
        # amounts remembered at entry: 場外 [tp, sl], 場內 (other) [tp, sl]
        self.mon._targets[7] = {"profile": "測試", "mt5_role": "external",
                                "mine": [1300.0, -1250.0], "other": [1280.0, -1240.0]}

    def test_external_mt5_tp_exact_and_internal_estimated_sl(self):
        self.deals = [NS(entry=1, reason=5, profit=1266.0, commission=-3.5, swap=0.0, fee=0.0)]
        self.mon._read_account(self.mt, self.entry)
        self.assertEqual(self.closed[-1]["pnl"], {"external": (1262.5, False), "internal": (-1240.0, True)})

    def test_internal_mt5_sl_means_external_tp_estimate(self):
        self.entry["mt5_role"] = "internal"
        self.mon._targets[7]["mt5_role"] = "internal"
        self.deals = [NS(entry=1, reason=4, profit=-1236.5, commission=-3.5, swap=0.0, fee=0.0)]
        self.mon._read_account(self.mt, self.entry)
        self.assertEqual(self.closed[-1]["outcome"], "tp")
        self.assertEqual(self.closed[-1]["pnl"], {"internal": (-1240.0, False), "external": (1280.0, True)})

    def test_no_other_side_no_estimate(self):
        self.entry["other_none"] = True
        self.deals = [NS(entry=1, reason=5, profit=10.0)]
        self.mon._read_account(self.mt, self.entry)
        self.assertEqual(self.closed[-1]["pnl"], {"external": (10.0, False)})


class ClosedCardTests(unittest.TestCase):
    CARD = dict(profile="A", outcome="tp", side="external", counter_side="external",
                balance="$98,760.00", tp="接近 3 單結束", sl="接近 2 單結束", ticket=1)

    def test_card_gets_one_row_taller_only_with_a_trade_pnl(self):
        from PySide6.QtWidgets import QApplication
        from trading_helper.live_pnl_view import LivePnlBar, PNL_ROW
        QApplication.instance() or QApplication([])
        bar = LivePnlBar(compact=True)
        bar.set_closed(dict(self.CARD))
        plain = bar.minimumHeight()
        bar.set_closed(dict(self.CARD, ticket=2, pnl_internal="-$1,240.00", pnl_external="約 +$1,260.00"))
        self.assertEqual(bar.minimumHeight(), plain + PNL_ROW)
        for width in (340, 200):   # narrow: the label shortens, nothing raises
            bar.resize(width, bar.minimumHeight())
            self.assertFalse(bar.grab().isNull())

    def test_phone_gets_the_fields(self):
        from trading_helper.close_followup import public_closed_card
        shown = public_closed_card(dict(self.CARD, pnl_internal="-$1.00", pnl_external="+$1.00"))
        self.assertEqual((shown["pnl_internal"], shown["pnl_external"]), ("-$1.00", "+$1.00"))
        import trading_helper.remote_mobile as mobile
        page = "".join(v for k, v in vars(mobile).items() if k.isupper() and isinstance(v, str))
        self.assertIn("+lpPnlRow(cc)+", page)          # closed card (canvas + record share it)
        self.assertIn('"<span>本筆 "+lpPnlHtml(row)', page)   # folded record line

    def test_phone_has_the_colours_of_the_computer(self):
        """White until 2027-01-01: the page refuses a style written in HTML."""
        from PySide6.QtQml import QJSEngine
        from PySide6.QtWidgets import QApplication
        from trading_helper.live_pnl_view import GAIN, LOSS, MUTED
        from trading_helper.remote_mobile import ASSETS
        QApplication.instance() or QApplication([])
        css, script = ASSETS["/app.css"][1], ASSETS["/app.js"][1]
        for name, color in (("up", GAIN), ("down", LOSS), ("word", MUTED)):
            self.assertIn(".pnl-%s{color:%s}" % (name, color), css)
        begin = script.index("function lpPnlHtml")
        engine = QJSEngine()
        engine.evaluate(script[begin:script.index("function lpPnlRow", begin)])
        row = engine.evaluate('lpPnlHtml({pnl_internal:"-$1,240.00",pnl_external:"約 +$1,260.00"})').toString()
        self.assertIn('<span class="pnl-down">-$1,240.00</span>', row)
        self.assertIn('約 </span><span class="pnl-up">+$1,260.00</span>', row)
        self.assertIn('<span class="pnl-word">—</span>', engine.evaluate("lpPnlHtml({})").toString())
        for url, (_kind, text) in ((u, a) for u, a in ASSETS.items() if isinstance(a[1], str)):
            self.assertNotIn('style="', text.replace('setAttribute("style"', ""), url)


class TradeRecordPnlTests(unittest.TestCase):
    def test_saved_and_shown_on_the_folded_line(self):
        from PySide6.QtWidgets import QApplication, QLabel
        from trading_helper.close_history import CloseHistory, history_widget
        QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = CloseHistory(Path(folder.name) / "history.json")
        now = time.time()
        for i in range(2):
            store.upsert(dict(close_id=f"c{i}", profile="A", outcome="tp", side="external", daily_pnl="+1.00",
                              internal_closed_confirmed_at=now - 1000 * (i + 1),
                              pnl_internal="-$1,240.00", pnl_external="約 +$1,260.00"))
            store._rows[f"c{i}"]["recorded_at"] = now - 1000 * (i + 1)
        again = CloseHistory(Path(folder.name) / "history.json")
        self.assertEqual(again.row("c0")["pnl_external"], "約 +$1,260.00")
        view = history_widget(again)
        texts = [label.text() for label in view.findChildren(QLabel)]
        self.assertTrue(any(t.startswith("本筆") and "約 " in t and "+$1,260.00" in t for t in texts))


class InternalBalancePnlTests(unittest.TestCase):
    def test_balance_read_back_gives_the_exact_internal_amount(self):
        from trading_helper.gui import TradingHelperApp
        app = NS(close_history=NS(row=lambda _id: {"balance_before": "$100,000.00"}))
        card = {"close_id": "c", "pnl_internal": "約 -$1,250.00"}
        TradingHelperApp._apply_internal_pnl(app, card, Decimal("98760"))
        self.assertEqual(card["pnl_internal"], "-$1,240.00")
        card = {"close_id": "c", "balance_before_retry": "98760", "pnl_internal": "約 -$1,250.00"}
        TradingHelperApp._apply_internal_pnl(app, card, Decimal("98760"))   # unchanged: keep the estimate
        self.assertEqual(card["pnl_internal"], "約 -$1,250.00")


if __name__ == "__main__":
    unittest.main()
