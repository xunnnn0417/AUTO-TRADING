"""Display-only: how far apart MT5 and another platform quote gold at a fill.

While a one-side (cTrader) entry runs, a separate process samples the gold
quote of any running MT5 terminal through the official READ-ONLY MetaTrader5
connection (initialize / symbols_get / symbol_info_tick / shutdown only - no
order, no symbol_select, nothing written). After the fill, the quote taken
nearest to the click is compared with the fill price. Each result is kept in
a small JSONL log so several entries show how stable the gap is.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from decimal import Decimal
from pathlib import Path

# Runs in its own process: the MetaTrader5 package holds one connection per
# process, so this never disturbs the live P/L reader in the app.
SAMPLER = r"""
import json, sys, time
sys.path.insert(0, sys.argv[1])
import MetaTrader5 as mt5
base = sys.argv[2].upper()
# cTrader calls gold GOLD, MT5 brokers XAUUSD (XAUUSD+, XAUUSD.r ...).
# An index arrives as its codes joined by "|" (NAS100|USTEC|US100).
keys = ("XAUUSD", "GOLD") if base.startswith(("XAU", "GOLD")) else tuple(base.split("|"))
# Attach ONLY to an MT5 that is already open (a path is required): never
# let initialize() start a terminal by itself.
if len(sys.argv) < 5 or not sys.argv[4] or not mt5.initialize(path=sys.argv[4], timeout=3000):
    print(json.dumps({"error": "沒有開著的 MT5"}), flush=True); sys.exit()
names = [s.name for s in (mt5.symbols_get() or ()) if s.visible and s.name.upper().startswith(keys)]
if not names:
    print(json.dumps({"error": "MT5 沒有 " + base}), flush=True); mt5.shutdown(); sys.exit()
name = sorted(names, key=len)[0]
server = getattr(mt5.account_info(), "server", "")
end = time.time() + float(sys.argv[3])
pause = float(sys.argv[5]) if len(sys.argv) > 5 else 0.02
while time.time() < end:
    tick = mt5.symbol_info_tick(name)
    if tick is not None:
        print(json.dumps({"t": time.time(), "bid": tick.bid, "ask": tick.ask,
                          "symbol": name, "server": server}), flush=True)
    time.sleep(pause)
mt5.shutdown()
"""


def running_mt5_terminal() -> str:
    """Path of an MT5 terminal64.exe that is open right now (read-only
    window / process lookup), or "" when none is open."""
    import ctypes
    from ctypes import wintypes
    user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    found = []
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def check(handle, _):
        if not user32.IsWindowVisible(handle):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        process = kernel32.OpenProcess(0x1000, False, pid.value)
        if process:
            try:
                buffer = ctypes.create_unicode_buffer(32768)
                length = wintypes.DWORD(len(buffer))
                if kernel32.QueryFullProcessImageNameW(process, 0, buffer, ctypes.byref(length)):
                    if Path(buffer.value).name.casefold() == "terminal64.exe":
                        found.append(buffer.value)
                        return False
            finally:
                kernel32.CloseHandle(process)
        return True
    try:
        user32.EnumWindows(callback_type(check), 0)
    except Exception:
        return ""
    return found[0] if found else ""


def _sampled_symbol(symbol) -> str:
    """Gold and others as given; an index as all its MT5 codes."""
    from .products import index_product
    index = index_product(symbol)
    return "|".join(index.aliases) if index is not None else str(symbol)


def _vendor() -> str:
    from .mt5_native_readonly import _sdk
    return str(Path(_sdk().__file__).resolve().parents[1])


class PriceGapSampler:
    """Collect MT5 gold quotes in the background for up to `seconds`."""

    def __init__(self, symbol: str, seconds: float = 180.0, keep: int | None = None,
                 interval: float = 0.02, terminal: str = ""):
        self.rows: list[dict] = []
        self.error = ""
        self._process = None
        self._keep = keep
        # The 方案's own MT5 when the caller knows it; else any open one.
        terminal = str(terminal or "") or running_mt5_terminal()
        if not terminal:
            self.error = "沒有開著的 MT5"
            return
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self._process = subprocess.Popen(
                [sys.executable, "-c", SAMPLER, _vendor(), _sampled_symbol(symbol),
                 str(seconds), terminal, str(interval)],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                encoding="utf-8", creationflags=flags)
        except Exception as exc:
            self.error = str(exc)
            return
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self._process.stdout:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if "error" in row:
                self.error = row["error"]
            else:
                self.rows.append(row)
                if self._keep and len(self.rows) > self._keep:
                    del self.rows[:-self._keep]

    def stop(self) -> None:
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()

    def around(self, when: float, before: float = 0.3, after: float = 0.7) -> list:
        """Quotes from just before the click to just after (the fill lands a
        moment after the click, at the broker's server)."""
        return [r for r in self.rows if when - before <= r["t"] <= when + after]

    def nearest(self, when: float, within: float = 1.0):
        rows = [r for r in self.rows if abs(r["t"] - when) <= within]
        return min(rows, key=lambda r: abs(r["t"] - when)) if rows else None


def gap_result(direction: str, fill, row, window=()) -> dict | None:
    """MT5 − fill on the same side (BUY: Ask, SELL: Bid). window: MT5
    quotes around the click, to show how much MT5 moved meanwhile."""
    if row is None or fill is None:
        return None
    side = "ask" if str(direction).upper() == "BUY" else "bid"
    quote = Decimal(str(row[side]))
    gap = quote - Decimal(str(fill))
    quotes = [Decimal(str(r[side])) for r in window] or [quote]
    return {"side": side, "quote": quote, "gap": gap, "symbol": row.get("symbol", ""),
            "server": row.get("server", ""), "low": min(quotes), "high": max(quotes),
            "samples": len(window)}


def gap_line(result) -> str:
    if result is None:
        return "MT5 比價：成交瞬間沒有讀到 MT5 報價"
    side = "Ask" if result["side"] == "ask" else "Bid"
    gap = result["gap"]
    trend = "MT5 較高" if gap > 0 else "MT5 較低" if gap < 0 else "一樣"
    text = (f"MT5 比價：{result['server']} {result['symbol']} {side} {result['quote']:.2f}，"
            f"差 {'+' if gap > 0 else ''}{gap:.2f}（{trend}）")
    low, high = result.get("low"), result.get("high")
    if low is not None and high is not None and high > low:
        text += f"\n送單前後 1 秒 MT5 {side} 在 {low:.2f}～{high:.2f}"
    return text


def record(path: Path, entry: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
