"""別人的電腦、別的商品、不照順序用（2026-12-28）：平台用系統管理員開要講清楚、
不是黃金也能校準、同一個試算表連結重貼不能洗掉設定。離線，不碰任何平台。"""
import os
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from trading_helper import gui, platform_launch, windows
from trading_helper.calibration_scan import Control, match_all
from trading_helper.config import ctrader_mode_for_profile, set_ctrader_mode_for_profile
from trading_helper.entry_status_report import summarize_interruption_reason, what_to_do
from trading_helper.sheets import sheet_place
from trading_helper.windows import AutomationError, WindowController, WindowInfo

from test_mt5_visual_scan import detect_order_dialog_regions, order_window
from test_wrong_use_20261225 import WindowCase

LINK = "https://docs.google.com/spreadsheets/d/madeupkey/edit"


class OtherProductTests(unittest.TestCase):
    QUOTES = {"EURUSD": ("1.08452", "1.08467"), "USDJPY": ("157.321", "157.334"),
              "NAS100": ("21450.5", "21452.1"), "US30": ("42650", "42653"),
              "BTCUSD": ("98765.43", "98781.10"), "XAUUSD": ("4100.10", "4100.32")}

    def test_the_order_window_is_found_whatever_the_product(self):
        for name, (bid, ask) in self.QUOTES.items():
            with self.subTest(name):
                self.assertEqual(len(detect_order_dialog_regions(order_window(quote=f"{bid} / {ask}"))), 4)

    def test_quotes_with_their_own_names_are_found_too(self):
        # 1.08452 (one digit before the point) and 42650 (none after) were not.
        targets = (("bid_price_left", "Bid"), ("ask_price_right", "Ask"))
        for name, (bid, ask) in self.QUOTES.items():
            controls = [Control("Text", f"Bid {bid}", "", (10, 10, 90, 40)),
                        Control("Text", f"Ask {ask}", "", (110, 10, 190, 40))]
            with self.subTest(name):
                report = match_all("MT5", targets, controls, (0, 0, 800, 600))
                self.assertEqual({key: found.rect[0] for key, found in report.candidates.items()},
                                 {"bid_price_left": 10, "ask_price_right": 110})

    def test_a_whole_number_can_be_pointed_at(self):
        controller = WindowController.__new__(WindowController)
        controller.screen_point = lambda _window, _point: (10, 10)
        controller.read_number = Mock(side_effect=AutomationError("沒有小數"))
        for texts, fine in ((["42650"], True), (["39 500"], True), (["/42653"], True),
                            (["Sell"], False), (["15"], False), (["0.01"], False)):
            controller._read_text_candidates_ocr = lambda *_a, texts=texts, **_k: texts
            with self.subTest(texts=texts):
                if fine:
                    controller.see_quote(None, {})
                else:
                    self.assertRaises(AutomationError, controller.see_quote, None, {})


class OpenedAsAdministratorTests(WindowCase):
    MAIN = WindowInfo(77, "12345 - Demo: XAUUSD", 0, 0, 1000, 800)

    def test_binding_says_why_and_how_and_keeps_the_old_one(self):
        self.w.external_platform.setCurrentText("MT5")
        before = dict(self.w.store.data["platforms"]["MT5"]["window_title"])
        told = []
        self.w.signals.window_binding_result.connect(told.append)
        with patch.object(self.w, "_wait_for_clicked_window", return_value=self.MAIN), \
             patch.object(gui, "process_id_for_window", return_value=4321), \
             patch.object(platform_launch, "opened_as_admin", return_value=True), \
             patch.object(self.w, "_start", side_effect=lambda _name, task, **_k: task()):
            self.w.bind_role_window("external")
            self.addCleanup(self.w._window_binding_dialog.close)
            self.w._window_binding_dialog.findChild(gui.QPushButton, "windowBindingChangeButton").click()
        self.assertEqual([row["ok"] for row in told], [False])
        for word in ("系統管理員", "重新打開", "相容性", "原綁定不變"):
            self.assertIn(word, told[0]["message"])
        self.assertEqual(self.w.store.data["platforms"]["MT5"]["window_title"], before)

    def test_an_operation_stops_before_anything_is_pressed(self):
        controller = WindowController(NS(guard=lambda: None))
        for as_admin in (True, False):
            with patch.object(controller, "find_all", return_value=[self.MAIN]), \
                 patch.object(controller, "_is_broker_main", return_value=True), \
                 patch.object(controller, "_window_pid", return_value=4321), \
                 patch.object(platform_launch, "opened_as_admin", return_value=as_admin), \
                 patch("trading_helper.fast_cores.platform_window"):
                if as_admin:
                    with self.assertRaisesRegex(AutomationError, "系統管理員"):
                        controller.find_broker_main("12345", platform="MT5")
                else:
                    self.assertIs(controller.find_broker_main("12345", platform="MT5"), self.MAIN)
                # The position on the screen is still looked up as before.
                self.assertIs(controller.find_broker_main_for_display("12345", platform="MT5"), self.MAIN)

    def test_this_program_is_an_ordinary_one(self):
        self.assertFalse(platform_launch.opened_as_admin(0))
        self.assertFalse(platform_launch.opened_as_admin(os.getpid()))


class MissingPartTests(unittest.TestCase):
    def test_no_file_the_package_does_not_have_and_nothing_garbled(self):
        source = open(windows.__file__, encoding="utf-8").read()
        self.assertNotIn("執行 install.bat。\"", source)
        self.assertNotIn("撠", source)
        text = windows._part_missing(ImportError("DLL load failed", name="cv2"))
        for word in ("cv2", "重新下載完整包", "媒體功能套件"):
            self.assertIn(word, text)


class NextStepTests(WindowCase):
    """「cTrader 找不到唯一方向按鈕」 told a new user nothing."""

    def test_the_window_says_what_to_do(self):
        for reason, words in (
                ("場內 cTrader 找不到唯一方向按鈕（0 個）。", ("Market", "下單面板")),
                ("MT5 找不到唯一紅／藍送單鍵，拒絕送單。", ("訂單視窗", "灰色", "休市")),
                ("場外 MT5 沒有 黃金 的圖表；請先在 MT5 開一個 黃金 圖表。", ("Ctrl+M", "拖到")),
                ("無法從校準點唯一定位可讀取的輸入欄位（找到 0 個）。", ("最大化", "重新校準"))):
            with self.subTest(reason), patch.object(gui.QMessageBox, "critical") as box:
                self.w._show_error(reason)
                for word in words:
                    self.assertIn(word, box.call_args.args[2])

    def test_a_reason_that_already_says_it_stays_as_it_is(self):
        with patch.object(gui.QMessageBox, "critical") as box:
            self.w._show_error("找不到綁定的平台視窗，請先打開平台。")
        self.assertEqual(box.call_args.args[2], "找不到綁定的平台視窗，請先打開平台。")

    def test_nobody_is_told_to_press_again_once_an_order_may_be_out(self):
        for reason in ("送單後 15 秒內未確認唯一新持倉，禁止再次送單。",
                       "持倉變化不只一筆，無法確認唯一成交。",
                       "cTrader 補讀發現不唯一的持倉變化，不能推定未成交或自動補單。"):
            with self.subTest(reason):
                self.assertNotRegex(what_to_do(reason), "再按一次。")
                self.assertEqual(summarize_interruption_reason(reason).count("怎麼做"), 0)     # a receipt: as before


class SameSheetLinkTests(WindowCase):
    def save_link(self, link):
        dialog = gui.SettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        dialog.sheet_fields["spreadsheet_url"].setText(link)
        dialog.save()
        return self.w.store.data

    def test_the_same_tab_copied_again_keeps_the_settings(self):
        name = self.w.profiles.active_name
        self.w.store.data["sheet"].update(spreadsheet_url=LINK + "#gid=5", gid="5")
        set_ctrader_mode_for_profile(self.w.store.data, name, "gooey")
        for link in (LINK + "?gid=5#gid=5", LINK + "?usp=sharing&gid=5#gid=5",
                     LINK.replace("/d/", "/u/1/d/") + "#gid=5"):
            with self.subTest(link):
                data = self.save_link(link)
                self.assertEqual(data["sheet"]["spreadsheet_url"], LINK + "#gid=5")
                self.assertEqual(ctrader_mode_for_profile(data, name), "gooey")

    def test_another_tab_or_book_is_a_new_one_as_before(self):
        name = self.w.profiles.active_name
        for link in (LINK + "#gid=6", LINK.replace("madeupkey", "another") + "#gid=5"):
            self.w.store.data["sheet"].update(spreadsheet_url=LINK + "#gid=5", gid="5")
            set_ctrader_mode_for_profile(self.w.store.data, name, "gooey")
            with self.subTest(link):
                data = self.save_link(link)
                self.assertEqual(data["sheet"]["spreadsheet_url"], link)
                self.assertEqual(ctrader_mode_for_profile(data, name), "native")

    def test_a_link_without_a_tab_is_no_place(self):
        self.assertIsNone(sheet_place(LINK))
        self.assertIsNone(sheet_place("https://docs.google.com/spreadsheets/d/e/2PACX-x/pubhtml?gid=5"))
        self.assertIsNone(sheet_place(""))


if __name__ == "__main__":
    unittest.main()
