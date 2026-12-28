"""MT5 screenshot fallback is visual PREVIEW only; mock RGB frames, no broker."""
import unittest
from PIL import Image, ImageDraw, ImageFont
from types import SimpleNamespace
from unittest.mock import patch
from trading_helper.mt5_visual_scan import describe_order_dialog, detect_order_dialog_regions
from trading_helper.calibration_scan import inspect_all_targets
from trading_helper.calibration_scan import _resolve_mt5_capture_origin


def frame():
    img=Image.new("RGB",(1126,603),(46,46,46))
    g=ImageDraw.Draw(img)
    # Relative layout from user-provided MT5 screenshot, but only synthetic
    # color blocks and a white pseudo quote; no user/account pixels.
    g.rectangle((250,468,477,495),fill=(227,65,65))
    g.rectangle((495,468,722,495),fill=(63,121,250))
    font=ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf",24)
    g.text((329,366),"81380.06",fill="white",font=font)
    g.text((515,366),"81385.06",fill="white",font=font)
    return img


def order_window(scale=1.0, chart=False, menu=233, back=(249,250,251), ink="black",
                 words=("Sell by Market","Buy by Market"), quote="1.15280 / 1.15280"):
    """The order window as MT5 shows it at first: light, without the chart.
    Drawn at each size, as Windows does; a shrunk picture keeps too much."""
    z=lambda v: round(v*scale)
    img=Image.new("RGB",(z(menu+503+(390 if chart else 0)),z(515)),back)
    g=ImageDraw.Draw(img)
    small=ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf",round(15*scale))
    big=ImageFont.truetype(r"C:\Windows\Fonts\tahoma.ttf",round(30*scale))
    for x,fill,text in ((menu+17,(226,66,66),words[0]),(menu+262,(62,120,250),words[1])):
        g.rectangle((z(x),z(428),z(x)+z(228)-1,z(428)+z(28)-1),fill=fill)
        g.text((z(x+114),z(442)),text,font=small,fill="white",anchor="mm")
    g.text((z(menu+253),z(336)),quote,font=big,fill=ink,anchor="mm")
    return img


class VisualMT5OrderScanTests(unittest.TestCase):
    def test_finds_four_distinct_preview_regions(self):
        areas=detect_order_dialog_regions(frame())
        self.assertEqual(set(areas),{
            "order_submit_sell","order_submit_buy",
            "bid_price_left","ask_price_right",
        })
        red=areas["order_submit_sell"]
        blue=areas["order_submit_buy"]
        bid=areas["bid_price_left"]
        ask=areas["ask_price_right"]
        self.assertLess(red[2],blue[0])
        self.assertLess(bid[3],red[1])
        self.assertLess(ask[3],blue[1])
        self.assertLess((bid[0]+bid[2])/2,red[2])
        self.assertGreater((ask[0]+ask[2])/2,blue[0])
    def test_real_scan_low_confidence_is_previews_not_blocking_warning(self):
        # Regression: visual fallback used to append an advisory to
        # ScanReport.warnings, which disabled ALL checkboxes after preview.
        # No broker window, mouse, account, or order used by this test.
        fake_info=SimpleNamespace(
            rectangle=SimpleNamespace(left=0,top=0,right=1126,bottom=603),
            name="Order: XAUUSD",automation_id="",control_type="Window",
            enabled=True,visible=True,children=lambda:[],
        )
        fake_window=SimpleNamespace(
            element_info=fake_info,window_text=lambda:"Order: XAUUSD",
        )
        fake_desktop=SimpleNamespace(window=lambda handle:fake_window)
        targets=(
            ("bid_price_left","左側 Bid"),
            ("ask_price_right","右側 Ask"),
            ("order_submit_sell","Sell 按市價"),
            ("order_submit_buy","Buy 按市價"),
        )
        with patch("pywinauto.Desktop",return_value=fake_desktop), \
             patch("PIL.ImageGrab.grab",return_value=frame()), \
             patch("trading_helper.calibration_scan._mt5_client_geometry",
                   return_value=((1126,603),(0,0))):
            result=inspect_all_targets(
                912, "MT5", targets, scan_related=False
            )
        self.assertEqual(set(result.candidates),{k for k,_ in targets})
        self.assertFalse(result.warnings, result.warnings)
        self.assertTrue(all(
            "低信度" in item.evidence for item in result.candidates.values()
        ))

    def test_a_window_without_the_two_buttons_says_what_was_seen(self):
        fake_info=SimpleNamespace(
            rectangle=SimpleNamespace(left=0,top=0,right=900,bottom=440),
            name="Order: XAUUSD",automation_id="",control_type="Window",
            enabled=True,visible=True,children=lambda:[],
        )
        fake_window=SimpleNamespace(element_info=fake_info,window_text=lambda:"Order: XAUUSD")
        with patch("pywinauto.Desktop",return_value=SimpleNamespace(window=lambda handle:fake_window)), \
             patch("PIL.ImageGrab.grab",return_value=Image.new("RGB",(900,440),"white")), \
             patch("trading_helper.calibration_scan._mt5_client_geometry",return_value=((900,440),(0,0))):
            result=inspect_all_targets(
                912,"MT5",(("bid_price_left","Bid"),("order_submit_buy","Buy")),scan_related=False)
        self.assertFalse(result.candidates)
        for key in ("bid_price_left","order_submit_buy"):
            self.assertIn("市場執行",result.reasons[key])
            self.assertIn("900×440",result.reasons[key])

    def test_preview_surrounds_actual_button_bars_and_quote_text(self):
        areas=detect_order_dialog_regions(frame())
        sell=areas["order_submit_sell"]
        buy=areas["order_submit_buy"]
        bid=areas["bid_price_left"]
        ask=areas["ask_price_right"]
        # The dark-background outline must go AROUND each colored bar,
        # not inside the bar or 36 pixels above the clickable region.
        self.assertLessEqual(sell[0],250)
        self.assertLessEqual(sell[1],468)
        self.assertGreaterEqual(sell[2],478)
        self.assertGreaterEqual(sell[3],496)
        self.assertLessEqual(buy[0],495)
        self.assertLessEqual(buy[1],468)
        self.assertGreaterEqual(buy[2],723)
        self.assertGreaterEqual(buy[3],496)
        self.assertLess(bid[1],374)
        self.assertGreater(bid[3],385)
        draw=ImageDraw.Draw(frame())
        font=ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf",24)
        bid_text=draw.textbbox((329,366),"81380.06",font=font)
        ask_text=draw.textbbox((515,366),"81385.06",font=font)
        self.assertLessEqual(bid[0],bid_text[0])
        self.assertGreaterEqual(bid[2],bid_text[2])
        self.assertLess(ask[1],374)
        self.assertGreater(ask[3],385)
        self.assertLessEqual(ask[0],ask_text[0])
        self.assertGreaterEqual(ask[2],ask_text[2])

    def test_screenshot_client_vs_full_window_origin(self):
        bounds=(100,100,1226,703)
        client_size=(1126,565)
        client_origin=(100,138)
        full=frame()
        client=full.crop((0,38,1126,603))
        self.assertEqual(
            _resolve_mt5_capture_origin(full.size,bounds,client_size,client_origin),
            (100,100))
        self.assertEqual(
            _resolve_mt5_capture_origin(client.size,bounds,client_size,client_origin),
            (100,138))
        # Before fix this rect was 38px too high due to window/client mix.
        quote=detect_order_dialog_regions(client)["ask_price_right"]
        price_screen_y=(quote[1]+quote[3])/2+client_origin[1]
        self.assertGreater(price_screen_y,100+357)
        self.assertLess(price_screen_y,100+397)
        sell=detect_order_dialog_regions(client)["order_submit_sell"]
        self.assertLessEqual(sell[1]+client_origin[1],100+468)
        self.assertGreaterEqual(sell[3]+client_origin[1],100+496)
        self.assertIsNone(
            _resolve_mt5_capture_origin((1100,532),bounds,client_size,client_origin)
        )

    def test_found_without_the_chart_and_with_the_left_menu_small(self):
        # The chart is right of x=736, the menu left of x=233, 60 wide when small.
        full=detect_order_dialog_regions(frame())
        for left,right in ((0,736),(173,736),(173,1126),(0,1126)):
            for scale in (.8,1,1.2,1.4,1.6):
                part=frame().crop((left,0,right,603))
                part=part.resize((round(part.width*scale),round(part.height*scale)))
                areas=detect_order_dialog_regions(part)
                with self.subTest(left=left,right=right,scale=scale):
                    self.assertEqual(set(areas),set(full))
                    for key,rect in areas.items():
                        for got,want in zip(rect,full[key]):
                            offset=left if want in (full[key][0],full[key][2]) else 0
                            self.assertAlmostEqual(got/scale,want-offset,delta=5)

    def test_found_at_every_size_and_in_both_colours(self):
        # 100% is .8 of the size on a screen at 125%.
        for scale in (.8,1,1.2,1.4,1.6,2):
            for chart in (False,True):
                for menu in (60,233):
                    for back,ink in (((249,250,251),"black"),((46,46,46),"white")):
                        areas=detect_order_dialog_regions(
                            order_window(scale,chart,menu,back,ink))
                        with self.subTest(scale=scale,chart=chart,menu=menu,back=back):
                            self.assertEqual(len(areas),4)
                            for key,x in (("order_submit_sell",menu+17),("order_submit_buy",menu+262)):
                                for got,want in zip(areas[key],(x,428,x+228,456)):
                                    self.assertAlmostEqual(got,want*scale,delta=10)
                            for key,x in (("bid_price_left",menu+185),("ask_price_right",menu+321)):
                                a,b,c,d=areas[key]
                                self.assertTrue(a < x*scale < c and b < 336*scale < d)

    def test_what_was_seen_is_told(self):
        self.assertIn("紅色 0 列、藍色 0 列",describe_order_dialog(Image.new("RGB",(900,440),(249,250,251))))
        self.assertIn("整張是黑的",describe_order_dialog(Image.new("RGB",(900,440))))
        self.assertRegex(describe_order_dialog(order_window()),r"736×515，紅色 2\d 列、藍色 2\d 列$")

    def test_without_the_chart_the_same_things_are_refused(self):
        def part(change):
            img=frame()
            change(ImageDraw.Draw(img))
            return detect_order_dialog_regions(img.crop((0,0,736,603)))
        for kwargs in ({"quote":""},{"back":(46,46,46),"quote":""}):
            self.assertEqual(detect_order_dialog_regions(order_window(**kwargs)),{})
        grey=(46,46,46)
        self.assertTrue(part(lambda g:None))
        self.assertEqual(part(lambda g:g.rectangle((490,335,665,440),fill=grey)),{})
        self.assertEqual(part(lambda g:g.rectangle((495,468,722,495),fill=grey)),{})
        self.assertEqual(part(lambda g:g.rectangle((250,468,477,495),fill=grey)),{})
        self.assertEqual(part(lambda g:(g.rectangle((250,330,477,357),fill=(227,65,65)),
                                        g.rectangle((495,330,722,357),fill=(63,121,250)))),{})

    def test_no_quote_rejects_all(self):
        img=frame()
        ImageDraw.Draw(img).rectangle((490,335,665,440),fill=(46,46,46))
        self.assertEqual(detect_order_dialog_regions(img),{})
    def test_chart_lines_do_not_qualify(self):
        img=Image.new("RGB",(1126,603),(46,46,46))
        g=ImageDraw.Draw(img)
        for i in range(100,800,35):
            g.line((i,80,i+20,390),fill=(230,30,40),width=1)
            g.line((i+10,110,i+30,380),fill=(50,110,240),width=1)
        self.assertFalse(detect_order_dialog_regions(img))
    def test_only_sell_bar_is_rejected(self):
        img=frame()
        ImageDraw.Draw(img).rectangle((495,468,722,495),fill=(46,46,46))
        self.assertEqual(detect_order_dialog_regions(img),{})
    def test_two_button_pairs_are_ambiguous(self):
        img=frame()
        g=ImageDraw.Draw(img)
        g.rectangle((250,330,477,357),fill=(227,65,65))
        g.rectangle((495,330,722,357),fill=(63,121,250))
        g.text((515,240),"4104.60",fill="white",stroke_width=1)
        self.assertEqual(detect_order_dialog_regions(img),{})


if __name__=="__main__":
    unittest.main()
