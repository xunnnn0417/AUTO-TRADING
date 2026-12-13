from __future__ import annotations

import csv
import io
import re
import threading
import time
import urllib.parse
import urllib.request
from typing import Any

from .models import TradeInstruction, ValidationError
from .products import (
    INDEX_CALC_CELLS, INDEX_CALC_TAB, PRODUCT_CELL, apply_sheet_product, index_from_sheet,
)


MISSING_SPREADSHEET_URL_MESSAGE = (
    "目前方案尚未填入 Google 試算表網址。\n"
    "請到「編輯」→「試算表設定」→「Google 試算表」貼上網址並儲存，"
    "再按「重新讀取」。"
)


def _column_index(reference: object, headers: list[str]) -> int:
    text = str(reference).strip()
    if not text:
        raise ValidationError("試算表欄位對應不可空白。")
    for index, header in enumerate(headers):
        if header.strip().casefold() == text.casefold():
            return index
    if text.isdigit():
        return int(text) - 1
    if re.fullmatch(r"[A-Za-z]+", text):
        result = 0
        for char in text.upper():
            result = result * 26 + ord(char) - 64
        return result - 1
    raise ValidationError(f"標題列找不到欄位「{text}」。")


def _cell_position(reference: object) -> tuple[int, int]:
    text = str(reference).strip().upper()
    match = re.fullmatch(r"([A-Z]+)([1-9][0-9]*)", text)
    if not match:
        raise ValidationError(f"儲存格位置「{text}」無效，請使用例如 B5 的格式。")
    column = 0
    for char in match.group(1):
        column = column * 26 + ord(char) - 64
    return int(match.group(2)) - 1, column - 1


def _a1_notation(row_index: int, column_index: int) -> str:
    column = column_index + 1
    letters = ""
    while column:
        column, remainder = divmod(column - 1, 26)
        letters = chr(65 + remainder) + letters
    return f"{letters}{row_index + 1}"


def spreadsheet_gid_from_url(url: str) -> str:
    """Read the selected worksheet ID from a Google Sheets URL, if present."""
    try:
        parsed = urllib.parse.urlsplit(str(url).strip())
    except ValueError:
        return ""
    query_values = urllib.parse.parse_qs(parsed.query).get("gid", [])
    fragment_values = urllib.parse.parse_qs(
        parsed.fragment.lstrip("?#")
    ).get("gid", [])
    for value in (*query_values, *fragment_values):
        candidate = str(value).strip()
        if candidate.isdigit():
            return candidate
    return ""


def _cell_or_literal(
    rows: list[list[str]], reference: object, *, allow_literal: bool
) -> tuple[object, int | None]:
    text = str(reference).strip()
    try:
        row_index, column_index = _cell_position(text)
    except ValidationError:
        if allow_literal:
            return text, None
        raise
    value = (
        rows[row_index][column_index]
        if row_index < len(rows) and column_index < len(rows[row_index])
        else ""
    )
    return value, row_index + 1


def _csv_export_url(url: str, gid: str) -> str:
    match = re.search(r"/spreadsheets/d/([^/]+)", url)
    if not match:
        raise ValidationError("試算表網址不是有效的 Google 試算表網址。")
    selected_gid = spreadsheet_gid_from_url(url) or str(gid).strip() or "0"
    return (
        f"https://docs.google.com/spreadsheets/d/{match.group(1)}/export"
        f"?format=csv&gid={urllib.parse.quote(selected_gid)}"
    )


class SheetReader:
    def __init__(self) -> None:
        # The rows the last read() of this thread fetched (A12 / A20 / E12
        # are then taken from the same moment of the sheet, one request less).
        self._last_read = threading.local()
        self._worksheet_cache: dict[tuple[str, str, str], Any] = {}
        # Every tab of a workbook, fetched once (sign-in + open + one tab
        # list): a 方案's other tabs (運算區) then need no extra opening.
        self._workbook_tabs: dict[tuple[str, str], list[Any]] = {}

    def read(self, config: dict[str, Any]) -> TradeInstruction:
        self._last_read.rows = None
        rows = self._fetch_rows(config)
        self._last_read.rows = (self._rows_key(config), rows)
        if not rows:
            raise ValidationError("工作表沒有資料。")
        if config.get("data_layout", "row") == "cells":
            return self._read_cells(rows, config)
        if len(rows) < 2:
            raise ValidationError("工作表沒有資料列。")
        headers = rows[0]
        row_number, row = self._select_row(rows, headers, config)
        columns = config["columns"]
        defaults = config.get("defaults", {})
        mapped: dict[str, object] = {}
        for field, reference in columns.items():
            try:
                index = _column_index(reference, headers)
                mapped[field] = row[index] if index < len(row) else ""
            except ValidationError:
                if field in {"point_size", "price_digits"}:
                    mapped[field] = defaults.get(field, "")
                elif field in {
                    "estimated_price",
                    "internal_entry_price",
                    "final_external_sl_price",
                    "final_external_tp_price",
                    "daily_pnl",
                    "internal_balance",
                    "original_sl_points",
                    "expected_sl_points",
                    "expected_sl_percent",
                }:
                    mapped[field] = ""
                else:
                    raise
        if not mapped.get("point_size"):
            mapped["point_size"] = defaults.get("point_size", "0.0001")
        if not mapped.get("price_digits"):
            mapped["price_digits"] = defaults.get("price_digits", "5")
        return self._instruction_from_values(row_number, mapped)

    @staticmethod
    def _instruction_from_values(row_number, mapped):
        try:
            return TradeInstruction.from_mapping(row_number, mapped)
        except ValidationError as exc:
            # These are actual read-back values, for display only, never an order.
            if not hasattr(exc, "display_values"):
                exc.display_values = dict(mapped)
                # The row the values came from: 場內餘額 / 每日獲利/虧損 can
                # still be written there (see TradingHelperApp._profile_sheet_cash).
                exc.source_row = row_number
            raise

    def _read_cells(
        self, rows: list[list[str]], config: dict[str, Any]
    ) -> TradeInstruction:
        defaults = config.get("defaults", {})
        optional = {
            "status",
            "estimated_price",
            "internal_entry_price",
            "final_external_sl_price",
            "final_external_tp_price",
            "daily_pnl",
            "internal_balance",
            "original_sl_points",
            "expected_sl_points",
            "expected_sl_percent",
        }
        mapped: dict[str, object] = {}
        source_rows: list[int] = []
        literal_allowed = {
            "status",
            "symbol",
            "direction",
            "estimated_price",
            "point_size",
            "price_digits",
        }
        for field, reference in config["columns"].items():
            if not str(reference).strip():
                if field in {"point_size", "price_digits"}:
                    mapped[field] = defaults.get(field, "")
                    continue
                if field in optional:
                    mapped[field] = ""
                    continue
                raise ValidationError(f"{field} 尚未設定儲存格位置。")
            try:
                value, source_row = _cell_or_literal(
                    rows,
                    reference,
                    allow_literal=field in literal_allowed,
                )
            except ValidationError:
                if field in {"point_size", "price_digits"}:
                    mapped[field] = defaults.get(field, "")
                    continue
                if field in optional:
                    mapped[field] = ""
                    continue
                raise
            if source_row is not None:
                source_rows.append(source_row)
            elif field == "estimated_price":
                try:
                    float(str(value).replace(",", ""))
                except ValueError:
                    value = ""
            elif field == "point_size":
                try:
                    float(str(value).replace(",", ""))
                except ValueError:
                    value = defaults.get("point_size", "0.0001")
            elif field == "price_digits":
                if not str(value).isdigit():
                    value = defaults.get("price_digits", "5")
            mapped[field] = value
        if not mapped.get("point_size"):
            mapped["point_size"] = defaults.get("point_size", "0.0001")
        if not mapped.get("price_digits"):
            mapped["price_digits"] = defaults.get("price_digits", "5")
        # 主要計算區 D2 names the product. Only an exact index name changes
        # anything; gold / blank / other keeps the same values as before.
        try:
            product_text, _ = _cell_or_literal(
                rows, PRODUCT_CELL, allow_literal=False
            )
        except ValidationError:
            product_text = ""
        calc = None
        if index_from_sheet(product_text) is not None:
            # 指數才多讀一次 運算區（黃金完全不變、不多花時間）。
            calc = self.read_a1_values(
                {**config, "worksheet": INDEX_CALC_TAB, "_worksheet_name_override": True},
                list(INDEX_CALC_CELLS),
            )
        mapped = apply_sheet_product(mapped, product_text, calc)
        return self._instruction_from_values(min(source_rows, default=1), mapped)

    def _fetch_rows(self, config: dict[str, Any]) -> list[list[str]]:
        url = str(config.get("spreadsheet_url", "")).strip()
        if not url:
            raise ValidationError(MISSING_SPREADSHEET_URL_MESSAGE)
        mode = config.get("mode", "csv")
        if mode == "service_account":
            return self._fetch_gspread(config)
        request = urllib.request.Request(
            _csv_export_url(url, config.get("gid", "0")),
            headers={"User-Agent": "TradingWorkflowHelper/0.1"},
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                text = response.read().decode("utf-8-sig")
        except Exception as exc:
            raise ValidationError(
                "無法以 CSV 讀取試算表。請開啟連結存取權限，或改用服務帳戶模式。"
            ) from exc
        return list(csv.reader(io.StringIO(text)))

    def _fetch_gspread(self, config: dict[str, Any]) -> list[list[str]]:
        worksheet = self._open_gspread_worksheet(config)
        return self._run_gspread(lambda: worksheet.get_all_values())

    def _open_gspread_worksheet(self, config: dict[str, Any]):
        spreadsheet_url = str(config.get("spreadsheet_url", "")).strip()
        if not spreadsheet_url:
            raise ValidationError(MISSING_SPREADSHEET_URL_MESSAGE)
        try:
            import gspread
        except ImportError as exc:
            raise ValidationError("請先安裝必要套件，才能使用服務帳戶模式。") from exc
        credential_file = config.get("service_account_file", "").strip()
        if not credential_file:
            raise ValidationError("必須提供服務帳戶 JSON 檔案路徑。")
        worksheet_name = str(config.get("worksheet", "Sheet1"))
        gid = spreadsheet_gid_from_url(spreadsheet_url)
        use_name_override = bool(config.get("_worksheet_name_override"))
        target = (
            ("name", worksheet_name) if use_name_override or not gid
            else ("gid", gid)
        )
        cache_key = (credential_file, spreadsheet_url, repr(target))
        cached = self._worksheet_cache.get(cache_key)
        if cached is not None:
            return cached
        book_key = (credential_file, spreadsheet_url)
        try:
            def find(tabs):
                for tab in tabs:
                    if (str(tab.id) == str(gid) if target[0] == "gid"
                            else tab.title == worksheet_name):
                        return tab
                return None

            def open_worksheet():
                tabs = self._workbook_tabs.get(book_key)
                worksheet = find(tabs) if tabs is not None else None
                if worksheet is None:
                    # First time, or a tab added / renamed since: list again.
                    tabs = gspread.service_account(
                        filename=credential_file
                    ).open_by_url(spreadsheet_url).worksheets()
                    self._workbook_tabs[book_key] = tabs
                    worksheet = find(tabs)
                if worksheet is None:
                    if target[0] == "gid":
                        raise ValidationError(
                            f"網址中的工作表 GID {gid} 不存在。"
                        )
                    raise gspread.exceptions.WorksheetNotFound(worksheet_name)
                return worksheet

            worksheet = self._run_gspread(open_worksheet)
            self._worksheet_cache[cache_key] = worksheet
            return worksheet
        except Exception as exc:
            raise ValidationError(f"Google 試算表 API 錯誤：{exc}") from exc

    def prewarm(self, config: dict[str, Any], tab_names=()) -> None:
        """Open a 方案's sheet (and its other tabs) ahead of time, read only,
        so switching to that 方案 later does not wait for the opening."""
        if config.get("mode") != "service_account":
            return
        self._open_gspread_worksheet(config)
        for name in tab_names:
            self._open_gspread_worksheet(
                {**config, "worksheet": name, "_worksheet_name_override": True}
            )

    def spreadsheet_title(self, config: dict[str, Any]) -> str:
        """The 試算表名稱 of this 方案's sheet only, no tab name (read only)."""
        worksheet = self._open_gspread_worksheet(config)
        return str(getattr(getattr(worksheet, "spreadsheet", None), "title", "") or "")

    def _run_gspread(self, operation, *, attempts: int = 3):
        last_exc: Exception | None = None
        transient_markers = (
            "RemoteDisconnected",
            "Connection aborted",
            "Connection reset",
            "closed connection",
            "timed out",
            "timeout",
            "temporarily unavailable",
            "429",
            "500",
            "502",
            "503",
            "504",
        )
        for attempt in range(attempts):
            try:
                return operation()
            except Exception as exc:  # pragma: no cover - network dependent
                last_exc = exc
                message = repr(exc)
                if attempt >= attempts - 1 or not any(
                    marker in message for marker in transient_markers
                ):
                    raise
                time.sleep(0.35 * (attempt + 1))
        if last_exc is not None:
            raise last_exc

    def resolve_field_targets(
        self,
        config: dict[str, Any],
        fields: list[str],
        *,
        source_row: int | None = None,
    ) -> dict[str, str]:
        if config.get("mode") != "service_account":
            raise ValidationError("此功能需要 service_account 讀取模式。")
        worksheet = self._open_gspread_worksheet(config)
        rows: list[list[str]] | None = None
        if config.get("data_layout", "row") != "cells":
            rows = self._run_gspread(lambda: worksheet.get_all_values())
            if not rows:
                raise ValidationError("試算表沒有可讀取的資料。")
        targets: dict[str, str] = {}
        for field in fields:
            reference = str(config["columns"].get(field, "")).strip()
            if not reference:
                raise ValidationError(f"{field} 尚未設定寫回欄位。")
            targets[field] = self._target_for_reference_from_rows(
                config,
                reference,
                rows,
                source_row=source_row,
            )
        return targets

    def _batch_get_values(self, worksheet, references: list[str]) -> dict[str, str]:
        if not references:
            return {}
        if not hasattr(worksheet, "batch_get"):
            return {
                reference: self._run_gspread(
                    lambda reference=reference: worksheet.acell(reference).value or ""
                )
                for reference in references
            }
        batches = self._run_gspread(lambda: worksheet.batch_get(references))
        values: dict[str, str] = {}
        for reference, matrix in zip(references, batches):
            value = ""
            if matrix and len(matrix) and matrix[0]:
                value = str(matrix[0][0])
            values[reference] = value
        return values

    def _batch_update_values(self, worksheet, values: dict[str, object]) -> None:
        if not values:
            return
        if not hasattr(worksheet, "batch_update"):
            for target, value in values.items():
                self._run_gspread(
                    lambda target=target, value=value: worksheet.update_acell(
                        target, str(value)
                    )
                )
            return
        data = [
            {"range": target, "values": [[str(value)]]}
            for target, value in values.items()
        ]
        self._run_gspread(
            lambda: worksheet.batch_update(data, value_input_option="USER_ENTERED")
        )

    def write_field_values(
        self,
        config: dict[str, Any],
        values: dict[str, object],
        *,
        source_row: int | None = None,
    ) -> dict[str, str]:
        if config.get("mode") != "service_account":
            raise ValidationError("寫回試算表需要 service_account 讀取模式。")
        worksheet = self._open_gspread_worksheet(config)
        targets = self.resolve_field_targets(
            config,
            list(values),
            source_row=source_row,
        )
        self._batch_update_values(
            worksheet,
            {target: values[field] for field, target in targets.items()},
        )
        return targets

    def write_value(
        self,
        config: dict[str, Any],
        field: str,
        value: object,
        *,
        source_row: int | None = None,
    ) -> str:
        if config.get("mode") != "service_account":
            raise ValidationError("寫回試算表需要使用 service_account 讀取模式。")
        reference = str(config["columns"].get(field, "")).strip()
        if not reference:
            raise ValidationError(f"{field} 尚未設定寫回位置。")
        worksheet = self._open_gspread_worksheet(config)
        target = self._target_for_reference(
            worksheet,
            config,
            reference,
            source_row=source_row,
        )
        self._batch_update_values(worksheet, {target: value})
        return target

    def read_field_values(
        self,
        config: dict[str, Any],
        fields: list[str],
        *,
        source_row: int | None = None,
    ) -> dict[str, str]:
        if config.get("mode") != "service_account":
            raise ValidationError("讀取原值需要 service_account 讀取模式。")
        worksheet = self._open_gspread_worksheet(config)
        targets = self.resolve_field_targets(config, fields, source_row=source_row)
        return self._batch_get_values(worksheet, list(targets.values()))

    @staticmethod
    def _rows_key(config: dict[str, Any]) -> tuple:
        return tuple(str(config.get(key, "")) for key in (
            "mode", "spreadsheet_url", "gid", "worksheet", "_worksheet_name_override",
            "service_account_file", "data_layout"))

    def read_a1_values_after_read(
        self, config: dict[str, Any], references: list[str]
    ) -> dict[str, str]:
        """Cells of the sheet read() just fetched in this thread (same
        worksheet, same formatted values); otherwise one normal request."""
        last = getattr(self._last_read, "rows", None)
        if last is None or last[0] != self._rows_key(config):
            return self.read_a1_values(config, references)
        rows = last[1]
        values: dict[str, str] = {}
        for reference in references:
            row_index, column_index = _cell_position(reference)
            values[reference] = (rows[row_index][column_index]
                                 if row_index < len(rows) and column_index < len(rows[row_index])
                                 else "")
        return values

    def read_a1_values(
        self, config: dict[str, Any], references: list[str]
    ) -> dict[str, str]:
        if config.get("mode") != "service_account":
            rows = self._fetch_rows(config)
            values: dict[str, str] = {}
            for reference in references:
                row_index, column_index = _cell_position(reference)
                values[reference] = (
                    rows[row_index][column_index]
                    if row_index < len(rows)
                    and column_index < len(rows[row_index])
                    else ""
                )
            return values
        worksheet = self._open_gspread_worksheet(config)
        return self._batch_get_values(worksheet, references)

    def read_tabs_a1_values(
        self, config: dict[str, Any], tabs: dict[str, Any]
    ) -> dict[str, dict[str, str]]:
        """Cells of several tabs of the SAME workbook in ONE request, so they
        are one moment of the sheet (e.g. 運算區 B31 槓桿 that depends on
        主要計算區 E8 手數). Read only. If that single request is not possible,
        the tabs are read one by one as before."""
        tabs = {name: list(cells) for name, cells in tabs.items() if cells}
        if not tabs:
            return {}
        if config.get("mode") == "service_account":
            try:
                first = next(iter(tabs))
                worksheet = self._open_gspread_worksheet(
                    {**config, "worksheet": first, "_worksheet_name_override": True}
                )
                spreadsheet = getattr(worksheet, "spreadsheet", None)
                pairs = [(name, cell) for name, cells in tabs.items() for cell in cells]
                ranges = [f"'{name}'!{cell}" for name, cell in pairs]
                reply = self._run_gspread(lambda: spreadsheet.values_batch_get(ranges))
                blocks = (reply or {}).get("valueRanges", [])
                if len(blocks) == len(pairs):
                    result: dict[str, dict[str, str]] = {name: {} for name in tabs}
                    for (name, cell), block in zip(pairs, blocks):
                        rows = block.get("values") or []
                        result[name][cell] = str(rows[0][0]) if rows and rows[0] else ""
                    return result
            except Exception:
                pass
        return {
            name: self.read_a1_values(
                {**config, "worksheet": name, "_worksheet_name_override": True}, cells
            )
            for name, cells in tabs.items()
        }

    def write_a1_values(
        self, config: dict[str, Any], values: dict[str, str]
    ) -> None:
        if config.get("mode") != "service_account":
            raise ValidationError("寫回試算表需要 service_account 讀取模式。")
        worksheet = self._open_gspread_worksheet(config)
        self._batch_update_values(worksheet, values)

    def _target_for_reference(
        self,
        worksheet,
        config: dict[str, Any],
        reference: str,
        *,
        source_row: int | None = None,
    ) -> str:
        if config.get("data_layout", "row") == "cells":
            row_index, column_index = _cell_position(reference)
        else:
            if source_row is None:
                source_row = max(2, int(config.get("row_number", 2)))
            rows = self._run_gspread(lambda: worksheet.get_all_values())
            if not rows:
                raise ValidationError("工作表沒有標題列，無法寫回。")
            column_index = _column_index(reference, rows[0])
            row_index = source_row - 1
        target = _a1_notation(row_index, column_index)
        return target

    def _target_for_reference_from_rows(
        self,
        config: dict[str, Any],
        reference: str,
        rows: list[list[str]] | None,
        *,
        source_row: int | None = None,
    ) -> str:
        if config.get("data_layout", "row") == "cells":
            row_index, column_index = _cell_position(reference)
        else:
            if source_row is None:
                source_row = max(2, int(config.get("row_number", 2)))
            if not rows:
                raise ValidationError("試算表沒有可讀取的資料。")
            column_index = _column_index(reference, rows[0])
            row_index = source_row - 1
        return _a1_notation(row_index, column_index)

    def _select_row(
        self, rows: list[list[str]], headers: list[str], config: dict[str, Any]
    ) -> tuple[int, list[str]]:
        status_value = str(config.get("status_value", "")).strip()
        if status_value:
            status_ref = config["columns"].get("status", "Status")
            status_index = _column_index(status_ref, headers)
            for row_number, row in enumerate(rows[1:], start=2):
                value = row[status_index].strip() if status_index < len(row) else ""
                if value.casefold() == status_value.casefold():
                    return row_number, row
            raise ValidationError(f"找不到狀態為「{status_value}」的資料列。")
        row_number = max(2, int(config.get("row_number", 2)))
        if row_number > len(rows):
            raise ValidationError(f"第 {row_number} 列不存在。")
        return row_number, rows[row_number - 1]
