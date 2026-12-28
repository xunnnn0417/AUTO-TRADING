"""Built-in product table: gold (unchanged) plus US / world indices.

Only an exact index name in the sheet's product cell (主要計算區 D2) moves
LAB onto an index. Anything else there - 黃金, blank, a note, a typo - keeps
every gold path exactly as before; this module then changes nothing.

Index specs are looked up in advance, never typed by the user:
- GooeyTrade cTrader (Lark): NAS100 "US Nasdaq 100", US30 "US Dow Jones 30",
  1 pip = 1.0 point, price with 1 decimal, $1 per point per lot. SPX500 there
  is $10 per point per lot (seen 2026-12-10; the sheet said $1). LAB does not
  trust any table for this: every platform's money per point per lot is
  checked on the platform itself and the lots converted (with_platform_contracts).
- Other cTrader brokers name and size the same index differently (IC Markets:
  USTEC "USA NASDAQ 100 Index", 1 pip = 0.1). Their full name is confirmed
  the first time it is seen (keywords below) and remembered per 方案; the
  pip and the money per point are read back from the order panel itself.
- GER40 (EUR) and JPN225 (JPY) are not quoted in dollars. They are filled
  only when the sheet gives each side's money per point already converted
  to dollars (運算區 B43 場內 Lark cTrader, B51 場外 Bybit MT5); a sheet
  without them (not synced yet) still stops them, as before.
"""
from __future__ import annotations

import json
import re

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .models import without_commas

PRODUCT_CELL = "D2"
PRODUCT_LABEL_CELL = "D1"
# 運算區「目前商品」固定格（試算表 2026-12-07 加）：
#   B43 每手每點$、B46 點數倍數（指數點 ÷ 黃金點）、B50 實際場內止損點數
#   （手數取到 0.1 之後真正的止損距離）。舊表沒有這些格 → 跟以前一樣。
#   B51 場外每手每點$（Bybit MT5）。B43／B51 已換成美元（GER40、JPN225 用）。
INDEX_CALC_TAB = "運算區"
INDEX_CALC_CELLS = ("B42", "B43", "B44", "B45", "B46", "B47", "B48", "B49", "B50",
                    "A43", "A51", "B51")
_INTERNAL_MONEY_LABEL = "目前每手每點$"
_EXTERNAL_MONEY_LABEL = "目前場外每手每點$"
# A dollar value of 1 EUR / 1 JPY outside these is not a rate: wrong row.
_RATE_RANGE = {"EUR": (Decimal("0.7"), Decimal("1.7")),
               "JPY": (Decimal("0.003"), Decimal("0.015"))}


@dataclass(frozen=True)
class IndexProduct:
    code: str                  # LAB / GooeyTrade cTrader symbol
    label: str                 # shown in messages
    ctrader_description: str   # GooeyTrade full name, checked before Send
    pip: Decimal               # GooeyTrade cTrader: price move of 1 pip
    price_digits: int          # decimals used for prices and distances
    contract: Decimal          # money per 1.0 point per lot (quote currency)
    aliases: tuple[str, ...]   # the usual codes (MT5 brokers differ)
    sheet_names: tuple[str, ...]
    # Words that identify this index in any broker's full name (lower case).
    keywords: tuple[str, ...] = ()
    currency: str = "USD"      # quote currency
    # 場外 Bybit MT5 money per point per lot when it differs (JPN225: ¥1).
    external_contract: Decimal | None = None
    # Other cTrader brokers' 場內 money per point per lot (IC Markets test
    # platform JP225: ¥1, whole lots). The sheet's B43 says which one this
    # 方案 trades; the order panel's $ row still has to match it.
    other_contracts: tuple[Decimal, ...] = ()
    # Other brokers' codes for the same index, tried after the usual ones.
    # Never a word that is also a share or another index (NDX, DAX, DOW).
    more: tuple[str, ...] = ()
    # Its full name besides `keywords`: the words, then the number.
    words: str = ""
    number: str = ""

    @property
    def codes(self) -> tuple[str, ...]:
        return self.aliases + self.more


INDEX_PRODUCTS: dict[str, IndexProduct] = {
    "NAS100": IndexProduct(
        "NAS100", "那斯達克 100", "US Nasdaq 100", Decimal("1"), 1,
        Decimal("1"), ("NAS100", "USTEC", "US100"),
        ("NAS100", "那斯達克", "那斯達克100", "納斯達克", "納斯達克100"),
        ("nasdaq", "us tech 100", "ustec", "nas100", "us100"),
        more=("NDX100", "USTECH100", "NSDQ100", "USNDAQ100", "USTECH", "USA100", "NASDAQ100"),
        words="nasdaq|nas|ndx|nsdq|ndaq|ustech|us tech|tech|ustec|usa?", number="100",
    ),
    "US30": IndexProduct(
        "US30", "道瓊 30", "US Dow Jones 30", Decimal("1"), 1,
        Decimal("1"), ("US30", "DJ30", "WS30"),
        ("US30", "道瓊", "道瓊30", "道瓊工業"),
        ("dow jones", "wall street 30", "us30", "dj30", "ws30"),
        more=("DJI30", "USA30", "DOW30"),
        words="dow jones|dow|dji?|wall st(?:reet)?|ws|usa?", number="30",
    ),
    # Full GooeyTrade names of the indices below are not known yet: they are
    # confirmed by keywords the first time an order panel shows them.
    "SPX500": IndexProduct(
        "SPX500", "標普 500", "", Decimal("1"), 1,
        Decimal("1"), ("SPX500", "US500", "SP500", "USSPX500"),
        ("SPX500", "US500", "標普", "標普500"),
        ("s&p 500", "s&p500", "spx", "us 500", "us500", "sp500"),
        more=("USA500",),
        words="s ?& ?p|spx|sp|usa?", number="500",
    ),
    # Lark (GooeyTrade) GER40 €1, JPN225 ¥100 per point per lot; Bybit MT5
    # GER40 €1 (0.1 lots, max 1,500), Nikkei225 ¥1 (whole lots, max 20,000).
    "GER40": IndexProduct(
        "GER40", "德指 40", "German DAX 40", Decimal("1"), 1,
        Decimal("1"), ("GER40", "DE40", "DAX40", "GER30", "DE30"),
        ("GER40", "DE40", "德指", "德國40", "DAX"),
        ("dax", "germany 40", "germany 30", "ger40", "de40", "ger30"),
        "EUR", more=("DEU40", "GERMANY40"),
        words="german dax|dax|germany|german|ger|deu?", number="40|30",
    ),
    "JPN225": IndexProduct(
        "JPN225", "日經 225", "Japan Nikkei 225", Decimal("1"), 1,
        Decimal("100"), ("JPN225", "JP225", "NIKKEI225", "NI225"),
        ("JPN225", "JP225", "日經", "日經225"),
        ("nikkei", "japan 225", "jpn225", "jp225"),
        "JPY", Decimal("1"), (Decimal("1"),), more=("NK225", "JAPAN225"),
        words="japan nikkei|nikkei|nk|ni|japan|jpn?", number="225",
    ),
}

# A different (smaller) contract under a similar name is never auto-confirmed,
# nor is a future, a fund, a bond or the company 「Nasdaq Inc」.
_NAME_EXCLUDE = ("mini", "micro")
_NAME_OTHER = re.compile(
    r"\b(?:futures?|fut|inc|corp|plc|ltd|etf|shares?|stocks?(?! (?:market )?(?:index|average))|trust|funds?|bonds?|treasury|years?|yrs?"
    r"|yields?|notes?|volatility|vix|equal|inverse|leveraged|ultra\w*|[2-5]x"
    r"|sectors?|composite|dividends?|energy|banks?|esg|biotech\w*|transport\w*|utilit\w*|next"
    r"|bear|bull|short|long|calls?|puts?|options?|weekend|gold|silver|oil|oz"
    r"|jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b"
    r"|\d ?(?:y|yr|yrs|oz|x)\b"                                        # US 30Y
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[ '-]?\d")
# What brokers write around an index's name without meaning another product.
_NAME_AROUND = re.compile(r"\b(?:index|indices|cash|cfds?|spot|the|usd|eur|jpy)\b|[()/,|]|(?<= )-(?= )")
# An index called by its name alone.
_NAME_ALONE = {
    "NAS100": r"nasdaq|ustec", "US30": r"dow jones(?: (?:ia|industrial)(?: average)?)?",
    "SPX500": r"spx", "GER40": r"(?:german |xetra )?dax(?: performance)?", "JPN225": r"(?:japan )?nikkei"}
_CURRENCY_TEXT = {"EUR": "歐元", "JPY": "日圓"}

_SUFFIXES = (".", "+", "-", "_")
_DISTANCE_FIELDS = (
    "internal_sl_points", "internal_tp_points",
    "external_sl_points", "external_tp_points",
)


def _plain(text) -> str:
    return "".join(str(text or "").split()).upper()


def index_from_sheet(text) -> IndexProduct | None:
    """The index named EXACTLY in the product cell, else None (gold path)."""
    name = _plain(text)
    if not name:
        return None
    for product in INDEX_PRODUCTS.values():
        if name in {_plain(alias) for alias in product.sheet_names}:
            return product
    return None


_CURRENCY = "(?:USD|EUR|GBP|JPY|CHF|AUD|NZD|CAD|CNH|HKD|SGD|TWD|MXN|ZAR|SEK|NOK|TRY)"
_OTHER_PRODUCT = re.compile(
    r"(?:XAG|SILVER|白銀|BTC|XBT|比特幣|ETH|以太幣|USOIL|UKOIL|WTI|BRENT|XTI|XBR|原油|NATGAS|XNG|天然氣|XPT|XPD|白金|鈀金).*"
    rf"|{_CURRENCY}/?{_CURRENCY}(?:[.+#!_-]?[A-Z]{{0,4}})?")


# What may stand beside gold's name in the product cell; any other word is another product.
_WHERE_TRADED = {"BYBIT", "OANDA", "TVC", "FOREXCOM", "ICMARKETS", "CTRADER", "MT5", "CFD", "CUR", "SPOT", "CASH", "現貨"}


def other_product_named(text, label="") -> bool:
    """The product cell names something LAB does not trade (US100, Bitcoin,
    歐元, NVDA). It was taken for gold without a word. Under the sheet's own
    label (標的／商品) every name that is not gold or an index is one; in a
    sheet without that label only the names known to be another product are,
    so a note standing there stays gold, as always. Blank is gold."""
    name = _plain(text)
    if not name or index_from_sheet(text) is not None:
        return False
    if index_product(name) is not None or _OTHER_PRODUCT.fullmatch(name):
        return True
    if not re.search(r"標的|商品|标的|品種", str(label or "")):
        return False
    # 「Gold (XAUUSD)」, 「OANDA:XAUUSD」 too, but not 「Gold / Silver」.
    parts = [part for part in re.split(r"[\s()（）\[\]:：,，]+", str(text).upper()) if part]
    return not (re.search(r"黃金|黄金", name) or gold_position(name) or gold_name(text)
                or all(gold_position(part) for part in parts)
                or any(gold_position(part) for part in parts)
                and all(gold_position(part) or part in _WHERE_TRADED for part in parts))


def index_product(symbol) -> IndexProduct | None:
    """The index a platform / LAB symbol stands for (broker suffixes such as
    NAS100.r or US30+ included), else None. Gold never matches."""
    name = str(symbol or "").strip().upper()
    if not name:
        return None
    for product in INDEX_PRODUCTS.values():
        for alias in product.codes:
            if name == alias or any(name.startswith(alias + s) for s in _SUFFIXES):
                return product
    # #US30, .US30Cash: a broker's mark in front (the position shows it too).
    return index_product(name[1:]) if name[0] in "#." and name[1:2].isalnum() else None


# What brokers add to an index's code for the same contract. US100_Z, US30-M:
# there a letter is a future's month.
_INDEX_ENDING = r"(?:[.+#!_-]?(?:I|R|S|B|P|E|A|PRO|ECN|RAW|STD|VIP|SPOT|CASH))?"

# What brokers add to gold's code: XAUUSD+, XAUUSD.r, XAUUSDm, GOLD#. Not c
# (cent accounts), not months or "fut" (futures).
# Not T either: XAUUSDT is gold against Tether.
_GOLD_LETTERS = r"(?:M|I|R|S|X|Z|B|P|E|A|PRO|ECN|RAW|STD|VIP|SPOT|CASH)"
_GOLD_CODE = re.compile(
    r"XAUUSD[.+-].*"        # as always; other endings only the known ones
    rf"|(?:XAU/?USD|GOLD)(?:[.+#!_-]?{_GOLD_LETTERS})?[.+#!_-]?")
_GOLD_NAME = re.compile(
    r"(?:spot )?(?:gold|xau)(?: spot)?(?: ?(?:vs\.?|/|-)? ?(?:the )?(?:us ?dollars?|u\.s\. dollar|usd))?(?: spot)?")


def gold_code(text) -> bool:
    """A platform's code for gold in dollars, broker suffixes included.
    XAUEUR, XAUUSD/EUR, GOLDSILVER, GOLD_Z6 are not. The money per point is still
    checked on the platform before anything is typed."""
    return bool(_GOLD_CODE.fullmatch(str(text or "").strip().upper()))


def ordinary_code(text, symbol) -> bool:
    """A code LAB may choose BY ITSELF out of a platform's list for this
    product: its own code, at most with an ending known to be the same
    contract (US100.cash, XAUUSD+). A future (US100_Z26, XAUUSD-DEC26), a mini
    or a cent contract (XAUUSD.c) is only ever the user's own choice."""
    index = index_product(symbol)
    names = (("XAUUSD", "XAU/USD", "GOLD") if gold_code(symbol)
             else ("XAGUSD",) if symbol in ("SILVER", "XAGUSD")
             else index.codes if index is not None else (str(symbol).upper(),))
    ending = rf"(?:[.+#!_-]?{_GOLD_LETTERS})?" if index is None else _INDEX_ENDING
    return bool(re.fullmatch(
        rf"[.#]?(?:{'|'.join(map(re.escape, names))}){ending}[.+#!_-]?",
        str(text or "").strip().upper()))


# cTrader shows only a product's full name before an order (that is checked)
# and only its code after it, and brokers write codes in more ways than any
# list holds (US 30, NAS100ft, GDAXI). So the code is learned from the position
# LAB's own order opened under a checked name; every later read knows it.
_HELD_CODES: dict[str, str] = {}


def position_symbol(text) -> str:
    """The code of a position cTrader shows, as LAB knows it."""
    code = str(text or "").strip()
    return _HELD_CODES.get(code.upper(), code)


def remember_position_code(text, symbol) -> bool:
    """Learn it. Never for a code that says what it is by itself (gold,
    an index, a currency pair, bitcoin): then it is that."""
    code, name = str(text or "").strip().upper(), _plain(text)
    code_of = lambda item: item.code if item is not None else ""
    product = code_of(index_product(symbol)) or ("XAUUSD" if gold_code(symbol) else "")
    says = code_of(index_product(name)) or ("XAUUSD" if gold_position(name) else "")    # US 30: US30
    if not name or not product or says not in ("", product) or _OTHER_PRODUCT.fullmatch(name):
        return False
    _HELD_CODES[code] = product
    return True


def load_position_codes(config) -> None:
    """Those learned earlier, kept with the 方案."""
    learned = config.get("ui", {}).get("ctrader_learned", {}) if isinstance(config, dict) else {}
    for key, entry in learned.items() if isinstance(learned, dict) else ():
        try:
            if entry.get("held"):
                remember_position_code(entry["held"], json.loads(key)[4])
        except Exception:            # a damaged setting never keeps LAB from starting
            continue


_GOLD_HELD = re.compile(
    r"(?:SPOT[^A-Z0-9]?)?(?:XAU|GOLD)(?:[^A-Z0-9]?(?:USD|SPOT))*"
    rf"(?:[.+#!_-]?{_GOLD_LETTERS})?[.+#!_-]?")


def gold_position(text) -> bool:
    """The code of a position a platform shows, also written the ways no
    order is accepted by (GOLDUSD, XAU, SPOTGOLD). cTrader shows only the
    full name before an order and only this code after it: a gold order it
    took must not be called another product once it is in. Only endings that
    are known: XAU/SEK, GOLD.NYSE (a share), GOLD_Z6 (a future) are not."""
    return gold_code(text) or bool(_GOLD_HELD.fullmatch(str(text or "").strip().upper()))


def gold_name(text) -> bool:
    """A cTrader broker's full name that says gold in dollars and nothing
    else: 「Gold vs US Dollar」, 「Gold Spot」, 「XAU/USD」. Not 「Gold」 alone:
    a future or a share may be called that, and the code is only seen after
    the order."""
    name = " ".join(str(text or "").casefold().split())
    return name not in ("gold", "xau") and bool(_GOLD_NAME.fullmatch(name))


def index_name_matches(product: IndexProduct, text) -> bool:
    """A broker's full instrument name plainly names THIS index (and no
    other index in the table). Used once per 方案 to confirm an unknown name."""
    name = " ".join(str(text or "").casefold().split())
    if not name or any(word in name for word in _NAME_EXCLUDE) or _NAME_OTHER.search(name):
        return False
    bare = " ".join(_NAME_AROUND.sub(" ", name).split())
    numbers = set(re.findall(r"\d+", name)) - {"1"}

    def names(item: IndexProduct) -> bool:
        its = set(item.number.split("|"))
        if numbers - its:
            return False                    # MDAX 50, US 1000
        if not numbers:                     # 「Nasdaq」, not 「Amazon.com (NASDAQ)」
            alone = " ".join(re.sub(r"\bstock (?:market )?(?:index|average)?", " ", bare).split())
            return bool(re.fullmatch(rf"(?:us |usa )?(?:{_NAME_ALONE[item.code]})", alone))
        return bool(re.fullmatch(rf"(?:usa? )?(?:{item.words})(?: (?:{item.words}))?[ -]?(?:{item.number})", bare)
                    or any(re.search(r"(?<![a-z])" + re.escape(word), name) for word in item.keywords))

    return names(product) and not any(
        names(other) for other in INDEX_PRODUCTS.values()
        if other.code != product.code
    )


def pickable_index_code(text, index: IndexProduct) -> int:
    """May LAB choose this code, read in cTrader's own list, for this index?
    3 the usual contract (US100.cash), 2 its code with another ending
    (US100.x), 1 not known (NDX: the full name decides), 0 no: another
    product, a mini or a future (US100_Z26, US30-M)."""
    code = _plain(text)
    if not code or re.search(r"MINI|MICRO|FUT|[_-](?:[A-Z]\d{1,2}|[A-Z]{3}\d{2,4})$", code):
        return 0
    if ordinary_code(code, index.code):
        return 3
    ending = next((code.lstrip("#.")[len(alias):] for alias in sorted(index.codes, key=len, reverse=True)
                   if code.lstrip("#.").startswith(alias)), None)
    if ending is not None:
        return 0 if re.search(r"\d|^[_-][A-Z]$", ending) else 2
    return 0 if index_product(code) or gold_position(code) or _OTHER_PRODUCT.fullmatch(code) else 1


def is_foreign_index(symbol) -> bool:
    """An index not quoted in dollars (GER40, JPN225)."""
    product = index_product(symbol)
    return product is not None and product.currency != "USD"


def usd_per_point(item, role) -> Decimal | None:
    """Dollars per 1.0 point per lot of one side's lots: the platform's own
    (checked on it, when it differs from the sheet and LAB changed the lots),
    else the sheet's (運算區 B43 / B51 of an index). None otherwise - callers
    keep their own (gold 100, the index table)."""
    if role not in ("internal", "external"):
        return None
    for field in (f"{role}_platform_usd", f"{role}_usd_per_point"):
        value = getattr(item, field, None)
        if isinstance(value, Decimal) and value > 0:
            return value
    return None


def sheet_usd_per_point(item, role) -> Decimal | None:
    """The sheet's own dollars per point per lot of one side (B43 / B51)."""
    if role not in ("internal", "external"):
        return None
    value = getattr(item, f"{role}_usd_per_point", None)
    return value if isinstance(value, Decimal) and value > 0 else None


# ---- A platform whose contract differs from the sheet's (2026-12-10: Lark
# cTrader SPX500 is $10 per point per lot, the sheet assumed $1 -> 10x the
# planned loss). LAB checks every platform's money per point per lot itself
# (cTrader: the order panel's SL money row; MT5: the symbol spec, read only),
# remembers it per 方案 / platform / side / symbol / account, and fills the
# lots that give the sheet's own money. Anything it cannot check the first
# time, or cannot convert cleanly, stops before anything is sent.
CONTRACT_TOLERANCE = Decimal("0.05")    # same as the money check
LOT_TOLERANCE = Decimal("0.025")        # converted lots vs. the exact amount
# A different contract is accepted only as a power of ten of the sheet's
# (1 vs 10, ¥1 vs ¥100, 1 oz vs 100 oz); anything else stops.
_CLEAN_RATIOS = tuple(Decimal(10) ** k for k in (-3, -2, -1, 1, 2, 3))
_LOT_STEPS = (Decimal(1), Decimal("0.1"), Decimal("0.01"))


def sheet_contract(item, role) -> Decimal | None:
    """Money per point per lot the SHEET's lots of this side were made for."""
    from .random_targets import contract_size
    return sheet_usd_per_point(item, role) or contract_size(getattr(item, "symbol", ""))


def same_contract(a, b) -> bool:
    try:
        a, b = Decimal(str(a)), Decimal(str(b))
    except (InvalidOperation, ValueError):
        return False
    return b > 0 and abs(a - b) <= b * CONTRACT_TOLERANCE


def clean_contract(measured, sheet) -> Decimal | None:
    """The platform's contract when it is the sheet's times a power of ten
    (measured within 3%), else None."""
    try:
        measured, sheet = Decimal(str(measured)), Decimal(str(sheet))
    except (InvalidOperation, ValueError):
        return None
    if measured <= 0 or sheet <= 0:
        return None
    ratio = measured / sheet
    for clean in _CLEAN_RATIOS:
        if abs(ratio / clean - 1) <= Decimal("0.03"):
            return sheet * clean
    return None


def platform_contract(measured, sheet) -> Decimal | None:
    """The platform's money per point per lot to use: a clean power of ten
    of the sheet's when it is one (a reading that is a hair off), else the
    measured value itself (2026-12-10: adapt to any platform, do not stop) -
    callers only pass values the platform itself confirmed (cTrader $ row
    checked against the % row, MT5's own spec)."""
    real = clean_contract(measured, sheet)
    if real is not None:
        return real
    try:
        measured = Decimal(str(measured))
    except (InvalidOperation, ValueError):
        return None
    if not measured.is_finite() or measured <= 0:
        return None
    return Decimal(f"{measured:.6g}")


def foreign_money_reading(symbol, measured, sheet) -> str:
    """A non-dollar index whose 「$ per point」 reading is really its own
    currency's number (¥100 / €1 shown as dollars): the currency's name, so
    it is never adapted to. "" otherwise."""
    product = index_product(symbol)
    if product is None or product.currency == "USD" or clean_contract(measured, sheet):
        return ""
    local = {product.contract, *product.other_contracts}
    if product.external_contract:
        local.add(product.external_contract)
    if any(clean_contract(measured, amount) is not None for amount in local):
        return {"JPY": "日圓", "EUR": "歐元"}.get(product.currency, product.currency)
    return ""


LOT_LAST_RESORT = Decimal("0.10")     # 0.01 lots, at most 10% off the amount


def lot_for_contract(lot, sheet, real) -> Decimal | None:
    """Lots on a platform of `real` money per point that give the sheet's
    money of `lot` x `sheet`: the coarsest of 1 / 0.1 / 0.01 lots within
    2.5% (fits any platform step down to it); a small amount that no step
    gets within 2.5%: the nearest 0.01 lots when within 10%. None: no such
    amount (it would be 0 lots or far off)."""
    try:
        exact = Decimal(str(lot)) * Decimal(str(sheet)) / Decimal(str(real))
    except (InvalidOperation, ValueError, ZeroDivisionError):
        return None
    if not exact.is_finite() or exact <= 0:
        return None
    for step in _LOT_STEPS:
        rounded = (exact / step).quantize(Decimal(1), ROUND_HALF_UP) * step
        if rounded > 0 and abs(rounded - exact) <= exact * LOT_TOLERANCE:
            return rounded.quantize(step)
    step = _LOT_STEPS[-1]
    rounded = (exact / step).quantize(Decimal(1), ROUND_HALF_UP) * step
    if rounded > 0 and abs(rounded - exact) <= exact * LOT_LAST_RESORT:
        return rounded.quantize(step)
    return None


def learned_contract(raw, account) -> Decimal | None:
    """A remembered platform contract ("10@1234567") when it was checked
    on this same bound account (another account: not trusted)."""
    value, _, tag = str(raw or "").partition("@")
    if not value or tag.strip() != str(account or "").strip():
        return None
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() and number > 0 else None


def contract_record(value, account) -> str:
    text = format(Decimal(str(value)).normalize(), "f")
    return f"{text}@{str(account or '').strip()}"


def with_platform_contracts(item, contracts: dict):
    """The instruction with each side's lots made for its platform's own
    contract (role -> checked money per point per lot), when that differs
    from the sheet's. The money at SL / TP stays the sheet's; the sheet's
    lots are kept in {role}_sheet_lot. Unchanged when nothing differs or
    the lots cannot be converted cleanly (the fill then stops with why)."""
    from dataclasses import replace
    changes = {}
    for role in ("internal", "external"):
        real = contracts.get(role)
        if not isinstance(real, Decimal) or real <= 0:
            continue
        if getattr(item, f"{role}_sheet_lot", None) is not None:
            continue                       # already converted
        sheet = sheet_contract(item, role)
        if sheet is None or same_contract(real, sheet):
            continue
        side = getattr(item, role)
        lot = lot_for_contract(side.lot, sheet, real)
        if lot is None:
            continue
        changes[role] = replace(side, lot=lot)
        changes[f"{role}_platform_usd"] = real
        changes[f"{role}_sheet_lot"] = side.lot
    return replace(item, **changes) if changes else item


# Two brokers quote the same index differently (2026-12-10: Lark NAS100
# 26590.8 vs Bybit 26601.75 at the same second; Bybit vs IC about 40). Gold
# quotes are the same everywhere, so it is never moved. Beyond this share of
# the price the two numbers are not the same moment / product: not used.
INDEX_OFFSET_LIMIT = Decimal("0.005")
INDEX_OFFSET_REUSE_SECONDS = 3600        # a measured offset stays usable 1 h


def index_offset(instruction, internal_fill, external_fill, external_spread=None):
    """Index only: the 場外 broker's price minus the 場內 broker's, on the
    quote side the 場內 fill was made on (SELL: Bid, BUY: Ask), from the two
    fills of the same entry. The 場外 fill is on the other side (a 場外 BUY
    fills at Ask), so its own spread is taken off. None for gold / anything
    not an index, a missing fill, or a difference too big to be a quote gap."""
    if index_product(getattr(instruction, "symbol", "")) is None:
        return None
    try:
        internal = Decimal(str(internal_fill))
        external = Decimal(str(external_fill))
        spread = Decimal(str(external_spread)) if external_spread is not None else Decimal(0)
    except Exception:
        return None
    if internal <= 0 or external <= 0:
        return None
    if spread < 0 or spread > internal * Decimal("0.002"):
        spread = Decimal(0)
    external_buy = str(getattr(instruction, "external_direction", "")).upper() == "BUY"
    same_side = external - spread if external_buy else external + spread
    offset = same_side - internal
    if abs(offset) > internal * INDEX_OFFSET_LIMIT:
        return None
    return offset


def index_quote_offset(symbol, gap, fill) -> Decimal | None:
    """Index only: a measured 「MT5 − fill」 gap (price_gap.gap_result, same
    quote side) as the offset to take off MT5 prices; None for gold or a gap
    too big to be two quotes of the same moment."""
    if index_product(symbol) is None or gap is None or fill is None:
        return None
    try:
        gap, fill = Decimal(str(gap)), Decimal(str(fill))
    except Exception:
        return None
    if fill <= 0 or abs(gap) > fill * INDEX_OFFSET_LIMIT:
        return None
    return gap


def index_currency_block(item) -> str:
    """Why this index may not be FILLED ("" when it may). `item`: the
    instruction (or a bare symbol). A non-dollar index needs the sheet's
    dollar value per point of BOTH sides, else lots / money would be off."""
    product = index_product(getattr(item, "symbol", item))
    if product is None or product.currency == "USD":
        return ""
    if sheet_usd_per_point(item, "internal") and sheet_usd_per_point(item, "external"):
        return ""
    currency = _CURRENCY_TEXT.get(product.currency, product.currency)
    return (
        f"{product.label} 是{currency}報價，這份試算表還沒有換成美元的每點金額"
        "（運算區 B43 場內、B51 場外），手數和金額會不準；先不填也不進場。"
        "請先把正本的商品設定表同步到這份表。"
    )


def _calc_number(calc, cell) -> Decimal | None:
    raw = without_commas((calc or {}).get(cell, "") or "").strip()
    try:
        number = Decimal(raw)
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def _sheet_usd_per_point(product: IndexProduct, calc) -> tuple[Decimal, Decimal] | None:
    """(場內, 場外) dollars per point per lot from 運算區 B43 / B51, only when
    both rows are the ones meant (labels A43 / A51) and both imply the same
    believable exchange rate for this index's currency."""
    calc = calc or {}
    if not (str(calc.get("A43", "")).strip().startswith(_INTERNAL_MONEY_LABEL)
            and str(calc.get("A51", "")).strip().startswith(_EXTERNAL_MONEY_LABEL)):
        return None
    inside, outside = _calc_number(calc, "B43"), _calc_number(calc, "B51")
    if inside is None or outside is None or inside <= 0 or outside <= 0:
        return None
    rate_out = outside / (product.external_contract or product.contract)
    low, high = _RATE_RANGE.get(product.currency, (Decimal(0), Decimal(0)))
    if not low <= rate_out <= high:
        return None
    for contract in (product.contract, *product.other_contracts):
        rate_in = inside / contract
        if low <= rate_in <= high and abs(rate_in - rate_out) <= rate_in * Decimal("0.01"):
            return inside, outside
    return None


def apply_sheet_product(mapped: dict, product_text, calc: dict | None = None, *, label="") -> dict:
    """Sheet values for an index product; the SAME dict object otherwise.

    Index: its own symbol, cTrader pip and price decimals; distances are
    rounded to the index price step like gold's 2-decimal display does for
    gold. `calc`: 運算區 B42:B50 of the same workbook.
    - With the 點數倍數 (B46): the 原 (E4) stop is kept - the sheet now gives
      「黃金原值 × 倍數」 there - and the multiplier scales LAB's gold-point
      rules (−2.5 / ±0.15 / 減 1).
    - With 實際場內止損點數 (B50): the internal stop sent is B50 (lots are
      rounded to 0.1, so the real stop differs a little from E6).
    - Without them (old sheet): E4 is ignored, the stop is E6, as before.
    """
    product = index_from_sheet(product_text)
    if product is None:
        if other_product_named(product_text, label):
            from .models import ValidationError
            raise ValidationError(
                f"試算表的商品（主要計算區 {PRODUCT_CELL}）寫的是「{str(product_text).strip()[:20]}」，LAB 不認得這個名字。"
                "請改成 黃金 或 " + "、".join(code for code in INDEX_PRODUCTS if code not in PAUSED_INDICES)
                + "，再按「重新讀取」。")
        return mapped
    original_e4 = mapped.get("original_sl_points", "")
    result = dict(mapped)
    result["symbol"] = product.code
    result["point_size"] = format(product.pip, "f")
    result["price_digits"] = str(product.price_digits)
    result["original_sl_points"] = ""
    step = Decimal(1).scaleb(-product.price_digits)
    for field in _DISTANCE_FIELDS:
        raw = without_commas(result.get(field, "")).strip()
        try:
            number = Decimal(raw)
        except (InvalidOperation, ValueError):
            continue
        if number.is_finite():
            result[field] = format(number.quantize(step, ROUND_HALF_UP), "f")
    multiplier = _calc_number(calc, "B46")
    if multiplier is not None and multiplier > 0:
        result["point_multiplier"] = format(multiplier, "f")
        result["original_sl_points"] = original_e4
    actual = _calc_number(calc, "B50")
    if actual is not None and actual != 0:
        expected = _calc_number({"x": mapped.get("internal_sl_points")}, "x")
        if expected is not None and expected != 0 and (expected < 0) != (actual < 0):
            from .models import ValidationError
            raise ValidationError(
                "運算區 B50（實際場內止損點數）跟 E6 正負不同，請先確認試算表。"
            )
        result["internal_sl_points"] = format(actual.quantize(step, ROUND_HALF_UP), "f")
    money = (_sheet_usd_per_point(product, calc) if product.currency != "USD"
             else _sheet_dollar_rows(calc))
    if money is not None:
        result["internal_usd_per_point"] = format(money[0], "f")
        result["external_usd_per_point"] = format(money[1], "f")
    return result


def _sheet_dollar_rows(calc) -> tuple[Decimal, Decimal] | None:
    """A dollar index: the money per point per lot the sheet's lots were
    made with (B43 場內, B51 場外), so LAB checks the platform against the
    sheet's own number (not only its built-in table). Old sheet: None."""
    calc = calc or {}
    if not (str(calc.get("A43", "")).strip().startswith(_INTERNAL_MONEY_LABEL)
            and str(calc.get("A51", "")).strip().startswith(_EXTERNAL_MONEY_LABEL)):
        return None
    inside, outside = _calc_number(calc, "B43"), _calc_number(calc, "B51")
    if inside is None or outside is None or inside <= 0 or outside <= 0:
        return None
    return inside, outside


# Paused by the user (2026-12-10): Bybit / IC Nikkei quotes moved apart up to
# 176 points within 4 hours (10% of a normal move; gold 2%) and it was never
# tested. Not offered in the 商品 list and not sent; everything else kept.
PAUSED_INDICES = frozenset({"JPN225"})


def index_paused(symbol) -> bool:
    product = index_product(symbol) or index_from_sheet(symbol)
    return product is not None and product.code in PAUSED_INDICES


def index_entry_block(item, profile_name) -> str:
    """Why an index may not be SENT under this 方案 ("" when allowed).
    `item`: the instruction (or a bare symbol).

    Every 方案 may send an index (opened 2026-12-10 by the user; before that
    only 「測試」). Still stopped: a non-dollar index whose sheet rows do not
    give a checked exchange rate. Gold and every other symbol: always "".
    """
    symbol = getattr(item, "symbol", item)
    if index_product(symbol) is None:
        return ""
    if index_paused(symbol):
        return (f"{index_product(symbol).label}先暫停使用（兩家報價差太不穩定、還沒測試好），"
                "已停止，未送單。")
    return index_currency_block(item)
