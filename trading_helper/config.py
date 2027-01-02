from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any


APP_DIR = Path(os.environ.get("APPDATA", Path.home())) / "TradingWorkflowHelper_TEST"
CONFIG_PATH = APP_DIR / "config.json"
PROFILES_PATH = APP_DIR / "profiles.json"
FALLBACK_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"
DEFAULT_PROFILE_NAME = "\u9810\u8a2d\u65b9\u6848"

DEFAULT_CONFIG: dict[str, Any] = {
    "sheet": {
        "mode": "service_account",
        "data_layout": "cells",
        "spreadsheet_url": "",
        "worksheet": "Sheet1",
        "gid": "",
        "service_account_file": "",
        "row_number": 2,
        "status_value": "",
        "columns": {
            "status": "",
            "symbol": "GOLD",
            "direction": "C4",
            "internal_lot": "E8",
            "internal_sl_points": "E6",
            "internal_tp_points": "F6",
            "external_lot": "G8",
            "external_sl_points": "G6",
            "external_tp_points": "H6",
            "estimated_price": "",
            "point_size": "0.01",
            "price_digits": "2",
            "internal_entry_price": "D6",
            "final_external_sl_price": "",
            "final_external_tp_price": "",
            "daily_pnl": "A6",
            "internal_balance": "C6",
            "original_sl_points": "E4",
            "expected_sl_points": "E6",
            "expected_sl_percent": "E6",
        },
        "defaults": {"point_size": "0.01", "price_digits": "2"},
    },
    "platforms": {
        "GooeyTrade": {
            "window_title": {
                "internal": "GooeyTrade",
                "external": "GooeyTrade",
            },
            "account_number": {"internal": "", "external": ""},
            "points": {},
            "open_panel_before_fill": False,
        },
        "cTrader": {
            "window_title": {"internal": "cTrader", "external": "cTrader"},
            "account_number": {"internal": "", "external": ""},
            "points": {},
            "open_panel_before_fill": False,
        },
        "MT5": {
            "window_title": {"internal": "MetaTrader", "external": "MetaTrader"},
            "points": {},
            "open_panel_before_fill": False,
        },
        "TradingView": {
            "window_title": {"internal": "TradingView", "external": "TradingView"},
            "points": {},
            "open_panel_before_fill": False,
        },
    },
    "ui": {
        # No default platform: each side must be chosen (cTrader / MT5 / 其他裝置 / 無).
        "internal_platform": "",
        "external_platform": "",
        "tv_draw_internal": False,
        "show_calibration_badges": True,
        "auto_entry_on_fill_both": False,
        "auto_fast_pair": True,
        "auto_sync_sl_tp_after_entry": True,
        "auto_draw_tv_after_entry": False,
        # Scheme-specific cTrader input preference; stale identities
        # always resolve to the original method, never a copied mode.
        "ctrader_sl_tp_input_mode": "native",
        "ctrader_sl_tp_input_identity": "",
        "daily_pnl_history": [],
        "trading_day_separator": {
            "enabled": True,
            "summer_reset_hour": 6,
            "winter_reset_hour": 7,
        },
    },
}


def _merge(default: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(default)
    for key, value in current.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = value
    return result


def _ensure_platform(platforms: dict[str, Any], platform: str) -> dict[str, Any]:
    platforms.setdefault(platform, deepcopy(DEFAULT_CONFIG["platforms"][platform]))
    return platforms[platform]


def _copy_platform_data_if_empty(
    platforms: dict[str, Any],
    source: str,
    target: str,
) -> None:
    if source not in platforms:
        return
    target_profile = _ensure_platform(platforms, target)
    source_profile = platforms[source]
    if (source_profile.get("points")
        and not target_profile.get("points")
        and not target_profile.get("cleared_calibration_keys")):
        target_profile["points"] = deepcopy(source_profile["points"])
    source_titles = source_profile.get("window_title", {})
    target_titles = target_profile.setdefault("window_title", {})
    for role in ("internal", "external"):
        if source_titles.get(role) and not target_titles.get(role):
            target_titles[role] = source_titles[role]
    if source_profile.get("open_panel_before_fill") and not target_profile.get(
        "open_panel_before_fill"
    ):
        target_profile["open_panel_before_fill"] = True


def _is_generic_title(platform: str, title: str | None) -> bool:
    if not title:
        return True
    default_titles = DEFAULT_CONFIG["platforms"].get(platform, {}).get(
        "window_title", {}
    )
    return title in set(default_titles.values())


def _is_bad_title(title: str | None) -> bool:
    if not title:
        return True
    return "交易流程輔助工具" in title or "對沖小幫手" in title


def _restore_legacy_role_titles(
    platforms: dict[str, Any],
    source: str,
    target: str,
    *,
    prefer_roles: dict[str, str] | None = None,
) -> None:
    if source not in platforms:
        return
    source_profile = platforms[source]
    target_profile = _ensure_platform(platforms, target)
    source_titles = source_profile.get("window_title", {})
    target_titles = target_profile.setdefault("window_title", {})
    prefer_roles = prefer_roles or {}
    for role in ("internal", "external"):
        source_role = prefer_roles.get(role, role)
        source_title = source_titles.get(source_role)
        target_title = target_titles.get(role)
        source_is_specific = not _is_generic_title(source, source_title)
        target_needs_restore = _is_bad_title(target_title) or (
            _is_generic_title(target, target_title) and source_is_specific
        )
        if source_title and target_needs_restore:
            target_titles[role] = source_title


def _restore_legacy_points(
    platforms: dict[str, Any],
    source: str,
    target: str,
) -> None:
    if source not in platforms:
        return
    source_points = platforms[source].get("points", {})
    if not source_points:
        return
    target_profile = _ensure_platform(platforms, target)
    target_points = target_profile.setdefault("points", {})
    # Explicitly cleared calibration entries must stay missing on startup.
    # Otherwise legacy GooeyTrade aliases silently re-add removed cTrader
    # points, hiding the incomplete badge and defeating user re-calibration.
    cleared = set(target_profile.get("cleared_calibration_keys",()))
    for point_name, point in source_points.items():
        if point_name not in target_points and point_name not in cleared:
            target_points[point_name] = deepcopy(point)


def _migrate_legacy_ctrader(config: dict[str, Any]) -> dict[str, Any]:
    migrated = deepcopy(config)
    platforms = migrated.setdefault("platforms", {})
    _ensure_platform(platforms, "cTrader")
    _copy_platform_data_if_empty(platforms, "GooeyTrade", "cTrader")
    _restore_legacy_role_titles(platforms, "GooeyTrade", "cTrader")
    _restore_legacy_points(platforms, "GooeyTrade", "cTrader")
    ui = migrated.setdefault("ui", {})
    if ui.get("internal_platform") == "GooeyTrade":
        ui["internal_platform"] = "cTrader"
    if ui.get("external_platform") == "GooeyTrade":
        ui["external_platform"] = "cTrader"
    return migrated


def _migrate_legacy_mt5(config: dict[str, Any]) -> dict[str, Any]:
    migrated = deepcopy(config)
    platforms = migrated.setdefault("platforms", {})
    _ensure_platform(platforms, "MT5")
    _copy_platform_data_if_empty(platforms, "BYBIT MT5", "MT5")
    _copy_platform_data_if_empty(platforms, "原版MT5", "MT5")
    _restore_legacy_role_titles(platforms, "BYBIT MT5", "MT5")
    _restore_legacy_role_titles(platforms, "原版MT5", "MT5")
    _restore_legacy_points(platforms, "BYBIT MT5", "MT5")
    _restore_legacy_points(platforms, "原版MT5", "MT5")
    ui = migrated.setdefault("ui", {})
    if ui.get("internal_platform") in {"BYBIT MT5", "原版MT5"}:
        ui["internal_platform"] = "MT5"
    if ui.get("external_platform") in {"BYBIT MT5", "原版MT5"}:
        ui["external_platform"] = "MT5"
    return migrated


def _migrate_config(config: dict[str, Any]) -> dict[str, Any]:
    migrated = _migrate_legacy_mt5(_migrate_legacy_ctrader(config))
    columns = migrated.setdefault("sheet", {}).setdefault("columns", {})
    if str(columns.get("internal_entry_price", "")).strip() in {
        "",
        "Internal Entry Price",
    }:
        columns["internal_entry_price"] = "D6"
    return migrated


def ctrader_mode_identity(name: str, sheet_url: str) -> str:
    """A renamed plan or changed spreadsheet URL is a new input scheme."""
    return json.dumps(
        [str(name).strip(), str(sheet_url).strip()],
        ensure_ascii=False, separators=(",", ":"),
    )


def ctrader_mode_for_profile(config: dict[str, Any], name: str) -> str:
    ui = config.get("ui", {})
    identity = ctrader_mode_identity(
        name, config.get("sheet", {}).get("spreadsheet_url", "")
    )
    if ui.get("ctrader_sl_tp_input_identity") != identity:
        return "native"
    return (
        "gooey" if ui.get("ctrader_sl_tp_input_mode") == "gooey"
        else "native"
    )


def set_ctrader_mode_for_profile(
    config: dict[str, Any], name: str, mode: str
) -> None:
    if mode not in {"native", "gooey"}:
        raise ValueError("不支援的 cTrader SL/TP 輸入方式。")
    ui = config.setdefault("ui", {})
    ui["ctrader_sl_tp_input_mode"] = mode
    ui["ctrader_sl_tp_input_identity"] = ctrader_mode_identity(
        name, config.get("sheet", {}).get("spreadsheet_url", "")
    )


# code: what cTrader's product search found; contract: the platform's own
# money per point per lot, checked on it ("10@<bound account>"); held: the code
# its position is shown under.
CTRADER_LEARNED_KINDS = ("pip", "name", "code", "contract", "held")


def ctrader_learned_key(
    name: str, sheet_url: str, platform: str, role: str, symbol: str
) -> str:
    """What a cTrader showed for one symbol belongs to THIS 方案 (name and
    sheet, like the input way above) and this side's own window."""
    return json.dumps(
        [str(name).strip(), str(sheet_url).strip(), str(platform).strip(),
         str(role).strip(), str(symbol).strip().upper()],
        ensure_ascii=False, separators=(",", ":"),
    )


def ctrader_learned(
    config: dict[str, Any], name: str, kind: str,
    platform: str, role: str, symbol: str,
) -> str:
    """A value LAB confirmed earlier on screen ("" when none)."""
    key = ctrader_learned_key(
        name, config.get("sheet", {}).get("spreadsheet_url", ""),
        platform, role, symbol,
    )
    entry = config.get("ui", {}).get("ctrader_learned", {}).get(key)
    if not isinstance(entry, dict):
        return ""
    return str(entry.get(kind) or "")


def set_ctrader_learned(
    config: dict[str, Any], name: str, kind: str,
    platform: str, role: str, symbol: str, value: str,
) -> None:
    if kind not in CTRADER_LEARNED_KINDS:
        raise ValueError("不支援的 cTrader 記錄種類。")
    key = ctrader_learned_key(
        name, config.get("sheet", {}).get("spreadsheet_url", ""),
        platform, role, symbol,
    )
    learned = config.setdefault("ui", {}).setdefault("ctrader_learned", {})
    entry = learned.get(key)
    if not isinstance(entry, dict):
        entry = learned[key] = {}
    entry[kind] = str(value)


class ConfigStore:
    def __init__(self, path: Path = CONFIG_PATH):
        self.path = path
        self.data = self.load()

    def load(self) -> dict[str, Any]:
        if not self.path.exists():
            return deepcopy(DEFAULT_CONFIG)
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            return _merge(DEFAULT_CONFIG, _migrate_config(loaded))
        except (OSError, json.JSONDecodeError):
            return deepcopy(DEFAULT_CONFIG)

    def save(self) -> None:
        payload = json.dumps(self.data, ensure_ascii=False, indent=2)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(payload, encoding="utf-8")
        except OSError:
            self.path = FALLBACK_CONFIG_PATH
            self.path.write_text(payload, encoding="utf-8")


class ProfileStore:
    def __init__(
        self,
        initial_config: dict[str, Any],
        path: Path = PROFILES_PATH,
    ):
        self.path = path
        self.data = self._load(initial_config)
        self.save()

    @property
    def active_name(self) -> str:
        return str(self.data["active"])

    def names(self) -> list[str]:
        return list(self.data["profiles"])

    def load_profile(self, name: str | None = None) -> dict[str, Any]:
        profile_name = name or self.active_name
        return _merge(
            DEFAULT_CONFIG,
            _migrate_config(deepcopy(self.data["profiles"][profile_name])),
        )

    def save_profile(self, name: str, config: dict[str, Any]) -> None:
        self.data["profiles"][name] = _merge(
            DEFAULT_CONFIG,
            _migrate_config(deepcopy(config)),
        )
        self.data["active"] = name
        self.save()

    def update_other_profile(self, name: str, config: dict[str, Any]) -> None:
        """Save a 方案 that is NOT the open one (e.g. its 初始餘額) without
        making it the active 方案 - save_profile() also switches 「active」,
        and the open 方案's settings would then be saved under that name."""
        if name not in self.data["profiles"]:
            raise KeyError(name)
        self.data["profiles"][name] = _merge(
            DEFAULT_CONFIG,
            _migrate_config(deepcopy(config)),
        )
        self.save()

    def create(self, name: str, config: dict[str, Any]) -> None:
        self._validate_new_name(name)
        fresh = deepcopy(config)
        # A new plan must not silently keep reading or writing the previous
        # spreadsheet copy. Keep its column map and service-account setup,
        # since those are shared defaults, but require a fresh URL/GID.
        sheet = fresh.setdefault("sheet", {})
        sheet["spreadsheet_url"] = ""
        sheet["gid"] = ""
        sheet["mode"] = "service_account"
        sheet["data_layout"] = "cells"
        # A new scheme keeps its calibration values but must bind both roles
        # again, so it cannot silently operate on the previous scheme's
        # internal or external terminal.
        for platform_config in fresh.get("platforms", {}).values():
            titles = platform_config.get("window_title")
            if not isinstance(titles, dict):
                titles = {}
                platform_config["window_title"] = titles
            titles["internal"] = ""
            titles["external"] = ""
            platform_config["window_bound"] = {
                "internal": False,
                "external": False,
            }
            accounts = platform_config.get("account_number")
            if isinstance(accounts, dict):
                accounts["internal"] = ""
                accounts["external"] = ""
        # A brand new scheme inherits the non-trading configuration, but
        # NEVER inherits authorization/preferences for automated trading.
        # Existing schemes keep their own previously selected toggles.
        for field in (
            "auto_entry_on_fill_both",
            "auto_draw_tv_after_entry",
        ):
            fresh.setdefault("ui", {})[field] = False
        fresh.setdefault("ui", {})["auto_sync_sl_tp_after_entry"] = False
        fresh["ui"]["auto_fast_pair"] = True
        fresh["ui"]["internal_platform"] = ""
        fresh["ui"]["external_platform"] = ""
        # 隨機 TP/SL 點數: ticked for a new scheme, but its range is never
        # copied - the scheme confirms its own (until then filling asks).
        fresh["ui"]["random_tpsl"] = {"enabled": True}
        # A payout (or a reset) the other scheme waits for is its own.
        fresh["ui"].pop("payout", None)
        fresh["ui"].pop("account_reset", None)
        fresh["ui"].pop("new_number_wanted", None)
        # Even if created by duplicating another scheme, defaults start
        # from native cTrader input until this scheme explicitly opts in.
        set_ctrader_mode_for_profile(fresh, name, "native")
        self.data["profiles"][name] = fresh
        self.data["active"] = name
        self.save()

    def rename(self, old_name: str, new_name: str) -> None:
        if old_name not in self.data["profiles"]:
            raise ValueError("找不到要重新命名的方案。")
        self._validate_new_name(new_name)
        profiles = self.data["profiles"]
        rebuilt: dict[str, Any] = {}
        for name, config in profiles.items():
            if name == old_name:
                config = deepcopy(config)
                set_ctrader_mode_for_profile(config, new_name, "native")
            rebuilt[new_name if name == old_name else name] = config
        self.data["profiles"] = rebuilt
        if self.active_name == old_name:
            self.data["active"] = new_name
        self.save()

    def delete(self, name: str) -> str:
        profiles = self.data["profiles"]
        if name not in profiles:
            raise ValueError("找不到要刪除的方案。")
        if len(profiles) <= 1:
            raise ValueError("至少必須保留一個方案。")
        del profiles[name]
        next_name = next(iter(profiles))
        if self.active_name == name:
            self.data["active"] = next_name
        self.save()
        return self.active_name

    def set_active(self, name: str) -> None:
        if name not in self.data["profiles"]:
            raise ValueError("找不到指定方案。")
        self.data["active"] = name
        self.save()

    def reorder(self, names: list[str]) -> None:
        profiles = self.data["profiles"]
        if set(names) != set(profiles) or len(names) != len(profiles):
            return
        self.data["profiles"] = {name: profiles[name] for name in names}
        self.save()
    def sync_calibration_point(
        self,
        platform: str,
        point_name: str,
        point: dict[str, Any],
    ) -> None:
        target_platforms = (
            ("cTrader", "GooeyTrade")
            if platform in {"GooeyTrade", "cTrader"}
            else ("MT5", "BYBIT MT5", "原版MT5")
            if platform in {"MT5", "BYBIT MT5", "原版MT5"}
            else (platform,)
        )
        for config in self.data["profiles"].values():
            for target_platform in target_platforms:
                config["platforms"].setdefault(
                    target_platform,
                    deepcopy(
                        DEFAULT_CONFIG["platforms"].get(
                            target_platform,
                            DEFAULT_CONFIG["platforms"]["MT5"],
                        )
                    ),
                )
                synced_point = deepcopy(point)
                if target_platform not in {"MT5", "BYBIT MT5", "原版MT5", "TradingView"}:
                    synced_point.pop("window_title", None)
                    synced_point.pop("calibration_window_title", None)
                config["platforms"][target_platform].setdefault("points", {})[
                    point_name
                ] = synced_point
                # Saving a newly captured point ends that field's explicit
                # "cleared" state so future migrations can work normally.
                cleared = config["platforms"][target_platform].get(
                    "cleared_calibration_keys",[]
                )
                if point_name in cleared:
                    config["platforms"][target_platform]["cleared_calibration_keys"] = [
                        item for item in cleared if item != point_name
                    ]
        self.save()

    def clear_calibration_point(self, platform: str, point_name: str) -> None:
        """Clear one calibration key everywhere its platform is aliased."""
        target_platforms = (
            ("cTrader", "GooeyTrade")
            if platform in {"GooeyTrade", "cTrader"}
            else ("MT5", "BYBIT MT5", "原版MT5")
            if platform in {"MT5", "BYBIT MT5", "原版MT5"}
            else (platform,)
        )
        for config in self.data["profiles"].values():
            platforms = config.setdefault("platforms", {})
            for target_platform in target_platforms:
                platform_config = platforms.setdefault(
                    target_platform,
                    deepcopy(
                        DEFAULT_CONFIG["platforms"].get(
                            target_platform, DEFAULT_CONFIG["platforms"]["MT5"]
                        )
                    ),
                )
                platform_config.setdefault("points", {}).pop(point_name, None)
                cleared = set(platform_config.get("cleared_calibration_keys", ()))
                cleared.add(point_name)
                platform_config["cleared_calibration_keys"] = sorted(cleared)
        self.save()

    def clear_calibration_points(self, platform: str) -> tuple[str, ...]:
        """Clear every calibration point for one platform family in all profiles."""
        target_platforms = (
            ("cTrader", "GooeyTrade")
            if platform in {"GooeyTrade", "cTrader"}
            else ("MT5", "BYBIT MT5", "原版MT5")
            if platform in {"MT5", "BYBIT MT5", "原版MT5"}
            else (platform,)
        )
        point_names = {
            point_name
            for config in self.data["profiles"].values()
            for target_platform in target_platforms
            for point_name in config.get("platforms", {}).get(
                target_platform, {}
            ).get("points", {})
        }
        for config in self.data["profiles"].values():
            platforms = config.setdefault("platforms", {})
            for target_platform in target_platforms:
                platform_config = platforms.setdefault(
                    target_platform,
                    deepcopy(
                        DEFAULT_CONFIG["platforms"].get(
                            target_platform, DEFAULT_CONFIG["platforms"]["MT5"]
                        )
                    ),
                )
                platform_config["points"] = {}
                cleared = set(platform_config.get("cleared_calibration_keys", ()))
                cleared.update(point_names)
                platform_config["cleared_calibration_keys"] = sorted(cleared)
        self.save()
        return tuple(sorted(point_names))

    def clear_calibration_stage(
        self, platform: str, point_names: tuple[str, ...] | list[str],
    ) -> tuple[str, ...]:
        """Clear only the selected stage's keys across profiles and aliases."""
        target_platforms = (
            ("cTrader", "GooeyTrade")
            if platform in {"GooeyTrade", "cTrader"}
            else ("MT5", "BYBIT MT5", "原版MT5")
            if platform in {"MT5", "BYBIT MT5", "原版MT5"}
            else (platform,)
        )
        requested = tuple(dict.fromkeys(str(name) for name in point_names if name))
        cleared: set[str] = set()
        for config in self.data["profiles"].values():
            platforms = config.setdefault("platforms", {})
            for target_platform in target_platforms:
                platform_config = platforms.setdefault(
                    target_platform,
                    deepcopy(
                        DEFAULT_CONFIG["platforms"].get(
                            target_platform, DEFAULT_CONFIG["platforms"]["MT5"]
                        )
                    ),
                )
                points = platform_config.setdefault("points", {})
                explicitly_cleared = set(
                    platform_config.get("cleared_calibration_keys", ())
                )
                for point_name in requested:
                    if point_name in points:
                        points.pop(point_name, None)
                        cleared.add(point_name)
                    explicitly_cleared.add(point_name)
                platform_config["cleared_calibration_keys"] = sorted(
                    explicitly_cleared
                )
        self.save()
        return tuple(sorted(cleared))

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _load(self, initial_config: dict[str, Any]) -> dict[str, Any]:
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                profiles = loaded.get("profiles")
                active = loaded.get("active")
                if (
                    isinstance(profiles, dict)
                    and profiles
                    and isinstance(active, str)
                    and active in profiles
                ):
                    shared = loaded.get("shared")
                    return {
                        "active": active,
                        # Settings that apply to every 方案 (e.g. 自動調 SL).
                        "shared": dict(shared) if isinstance(shared, dict) else {},
                        "profiles": {
                            str(name): _merge(
                                DEFAULT_CONFIG,
                                _migrate_config(config),
                            )
                            for name, config in profiles.items()
                            if isinstance(config, dict)
                        },
                    }
            except (OSError, json.JSONDecodeError):
                pass
        seeded = {
            "active": DEFAULT_PROFILE_NAME,
            "profiles": {DEFAULT_PROFILE_NAME: deepcopy(initial_config)},
        }
        self.data = seeded
        self.save()
        return seeded

    def _validate_new_name(self, name: str) -> None:
        if not name.strip():
            raise ValueError("方案名稱不能空白。")
        if name in self.data["profiles"]:
            raise ValueError("方案名稱已存在。")
