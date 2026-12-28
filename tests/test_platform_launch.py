"""開啟平台 (offline: no program is started, no real process is read)."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from trading_helper import platform_launch as pl  # noqa: E402

EXE = r"C:\Spotware\cTrader\abc\cTrader.exe"
HEX = "Lark 考試".encode("utf-8").hex().upper()


class LaunchInfoTests(unittest.TestCase):
    def test_official_ctrader_profile_from_its_shortcut(self):
        with patch.object(pl, "file_description", return_value="cTrader"):
            info = pl.info_from_process(EXE, f'"{EXE}" /startup-profile="{HEX}"', "cTrader")
        self.assertEqual((info["kind"], info["profile"]), (pl.OFFICIAL, "Lark 考試"))
        self.assertEqual(info["tail"], f'/startup-profile="{HEX}"')
        self.assertEqual(pl.describe(info), "官方 cTrader・設定檔「Lark 考試」")

    def test_broker_ctrader_and_no_profile(self):
        with patch.object(pl, "file_description", return_value="GooeyTrade cTrader"):
            info = pl.info_from_process(EXE, f'"{EXE}" ', "cTrader")
        self.assertEqual((info["kind"], info["brand"], info["profile"]), (pl.BROKER, "GooeyTrade", ""))
        self.assertEqual(pl.describe(info), "券商版 cTrader（GooeyTrade）・沒有設定檔")

    def test_mt5_is_one_program_per_folder(self):
        exe = r"C:\Program Files\FTMO MT5\terminal64.exe"
        info = pl.info_from_process(exe, f'"{exe}" /portable', "MT5")
        self.assertEqual(info["kind"], pl.MT5)
        self.assertEqual(pl.describe(info), "MT5・FTMO MT5")
        other = dict(info, tail="")
        self.assertEqual(pl.key(info), pl.key(other))

    def test_running_programs_are_keyed_like_saved_ones(self):
        rows = [{"pid": 5, "exe": EXE, "cmd": f'"{EXE}" /startup-profile="{HEX.lower()}"'},
                {"pid": 6, "exe": EXE, "cmd": f'"{EXE}"'}]
        with patch.object(pl, "_wmi_processes", return_value=rows), \
             patch.object(pl, "file_description", return_value="cTrader"):
            found = pl.running()
            saved = pl.info_from_process(EXE, f'"{EXE}" /startup-profile="{HEX}"', "cTrader")
        self.assertEqual(found[pl.key(saved)], [5])
        self.assertEqual(len(found), 2)

    def test_start_runs_the_same_command_as_the_shortcut(self):
        info = {"exe": EXE, "tail": f'/startup-profile="{HEX}"', "kind": pl.OFFICIAL}
        with patch.object(pl.Path, "is_file", return_value=True), \
             patch.object(pl.subprocess, "Popen") as popen:
            pl.start(info)
        self.assertEqual(popen.call_args.args[0], f'"{EXE}" /startup-profile="{HEX}"')
        with patch.object(pl.Path, "is_file", return_value=False):
            with self.assertRaises(FileNotFoundError):
                pl.start(info)


class ProfileWindowTitleTests(unittest.TestCase):
    def test_confirm_close_presses_yes_only_while_the_program_closes(self):
        pressed = []
        button = type("B", (), {"invoke": lambda self: pressed.append(1)})()
        alive = iter([True, True, False])
        with patch.object(pl, "_alive", side_effect=lambda pid: next(alive)), \
             patch.object(pl, "_yes_buttons", side_effect=[[button], []]) as look:
            self.assertEqual(pl.confirm_close([7], seconds=5, sleep=lambda s: None), 1)
        self.assertEqual(pressed, [1])
        self.assertEqual(look.call_args.args[1], ())          # main windows skipped
        with patch.object(pl, "_alive", return_value=False), \
             patch.object(pl, "_yes_buttons") as look:
            self.assertEqual(pl.confirm_close([7], seconds=5, sleep=lambda s: None), 0)
        look.assert_not_called()                     # already closed: nothing to press
        self.assertIn("yes", pl.YES_NAMES)
        self.assertNotIn("close", pl.YES_NAMES)              # never the ✕ of a question

    def test_closing_runs_in_its_own_process(self):
        with patch("subprocess.Popen") as popen:
            self.assertTrue(pl.spawn_close_helper([5, 6]))
        command = popen.call_args.args[0]
        self.assertIn("--close-platforms", command)
        self.assertEqual(command[-2:], ["5", "6"])
        self.assertTrue(str(command[1]).endswith("main.py"))
        with patch.object(pl, "_top_windows", return_value=[11]), \
             patch.object(pl, "close_programs") as closing, \
             patch.object(pl, "confirm_close", return_value=2) as confirm, \
             patch.object(pl, "_alive", return_value=False):
            pl.close_and_confirm(["5"])
        closing.assert_called_once_with({5})
        self.assertEqual(confirm.call_args.kwargs["skip"], {11})

    def test_window_opened_by_a_profile_shortcut_is_a_main_window(self):
        import re
        from trading_helper.windows import CTRADER_MAIN_TITLE, GOOEY_MAIN_TITLE
        ok = lambda rule, title: bool(re.match(rule, title, re.IGNORECASE))
        self.assertTrue(ok(CTRADER_MAIN_TITLE, "Lark 考試 - cTrader 5.10.22"))
        self.assertTrue(ok(CTRADER_MAIN_TITLE, "cTrader 5.10.22 - Lark"))
        self.assertFalse(ok(CTRADER_MAIN_TITLE, "Modify order or position - cTrader"))
        self.assertTrue(ok(GOOEY_MAIN_TITLE, "Lark - GooeyTrade cTrader 5.7.14"))
        self.assertFalse(ok(GOOEY_MAIN_TITLE, "Modify order or position - GooeyTrade"))


from trading_helper import gui as gui_flash


class OpenPlatformsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qtapp = QApplication.instance() or QApplication([])

    setUp = __import__("test_compact_followup_controls").CompactFollowUpControlsTests.setUp
    tearDown = __import__("test_compact_followup_controls").CompactFollowUpControlsTests.tearDown

    def _bind(self, role, platform, info, account=""):
        getattr(self.w, role + "_platform").setCurrentText(platform)
        settings = self.w.store.data["platforms"].setdefault(platform, {})
        settings.setdefault("launch", {})[role] = info
        settings.setdefault("account_number", {})[role] = account

    def _run(self, every=False):
        notes = []
        self.w.signals.platform_launch_note.connect(notes.append)
        try:
            with patch("threading.Thread") as thread,                  patch.object(pl, "foreground_window", return_value=0):
                self.w.open_platforms(every)
            if thread.called:
                kwargs = thread.call_args.kwargs
                with patch.object(pl, "bring_back") as self.bring_back,                      patch.object(self.w, "_read_opened_balances") as self.balances:
                    kwargs["target"](*kwargs["args"])
        finally:
            self.w.signals.platform_launch_note.disconnect(notes.append)
        return notes

    def test_missing_launch_asks_to_bind_again(self):
        self.w.internal_platform.setCurrentText("cTrader")
        self.w.external_platform.setCurrentText("其他裝置")
        self.w.store.data["platforms"]["cTrader"].pop("launch", None)
        with patch.object(self.w, "_show_platform_launch_note") as shown:
            self.w.open_platforms(False)
        self.assertIn("還沒記住要開哪個平台", shown.call_args.args[0])
        self.assertIn("「編輯」綁定", shown.call_args.args[0])
        self.w._refresh_open_platforms_menu()
        self.assertIn("需重新綁定", self.w.open_current_platforms_action.text())

    def test_all_running_just_says_so(self):
        info = {"exe": EXE, "tail": "", "kind": pl.OFFICIAL, "profile_hex": HEX}
        self._bind("internal", "cTrader", info)
        self.w.external_platform.setCurrentText("無")
        with patch.object(pl, "running", return_value={pl.key(info): [1]}), \
             patch.object(pl, "start") as start:
            notes = self._run()
        start.assert_not_called()
        self.assertEqual(notes, ["1 個平台都已開啟"])

    def test_every_ctrader_opens_before_the_mt5s(self):
        a = {"exe": EXE, "tail": "", "kind": pl.OFFICIAL, "profile_hex": HEX}
        mt5 = {"exe": r"C:\MT5\terminal64.exe", "tail": "", "kind": pl.MT5}
        self._bind("internal", "MT5", mt5, "2002")
        self._bind("external", "cTrader", a, "1001")
        with patch.object(pl, "running", return_value={}), \
             patch.object(pl, "start") as start, \
             patch.object(self.w, "_opened_account", return_value=""), \
             patch.object(type(self.w), "PLATFORM_LOGIN_WAIT", 0), patch("time.sleep"):
            self._run()
        self.assertEqual([c.args[0] for c in start.call_args_list], [a, mt5])

    def test_opens_only_what_is_missing_once_and_checks_the_account(self):
        a = {"exe": EXE, "tail": "", "kind": pl.OFFICIAL, "profile_hex": HEX}
        mt5 = {"exe": r"C:\MT5\terminal64.exe", "tail": "", "kind": pl.MT5}
        self._bind("internal", "cTrader", a, "1001")
        self._bind("external", "MT5", mt5, "2002")
        before = {pl.key(mt5): [9]}
        after = {**before, pl.key(a): [10]}
        with patch.object(pl, "running", side_effect=[before, after, after]), \
             patch.object(pl, "start") as start, \
             patch.object(self.w, "_opened_account", return_value="1999"), \
             patch("time.sleep"):
            notes = self._run()
        start.assert_called_once_with(a)
        self.assertIn("正在開啟：", notes[0])
        self.assertNotIn("本來就開著", notes[0])
        self.assertIn("開的是帳號 1999", notes[1])
        self.assertIn("請手動切換", notes[1])
        self.assertNotIn("全部視窗都已開啟", notes[1])

    def test_progress_shows_count_and_moving_dots(self):
        shown = []
        with patch.object(gui_flash, "flash_toast", lambda _p, text, _ms=0, **_k: shown.append(text)):
            self.w._show_platform_launch_progress({"done": 1, "total": 5, "lines": []})
            self.w._tick_platform_launch_progress()
            self.w._tick_platform_launch_progress()
            self.w._tick_platform_launch_progress()
            self.w._show_platform_launch_progress(None)
        pad = "\u2008"
        self.assertEqual(shown, ["平台開啟中（1/5）." + pad * 2, "平台開啟中（1/5）.." + pad,
                                 "平台開啟中（1/5）...", "平台開啟中（1/5）." + pad * 2])
        self.assertFalse(self.w._launch_progress_timer.isActive())

    def test_right_account_says_opened_correctly(self):
        a = {"exe": EXE, "tail": "", "kind": pl.OFFICIAL, "profile_hex": HEX}
        self._bind("internal", "cTrader", a, "1001")
        self.w.external_platform.setCurrentText("無")
        with patch.object(pl, "running", side_effect=[{}, {pl.key(a): [3]}]),              patch.object(pl, "start"),              patch.object(self.w, "_opened_account", return_value="1001"), patch("time.sleep"):
            notes = self._run()
        self.assertIn("cTrader（帳號 1001） 已正確開啟", notes[-1])
        lines = self.w._opened_lines([("ok", "測試", "cTrader（帳號 1）"), "⚠ 甲 的 MT5 開的是帳號 9",
                                      ("ok", "測試", "MT5（帳號 2）")])
        self.assertEqual(lines, ["✓ 測試 的 cTrader（帳號 1）、MT5（帳號 2） 已正確開啟", "⚠ 甲 的 MT5 開的是帳號 9"])
        self.assertTrue(notes[-1].startswith("平台開啟完成（1/1）"))
        self.assertEqual(self.w.PLATFORM_LOGIN_WAIT, 45)

    def test_pressing_again_while_starting_queues_it(self):
        a = {"exe": EXE, "tail": "", "kind": pl.OFFICIAL, "profile_hex": HEX}
        self._bind("internal", "cTrader", a, "1001")
        self.w._platform_keys_in_progress = set()
        self.w._launching_platforms = True
        self.w._platform_launch_queue = []
        self.addCleanup(setattr, self.w, "_launching_platforms", False)
        queued = []
        with patch.object(self.w, "_show_platform_launch_note") as shown:
            self.w.open_platforms(False)
        self.assertIn("其他平台會接著開啟", shown.call_args.args[0])
        self.w.signals.platform_launch_queued.connect(queued.append)
        self.addCleanup(self.w.signals.platform_launch_queued.disconnect, queued.append)
        with patch.object(self.w, "_show_platform_launch_note"), patch("threading.Thread"):
            self.w._finish_platform_launch()
        self.assertEqual(queued, [[self.w.profiles.active_name]])

    def test_not_logged_in_in_time(self):
        a = {"exe": EXE, "tail": "", "kind": pl.OFFICIAL, "profile_hex": HEX}
        self._bind("internal", "cTrader", a, "1001")
        self.w.external_platform.setCurrentText("無")
        with patch.object(pl, "running", return_value={}), patch.object(pl, "start"), \
             patch.object(self.w, "_opened_account", return_value=""), \
             patch.object(type(self.w), "PLATFORM_LOGIN_WAIT", 0), patch("time.sleep"):
            notes = self._run()
        self.assertIn("還沒登入完成", notes[-1])

    def test_closed_before_the_check_does_not_block_the_next_open(self):
        a = {"exe": EXE, "tail": "", "kind": pl.OFFICIAL, "profile_hex": HEX}
        self._bind("internal", "cTrader", a, "1001")
        self.w.external_platform.setCurrentText("無")
        with patch.object(pl, "running", return_value={}), patch.object(pl, "start"), \
             patch.object(self.w, "_opened_account", return_value="") as read, \
             patch("time.sleep"):
            notes = self._run()
        read.assert_not_called()
        self.assertIn("已關閉，略過核對帳號", notes[-1])
        self.assertFalse(self.w._launching_platforms)

    def _guard(self, front, now, owner, alive, before=(), done=()):
        guard = {"front": front, "before": set(before), "done": set(done), "stopped": False}
        with patch.object(pl, "foreground_window", return_value=now),              patch("trading_helper.gui.process_id_for_window", return_value=owner),              patch.object(pl, "bring_back", return_value=True) as back:
            self.w._keep_user_front(guard, alive)
        return guard, back

    def test_platform_jumping_up_puts_the_user_window_back_once(self):
        guard, back = self._guard(front=100, now=555, owner=10, alive={("x", ""): [10]})
        back.assert_called_once_with(100, 555)
        self.assertEqual(guard["done"], {555})
        # Same window again = the user clicked it: leave it.
        _, back = self._guard(front=100, now=555, owner=10, alive={("x", ""): [10]}, done={555})
        back.assert_not_called()

    def test_platform_that_was_already_open_is_not_pushed_back(self):
        guard, back = self._guard(front=100, now=555, owner=9, alive={("x", ""): [9]}, before={9})
        back.assert_not_called()
        self.assertTrue(guard["stopped"])

    def test_user_moved_to_another_window_is_left_alone(self):
        guard, back = self._guard(front=100, now=777, owner=4242, alive={("x", ""): [10]})
        back.assert_not_called()
        self.assertTrue(guard["stopped"])

    def test_own_window_or_toast_in_front_keeps_guarding(self):
        guard, back = self._guard(front=100, now=300, owner=os.getpid(), alive={("x", ""): [10]})
        back.assert_not_called()
        self.assertFalse(guard["stopped"])

    def test_open_passes_the_front_window_to_the_check(self):
        a = {"exe": EXE, "tail": "", "kind": pl.OFFICIAL, "profile_hex": HEX}
        self._bind("internal", "cTrader", a, "1001")
        self.w.external_platform.setCurrentText("無")
        with patch("threading.Thread") as thread,              patch.object(pl, "foreground_window", return_value=4321):
            self.w.open_platforms(False)
        args = thread.call_args.kwargs["args"]
        self.assertEqual(args[2], 4321)
        self.w._launching_platforms = False
        with patch.object(pl, "running", side_effect=[{pl.key({"exe": "y", "kind": pl.MT5}): [7]},
                                                      {pl.key(a): [3]}]),              patch.object(pl, "start"),              patch.object(self.w, "_check_opened_accounts") as check:
            self.w._open_platforms_task(*args)
        self.assertEqual(check.call_args.args[2:], (4321, {7}))

    def test_wait_is_45_seconds_per_profile(self):
        a = {"exe": EXE, "tail": "", "kind": pl.OFFICIAL, "profile_hex": HEX}
        b = {"exe": r"C:\MT5	erminal64.exe", "tail": "", "kind": pl.MT5}
        opened = [(pl.key(a), ("甲", "internal", "cTrader", a, "1")),
                  (pl.key(b), ("乙", "internal", "MT5", b, "2"))]
        clock = iter([0, 0, 89, 91])
        notes = []
        with patch("time.monotonic", side_effect=lambda: next(clock)), patch("time.sleep"),              patch.object(pl, "running", return_value={pl.key(a): [1], pl.key(b): [2]}),              patch.object(self.w, "_opened_account", return_value=""):
            self.w._check_opened_accounts(opened, notes.append)
        self.assertIn("還沒登入完成", notes[-1])
        self.assertEqual(next(clock, "end"), "end")      # waited past 45 s, up to 90 s

    def test_opened_internal_goes_full_screen_then_reads_balance(self):
        a = {"exe": EXE, "tail": "", "kind": pl.OFFICIAL, "profile_hex": HEX}
        name = self.w.profiles.active_name
        opened = [(pl.key(a), (name, "internal", "cTrader", a, "1001"))]
        self.w._opened_windows = {pl.key(a): 888}
        full_screen = patch.object(type(self.w), "PLATFORM_FULL_SCREEN", True)
        full_screen.start()
        self.addCleanup(full_screen.stop)
        with patch("time.sleep"),              patch.object(pl, "running", return_value={pl.key(a): [1]}),              patch.object(self.w, "_opened_account", return_value="1001"),              patch.object(pl, "foreground_window", return_value=100),              patch.object(pl, "maximize", return_value=True) as full,              patch.object(pl, "bring_back") as back,              patch.object(self.w, "_read_opened_balances") as balances:
            self.w._check_opened_accounts(opened, lambda _t: None, front=100)
        full.assert_called_once_with(888)
        back.assert_called_once_with(100, 888)
        self.assertEqual(balances.call_args.args[0], {name: "cTrader"})

    def test_full_screen_is_on_and_can_be_turned_off(self):
        self.assertTrue(self.w.PLATFORM_FULL_SCREEN)
        self.w._opened_windows = {("x", ""): 888}
        with patch.object(type(self.w), "PLATFORM_FULL_SCREEN", False),              patch.object(pl, "maximize") as full:
            self.w._show_opened_full_screen(("x", ""), {"front": 1, "done": set(), "stopped": False})
        full.assert_not_called()

    def test_balances_are_read_and_written_for_every_opened_profile(self):
        active = self.w.profiles.active_name
        done = []
        self.w.signals.platform_balances_read.disconnect(self.w._platform_balances_done)
        self.addCleanup(self.w.signals.platform_balances_read.connect, self.w._platform_balances_done)
        self.w.signals.platform_balances_read.connect(done.append)
        self.addCleanup(self.w.signals.platform_balances_read.disconnect, done.append)
        reads = {active: [RuntimeError("loading"), "1000.5"], "乙": ["2000"], "丙": []}

        def read(name, _config, _platform):
            if not reads[name]:
                raise RuntimeError("not yet")
            value = reads[name].pop(0)
            if isinstance(value, Exception):
                raise value
            return value

        with patch.object(self.w, "_profile_config", return_value={}),              patch.object(self.w, "_read_profile_balance", side_effect=read),              patch.object(self.w, "_write_profile_balance", return_value=(True, None, None)) as write,              patch("time.monotonic", side_effect=[0] + [1] * 3 + [99] * 20), patch("time.sleep"):
            self.w._read_opened_balances({active: "cTrader", "乙": "MT5", "丙": "cTrader"}, 0)
        write.assert_called_once()
        self.assertEqual(write.call_args.args[0], "乙")
        kinds = {r["profile"]: r["kind"] for r in done[0]["results"]}
        self.assertEqual(kinds, {active: "active", "乙": "written"})
        self.assertEqual(done[0]["unread"], ["丙"])

    def test_test_profiles_are_read_but_never_written_or_asked(self):
        done = []
        self.w.signals.platform_balances_read.disconnect(self.w._platform_balances_done)
        self.addCleanup(self.w.signals.platform_balances_read.connect, self.w._platform_balances_done)
        self.w.signals.platform_balances_read.connect(done.append)
        with patch.object(self.w, "_profile_config", return_value={}),              patch.object(self.w, "_read_profile_balance", return_value="500"),              patch.object(self.w, "_write_profile_balance") as write, patch("time.sleep"):
            self.w._read_opened_balances({"測試": "cTrader", "Lark 測試2": "MT5"}, 0)
        write.assert_not_called()
        self.assertEqual({r["kind"] for r in done[0]["results"]}, {"test"})
        with patch.object(self.w, "_show_platform_launch_note") as shown,              patch.object(self.w, "_update_balance_after_open") as update,              patch("trading_helper.gui.QMessageBox.question") as ask:
            self.w._platform_balances_done(done[0])
        update.assert_not_called()
        ask.assert_not_called()
        self.assertIn("測試方案，不寫回", shown.call_args.args[0])

    def _balances_done(self, payload, pick=None, marked=(), sheet="1000.50"):
        D = __import__("decimal").Decimal
        day = "2026-11-28"
        configs = {}

        def load(name):
            return configs.setdefault(name, {"ui": {k: day for k in marked}})

        self.w.store.data.setdefault("ui", {}).pop("day_start_balance", None)
        for key in ("pnl_changed_day",):
            self.w.store.data["ui"].pop(key, None)
        for key in marked:
            self.w.store.data["ui"][key] = day
        self.addCleanup(self.w.store.data["ui"].pop, "day_start_balance", None)
        self.addCleanup(self.w.store.data["ui"].pop, "pnl_changed_day", None)
        with patch.object(self.w, "_show_platform_launch_note") as shown,              patch.object(self.w, "_update_balance_after_open") as update,              patch.object(type(self.w), "_trading_day_now", return_value=day),              patch.object(self.w.profiles, "load_profile", side_effect=load),              patch.object(self.w.profiles, "save_profile"), patch.object(self.w.profiles, "update_other_profile"), patch.object(self.w.store, "save"),              patch.object(type(self.w), "_sheet_internal_balance", return_value=D(sheet)),              patch.object(type(self.w), "_current_daily_pnl", return_value=D("50.50")),              patch.object(type(self.w), "_ask_overnight_batch", return_value=pick) as ask,              patch.object(type(self.w), "_start_pnl_after_day_start") as pnl:
            # The background write is faked here; report its readback too.
            pnl.side_effect = lambda name, start, value: self.w._platform_pnl_readback_done(
                (self.w._platform_preparation, name, True))
            self.w._platform_balances_done(payload)
        return shown, update, ask, configs, pnl

    def test_after_open_same_as_sheet_records_without_asking(self):
        active = self.w.profiles.active_name
        payload = {"results": [{"profile": active, "value": "1000.50", "kind": "active"},
                               {"profile": "乙", "value": "2000.00", "kind": "same", "last": "2000"},
                               {"profile": "測試", "value": "5.00", "kind": "test"}],
                   "unread": ["丙"]}
        shown, update, ask, configs, pnl = self._balances_done(payload)
        update.assert_called_once()
        ask.assert_not_called()
        text = shown.call_args.args[0]
        for part in ("乙：2,000.00（跟試算表一樣）", "測試：5.00（測試方案，不寫回）",
                     "丙：讀不到，請自己按讀取", "已記今天初始餘額："):
            self.assertIn(part, text)
        self.assertEqual(self.w.store.data["ui"]["day_start_balance"]["value"], "1000.50")
        self.assertEqual(configs["乙"]["ui"]["day_start_balance"]["value"], "2000.00")
        self.assertNotIn("測試", configs)
        D = __import__("decimal").Decimal
        self.assertIn((active, D("1000.50"), D("1000.50")), [c.args for c in pnl.call_args_list])

    def test_after_open_different_balance_asks_and_uses_the_sheet_value(self):
        D = __import__("decimal").Decimal
        payload = {"results": [{"profile": "乙", "value": "2250.00", "kind": "written", "last": "2000"}],
                   "unread": []}
        shown, _update, ask, configs, pnl = self._balances_done(payload, pick="last")
        ask.assert_called_once()
        self.assertEqual(ask.call_args.args[1], [("乙", D("2250.00"), D("2000.00"))])
        self.assertEqual(configs["乙"]["ui"]["day_start_balance"]["value"], "2000.00")
        pnl.assert_called_once_with("乙", D("2000.00"), D("2250.00"))
        self.assertIn("開啟平台後讀到的場內餘額", shown.call_args.args[0])

    def test_after_open_closed_without_choosing_records_nothing(self):
        payload = {"results": [{"profile": "乙", "value": "2250.00", "kind": "written", "last": "2000"}],
                   "unread": []}
        _shown, _update, _ask, configs, pnl = self._balances_done(payload, pick=None)
        self.assertNotIn("day_start_balance", configs["乙"]["ui"])
        pnl.assert_not_called()

    def test_after_open_pnl_changed_today_is_converted_without_asking(self):
        active = self.w.profiles.active_name
        payload = {"results": [{"profile": active, "value": "1000.50", "kind": "active"},
                               {"profile": "乙", "value": "2000.00", "kind": "same", "pnl": "-100",
                                "last": "1"}],
                   "unread": []}
        _shown, _update, ask, configs, _pnl = self._balances_done(payload, marked=("pnl_changed_day",))
        ask.assert_not_called()
        self.assertEqual(self.w.store.data["ui"]["day_start_balance"]["value"], "950.00")
        self.assertEqual(configs["乙"]["ui"]["day_start_balance"]["value"], "2100.00")

    def _close_choice(self, label):
        from trading_helper import gui

        def fake_exec(box):
            box._clicked_button = next((b for b in box._buttons if b.text() == label), None)
            self.shown_text = box._text_label.text() if hasattr(box, "_text_label") else ""
            self.labels = [b.text() for b in box._buttons]
            return 0
        return patch.object(gui.ThemedMessageBox, "exec", fake_exec)

    def test_user_close_always_asks_and_keeps_platforms_with_positions(self):
        a = {"exe": EXE, "tail": "", "kind": pl.OFFICIAL, "profile_hex": HEX}
        b = {"exe": r"C:\MT5\terminal64.exe", "tail": "", "kind": pl.MT5}
        jobs = [("甲", "internal", "cTrader", a, ""), ("乙", "external", "MT5", b, "")]
        running = {pl.key(a): [5], pl.key(b): [6]}
        with patch.object(self.w, "_launch_jobs", return_value=(jobs, [])), \
             patch.object(pl, "running", return_value=running), \
             patch.object(type(self.w), "_positions_profiles", return_value={"甲"}):
            self.assertEqual(self.w._platforms_to_close(), ([6], ["甲"], ["乙 的 MT5"]))
            with self._close_choice(None):          # ✕ on the question = cancel
                self.assertIsNone(self.w._confirm_user_close())
            self.assertEqual(self.labels, ["一起關閉", "只關閉本程式"])
            with self._close_choice("一起關閉"):
                self.assertEqual(self.w._confirm_user_close(), [6])
            with self._close_choice("只關閉本程式"):
                self.assertEqual(self.w._confirm_user_close(), [])
        with patch.object(self.w, "_launch_jobs", return_value=(jobs, [])), \
             patch.object(pl, "running", return_value=running), \
             patch.object(type(self.w), "_positions_profiles", return_value=set()):
            with self._close_choice("一起關閉"):
                self.assertEqual(self.w._confirm_user_close(), [5, 6])
            with self._close_choice(None):          # ✕ on the question = cancel
                self.assertIsNone(self.w._confirm_user_close())
        with patch.object(self.w, "_launch_jobs", return_value=(jobs, [])), \
             patch.object(pl, "running", return_value={}), \
             patch.object(type(self.w), "_positions_profiles", return_value=set()), \
             patch("trading_helper.gui.ThemedMessageBox.exec") as shown:
            self.assertEqual(self.w._confirm_user_close(), [])
        shown.assert_not_called()                  # nothing open: no question

    def _start_up_choice(self, label, untick=()):
        from trading_helper import gui

        def fake_exec(box):
            from PySide6.QtWidgets import QCheckBox
            self.rows = []
            self.ticks = [tick.text() for tick in box.findChildren(QCheckBox)]
            for tick in box.findChildren(QCheckBox):
                if tick.text() in untick:
                    tick.setChecked(False)
            self.labels = [b.text() for b in box._buttons]
            self.enabled = box._buttons[0].isEnabled()
            box._clicked_button = next((b for b in box._buttons if b.text() == label), None)
            return 0
        return patch.object(gui.ThemedMessageBox, "exec", fake_exec)

    def test_start_up_ticks_profiles_one_line_each(self):
        closed = ["甲 的 MT5", "甲 的 cTrader", "乙 的 cTrader"]
        with self._start_up_choice("開啟勾選的方案", untick=("乙（cTrader）",)), \
             patch.object(self.w, "_open_platform_names") as opening:
            self.w._ask_open_platforms_at_start(closed)
        opening.assert_called_once_with(["甲"])
        self.assertEqual(self.ticks, ["甲（MT5、cTrader）", "乙（cTrader）"])
        self.assertEqual(self.labels, ["開啟勾選的方案", "先不要"])   # text follows the ticks
        # Remembered: next start 乙 starts unticked, 甲 ticked.
        self.assertEqual(self.w._shared_setting("start_open_unticked"), ["乙"])
        with self._start_up_choice("先不要"):
            self.w._ask_open_platforms_at_start(closed)
        self.assertEqual(self.labels, ["開啟勾選的方案", "先不要"])
        self.assertEqual(self.w._shared_setting("start_open_unticked"), ["乙"])   # 先不要: kept
        self.w._set_shared_setting("start_open_unticked", [])
        with self._start_up_choice("全部開啟"), patch.object(self.w, "open_platforms") as every:
            self.w._ask_open_platforms_at_start(closed)
        every.assert_called_once_with(True)
        self.assertEqual(self.labels, ["全部開啟", "先不要"])
        with self._start_up_choice("先不要"), patch.object(self.w, "open_platforms") as every, \
             patch.object(self.w, "_open_platform_names") as opening:
            self.w._ask_open_platforms_at_start(closed)
        every.assert_not_called()
        opening.assert_not_called()
        with self._start_up_choice("開啟勾選的方案", untick=("甲（MT5、cTrader）", "乙（cTrader）")):
            self.w._ask_open_platforms_at_start(closed)
        self.assertFalse(self.enabled)                           # nothing ticked: greyed out

    def test_only_test_profiles_closed_is_not_asked(self):
        with self._start_up_choice("全部開啟"), patch.object(self.w, "open_platforms") as every:
            self.labels = None
            self.w._ask_open_platforms_at_start(["測試 的 MT5", "測試2 的 cTrader"])
        self.assertIsNone(self.labels)                  # no question at all
        every.assert_not_called()
        # Another 方案 not open: asked, the 測試 ones listed too.
        with self._start_up_choice("先不要"):
            self.w._ask_open_platforms_at_start(["測試 的 MT5", "甲 的 cTrader"])
        self.assertEqual(self.ticks, ["測試（MT5）", "甲（cTrader）"])

    def test_only_the_ticked_platforms_are_opened(self):
        a = {"exe": EXE, "tail": "", "kind": pl.OFFICIAL, "profile_hex": HEX}
        mt5 = {"exe": r"C:\MT5\terminal64.exe", "tail": "", "kind": pl.MT5}
        name = self.w.profiles.active_name
        self._bind("internal", "cTrader", a, "1001")
        self._bind("external", "MT5", mt5, "2002")
        with patch("threading.Thread") as thread:
            self.w._open_platform_names([name], only={f"{name} 的 cTrader"})
        self.addCleanup(setattr, self.w, "_launching_platforms", False)
        jobs = thread.call_args.kwargs["args"][0]
        self.assertEqual([job[2] for job in jobs], ["cTrader"])

    def test_sheet_button_shows_the_sheet_name(self):
        self.w._show_sheet_title((self.w.profiles.active_name, "Lark 50k 考試／第一階段"))
        self.assertEqual(self.w.sheet_url_button.toolTip(), "Lark 50k 考試／第一階段")
        self.w._show_sheet_title(("別的方案", "別的表"))
        self.assertEqual(self.w.sheet_url_button.toolTip(), "Lark 50k 考試／第一階段")
        from trading_helper.sheets import SheetReader as GoogleSheetReader
        sheet = type("S", (), {"title": "表A"})()
        tab = type("T", (), {"title": "分頁1", "spreadsheet": sheet})()
        with patch.object(GoogleSheetReader, "_open_gspread_worksheet", return_value=tab):
            self.assertEqual(GoogleSheetReader().spreadsheet_title({}), "表A")

    def test_test_profile_close_never_asks_or_reads(self):
        from trading_helper import gui
        with patch.object(gui, "is_test_profile", return_value=True), \
             patch.object(self.w, "can_update", return_value=True), \
             patch.object(gui.QMessageBox, "question") as ask, \
             patch.object(self.w, "read_internal_balance") as read:
            self.w.internal_platform.setCurrentText("cTrader")
            self.w._after_close_update()
        ask.assert_not_called()
        read.assert_not_called()

    def test_platform_notes_put_one_profile_per_line(self):
        text = self.w._by_profile([("甲", "cTrader"), ("甲", "MT5"), ("乙", "MT5")])
        self.assertEqual(text, "甲 cTrader、MT5\n乙 MT5")
        from trading_helper import gui
        html = gui.toast_rows_html("正在開啟：" + text + "；需重新綁定：丙 場內")
        self.assertEqual(html.count("<tr>"), 1)                  # block: 「標題：」 + several items
        self.assertIn("<p align='center' style='margin:1px 0'>需重新綁定：丙 場內</p>", html)
        self.assertIn("甲 cTrader、MT5<br>乙 MT5", html)          # same column after 「：」

    def test_long_toast_wraps_and_stays_longer(self):
        from trading_helper import gui
        parent = self.w
        short = gui.flash_toast(parent, "已複製", 2000)
        self.assertEqual(short._timer.interval(), 2000)
        long_text = "；".join(f"方案{i} 場內餘額 12,345.67（已更新到試算表）" for i in range(8))
        toast = gui.flash_toast(parent, long_text, 4000)
        self.assertLessEqual(toast.width(), parent.width() - 60)
        self.assertIn("<p align='center'", toast.text())       # each line centred
        self.assertGreater(toast._timer.interval(), 4000)
        self.assertLessEqual(toast._timer.interval(), 20000)
        again = gui.flash_toast(parent, "短", 2000)
        self.assertLess(again.width(), parent.width() - 60)   # no width left over

    def test_close_both_then_reads_balance_once(self):
        with patch("trading_helper.gui.QMessageBox.information"),              patch("trading_helper.gui.QTimer.singleShot") as later:
            self.w._show_close_both_result("場內 cTrader：已平倉，畫面顯示沒有持倉。")
        self.assertIs(later.call_args.args[-1].__func__, type(self.w)._balance_after_close_both)
        with patch.object(self.w, "_after_close_update") as update,              patch.object(self.w, "can_update", return_value=True):
            self.w._balance_after_close_both()
        update.assert_called_once_with("一鍵平倉完成")
        with patch.object(self.w, "_after_close_update") as update:
            self.w._live_pnl_closed({"profile": "甲", "outcome": None, "ticket": 1})
        update.assert_not_called()

    def test_current_profile_update_writes_only_the_balance_as_its_own_update(self):
        seen = []
        self.w.parameter_inputs["expected_sl_combined"].setText("-7")     # being typed: not written with it
        with patch.object(self.w, "_sheet_internal_balance", return_value=None), \
             patch.object(self.w, "_write_trade_parameter_values",
                          side_effect=lambda values, _label, **_kw: seen.append(
                              (dict(values), self.w._auto_parameter_update))):
            self.w._update_balance_after_open(__import__("decimal").Decimal("1000.50"))
        self.assertEqual(seen, [({"internal_balance": "1000.50"}, True)])  # True: not a hand update
        self.assertEqual(self.w.parameter_inputs["expected_sl_combined"].text(), "-7")

    def test_missing_program_is_reported(self):
        a = {"exe": EXE, "tail": "", "kind": pl.OFFICIAL, "profile_hex": HEX}
        self._bind("internal", "cTrader", a)
        self.w.external_platform.setCurrentText("無")
        with patch.object(pl, "running", return_value={}), \
             patch.object(pl, "start", side_effect=FileNotFoundError(EXE)):
            notes = self._run()
        self.assertIn("找不到程式，請重新綁定", notes[0])

    def test_while_filling_it_opens_afterwards(self):
        self.w._active_tasks = 1
        self.w._active_task_name = "填入兩邊"
        self.addCleanup(setattr, self.w, "_active_tasks", 0)
        self.addCleanup(setattr, self.w, "_platform_after_task", None)
        with patch.object(self.w, "_show_platform_launch_note") as shown:
            self.w.open_platforms(False)
        shown.assert_called_once_with("正在填入兩邊，完成後將自動開啟平台")
        self.assertEqual(self.w._platform_after_task, [self.w.profiles.active_name])

    def test_same_platform_pressed_again_is_opening(self):
        a = {"exe": EXE, "tail": "", "kind": pl.OFFICIAL, "profile_hex": HEX}
        self._bind("internal", "cTrader", a, "1001")
        self.w.external_platform.setCurrentText("無")
        self.w._platform_keys_in_progress = {pl.key(a)}
        self.addCleanup(setattr, self.w, "_platform_keys_in_progress", set())
        with patch.object(pl, "running", return_value={pl.key(a): [3]}),              patch.object(pl, "start") as start:
            notes = self._run()
        start.assert_not_called()
        self.assertEqual(notes, ["平台正在開啟中"])

    def test_binding_shows_the_account(self):
        self.w.store.data["platforms"]["cTrader"].setdefault("account_number", {})["internal"] = "1234567"
        self.assertEqual(self.w._binding_text("cTrader", "internal", "cTrader"), "cTrader・帳號 1234567")
        self.w.store.data["platforms"]["cTrader"]["account_number"]["internal"] = ""
        self.assertEqual(self.w._binding_text("cTrader", "internal", "cTrader"), "cTrader・還沒讀到帳號")
        self.w.store.data["platforms"].setdefault("MT5", {}).setdefault("account_number", {})["external"] = ""
        self.assertIn("帳號 7000002", self.w._binding_text("MT5", "external", r"7000002.*Bybit\-Live"))
        self.assertEqual(self.w._binding_text("cTrader", "internal", ""), "尚未綁定")

    def test_binding_receipt_lines(self):
        broker = {"exe": EXE, "tail": "", "kind": pl.BROKER, "brand": "GooeyTrade", "profile": ""}
        with patch.object(pl, "launch_info_for_pid", return_value=broker):
            launch, note = self.w._launch_for_binding("cTrader", "internal", 7)
        self.assertIn("券商版 cTrader（GooeyTrade）", note)
        self.assertIn("點數輸入：自動用「券商版 cTrader 方式」", note)
        self.w.store.data["platforms"]["cTrader"].setdefault("launch", {})["internal"] = broker
        plain = {"exe": EXE, "tail": "", "kind": pl.OFFICIAL, "brand": "", "profile": ""}
        with patch.object(pl, "launch_info_for_pid", return_value=plain):
            _, note = self.w._launch_for_binding("cTrader", "internal", 7)
        self.assertIn("改回原本方式", note)
        self.assertIn("不是用捷徑開的", note)
        with patch.object(pl, "launch_info_for_pid", side_effect=OSError):
            self.assertEqual(self.w._launch_for_binding("cTrader", "internal", 7), (None, ""))


class BrokerPointSizeTests(unittest.TestCase):
    def test_broker_ctrader_side_uses_point_size(self):
        from trading_helper.automation import PlatformAutomation as TradingAutomation
        auto = TradingAutomation.__new__(TradingAutomation)
        auto.config = {"profiles": {}, "ui": {}}
        auto.profile_name = "x"
        profile = {"window_title": {"internal": "cTrader"},
                   "launch": {"internal": {"kind": "broker"}}}
        with patch("trading_helper.automation.ctrader_mode_for_profile", return_value="native"):
            self.assertTrue(auto._ctrader_uses_point_size("cTrader", profile, "internal", {}))
            self.assertFalse(auto._ctrader_uses_point_size("cTrader", profile, "external", {}))


if __name__ == "__main__":
    unittest.main()
