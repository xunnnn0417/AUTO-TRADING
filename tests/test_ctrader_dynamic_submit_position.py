"""Read-only synthetic checks for dynamic cTrader Place order position.
Never clicks any actual trading window.
"""
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from trading_helper.demo_broker_port import DemoUiBrokerPort
from trading_helper.windows import AutomationError, WindowInfo


NEW_ID="Button_PlaceOrder_AId"                    # cTrader 5.12.11
NEW_PARENTS=("Button_PlaceOrder_AId","PropertySectionView_AId")


def panel(tab="AspSymbolMarketTab_AId", form=True):
    """Children of the Place order panel: 4 order-type tabs (one selected)
    and the market-order form, as read from cTrader 5.12.11."""
    kid=lambda aid,selected=False,visible=True: SimpleNamespace(
        element_info=SimpleNamespace(automation_id=aid),
        is_selected=lambda: selected, is_visible=lambda: visible)
    tabs=[kid(t,t==tab) for t in ("AspSymbolMarketTab_AId","AspSymbolLimitTab_AId",
                                 "AspSymbolStopTab_AId","AspSymbolStopLimitTab_AId")]
    return tabs+([kid("AspNewMarketOrderControl_AId")] if form else [])+[kid("Button_PlaceOrder_AId")]


class FakeNativeButton:
    def __init__(self, rect=(1471, 720, 1867, 743), parents=None, aid=None, kids=None):
        self.element_info=SimpleNamespace(
            control_type="Button",
            automation_id=aid or (
                "Orders_Create_MarketOrderPlaceButtonControl__Button_"
                "NewOrdersWindowPlaceOrder_AId"
            )
        )
        self.rect=rect
        self.kids=panel() if kids is None else kids
        self.parents=parents or (
            "AspPlaceOrderButton_AId", "PropertySectionView_AId"
        )
        self.level=0

    def is_visible(self):return True
    def is_enabled(self):return True
    def rectangle(self):
        a,b,c,d=self.rect
        return SimpleNamespace(left=a, top=b, right=c, bottom=d)
    def parent(self):
        if self.level>=len(self.parents):
            raise AssertionError("unexpected parent traversal")
        p=SimpleNamespace(element_info=SimpleNamespace(
            automation_id=self.parents[self.level]
        ))
        self.level+=1
        p.parent=lambda: self.parent()
        p.children=lambda: list(self.kids)
        return p


class DynamicCTraderPlaceOrderTests(unittest.TestCase):
    def setUp(self):
        self.win=WindowInfo(330,"cTrader 5.10.20",-9,-9,1929,1029)
        self.point=dict(x_px=1678,y_px=597,window_width=1938,
                        window_height=1038)
        self.profile={"points":{"order_submit_button":self.point}}
        self.automation=MagicMock()
        self.automation._last_verified_fills={
            ("cTrader","internal"):{
                "direction":"BUY", "symbol":"GOLD",
                "values":{"lot_input":0.16,"sl_input":-527,"tp_input":3378},
            }
        }
        self.automation.windows.screen_point.side_effect=(
            lambda w,p:(w.left+p["x_px"],w.top+p["y_px"])
        )
        self.automation.windows.relative_point.side_effect=(
            lambda w,x,y:dict(
                x_px=x-w.left,y_px=y-w.top,
                window_width=w.width,window_height=w.height
            )
        )
        self.port=DemoUiBrokerPort(self.automation,lambda message:None)
        self.port.set_expected_symbol("GOLD")
        self.port.inspect_account=MagicMock()
        self.port.verify_order_form=MagicMock()
        self.port._form_window=MagicMock(return_value=(self.profile,self.win))
        self.buttons=[FakeNativeButton()]

    def submit(self,submit_deadline=None):
        desktop=SimpleNamespace(window=lambda handle:SimpleNamespace(
            descendants=lambda control_type=None:list(self.buttons)
        ))
        with patch("pywinauto.Desktop",return_value=desktop):
            self.port.submit_once(
                "cTrader","internal","BUY",0.16,"key",
                submit_deadline=submit_deadline,
            )

    def test_132_pixel_vertical_shift_targets_unique_real_button(self):
        self.submit()
        self.port.verify_order_form.assert_called_once()
        self.automation.windows.click.assert_called_once()
        w,p=self.automation.windows.click.call_args.args
        self.assertEqual(w,self.win)
        self.assertEqual(
            self.automation.windows.screen_point(w,p),(1669,731)
        )

    def test_no_shift_keeps_saved_calibration(self):
        self.point["y_px"]=740
        self.submit()
        self.automation.windows.click.assert_called_once_with(
            self.win,self.point
        )

    def test_large_shift_never_clicks(self):
        self.point["y_px"]=300
        with self.assertRaisesRegex(AutomationError,"重新校準"):
            self.submit()
        self.automation.windows.click.assert_not_called()

    def test_horizontal_misalignment_never_clicks(self):
        self.point["x_px"]=500
        with self.assertRaises(AutomationError):
            self.submit()
        self.automation.windows.click.assert_not_called()

    def test_wrong_parent_never_clicks(self):
        self.buttons=[FakeNativeButton(
            parents=("AspNewMarketOrderControl_AId","SomethingElse")
        )]
        with self.assertRaisesRegex(AutomationError,"下單面板"):
            self.submit()
        self.automation.windows.click.assert_not_called()

    def test_expired_recovery_deadline_is_checked_after_final_readback(self):
        with patch(
            "trading_helper.demo_broker_port.time.monotonic",
            return_value=10.0,
        ):
            with self.assertRaisesRegex(AutomationError,"未點擊送單鍵"):
                self.submit(submit_deadline=9.0)
        self.port.verify_order_form.assert_called_once()
        self.automation.windows.click.assert_not_called()
        self.assertIn(
            "deadline_expired",self.port.submit_phase_timings["internal"]
        )

    def test_ctrader_5_12_11_place_order_clicks(self):
        # 2026-12-21: cTrader 5.12.11 renamed the button; entries stopped.
        self.buttons=[FakeNativeButton(aid=NEW_ID,parents=NEW_PARENTS)]
        self.submit()
        self.automation.windows.click.assert_called_once()

    def test_new_and_old_names_never_mix(self):
        old_aid=FakeNativeButton().element_info.automation_id
        for aid,parents in ((NEW_ID,("AspPlaceOrderButton_AId","PropertySectionView_AId")),
                            (old_aid,NEW_PARENTS),
                            (NEW_ID,("Button_PlaceOrder_AId","SomethingElse"))):
            with self.subTest(aid=aid,parents=parents):
                self.buttons=[FakeNativeButton(aid=aid,parents=parents)]
                with self.assertRaisesRegex(AutomationError,"下單面板"):
                    self.submit()
        self.automation.windows.click.assert_not_called()

    def test_new_button_needs_the_market_tab(self):
        # Limit / Stop tab selected, or no market form: never clicked.
        for kids in (panel("AspSymbolLimitTab_AId"), panel("AspSymbolStopTab_AId"),
                     panel("AspSymbolStopLimitTab_AId"), panel(form=False), []):
            with self.subTest(kids=len(kids)):
                self.buttons=[FakeNativeButton(aid=NEW_ID,parents=NEW_PARENTS,kids=kids)]
                with self.assertRaisesRegex(AutomationError,"市價單"):
                    self.submit()
        self.automation.windows.click.assert_not_called()

    def test_old_button_path_does_not_read_the_tabs(self):
        # The old id named the market button itself: unchanged behavior.
        self.buttons=[FakeNativeButton(kids=[])]
        self.submit()
        self.automation.windows.click.assert_called_once()

    def test_old_and_new_button_together_never_clicks(self):
        self.buttons=[FakeNativeButton(),FakeNativeButton(aid=NEW_ID,parents=NEW_PARENTS)]
        with self.assertRaisesRegex(AutomationError,"唯一"):
            self.submit()
        self.automation.windows.click.assert_not_called()

    def test_inventory_asks_for_both_button_names(self):
        from trading_helper.uia_inventory import PLACE_ORDER_ID
        with patch("trading_helper.demo_broker_port.fresh_controls",return_value=[]) as query, \
             patch("pywinauto.Desktop"):
            self.port._fresh_form_controls(self.win)
        self.assertEqual(set(query.call_args.kwargs["button_ids"]),{PLACE_ORDER_ID,NEW_ID})

    def test_multiple_buttons_never_clicks(self):
        self.buttons=[FakeNativeButton(),FakeNativeButton()]
        with self.assertRaisesRegex(AutomationError,"唯一"):
            self.submit()
        self.automation.windows.click.assert_not_called()

    def test_no_button_never_clicks(self):
        self.buttons=[]
        with self.assertRaisesRegex(AutomationError,"UIA"):
            self.submit()
        self.automation.windows.click.assert_not_called()


if __name__=="__main__":
    unittest.main()
