"""目前持倉 for a one-side position on a platform the read-only MT5 link cannot
read (cTrader), display only.

The position's entry price, direction, lot and SL / TP prices are taken when
the entry is confirmed. The live price comes from any running MT5 terminal
(read-only quote stream, see price_gap.SAMPLER), so the bar moves as fast as
the MT5 one. The SL / TP lines are pushed out by the sheet's own
「場外多／少打點數」 (止盈少打 / 止損多打, e.g. 0.3): when the MT5 price reaches
a line, the platform has surely reached its SL / TP too.

Nothing here sends anything to a platform.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

QUOTE_FRESH_SECONDS = 3.0
RETRY_SECONDS = 2.0   # look for a (re)opened MT5 this often
DEFAULT_EXTRA = 0.3


def display_contract(symbol, item=None, role="") -> float | None:
    """Dollars per 1.0 point per lot for 目前持倉: 100 as before (gold), an
    index its own ($1). GER40 / JPN225: the sheet's converted value of that
    side (item / role); None when not known (no amounts shown)."""
    from .products import index_product, usd_per_point
    # The platform's own (lots converted) or the sheet's value of that side.
    value = usd_per_point(item, role) if item is not None else None
    if value is not None:
        return float(value)
    index = index_product(symbol)
    if index is None:
        return 100
    if index.currency == "USD":
        return float(index.contract)
    return None


def sheet_extras(item) -> tuple[float, float]:
    """(止盈少打, 止損多打) as the sheet applied them: the 場外 TP is the 場內
    SL distance minus 止盈少打; the 場外 SL is the 場內 TP distance plus 止損多打."""
    try:
        tp_less = abs(float(item.internal.sl_points)) - abs(float(item.external.tp_points))
        sl_more = abs(float(item.external.sl_points)) - abs(float(item.internal.tp_points))
    except Exception:
        return DEFAULT_EXTRA, DEFAULT_EXTRA
    ok = lambda v: 0 <= v < 50
    return (round(tp_less, 5) if ok(tp_less) else DEFAULT_EXTRA,
            round(sl_more, 5) if ok(sl_more) else DEFAULT_EXTRA)


def make_target(*, profile, role, platform, ticket, direction, entry, sl_price, tp_price,
                lot, contract, sl_points, tp_points, extras, offset=None) -> dict:
    """offset: an index's 「MT5 − this platform」 price gap measured at the
    fill (two brokers quote an index differently); MT5 prices are moved back
    by it, so the bar and the TP / SL alerts follow this platform's own
    price. Gold: none (the same price everywhere)."""
    tp_extra, sl_extra = extras
    long_ = str(direction).upper() == "BUY"
    size = float(lot) * float(contract)
    sign = 1 if long_ else -1
    return {
        "profile": profile, "role": role, "platform": platform, "ticket": str(ticket),
        "long": long_, "entry": float(entry), "size": size,
        "sl_price": float(sl_price), "tp_price": float(tp_price),
        # Lines pushed AWAY from the entry by the sheet's extras.
        "sl_line": float(sl_price) - sign * sl_extra,
        "tp_line": float(tp_price) + sign * tp_extra,
        "tp_money": abs(float(tp_points)) * size, "sl_money": -abs(float(sl_points)) * size,
        "armed": True, "offset": float(offset) if offset else 0.0,
    }


def _own_price(target: dict, quote) -> float:
    """The MT5 price this position closes at, moved back by the index gap."""
    price = float(quote["bid"] if target["long"] else quote["ask"])
    return price - float(target.get("offset") or 0.0)


def _usable(target: dict, quote) -> bool:
    """A quote of another product (gold for an index after a restart, or two
    one-side positions of different products) is far from the entry: never
    priced or alerted from it."""
    if quote is None:
        return False
    wanted, read = target.get("symbol"), quote.get("symbol")
    if wanted and read and product_key(wanted) != product_key(read):
        return False          # e.g. GER40's price for a NAS100 position
    entry = float(target.get("entry") or 0.0)
    return entry > 0 and abs(_own_price(target, quote) / entry - 1) <= 0.2


def product_key(symbol) -> str:
    """NAS100 / USTEC / NAS100 Cash -> NAS100; XAUUSD / GOLD -> GOLD."""
    from .products import index_product
    text = str(symbol or "").strip()
    if not text:
        return ""
    product = index_product(text) or index_product(text.split()[0])
    return product.code if product is not None else "GOLD"


def target_from_position(*, profile, role, platform, position, contract=100,
                         extras=(DEFAULT_EXTRA, DEFAULT_EXTRA)) -> dict | None:
    """A position that was already open (e.g. before this helper started),
    read from the platform's own Positions list. Needs its SL and TP."""
    if position.sl is None or position.tp is None:
        return None
    entry, sl, tp = float(position.entry_price), float(position.sl), float(position.tp)
    size = float(position.volume) * float(contract)
    return make_target(profile=profile, role=role, platform=platform, ticket=position.ticket,
                       direction=position.direction, entry=entry, sl_price=sl, tp_price=tp,
                       lot=position.volume, contract=contract,
                       sl_points=-abs(entry - sl), tp_points=abs(tp - entry), extras=extras) \
        if size > 0 else None


def target_state(target: dict, quote) -> dict | None:
    """The bar for this one side, in the same shape as live_pnl.single_view."""
    if not _usable(target, quote):
        return {"no_quote": True, "top_role": target["role"]}
    long_ = target["long"]
    price = _own_price(target, quote)                         # the price it would close at
    sign = 1 if long_ else -1
    pnl = (price - target["entry"]) * target["size"] * sign
    lo, hi = target["sl_line"], target["tp_line"]
    span = (hi - lo) if long_ else (lo - hi)
    x = ((price - lo) if long_ else (lo - price)) / span if span else 0.5
    zero = ((target["entry"] - lo) if long_ else (lo - target["entry"])) / span if span else 0.5
    return {
        "x": max(0.0, min(1.0, x)), "zero": max(0.0, min(1.0, zero)),
        "external": {"pnl": round(pnl, 2), "tp": round(target["tp_money"], 2),
                     "sl": round(target["sl_money"], 2)},
        "internal": None, "top_role": target["role"], "estimated": None,
        "price": price, "entry_price": target["entry"],
        "sl_price": target["sl_line"], "tp_price": target["tp_line"],
    }


def hit(target: dict, quote) -> str | None:
    """"tp" / "sl" once the price reaches a line. The same line tells again
    only after the price has come back at least half way to the entry: a
    price bouncing on the line must not alert at every touch. The other
    line always tells."""
    if not _usable(target, quote):
        return None
    long_ = target["long"]
    price = _own_price(target, quote)
    at_tp = price >= target["tp_line"] if long_ else price <= target["tp_line"]
    at_sl = price <= target["sl_line"] if long_ else price >= target["sl_line"]
    last = target.get("last_hit")
    if not (at_tp or at_sl):
        if last in ("tp", "sl"):
            line = target["tp_line"] if last == "tp" else target["sl_line"]
            if abs(price - line) >= abs(line - target["entry"]) / 2:
                target["armed"] = True
        else:
            target["armed"] = True
        return None
    outcome = "tp" if at_tp else "sl"
    if not target.get("armed", True) and outcome == last:
        return None
    if not target.get("armed", True) and last not in ("tp", "sl"):
        return None          # saved before last_hit existed: as before
    target["armed"] = False
    target["last_hit"] = outcome
    return outcome


def awaiting_outcomes(targets: dict) -> dict:
    """方案 -> "tp"/"sl" told before (a restart) and not yet answered."""
    return {name: t["awaiting"] for name, t in targets.items()
            if isinstance(t, dict) and t.get("awaiting") in ("tp", "sl")}


class SingleLive:
    """One-side positions by 方案, kept on disk so a restart keeps them."""

    def __init__(self, store_path: Path | None = None, sampler_factory=None):
        self.store_path = store_path
        self.targets: dict[str, dict] = self._load()
        self._sampler_factory = sampler_factory
        self._sampler = None
        # Saved with each target (2026-12-10): a restart must not price an
        # index position from gold.
        self._symbol = next((str(t.get("symbol")) for t in reversed(list(self.targets.values()))
                             if t.get("symbol")), "")
        # The MT5 of the 方案's other side, saved with its target ("" = any).
        self._terminal = next((str(t.get("mt5_terminal")) for t in reversed(list(self.targets.values()))
                               if t.get("mt5_terminal")), "")

    def _load(self) -> dict:
        try:
            with open(self.store_path, encoding="utf-8") as handle:
                data = json.load(handle)
            return {k: v for k, v in data.items() if isinstance(v, dict)}
        except Exception:
            return {}

    def _save(self) -> None:
        if not self.store_path:
            return
        try:
            Path(self.store_path).parent.mkdir(parents=True, exist_ok=True)
            with open(self.store_path, "w", encoding="utf-8") as handle:
                json.dump(self.targets, handle, ensure_ascii=False)
        except OSError:
            pass

    def add(self, target: dict, symbol: str) -> None:
        if symbol:
            target.setdefault("symbol", str(symbol))
        self.targets[target["profile"]] = target
        if symbol and product_key(symbol) != product_key(self._symbol):
            self.stop()               # the next quote() reads this product
        self._symbol = symbol or self._symbol
        terminal = str(target.get("mt5_terminal") or "")
        if terminal and terminal != self._terminal:
            self._terminal = terminal
            self.stop()               # the next quote() opens that MT5
        self._save()

    def remove(self, profile: str) -> None:
        if self.targets.pop(profile, None) is not None:
            self._save()
        if not self.targets:
            self.stop()

    def rename(self, old: str, new: str) -> None:
        if old in self.targets:
            self.targets[new] = dict(self.targets.pop(old), profile=new)
            self._save()

    # -- live quote ------------------------------------------------------------
    def follow(self, symbol, terminal: str = "") -> None:
        """Quote this product (and this MT5) from now on: the position shown
        decides when one-side positions of different products are open."""
        changed = False
        if symbol and product_key(symbol) != product_key(self._symbol):
            self._symbol, changed = str(symbol), True
        if terminal and terminal != self._terminal:
            self._terminal, changed = terminal, True
        if changed:
            self.stop()

    def save(self) -> None:
        self._save()

    def quote(self):
        """Latest MT5 quote of the product followed, or None (no MT5 running
        / not fresh). The stream starts by itself and restarts when MT5 is
        opened later."""
        if not self.targets:
            return None
        sampler = self._sampler
        alive = sampler is not None and getattr(sampler, "_process", None) is not None \
            and sampler._process.poll() is None
        since = time.monotonic() - getattr(self, "_started", -1e9)
        if not alive:
            if sampler is None or since > RETRY_SECONDS:
                self._start_sampler()
            return None
        rows = sampler.rows
        if rows and time.time() - rows[-1]["t"] <= QUOTE_FRESH_SECONDS:
            return rows[-1]
        # Running but silent: MT5 was closed (or is still starting) - the old
        # link never recovers by itself, so start a fresh one.
        if since > RETRY_SECONDS + QUOTE_FRESH_SECONDS:
            self._start_sampler()
        return None

    def _start_sampler(self) -> None:
        self.stop()
        factory = self._sampler_factory
        if factory is None:
            from .price_gap import PriceGapSampler as factory
        self._started = time.monotonic()
        self._sampler = factory(self._symbol or "XAUUSD", seconds=6 * 3600, keep=300,
                                terminal=self._terminal)

    def stop(self) -> None:
        if self._sampler is not None:
            try:
                self._sampler.stop()
            except Exception:
                pass
        self._sampler = None
