"""Offline URL-to-worksheet selection tests; no Google API calls."""
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from trading_helper.sheets import (
    MISSING_SPREADSHEET_URL_MESSAGE, SheetReader, _csv_export_url,
    spreadsheet_gid_from_url,
)
from trading_helper.models import ValidationError


class SpreadsheetUrlGidTests(unittest.TestCase):
    def test_reads_gid_from_query_or_fragment(self):
        self.assertEqual(
            spreadsheet_gid_from_url(
                "https://docs.google.com/spreadsheets/d/book/edit?gid=1234"
            ),
            "1234",
        )
        self.assertEqual(
            spreadsheet_gid_from_url(
                "https://docs.google.com/spreadsheets/d/book/edit#gid=5678"
            ),
            "5678",
        )
        self.assertEqual(
            spreadsheet_gid_from_url(
                "https://docs.google.com/spreadsheets/d/book/edit#gid=not-a-number"
            ),
            "",
        )

    def test_csv_export_uses_gid_in_url_before_legacy_setting(self):
        self.assertEqual(
            _csv_export_url(
                "https://docs.google.com/spreadsheets/d/book/edit#gid=5678",
                "1234",
            ),
            "https://docs.google.com/spreadsheets/d/book/export?format=csv&gid=5678",
        )

    @staticmethod
    def _book(*tabs):
        """An offline workbook: tabs are (id, title); counts every opening."""
        tabs = [SimpleNamespace(id=tab_id, title=title) for tab_id, title in tabs]
        spreadsheet = MagicMock()
        spreadsheet.worksheets.return_value = tabs
        client = MagicMock()
        client.open_by_url.return_value = spreadsheet
        gspread = SimpleNamespace(
            service_account=MagicMock(return_value=client),
            exceptions=SimpleNamespace(WorksheetNotFound=type("WorksheetNotFound", (Exception,), {})),
        )
        return gspread, spreadsheet, tabs

    def test_service_account_selects_worksheet_gid_from_url(self):
        gspread, spreadsheet, tabs = self._book((1, "Old tab name"), (1745982444, "主要計算區"))
        config = {
            "service_account_file": "offline-test.json",
            "spreadsheet_url": (
                "https://docs.google.com/spreadsheets/d/book/edit#gid=1745982444"
            ),
            "worksheet": "Old tab name",
        }

        with patch.dict(sys.modules, {"gspread": gspread}):
            found = SheetReader()._open_gspread_worksheet(config)

        self.assertIs(found, tabs[1])
        spreadsheet.worksheets.assert_called_once_with()

    def test_other_tabs_of_an_opened_workbook_need_no_new_opening(self):
        gspread, spreadsheet, tabs = self._book((7, "主要計算區"), (8, "運算區"))
        config = {"mode": "service_account", "service_account_file": "offline-test.json",
                  "spreadsheet_url": "https://docs.google.com/spreadsheets/d/book/edit#gid=7"}
        reader = SheetReader()
        with patch.dict(sys.modules, {"gspread": gspread}):
            reader.prewarm(config, ("運算區", "主要計算區"))
            # A later switch to this 方案: every tab is already open.
            self.assertIs(reader._open_gspread_worksheet(config), tabs[0])
            self.assertIs(reader._open_gspread_worksheet(
                {**config, "worksheet": "運算區", "_worksheet_name_override": True}), tabs[1])
        self.assertEqual(gspread.service_account.call_count, 1)
        self.assertEqual(spreadsheet.worksheets.call_count, 1)
        with patch.dict(sys.modules, {"gspread": gspread}):
            reader.prewarm({**config, "mode": "csv"}, ("運算區",))   # never opens CSV sheets
        self.assertEqual(gspread.service_account.call_count, 1)

    def test_a_tab_missing_from_the_list_is_looked_up_again_once(self):
        gspread, spreadsheet, tabs = self._book((7, "主要計算區"))
        config = {"service_account_file": "offline-test.json",
                  "spreadsheet_url": "https://docs.google.com/spreadsheets/d/book/edit#gid=7"}
        reader = SheetReader()
        with patch.dict(sys.modules, {"gspread": gspread}):
            reader._open_gspread_worksheet(config)
            new_tab = SimpleNamespace(id=9, title="新分頁")
            spreadsheet.worksheets.return_value = [*tabs, new_tab]   # added later
            self.assertIs(reader._open_gspread_worksheet(
                {**config, "worksheet": "新分頁", "_worksheet_name_override": True}), new_tab)
            for missing in ({**config, "worksheet": "沒有", "_worksheet_name_override": True},
                            {**config, "spreadsheet_url": config["spreadsheet_url"][:-1] + "99"}):
                with self.subTest(missing=missing), self.assertRaises(ValidationError):
                    reader._open_gspread_worksheet(missing)
        self.assertEqual(spreadsheet.worksheets.call_count, 4)

    def test_missing_url_has_clear_next_step_before_google_api_call(self):
        reader = SheetReader()
        config = {
            "mode": "service_account",
            "spreadsheet_url": "  ",
            "service_account_file": "offline-test.json",
        }

        with patch.object(
            reader, "_fetch_gspread", side_effect=AssertionError("API was called")
        ) as fetch:
            with self.assertRaises(ValidationError) as caught:
                reader._fetch_rows(config)

        self.assertEqual(str(caught.exception), MISSING_SPREADSHEET_URL_MESSAGE)
        self.assertIn("試算表設定", str(caught.exception))
        fetch.assert_not_called()

    def test_open_gspread_worksheet_rejects_missing_url_before_import(self):
        reader = SheetReader()
        config = {"spreadsheet_url": "", "service_account_file": "unused.json"}

        with patch.dict(sys.modules, {"gspread": None}):
            with self.assertRaises(ValidationError) as caught:
                reader._open_gspread_worksheet(config)

        self.assertEqual(str(caught.exception), MISSING_SPREADSHEET_URL_MESSAGE)

    def test_internal_supplementary_tab_can_override_url_gid_by_name(self):
        gspread, spreadsheet, tabs = self._book((1745982444, "主要計算區"), (5, "Progress tab"))
        config = {
            "service_account_file": "offline-test.json",
            "spreadsheet_url": (
                "https://docs.google.com/spreadsheets/d/book/edit#gid=1745982444"
            ),
            "worksheet": "Progress tab",
            "_worksheet_name_override": True,
        }

        with patch.dict(sys.modules, {"gspread": gspread}):
            found = SheetReader()._open_gspread_worksheet(config)

        self.assertIs(found, tabs[1])


if __name__ == "__main__":
    unittest.main()
