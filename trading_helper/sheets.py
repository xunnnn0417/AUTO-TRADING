from __future__ import annotations

import csv
import io
import json
import re
import threading
import time
import urllib.parse
import urllib.request
from typing import Any

from .models import DECIMAL_COMMA_TEXT, DIRECTIONS, NothingWritten, TradeInstruction, ValidationError, without_commas
from .products import (
    INDEX_CALC_CELLS, INDEX_CALC_TAB, PRODUCT_CELL, PRODUCT_LABEL_CELL, apply_sheet_product, index_from_sheet,
)


MISSING_SPREADSHEET_URL_MESSAGE = (
    "目前方案尚未填入 Google 試算表網址。\n"
    "請到「編輯」→「試算表設定」→「Google 試算表」貼上網址並儲存，"
    "再按「重新讀取」。\n"
    "第一次設定：按裡面的「一步一步教我設定」，照著做就好。"
)


# Google answering "busy" used to get three tries in about one second; a 503
# outlasted that (2026-12-25). Its 5xx and a dropped connection are now tried
# again for up to this long. The quota answer (429) keeps the three tries:
# asking faster does not bring a quota back.
SHEET_BUSY_SECONDS = 6.0
# One spell of those seconds per thread, for good. It begins with the call
# that met the thread's first busy answer; every later call of the thread
# shares it, however the calls are spaced and whether some were answered, and
# after it each call has the three tries again. A sheet task of LAB is one new
# thread, so no task waits those seconds twice (while it runs, 兩邊平倉 has
# to wait). .until: when the spell ends; .told: on_busy was called.
_BUSY = threading.local()
_NETWORK_MARKERS = (
    "RemoteDisconnected", "Connection aborted", "Connection reset", "closed connection",
    "timed out", "timeout", "temporarily unavailable",
)


def _busy_kind(exc: BaseException) -> tuple[str, int | None]:
    """("server", code) for Google's 5xx, ("quota", 429), ("network", None)
    when no answer came, ("", ...) for anything else - told by the error
    itself, never by digits in its text (a tab name or a GID may hold "503")."""
    code = getattr(exc, "code", None)
    if code == -1:      # the library could not read the answer: Google's HTML error page
        code = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(code, int) and not isinstance(code, bool):
        return ("server" if code in (500, 502, 503, 504) else "quota" if code == 429 else ""), code
    names = {cls.__name__ for cls in type(exc).__mro__}
    if names & {"ConnectionError", "Timeout", "TimeoutError", "TransportError", "ProtocolError"}:
        return "network", None
    return "", None


def sheet_busy_text(exc: BaseException | None) -> str:
    """Plain words for a Google call that was given up on as busy; "" for any
    other error - also for one raised FROM it: that one has words of its own
    (「設定已更新，交易數值尚未確認…」) and they say more."""
    busy = getattr(exc, "_sheet_busy", None)
    if not busy:
        return ""
    # No count of tries (a task's later calls get fewer), and "read again
    # first", not "do it again": a write may be in although its read-back failed.
    kind, code = busy[0], busy[1]
    if kind == "quota":
        return "Google 試算表說讀寫太頻繁（429），自動重試後仍沒成功。請等一分鐘，重新讀取試算表後再操作。"
    if kind == "server":
        return f"Google 試算表暫時沒有回應（{code}），自動重試後仍沒成功。請稍等幾秒，重新讀取試算表後再操作。"
    return "連不上 Google 試算表（連線中斷或逾時），自動重試後仍沒成功。請確認網路，重新讀取試算表後再操作。"


NO_EDIT_TEXT = ("試算表沒有編輯權限，沒有寫入。請把試算表共用給金鑰檔裡的服務帳號，權限選「編輯者」"
                "（到「編輯 → 試算表設定」可以看到那個帳號），再按「重新讀取」。")


PROTECTED_CELL_TEXT = ("試算表這一格被設成「保護」，沒有寫入。請打開試算表的「資料 → 保護工作表和範圍」，"
                       "點那一個範圍，把金鑰檔裡的服務帳號加進可以編輯的人，再按「重新讀取」。")


def no_network_text(exc: BaseException, *, opening: bool = False) -> str:
    """Plain words when Google was not reached at all ("" = another error):
    it was shown as 「HTTPSConnectionPool(host=…): Max retries exceeded…」.
    A time-out of Python's own is only Google's while a sheet is opened:
    the same words are asked for errors of the trading platforms."""
    if not opening and not {cls.__module__.split(".")[0] for cls in type(exc).__mro__} & {
            "requests", "google", "urllib3"}:
        return ""
    names = {cls.__name__ for cls in type(exc).__mro__}
    if "ProxyError" in names or "ProxyError" in str(exc):
        return ("連不上 Google：這台電腦設定的代理伺服器（Proxy）沒有回應。請到 Windows 設定的"
                "「網路和網際網路 → Proxy」把它關掉或改對，再按「重新讀取」。")
    if "CERTIFICATE_VERIFY_FAILED" in str(exc) or "CertVerification" in str(exc):
        return ("連不上 Google：安全連線被擋下來。多半是這台電腦的時間不對，"
                "或防毒軟體、公司網路在檢查連線；請先確認時間，或換一個網路再按「重新讀取」。")
    if names & {"ConnectionError", "Timeout", "TimeoutError", "TransportError", "gaierror", "SSLError"}:
        return "連不上 Google（網路中斷或逾時）。請確認網路後再按「重新讀取」。"
    return ""


def no_edit_permission_text(exc: BaseException) -> str:
    """Plain words when Google refused a step for lack of permission (a sheet
    shared as 檢視者: reading works, every write is a 403; a protected cell:
    a 400); "" otherwise. A 403 that is about the number of requests is not
    this one."""
    text = str(exc)
    if "protected cell" in text:
        return PROTECTED_CELL_TEXT
    if re.search(r"quota|rate.?limit|RESOURCE_EXHAUSTED", text, re.IGNORECASE):
        return ""
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status == 403 or "PERMISSION_DENIED" in text or "does not have permission" in text:
        return NO_EDIT_TEXT
    return ""


def plain_sheet_error(exc: BaseException) -> str:
    """What to show for an error of a sheet step: the plain words when Google
    was busy or refused for lack of permission (it was shown as 「APIError:
    [403]: The caller does not have permission」), else the error's own text
    as before."""
    return sheet_busy_text(exc) or no_edit_permission_text(exc) or no_network_text(exc) or str(exc)


def open_failure_text(exc: BaseException) -> str:
    """Plain words for the usual reasons a sheet cannot be opened ("" = no
    usual one: the error itself is shown as before). They were shown as
    「[Errno 2] No such file…」 and 「Expecting value: line 1 column 1」."""
    where = "請到「編輯 → 試算表設定」"
    name = type(exc).__name__
    text = str(exc)
    # gspread hides Google's words behind a bare PermissionError.
    said = f"{text} {exc.__cause__ or ''}"
    if re.search(r"has not been used in project|SERVICE_DISABLED|accessNotConfigured|API .{0,60}is disabled", said):
        # It said 「沒有權限，請分享」 though the sheet was shared.
        return (f"Google 試算表的功能（Google Sheets API）還沒打開。{where}按「一步一步教我設定」，"
                "回到第 2 步按「啟用」，等 1～2 分鐘再按「重新讀取」。")
    if "invalid_grant" in said:
        if re.search(r"short-lived|iat|exp\b|timeframe", said):
            return "這台電腦的時間不對，Google 不接受。請到 Windows 設定的「日期和時間」打開「自動設定時間」，再按「重新讀取」。"
        return f"這把 Google 金鑰已經不能用（可能在 Google 那邊被刪掉或停用）。{where}按「一步一步教我設定」，重新下載一把金鑰。"
    if isinstance(exc, FileNotFoundError):
        return f"找不到 Google 金鑰檔。{where}重新選擇金鑰檔。"
    if isinstance(exc, OSError) and not hasattr(exc, "response"):
        if getattr(exc, "filename", None):
            # the key FILE cannot be read (in use by another program, no
            # access): not 「把試算表分享給服務帳號」
            return f"金鑰檔打不開（可能被別的程式佔用，或沒有讀取權限）。關掉佔用它的程式後再試，或{where[1:]}重新選擇金鑰檔。"
        if isinstance(exc, PermissionError):
            # gspread raises a bare PermissionError for Google's 403 (a
            # sheet not shared with the service account): no file in it.
            return f"沒有權限開這份試算表。請把試算表分享給金鑰檔裡的服務帳號，權限選「編輯者」（{where}可以看到那個帳號）。"
        return no_network_text(exc, opening=True)
    if no_network_text(exc):
        return no_network_text(exc)
    if "not supported for this document" in text:
        return ("這個網址是 Excel 檔（.xlsx），不是 Google 試算表，讀不到。請打開它，按「檔案 → 儲存為 Google 試算表」，"
                f"用新開的那一份；新的那份也要分享給服務帳號，再{where[1:]}貼上它的網址。")
    if (isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError)) or "not in the expected format" in text
            or "PEM file" in text or "Could not deserialize key data" in text):
        return f"金鑰檔的內容不對（不是 Google 服務帳號的 JSON 金鑰）。{where}重新選擇金鑰檔。"
    if name == "NoValidUrlKeyFound":
        return f"試算表網址不對：這不是 Google 試算表的網址。{where}重新貼上網址。"
    if name == "WorksheetNotFound":
        return f"試算表裡找不到分頁「{text}」。請確認這份試算表有這個分頁（名稱要完全一樣），或{where[1:]}換成正確的試算表網址。"
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status in (403, 429) and re.search(r"quota|rate.?limit|RESOURCE_EXHAUSTED", text, re.IGNORECASE):
        return "Google 暫時限制了讀取次數（短時間內讀太多次）。請等一分鐘再按「重新讀取」。"
    if name == "SpreadsheetNotFound" or status == 404:
        return f"找不到這份試算表。請確認網址正確，並已把試算表分享給金鑰檔裡的服務帳號（{where}可以看到那個帳號）。"
    if name == "PermissionError" or status == 403:
        return f"沒有權限開這份試算表。請把試算表分享給金鑰檔裡的服務帳號，權限選「編輯者」（{where}可以看到那個帳號）。"
    return ""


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


def sheet_place(link: str) -> tuple[str, str] | None:
    """(spreadsheet, tab) a link points at. One tab has many links:
    「…/edit#gid=5」, 「…/edit?gid=5#gid=5」, 「…/edit?usp=sharing#gid=5」."""
    found = re.search(r"docs\.google\.com/spreadsheets/d/(?!e/)([\w-]+)", plain_sheet_link(link))
    gid = spreadsheet_gid_from_url(str(link or ""))
    return (found.group(1), gid) if found and gid else None


def plain_sheet_link(link: str) -> str:
    """The link as Google gives it to a single account: a browser signed in
    to several puts 「/u/1/」 in it, a company account 「/a/公司/」."""
    return re.sub(r"(docs\.google\.com/)(?:a/[\w.-]+/)?(spreadsheets/)(?:u/\d+/)?(?=d/)", r"\1\2", str(link or ""))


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


MAIN_TAB = "主要計算區"
# Regions whose sheets write 0,40 for 0.40: read as 40, and 50310.00 written
# there is a text to its formulas.
DECIMAL_COMMA = re.compile(
    r"(?:de_(?:DE|AT)|fr_(?:FR|BE|CA)|es_(?:ES|AR|CL|CO)|it_IT|pt_(?:BR|PT)|nl_(?:NL|BE)|ru_RU|pl_PL|tr_TR|vi_VN|(?:id|in)_ID"
    r"|da_DK|sv_SE|(?:no|nb)_NO|fi_FI|cs_CZ|sk_SK|hu_HU|ro_RO|bg_BG|uk_UA|el_GR|hr_HR|sl_SI|sr_RS|lt_LT|lv_LV|et_EE)")
# A tab LAB itself reads by this name beside the 方案's own tab: a link to it
# is never the 方案's tab.
OTHER_TABS = ("運算區",)


class SheetReader:
    on_busy = None      # told once per task (any thread) when a call is tried beyond the usual three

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
            raise ValidationError("這個分頁是空的。請確認試算表網址指到有資料的分頁（網址結尾的 gid=數字）。")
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
            if not hasattr(exc, "source_row"):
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
                    float(without_commas(value))
                except ValueError:
                    value = ""
            elif field == "point_size":
                try:
                    float(without_commas(value))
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
        try:
            label, _ = _cell_or_literal(rows, PRODUCT_LABEL_CELL, allow_literal=False)
        except ValidationError:
            label = ""
        try:
            mapped = apply_sheet_product(mapped, product_text, calc, label=label)
        except ValidationError as exc:
            # As with a verdict in the sheet (已達到獲利目標): no trade from
            # these values, but the balance after a close is still written.
            exc.display_values = dict(mapped)
            exc.source_row = min(source_rows, default=1)
            raise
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
        spreadsheet_url = plain_sheet_link(str(config.get("spreadsheet_url", "")).strip())
        if not spreadsheet_url:
            raise ValidationError(MISSING_SPREADSHEET_URL_MESSAGE)
        try:
            import gspread
        except ImportError as exc:
            raise ValidationError("請先安裝必要套件，才能使用服務帳戶模式。") from exc
        credential_file = config.get("service_account_file", "").strip()
        if not credential_file:
            raise ValidationError(
                "還沒選金鑰檔（服務帳戶的 JSON 檔）。\n"
                "請到「編輯」→「試算表設定」按「選擇檔案」選好並儲存，再按「重新讀取」。")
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
                if worksheet is None and not gid and not use_name_override:
                    # A link without a tab in it (「共用 → 複製連結」). No tab
                    # is picked for the user: another tab of the same book
                    # may hold another account's numbers.
                    raise NothingWritten(
                        "網址裡沒有指定分頁" + ("" if worksheet_name == "Sheet1" else
                                                f"，試算表裡也沒有叫「{worksheet_name}」的分頁") + "。"
                        "請打開試算表、點到要用的分頁，從瀏覽器網址列複製網址（結尾有 gid=數字），"
                        "貼到「編輯 → 試算表設定」。"
                    )
                if worksheet is None:
                    if target[0] == "gid":
                        raise NothingWritten(
                            f"網址中的工作表 GID {gid} 不存在。"
                            "這個分頁可能已被刪除；請打開要用的分頁，從瀏覽器網址列重新複製網址，"
                            "貼到「編輯 → 試算表設定」。"
                        )
                    raise gspread.exceptions.WorksheetNotFound(worksheet_name)
                region = getattr(getattr(worksheet, "spreadsheet", None), "locale", "")
                if isinstance(region, str) and DECIMAL_COMMA.fullmatch(region.replace("-", "_")):
                    self._workbook_tabs.pop(book_key, None)     # asked again after he changed it
                    raise NothingWritten(DECIMAL_COMMA_TEXT)
                title = str(getattr(worksheet, "title", "") or "").strip()
                if target[0] == "gid" and title in OTHER_TABS:
                    # The link was copied with another tab of the book open.
                    # Its cells were shown as trade values, and 更新 / 多空
                    # wrote the balance, 預期止損 and the direction into it
                    # (2026-12-26). Nothing is read from or written to it.
                    raise NothingWritten(
                        f"網址指到的是「{title}」分頁，不是放交易數值的那一頁（通常叫「{MAIN_TAB}」）；"
                        "LAB 不會讀也不會寫這一頁。請打開正確的分頁，從瀏覽器網址列複製網址"
                        "（結尾有 gid=數字），貼到「編輯 → 試算表設定」。"
                    )
                return worksheet

            worksheet = self._run_gspread(open_worksheet)
            self._worksheet_cache[cache_key] = worksheet
            return worksheet
        except Exception as exc:
            error = (NothingWritten if isinstance(exc, NothingWritten) else ValidationError)(
                str(exc) if isinstance(exc, ValidationError)       # its own words already say what to do
                else open_failure_text(exc) or f"Google 試算表 API 錯誤：{exc}")
            if getattr(exc, "_sheet_busy", None):
                error._sheet_busy = exc._sheet_busy     # still known as busy in this wrapping
            raise error from exc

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

    def other_tab_hint(self, config: dict[str, Any]) -> str:
        """Words to add to a 「請調整交易數值」 message when the 方案's link
        points to a tab that is not called 主要計算區 in a book that has one
        ("" otherwise, and whenever that is not known without asking
        Google again). The values are then most likely another tab's: he is
        told before he 「adjusts」 them there."""
        try:
            url = plain_sheet_link(str(config.get("spreadsheet_url", "")).strip())
            key = (str(config.get("service_account_file", "")).strip(), url)
            gid = spreadsheet_gid_from_url(url)
            tabs = self._workbook_tabs.get(key) or []
            if not gid or config.get("_worksheet_name_override"):
                return ""
            titles = {str(tab.id): str(getattr(tab, "title", "") or "").strip() for tab in tabs}
            linked = titles.get(str(gid), "")
            if not linked or linked == MAIN_TAB or MAIN_TAB not in titles.values():
                return ""
            return (f"（網址指到的是「{linked}」分頁，不是「{MAIN_TAB}」；如果連錯分頁，"
                    "請到「編輯 → 試算表設定」換網址，不要在這裡更新）")
        except Exception:
            return ""

    def spreadsheet_title(self, config: dict[str, Any]) -> str:
        """The 試算表名稱 of this 方案's sheet only, no tab name (read only)."""
        worksheet = self._open_gspread_worksheet(config)
        return str(getattr(getattr(worksheet, "spreadsheet", None), "title", "") or "")

    def _run_gspread(self, operation, *, attempts: int = 3):
        """One Google call. An error that looks passing is tried again
        `attempts` times, as always. Google's own 5xx and a dropped connection
        are tried on for SHEET_BUSY_SECONDS - once per thread (see _BUSY), so
        a task with several calls waits them once, not once per call - and
        a slow failure (a timeout) gets no more tries than before. Never on
        the window's own thread: it must not stand still longer than it did.
        Every call made through here reads, or writes fixed cells, so a
        second try cannot write twice. What is given up on is marked for
        sheet_busy_text()."""
        transient_markers = _NETWORK_MARKERS + ("429", "500", "502", "503", "504")
        started = time.monotonic()
        patient = threading.current_thread() is not threading.main_thread()
        attempt = 0
        while True:
            try:
                return operation()
            except Exception as exc:
                attempt += 1
                text = repr(exc)
                if not any(marker in text for marker in transient_markers):
                    raise
                kind, code = _busy_kind(exc)
                if kind == "network" and not any(marker in text for marker in _NETWORK_MARKERS):
                    kind = ""       # only digits in its text matched: three tries as before
                wait = min(0.35 * attempt, 2.0)
                longer = False
                if patient and kind in ("server", "network"):
                    until = getattr(_BUSY, "until", None)
                    if until is None:
                        until = _BUSY.until = started + SHEET_BUSY_SECONDS
                    longer = time.monotonic() + wait <= until
                if attempt >= attempts and not longer:
                    if kind:
                        try:
                            exc._sheet_busy = (kind, code, attempt)
                        except Exception:
                            pass        # an error that takes no mark is shown in its own words
                    raise
                if attempt == attempts and self.on_busy is not None and not getattr(_BUSY, "told", False):
                    _BUSY.told = True
                    try:
                        self.on_busy("Google 試算表暫時沒有回應，正在自動重試，請稍等幾秒。" if kind == "server"
                                     else "連不上 Google 試算表，正在自動重試，請稍等幾秒。")
                    except Exception:
                        pass
                time.sleep(wait)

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

    def _refuse_other_sheet(self, worksheet, config: dict[str, Any], source_row=None) -> None:
        """Nothing is written into a tab that is not a trade sheet. With a
        link to another tab of the book, or to another file, the values
        could not be read, but the balance was still written over whatever
        stood in those cells (2026-12-28). A tab called 主要計算區 is one;
        any other must show a direction in its 方向 cell."""
        title = str(getattr(worksheet, "title", "") or "").strip()
        # (「主要計算區」的副本, Copy of 主要計算區: the tab copied for another account)
        if not title or MAIN_TAB in title or config.get("_worksheet_name_override"):
            return
        columns = config.get("columns", {})
        reference = str(columns.get("direction", "")).strip()
        if not reference or reference.upper() in DIRECTIONS:
            return
        cell = self._target_for_reference(worksheet, config, reference, source_row=source_row)
        # A renamed copy whose direction is empty: its labels still tell.
        labels = {}
        for field, words in (("direction", ("多空", "方向")), ("internal_balance", ("餘額",)),
                             ("internal_lot", ("手數", "倉位"))):
            try:
                row, column = _cell_position(str(columns.get(field, "")).strip())
            except ValidationError:
                continue
            if row > 0:
                labels[_a1_notation(row - 1, column)] = words
        found = self._batch_get_values(worksheet, list(dict.fromkeys((cell, *labels))))
        shown = str(found.get(cell, "")).strip()
        if shown.upper() in DIRECTIONS or sum(
                any(word in str(found.get(place, "")) for word in words) for place, words in labels.items()) >= 2:
            return
        raise NothingWritten(
            f"網址指到的「{title}」分頁看起來不是放交易數值的那一頁"
            f"（方向 {cell} {f'是「{shown[:12]}」' if shown else '是空的'}），所以沒有寫入任何數值。"
            f"請打開正確的分頁（通常叫「{MAIN_TAB}」），從瀏覽器網址列複製網址，"
            "貼到「編輯 → 試算表設定」；如果就是這一頁，請先在那一格選好 多 或 空。")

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
        self._refuse_other_sheet(worksheet, config, source_row)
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
        self._refuse_other_sheet(worksheet, config, source_row)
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
        self._refuse_other_sheet(worksheet, config)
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
