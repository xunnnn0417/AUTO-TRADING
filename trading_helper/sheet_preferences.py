"""The four user-editable settings belong to the selected sheet, not profiles."""
from dataclasses import dataclass, replace
import re

from .models import ValidationError, without_commas


# Labels are concise; confirmation text retains the effect of enabling each rule.
TRADE_RULES = {
    "C2": ("來回打", "請先確認目前階段允許來回打。", "將以不來回打的方式計算。"),
    "B6": ("最小交易日目標", "獲利目標改成最小交易日限額，請先確認考試商規則。", "獲利目標恢復表格原本的計算方式。"),
    "E14": ("固定場內止盈", "場內止盈不隨虧損放大。", "場內止盈可隨虧損放大。"),
}
SETTINGS_CELLS = ("A4", *TRADE_RULES)
# 主要計算區 D2 = 商品. Chosen from LAB's 商品 dropdown; an old sheet without a
# D2 list (or a formula there) just keeps the read-only product text.
PRODUCT_SETTING = "D2"
# 主要計算區 B2 = 場內倉位: the size of the account (帳號規模). A sheet without a
# list there (or with a formula) has no choices: it is changed in the sheet.
SIZE_SETTING = "B2"
GOLD_PRODUCT = "黃金"


def product_label(name: str) -> str:
    """What LAB's 商品 shows: gold stays 「GOLD」 as before; D2 keeps 黃金."""
    return "GOLD" if name == GOLD_PRODUCT else name


@dataclass(frozen=True)
class TradeSheetSettings:
    stage: str
    stage_options: tuple[str, ...]
    rules: dict[str, bool]
    product: str = ""
    product_options: tuple[str, ...] = ()
    size: str = ""
    size_options: tuple[str, ...] = ()


def size_value(text):
    """「50,000」 as a number; None when it is no account size."""
    from decimal import Decimal, InvalidOperation
    try:
        value = Decimal(without_commas(text).strip())
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() and value > 0 else None


def size_text(value) -> str:
    return f"{int(value):,}" if value == int(value) else f"{value.normalize():,f}"


def _product_options(cell: dict) -> tuple[str, tuple[str, ...]]:
    """(D2 now, the D2 list items LAB can trade: 黃金 and the built-in indices)."""
    from .products import index_from_sheet, index_paused
    current = str(cell.get("formattedValue", "")).strip()
    rule = cell.get("dataValidation", {}).get("condition", {})
    if "formulaValue" in cell.get("userEnteredValue", {}) or rule.get("type") != "ONE_OF_LIST":
        return current, ()
    listed = [str(v.get("userEnteredValue", "")).strip() for v in rule.get("values", [])]
    usable = [name for name in listed
              if name == GOLD_PRODUCT
              or (index_from_sheet(name) is not None and not index_paused(name))]
    if current and current not in usable:
        usable.insert(0, current)     # shown as it is; LAB keeps its gold path
    return current, tuple(dict.fromkeys(usable)) if len(usable) > 1 else ()


def _range_size(reference: str) -> int:
    """Only resolve a bounded ordinary range from this workbook's validation."""
    match = re.fullmatch(
        r"(?:(?:'(?:[^']|'')+'|[^'!=]+)!)?\$?([A-Z]{1,3})\$?([1-9][0-9]*)"
        r"(?::\$?([A-Z]{1,3})\$?([1-9][0-9]*))?", reference,
    )
    if not match:
        raise ValidationError("階段下拉來源無法辨識，請在試算表確認。")
    def column(text):
        value = 0
        for letter in text:
            value = value * 26 + ord(letter) - ord("A") + 1
        return value
    first, row, last, end = match.groups()
    width = column(last or first) - column(first) + 1
    height = int(end or row) - int(row) + 1
    if width < 1 or height < 1 or width * height > 200:
        raise ValidationError("階段下拉來源超出可讀範圍，請在試算表確認。")
    return width * height


def _size_options(reader, worksheet, quoted: str, cell: dict) -> tuple[str, tuple[str, ...]]:
    """(B2 now, the sizes its drop-down offers). Nothing here may stop 階段
    and 交易規則 from being read: no usable list = no choices."""
    current = str(cell.get("formattedValue", "")).strip()
    rule = cell.get("dataValidation", {}).get("condition", {})
    listed = [str(v.get("userEnteredValue", "")).strip() for v in rule.get("values", [])]
    if "formulaValue" in cell.get("userEnteredValue", {}) or size_value(current) is None:
        return current, ()
    if rule.get("type") == "ONE_OF_RANGE" and len(listed) == 1:
        reference = listed[0].removeprefix("=")
        # (a whole column from one row down, 「$G$2:$G」, is usual here)
        if not re.fullmatch(r"(?:(?:'(?:[^']|'')+'|[^'!=]+)!)?\$?([A-Z]{1,3})\$?[1-9][0-9]*:\$?\1(?:\$?[1-9][0-9]*)?",
                            reference):
            return current, ()
        if "!" not in reference:
            reference = quoted + "!" + reference
        # The list itself hardly ever changes: asked for once per sheet.
        known = reader.__dict__.setdefault("_size_lists", {})
        key = (str(getattr(worksheet.spreadsheet, "id", "")), worksheet.id, reference)
        if key not in known:
            try:
                rows = reader._run_gspread(lambda: worksheet.spreadsheet.values_get(reference)).get("values", [])
            except Exception:
                return current, ()
            known[key] = [str(value).strip() for row in rows[:200] for value in row]
        listed = known[key]
    elif rule.get("type") != "ONE_OF_LIST":
        return current, ()
    found = {}
    for text in listed:
        if size_value(text) is not None:
            found.setdefault(size_value(text), size_text(size_value(text)))
    if len(found) < 2:
        return current, ()
    now = size_value(current)
    options = list(found.values()) if now in found else [size_text(now), *found.values()]
    return size_text(now), tuple(options)


def read_trade_settings(reader, config: dict) -> TradeSheetSettings:
    if config.get("mode") != "service_account" or config.get("data_layout") != "cells":
        raise ValidationError("階段與交易規則需要可寫入的儲存格模式。")
    worksheet = reader._open_gspread_worksheet(config)
    quoted = "'" + worksheet.title.replace("'", "''") + "'"
    metadata = reader._run_gspread(lambda: worksheet.spreadsheet.fetch_sheet_metadata(params={
        "ranges": [f"{quoted}!{cell}" for cell in (*SETTINGS_CELLS, PRODUCT_SETTING, SIZE_SETTING)],
        "includeGridData": "true",
        "fields": "sheets(properties(sheetId),data(startRow,startColumn,rowData(values(formattedValue,userEnteredValue,dataValidation))))",
    }))
    cells = {}
    for sheet in metadata.get("sheets", []):
        if sheet.get("properties", {}).get("sheetId") != worksheet.id:
            continue
        for block in sheet.get("data", []):
            for row_index, row in enumerate(block.get("rowData", []), block.get("startRow", 0)):
                for col_index, value in enumerate(row.get("values", []), block.get("startColumn", 0)):
                    cells[(row_index, col_index)] = value
    references = {"A4": (3, 0), "C2": (1, 2), "B6": (5, 1), "E14": (13, 4)}
    values = {}
    for ref, position in references.items():
        cell = cells.get(position, {})
        if "formulaValue" in cell.get("userEnteredValue", {}):
            raise ValidationError(f"{ref} 是公式，不會覆寫；請確認試算表設定。")
        values[ref] = str(cell.get("formattedValue", "")).strip()
    stage_rule = cells.get((3, 0), {}).get("dataValidation", {}).get("condition", {})
    listed = [str(v.get("userEnteredValue", "")) for v in stage_rule.get("values", [])]
    if stage_rule.get("type") == "ONE_OF_LIST":
        options = listed
    elif stage_rule.get("type") == "ONE_OF_RANGE" and len(listed) == 1:
        reference = listed[0].removeprefix("=")
        _range_size(reference)
        if "!" not in reference:
            reference = quoted + "!" + reference
        rows = reader._run_gspread(lambda: worksheet.spreadsheet.values_get(reference)).get("values", [])
        options = [str(value) for row in rows for value in row]
    else:
        raise ValidationError("A4 尚未設定可辨識的階段下拉選項。")
    stages = tuple(dict.fromkeys(value.strip() for value in options if value.strip()))
    if not stages or (values["A4"] and values["A4"] not in stages):
        raise ValidationError("目前階段與下拉選項不符，請重新讀取試算表。")
    rules = {}
    for ref in TRADE_RULES:
        condition = cells.get(references[ref], {}).get("dataValidation", {}).get("condition", {})
        allowed = {v.get("userEnteredValue") for v in condition.get("values", [])}
        if condition.get("type") != "ONE_OF_LIST" or allowed != {"是", "否"} or values[ref] not in allowed:
            raise ValidationError(f"{ref} 不是「是／否」選項，請確認試算表。")
        rules[ref] = values[ref] == "是"
    product, product_options = _product_options(cells.get((1, 3), {}))
    size, size_options = _size_options(reader, worksheet, quoted, cells.get((1, 1), {}))
    return TradeSheetSettings(values["A4"], stages, rules, product, product_options, size, size_options)


def redraw_expected_sl(reader, config: dict, product: str, *, rng=None):
    """After a 商品 change (D2): 預期止損 (E6) gets a new draw from the range
    the 「!」 suggests - 原始止損 (E4) to 2.5 points farther, × the index's
    點數倍數 (運算區 B46) - written once and read back.
    Returns (value, (low, high)); None when the sheet gives no usable E4."""
    from decimal import Decimal, InvalidOperation
    from .expected_sl_adjustment import choose_widened_sl, widened_sl_range
    from .products import INDEX_CALC_TAB, index_from_sheet
    columns = config.get("columns", {})
    original_ref = str(columns.get("original_sl_points", "")).strip()
    expected_ref = str(columns.get("expected_sl_points", "")).strip()
    if not original_ref or not expected_ref:
        return None

    def number(text):
        try:
            value = Decimal(without_commas(text).strip())
        except (InvalidOperation, ValueError):
            return None
        return value if value.is_finite() else None

    original = number(reader.read_a1_values(config, [original_ref]).get(original_ref, ""))
    scale = None
    if index_from_sheet(product) is not None:
        calc = reader.read_a1_values(
            {**config, "worksheet": INDEX_CALC_TAB, "_worksheet_name_override": True},
            ["B42", "B46"])
        scale = number(calc.get("B46", "")) if str(calc.get("B42", "")).strip() else None
        if scale is None or scale <= 0:
            raise ValidationError("讀不到這個指數的點數倍數（運算區 B46），預期止損沒有改。")
    bounds = widened_sl_range(original, scale=scale)
    value = choose_widened_sl(original, rng=rng, scale=scale)
    if value is None or bounds is None:
        return None
    reader.write_a1_values(config, {expected_ref: format(value, "f")})
    readback = number(reader.read_a1_values(config, [expected_ref]).get(expected_ref, ""))
    if readback != value:
        raise ValidationError("預期止損已送出但讀回不符，請重新讀取確認；不會再次寫入。")
    return value, bounds


def write_trade_setting(reader, config: dict, expected: TradeSheetSettings,
                        cell: str, value: str | bool) -> TradeSheetSettings:
    """One explicit UI approval writes one cell; never blindly retry/restore."""
    if cell not in (*SETTINGS_CELLS, PRODUCT_SETTING, SIZE_SETTING):
        raise ValidationError("不支援的交易設定。")
    current = read_trade_settings(reader, config)
    # (the list of sizes may have failed to load the first time: no change)
    if (replace(current, size="", size_options=()) != replace(expected, size="", size_options=())
            or size_value(current.size) != size_value(expected.size)):
        raise ValidationError("表格設定已改變，請重新讀取後再調整。")
    if cell == PRODUCT_SETTING:
        if not isinstance(value, str) or value not in current.product_options:
            raise ValidationError("請選擇表格提供的商品。")
        written = value
        original = current.product
    elif cell == SIZE_SETTING:
        if not isinstance(value, str) or value not in current.size_options:
            raise ValidationError("請選擇表格提供的帳號規模。")
        written = value
        original = current.size
    elif cell == "A4":
        if not isinstance(value, str) or value not in current.stage_options:
            raise ValidationError("請選擇表格提供的階段。")
        written = value
        original = current.stage
    else:
        if not isinstance(value, bool):
            raise ValidationError("交易規則必須選擇啟用或關閉。")
        written = "是" if value else "否"
        original = "是" if current.rules[cell] else "否"
    if written == original:
        return current
    reader.write_a1_values(config, {cell: without_commas(written) if cell == SIZE_SETTING else written})
    fresh = read_trade_settings(reader, config)
    observed = (fresh.product if cell == PRODUCT_SETTING else fresh.stage if cell == "A4"
                else fresh.size if cell == SIZE_SETTING
                else ("是" if fresh.rules[cell] else "否"))
    if observed != written:
        raise ValidationError("設定已送出但讀回不符，請重新讀取確認；不會再次寫入。")
    return fresh


def write_stage_and_size(reader, config: dict, stage: str, size: str,
                         also: dict[str, str] | None = None) -> TradeSheetSettings:
    """A new account or the next stage: 階段 (A4) and 帳號規模 (B2) in one
    write, read back. size "" = this sheet has no list of sizes: left alone.
    also: cells that belong to the same change (場內餘額, 今日盈虧)."""
    current = read_trade_settings(reader, config)
    if stage not in current.stage_options:
        raise ValidationError(f"這份試算表沒有「{stage}」這個階段，沒有寫入。")
    if size and size not in current.size_options:
        raise ValidationError(f"這份試算表沒有 {size} 這個帳號規模，沒有寫入。")
    values = {}
    if stage != current.stage:
        values["A4"] = stage
    if size and size != current.size:
        values[SIZE_SETTING] = without_commas(size)
    values.update(also or {})
    if not values:
        return current
    reader.write_a1_values(config, values)
    fresh = read_trade_settings(reader, config)
    if fresh.stage != stage or (size and fresh.size != size):
        raise ValidationError("階段和帳號規模已送出但讀回不符，請重新讀取確認；不會再次寫入。")
    return fresh
