import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from trading_helper.config import (
    ConfigStore,
    DEFAULT_CONFIG,
    ProfileStore,
    _migrate_config,
)


class ProfileStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "profiles.json"
        self.config = {
            **DEFAULT_CONFIG,
            "sheet": {
                **DEFAULT_CONFIG["sheet"],
                "spreadsheet_url": "https://docs.google.com/example",
            },
        }

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_seeds_default_profile_with_complete_config(self):
        store = ProfileStore(self.config, self.path)

        self.assertEqual(store.names(), ["預設方案"])
        self.assertEqual(
            store.load_profile()["sheet"]["spreadsheet_url"],
            "https://docs.google.com/example",
        )

    def test_internal_entry_price_defaults_to_d6(self):
        self.assertEqual(
            DEFAULT_CONFIG["sheet"]["columns"]["internal_entry_price"],
            "D6",
        )

    def test_first_user_starts_with_default_plan_without_any_personal_data(self):
        config=ConfigStore(self.path.parent/"new-config.json")
        store=ProfileStore(config.data,self.path)
        self.assertEqual(store.active_name,"預設方案")
        data=store.load_profile()
        self.assertEqual(data["sheet"]["spreadsheet_url"],"")
        self.assertEqual(data["sheet"]["service_account_file"],"")
        self.assertEqual(data["sheet"]["gid"],"")
        for platform,profile in data["platforms"].items():
            self.assertFalse(profile["points"],platform)
            self.assertFalse(any(profile.get("account_number",{}).values()),platform)
        self.assertFalse(data["ui"]["auto_entry_on_fill_both"])

    def test_legacy_internal_entry_price_header_migrates_to_d6(self):
        migrated = _migrate_config(
            {
                "sheet": {
                    "columns": {
                        "internal_entry_price": "Internal Entry Price",
                    }
                }
            }
        )

        self.assertEqual(
            migrated["sheet"]["columns"]["internal_entry_price"],
            "D6",
        )

    def test_new_profile_ticks_random_tpsl_but_never_copies_its_range(self):
        store = ProfileStore(self.config, self.path)
        source = store.load_profile()
        source.setdefault("ui", {})["random_tpsl"] = {
            "enabled": False, "confirmed": True, "tp_up": "20", "draw": {"tp": "1.1"}}
        store.create("第二方案", source)
        self.assertEqual(store.load_profile()["ui"]["random_tpsl"], {"enabled": True})

    def test_create_rename_and_delete_profiles(self):
        store = ProfileStore(self.config, self.path)
        second = store.load_profile()
        second["sheet"]["gid"] = "123"

        store.create("第二方案", second)
        self.assertEqual(store.active_name, "第二方案")
        self.assertEqual(store.load_profile()["sheet"]["gid"], "")

        store.rename("第二方案", "新名稱")
        self.assertEqual(store.active_name, "新名稱")
        self.assertIn("新名稱", store.names())

        active = store.delete("新名稱")
        self.assertEqual(active, "預設方案")

    def test_new_scheme_disarms_all_automation_only_for_new_scheme(self):
        all_auto=(
            "auto_entry_on_fill_both",
            "auto_draw_tv_after_entry",
        )
        existing=deepcopy(self.config)
        for key in all_auto:
            existing["ui"][key]=True
        store=ProfileStore(existing,self.path)
        old_name=store.active_name
        store.create("新方案",store.load_profile(old_name))
        new_scheme=store.load_profile()
        old_scheme=store.load_profile(old_name)
        for key in all_auto:
            self.assertFalse(new_scheme["ui"][key],key)
            self.assertTrue(old_scheme["ui"][key],key)
        self.assertFalse(new_scheme["ui"]["auto_sync_sl_tp_after_entry"])
        self.assertTrue(new_scheme["ui"]["auto_fast_pair"])
        self.assertTrue(old_scheme["ui"]["auto_sync_sl_tp_after_entry"])
        store_again=ProfileStore(existing,self.path)
        self.assertEqual(store_again.active_name,"新方案")
        for key in all_auto:
            self.assertFalse(store_again.load_profile("新方案")["ui"][key])
            self.assertTrue(store_again.load_profile(old_name)["ui"][key])
        self.assertFalse(store_again.load_profile("新方案")["ui"]["auto_sync_sl_tp_after_entry"])
        self.assertTrue(store_again.load_profile(old_name)["ui"]["auto_sync_sl_tp_after_entry"])
        # The sheet columns and credentials carry across, but the URL/GID do not.
        self.assertEqual(new_scheme["sheet"]["spreadsheet_url"], "")
        self.assertEqual(new_scheme["sheet"]["gid"], "")
        self.assertEqual(new_scheme["sheet"]["mode"], "service_account")
        self.assertEqual(new_scheme["sheet"]["data_layout"], "cells")
        self.assertEqual(
            new_scheme["sheet"]["columns"], old_scheme["sheet"]["columns"]
        )

    def test_new_scheme_clears_window_bindings_but_keeps_calibration_points(self):
        existing=deepcopy(self.config)
        existing["sheet"]["service_account_file"] = "credential-for-test.json"
        existing["sheet"]["gid"] = "11111111"
        existing["platforms"]["cTrader"]["account_number"] = {
            "internal": "TEST_ACCOUNT", "external": "TEST_ACCOUNT",
        }
        for platform, platform_config in existing["platforms"].items():
            platform_config.setdefault("window_title", {})["internal"] = (
                f"{platform} internal window"
            )
            platform_config["window_title"]["external"] = (
                f"{platform} external window"
            )
        existing["platforms"]["cTrader"].setdefault("points", {})[
            "lot_input"
        ] = {"x": 0.25, "y": 0.75, "window_width": 1938, "window_height": 1038}
        store=ProfileStore(existing,self.path)
        store.save_profile("預設方案", existing)

        store.create("新方案", store.load_profile("預設方案"))

        new_scheme=store.load_profile("新方案")
        old_scheme=store.load_profile("預設方案")
        for platform_config in new_scheme["platforms"].values():
            self.assertEqual(platform_config["window_title"]["internal"], "")
            self.assertEqual(platform_config["window_title"]["external"], "")
            self.assertEqual(
                platform_config["window_bound"],
                {"internal": False, "external": False},
            )
        self.assertEqual(new_scheme["sheet"]["spreadsheet_url"], "")
        self.assertEqual(new_scheme["sheet"]["gid"], "")
        self.assertEqual(
            new_scheme["sheet"]["service_account_file"],
            "credential-for-test.json",
        )
        self.assertEqual(
            new_scheme["platforms"]["cTrader"]["account_number"],
            {"internal": "", "external": ""},
        )
        self.assertEqual(
            new_scheme["platforms"]["cTrader"]["points"]["lot_input"],
            {"x": 0.25, "y": 0.75, "window_width": 1938, "window_height": 1038},
        )
        self.assertEqual(
            old_scheme["platforms"]["cTrader"]["window_title"]["internal"],
            "cTrader internal window",
        )
        self.assertEqual(
            old_scheme["platforms"]["cTrader"]["window_title"]["external"],
            "cTrader external window",
        )

    def test_profile_snapshots_are_independent(self):
        store = ProfileStore(self.config, self.path)
        copied = store.load_profile()
        store.create("副本", copied)
        copied["platforms"]["cTrader"]["points"]["lot_input"] = {"x": 0.5}
        store.save_profile("副本", copied)

        self.assertNotIn(
            "lot_input",
            store.load_profile("預設方案")["platforms"]["cTrader"]["points"],
        )

    def test_cannot_delete_only_profile(self):
        store = ProfileStore(self.config, self.path)

        with self.assertRaises(ValueError):
            store.delete("預設方案")

    def test_calibration_point_syncs_to_every_profile(self):
        store = ProfileStore(self.config, self.path)
        store.create("第二方案", store.load_profile())
        point = {"x": 0.4, "y": 0.6, "window_title": "current"}

        store.sync_calibration_point("MT5", "lot_input", point)

        active_point = store.load_profile("第二方案")["platforms"][
            "MT5"
        ]["points"]["lot_input"]
        other_point = store.load_profile("預設方案")["platforms"][
            "MT5"
        ]["points"]["lot_input"]
        self.assertEqual(active_point["window_title"], "current")
        self.assertEqual(other_point["window_title"], "current")
        self.assertEqual(other_point["x"], 0.4)
        original_point = store.load_profile("預設方案")["platforms"][
            "原版MT5"
        ]["points"]["lot_input"]
        self.assertEqual(original_point["x"], 0.4)

    def test_clear_calibration_point_only_clears_selected_key_across_aliases(self):
        store = ProfileStore(self.config, self.path)
        store.create("第二方案", store.load_profile())
        store.sync_calibration_point(
            "MT5", "lot_input", {"x": 0.4, "y": 0.6}
        )
        store.sync_calibration_point(
            "MT5", "tp_input", {"x": 0.2, "y": 0.3}
        )

        store.clear_calibration_point("MT5", "lot_input")

        for name in ("預設方案", "第二方案"):
            profile = store.load_profile(name)["platforms"]
            for platform in ("MT5", "BYBIT MT5", "原版MT5"):
                self.assertNotIn("lot_input", profile[platform]["points"])
                self.assertIn(
                    "lot_input", profile[platform]["cleared_calibration_keys"]
                )
                self.assertIn("tp_input", profile[platform]["points"])

    def test_clear_calibration_points_clears_only_one_platform_family(self):
        store = ProfileStore(self.config, self.path)
        store.create("第二方案", store.load_profile())
        store.sync_calibration_point(
            "MT5", "lot_input", {"x": 0.4, "y": 0.6}
        )
        store.sync_calibration_point(
            "MT5", "tp_input", {"x": 0.2, "y": 0.3}
        )
        store.sync_calibration_point(
            "cTrader", "lot_input", {"x": 0.3, "y": 0.5}
        )

        cleared = store.clear_calibration_points("MT5")

        self.assertEqual(set(cleared), {"lot_input", "tp_input"})
        for name in ("預設方案", "第二方案"):
            platforms = store.load_profile(name)["platforms"]
            for platform in ("MT5", "BYBIT MT5", "原版MT5"):
                self.assertEqual(platforms[platform]["points"], {})
                self.assertTrue(
                    {"lot_input", "tp_input"}.issubset(
                        platforms[platform]["cleared_calibration_keys"]
                    )
                )
            self.assertIn(
                "lot_input", platforms["cTrader"]["points"]
            )

    def test_clear_calibration_stage_clears_only_those_keys_across_profiles(self):
        store = ProfileStore(self.config, self.path)
        store.create("第二方案", store.load_profile())
        store.sync_calibration_point(
            "MT5", "position_order_lot", {"x": 0.4, "y": 0.6}
        )
        store.sync_calibration_point(
            "MT5", "position_order_row", {"x": 0.2, "y": 0.3}
        )
        store.sync_calibration_point(
            "MT5", "position_close_button", {"x": 0.7, "y": 0.4}
        )
        store.sync_calibration_point(
            "MT5", "lot_input", {"x": 0.3, "y": 0.5}
        )
        store.sync_calibration_point(
            "cTrader", "position_order_row", {"x": 0.6, "y": 0.7}
        )

        cleared = store.clear_calibration_stage(
            "MT5",
            ["position_order_lot", "position_order_row", "position_close_button"],
        )

        self.assertEqual(
            set(cleared),
            {"position_order_lot", "position_order_row", "position_close_button"},
        )
        for name in ("預設方案", "第二方案"):
            platforms = store.load_profile(name)["platforms"]
            for platform in ("MT5", "BYBIT MT5", "原版MT5"):
                points = platforms[platform]["points"]
                self.assertIn("lot_input", points)
                self.assertNotIn("position_order_lot", points)
                self.assertNotIn("position_order_row", points)
                self.assertNotIn("position_close_button", points)
            self.assertIn("position_order_row", platforms["cTrader"]["points"])

    def test_ctrader_calibration_syncs_to_gooeytrade(self):
        store = ProfileStore(self.config, self.path)
        point = {"x": 0.25, "y": 0.75, "window_title": "cTrader"}

        store.sync_calibration_point("cTrader", "tp_input", point)

        profile = store.load_profile()
        self.assertEqual(
            profile["platforms"]["cTrader"]["points"]["tp_input"]["x"],
            0.25,
        )
        self.assertEqual(
            profile["platforms"]["GooeyTrade"]["points"]["tp_input"]["x"],
            0.25,
        )
        self.assertNotIn(
            "window_title",
            profile["platforms"]["GooeyTrade"]["points"]["tp_input"],
        )

    def test_legacy_ctrader_configuration_migrates_to_ctrader(self):
        legacy = {
            "platforms": {
                "cTrader": {
                    "window_title": {
                        "internal": "GooeyTrade Trader 5.7.10",
                        "external": "GooeyTrade Trader 5.7.10",
                    },
                    "points": {"lot_input": {"x": 0.5, "y": 0.4}},
                    "open_panel_before_fill": False,
                }
            },
            "ui": {
                "internal_platform": "cTrader",
                "external_platform": "MT5",
            },
        }
        config_path = Path(self.temp_dir.name) / "config.json"
        config_path.write_text(
            __import__("json").dumps(legacy),
            encoding="utf-8",
        )

        loaded = ConfigStore(config_path).data

        self.assertEqual(loaded["ui"]["internal_platform"], "cTrader")
        self.assertIn(
            "lot_input",
            loaded["platforms"]["cTrader"]["points"],
        )
        self.assertEqual(
            loaded["platforms"]["cTrader"]["window_title"]["internal"],
            "GooeyTrade Trader 5.7.10",
        )
        self.assertIn(
            "lot_input",
            loaded["platforms"]["cTrader"]["points"],
        )

    def test_existing_gooeytrade_points_fill_empty_ctrader_points(self):
        current = {
            "platforms": {
                "GooeyTrade": {
                    "window_title": {
                        "internal": "GooeyTrade",
                        "external": "GooeyTrade",
                    },
                    "points": {"lot_input": {"x": 0.2, "y": 0.3}},
                    "open_panel_before_fill": False,
                },
                "cTrader": {
                    "window_title": {
                        "internal": "cTrader",
                        "external": "cTrader",
                    },
                    "points": {},
                    "open_panel_before_fill": False,
                },
            }
        }
        config_path = Path(self.temp_dir.name) / "config.json"
        config_path.write_text(
            __import__("json").dumps(current),
            encoding="utf-8",
        )

        loaded = ConfigStore(config_path).data

        self.assertEqual(
            loaded["platforms"]["cTrader"]["points"]["lot_input"]["x"],
            0.2,
        )

    def test_default_gooeytrade_title_does_not_overwrite_ctrader_binding(self):
        current = {
            "platforms": {
                "GooeyTrade": {
                    "window_title": {
                        "internal": "GooeyTrade",
                        "external": "GooeyTrade",
                    },
                    "points": {},
                    "open_panel_before_fill": False,
                },
                "cTrader": {
                    "window_title": {
                        "internal": "cTrader",
                        "external": "cTrader",
                    },
                    "points": {},
                    "open_panel_before_fill": False,
                },
            }
        }
        config_path = Path(self.temp_dir.name) / "config.json"
        config_path.write_text(
            __import__("json").dumps(current),
            encoding="utf-8",
        )

        loaded = ConfigStore(config_path).data

        self.assertEqual(
            loaded["platforms"]["cTrader"]["window_title"]["internal"],
            "cTrader",
        )

    def test_legacy_mt5_configuration_migrates_to_mt5(self):
        legacy = {
            "platforms": {
                "MT5": {
                    "window_title": {
                        "internal": "TEST_ACCOUNT - Example-Live",
                        "external": "TEST_ACCOUNT - Example-Live",
                    },
                    "points": {"lot_input": {"x": 0.7, "y": 0.2}},
                    "open_panel_before_fill": True,
                }
            },
            "ui": {
                "internal_platform": "cTrader",
                "external_platform": "MT5",
            },
        }
        config_path = Path(self.temp_dir.name) / "config.json"
        config_path.write_text(
            __import__("json").dumps(legacy),
            encoding="utf-8",
        )

        loaded = ConfigStore(config_path).data

        self.assertEqual(loaded["ui"]["external_platform"], "MT5")
        self.assertEqual(
            loaded["platforms"]["MT5"]["points"]["lot_input"]["x"],
            0.7,
        )
        self.assertTrue(loaded["platforms"]["MT5"]["open_panel_before_fill"])
