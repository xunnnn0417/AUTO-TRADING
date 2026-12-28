"""「一步一步教我設定」 of 試算表設定 (使用者 2026-12-28)."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QPushButton, QWidget
from trading_helper import gui, sheet_setup_guide as guide_module
from trading_helper.sheet_setup_guide import KEY_STEP, SHARE_STEP, STEPS, URL_STEP, SheetSetupGuide, newest_key

EMAIL = "lab@synthetic.example.invalid"
SHEET = "https://docs.google.com/spreadsheets/d/synthetic-sheet/edit?gid=42#gid=42"


class GuideCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for change in (patch.object(gui, "ConfigStore", lambda: gui_store(self.folder)),
                       patch.object(gui, "ProfileStore", lambda config, kind=gui.ProfileStore: kind(
                           config, path=self.folder / "profiles.json")),
                       patch.object(gui.WindowController, "warm_ocr", return_value=None),
                       patch.object(gui.TradingHelperApp, "read_sheet", lambda _app: None),
                       patch.object(guide_module.QStandardPaths, "writableLocation", return_value=str(self.folder))):
            change.start()
            self.addCleanup(change.stop)
        self.w = gui.TradingHelperApp()
        self.addCleanup(self.w.deleteLater)
        self.settings = gui.SettingsDialog(self.w)
        self.addCleanup(self.settings.deleteLater)
        for name in ("service_account_file", "spreadsheet_url"):
            self.settings.sheet_fields[name].setText("")

    def key(self, name="key.json", **more):
        path = self.folder / name
        path.write_text(json.dumps({"type": "service_account", "client_email": EMAIL,
                                    "private_key": "made up", **more}), encoding="utf-8")
        return path

    def guide(self):
        guide = SheetSetupGuide(self.settings, gui._service_account_email)
        self.addCleanup(guide.deleteLater)
        return guide

    def field(self, name="service_account_file"):
        return self.settings.sheet_fields[name].text()

    @staticmethod
    def drop(window, *paths):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        enter = QDragEnterEvent(window.rect().center(), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        enter.ignore()
        window.dragEnterEvent(enter)
        if enter.isAccepted():
            window.dropEvent(QDropEvent(QPointF(window.rect().center()), Qt.CopyAction, mime,
                                        Qt.LeftButton, Qt.NoModifier))
        return enter.isAccepted()


def gui_store(folder):
    from trading_helper.config import ConfigStore
    return ConfigStore(folder / "config.json")


class StepTests(GuideCase):
    def test_every_step_opens_its_own_page(self):
        guide = self.guide()
        for index, (_title, text, link, _todo, _done) in enumerate(STEPS):
            buttons = [b for b in guide.pages.widget(index).findChildren(QPushButton) if text and b.text() == text]
            self.assertEqual(len(buttons), 1 if link else 0, index)
            for button in buttons:
                with patch.object(guide_module.QDesktopServices, "openUrl") as opened:
                    button.click()
                opened.assert_called_once_with(QUrl(link))
        self.assertEqual([bool(step[2]) for step in STEPS], [True, True, True, True, False, True, False])

    def test_it_starts_where_there_is_something_to_do(self):
        self.assertEqual(self.guide().pages.currentIndex(), 0)
        self.settings.sheet_fields["service_account_file"].setText(str(self.key()))
        self.assertEqual(self.guide().pages.currentIndex(), SHARE_STEP)

    def test_a_step_that_is_not_done_cannot_be_passed(self):
        guide = self.guide()
        guide.go(KEY_STEP)
        self.assertFalse(guide.next.isEnabled())
        guide.take(str(self.key()))
        self.assertTrue(guide.next.isEnabled())
        guide.go(URL_STEP)
        self.assertFalse(guide.next.isEnabled())
        for wrong in ("abc", "https://docs.google.com/spreadsheets/d/synthetic-sheet/edit?usp=sharing",
                      "https://docs.google.com/spreadsheets/d/e/synthetic/pubhtml?gid=42"):
            guide.url.setText(wrong)
            self.assertFalse(guide.next.isEnabled(), wrong)
        guide.url.setText(SHEET)
        self.assertTrue(guide.next.isEnabled())
        self.assertEqual(self.field("spreadsheet_url"), SHEET)

    def test_the_example_names_are_ones_google_takes(self):
        # A project name has 4-30 letters or digits, an account id 6-30.
        project, account = "".join(STEPS[0][3]), "".join(STEPS[2][3])
        self.assertIn("<b>LAB sheet</b>", project)
        self.assertIn("至少 4 個字", project)
        self.assertIn("<b>lab-sheet</b>", account)

    def test_a_key_file_that_is_gone_is_named(self):
        self.settings.sheet_fields["service_account_file"].setText(str(self.folder / "gone.json"))
        guide = self.guide()
        self.assertEqual(guide.pages.currentIndex(), KEY_STEP)
        self.assertIn("gone.json", guide.key_note.text())
        guide.go(URL_STEP)
        self.assertIn("第 5 步", guide.url_note.text())

    def test_the_address_to_share_with_is_copied(self):
        guide = self.guide()
        guide.go(SHARE_STEP)
        self.assertFalse(guide.copy_email.isEnabled())
        guide.take(str(self.key()))
        self.assertEqual(guide.email.text(), EMAIL)
        guide.copy_email.click()
        self.assertEqual(QApplication.clipboard().text(), EMAIL)


class KeyFileTests(GuideCase):
    def test_a_key_dropped_on_either_window_is_taken(self):
        key = self.key()
        for window in (self.guide(), self.settings):
            self.settings.sheet_fields["service_account_file"].setText("")
            self.assertTrue(self.drop(window, key))
            self.assertEqual(Path(self.field()), key)
            self.assertEqual(self.settings.credential_email.text(), EMAIL)

    def test_guide_closed_half_way_says_the_key_is_not_saved(self):
        note, before = self.settings.account_note, self.settings.account_note.text()
        with patch("trading_helper.sheet_setup_guide.SheetSetupGuide.run", lambda _guide: False):    # no Mock: PySide crashes on one in a class
            self.settings._show_service_account_help()            # looked at it only
            self.assertEqual(note.text(), before)
            self.settings.sheet_fields["service_account_file"].setText(str(self.key()))
            self.settings._show_service_account_help()
        self.assertIn("還沒儲存", note.text())
        self.settings.draft["sheet"]["service_account_file"] = self.field()     # 「儲存」
        self.settings._say_unsaved_key()
        self.assertEqual(note.text(), before)

    def test_another_file_replaces_nothing(self):
        used = str(self.key())
        self.settings.sheet_fields["service_account_file"].setText(used)
        wrong = self.folder / "client.json"
        wrong.write_text('{"installed": {"client_id": "made up"}}', encoding="utf-8")
        guide = self.guide()
        self.drop(guide, wrong)
        self.assertEqual(self.field(), used)
        self.assertIn("不是服務帳戶的金鑰", guide.key_note.text())
        self.drop(guide, Path(used))              # the right one, already in use
        self.assertIn("已放進來", guide.key_note.text())
        with patch.object(gui.QMessageBox, "warning") as told:
            self.drop(self.settings, wrong)
        told.assert_called_once()
        self.assertEqual(self.field(), used)

    def test_two_files_a_folder_or_text_are_not_taken(self):
        one, two = self.key("a.json"), self.key("b.json")
        for window in (self.guide(), self.settings):
            self.assertFalse(self.drop(window, one, two))
            self.assertFalse(self.drop(window, self.folder))
        self.assertEqual(self.field(), "")

    def test_the_link_of_a_sheet_can_be_dropped_too(self):
        for window in (self.guide(), self.settings):
            self.settings.sheet_fields["spreadsheet_url"].setText("old")
            mime = QMimeData()
            mime.setText(SHEET)
            window.dropEvent(QDropEvent(QPointF(5, 5), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
            self.assertEqual(self.field("spreadsheet_url"), SHEET)

    def test_no_box_in_the_way_takes_the_file_instead(self):
        # Windows gives a drop to the innermost widget that takes drops.
        guide = self.guide()
        for window, part in ((guide, guide), (self.settings, self.settings.settings_tabs.widget(0))):
            self.assertTrue(window.acceptDrops())
            self.assertEqual([child.objectName() or type(child).__name__
                              for child in part.findChildren(QWidget) if child.acceptDrops()], [])

    def test_the_key_just_downloaded_is_found(self):
        old, new = self.key("old.json"), self.key("new.json")
        os.utime(old, (time.time() - 9000,) * 2)
        (self.folder / "other.json").write_text('{"type": "authorized_user"}', encoding="utf-8")
        (self.folder / "broken.json").write_text("{", encoding="utf-8")
        (self.folder / "list.json").write_text("[]", encoding="utf-8")
        self.assertEqual(newest_key(str(self.folder)), new)
        guide = self.guide()
        guide.go(KEY_STEP)
        self.assertFalse(guide.found.isHidden())
        self.assertIn("new.json", guide.found_label.text())
        self.assertEqual(self.field(), "")            # found, not taken without a press
        guide.found.click()
        self.assertEqual(Path(self.field()), new)
        self.assertTrue(guide.found.isHidden())
        self.assertIsNone(newest_key(str(self.folder / "no such folder")))

    def test_the_download_is_looked_for_only_on_its_step(self):
        guide = self.guide()
        self.assertFalse(guide._look.isActive())
        guide.go(KEY_STEP)
        self.assertTrue(guide._look.isActive())
        guide.go(SHARE_STEP)
        self.assertFalse(guide._look.isActive())


class OnlyThisWindowOnTopTests(GuideCase):
    def run_guide(self, answer, main_on_top=False):
        self.w.setWindowFlag(Qt.WindowStaysOnTopHint, main_on_top)
        placed, during = [], []

        def shown(guide):
            during.append((list(placed), bool(guide.windowFlags() & Qt.WindowStaysOnTopHint), guide.parentWidget()))
            answer(guide)
            return guide.result()
        with patch.object(guide_module, "keep_on_top", lambda window, on: placed.append((window, on))), \
                patch.object(SheetSetupGuide, "exec", shown), patch.object(gui.SettingsDialog, "save") as save:
            self.settings._show_service_account_help()
        return placed, during[0], save

    def test_the_windows_under_it_let_go_and_come_back(self):
        placed, (before, on_top, owner), save = self.run_guide(lambda guide: guide.reject())
        self.assertEqual(before, [(self.settings, False)])
        self.assertTrue(on_top)
        self.assertIsNone(owner)                      # an owner would come up with it
        self.assertEqual(placed, [(self.settings, False), (self.settings, True)])
        save.assert_not_called()

    def test_lab_kept_on_top_lets_go_too(self):
        placed, _during, _save = self.run_guide(lambda guide: guide.reject(), main_on_top=True)
        self.assertEqual(placed, [(self.settings, False), (self.w, False), (self.w, True), (self.settings, True)])

    def test_finishing_saves_and_closing_does_not(self):
        disk = (self.folder / "config.json").read_bytes() if (self.folder / "config.json").exists() else b""

        def finish(guide):
            guide.take(str(self.key()))
            guide.go(URL_STEP)
            guide.url.setText(SHEET)
            guide.next.click()
        _placed, _during, save = self.run_guide(finish)
        save.assert_called_once()
        self.assertTrue(self.settings.read_after_save)
        self.assertEqual((self.field("spreadsheet_url"), Path(self.field()).name), (SHEET, "key.json"))
        now = (self.folder / "config.json").read_bytes() if (self.folder / "config.json").exists() else b""
        self.assertEqual(now, disk)                   # only 「儲存」 of the settings window writes

    def test_closing_it_does_not_leave_the_link_emptied(self):
        self.settings.sheet_fields["spreadsheet_url"].setText(SHEET)

        def empty_and_close(guide):
            guide.url.clear()
            guide.reject()
        self.run_guide(empty_and_close)
        self.assertEqual(self.field("spreadsheet_url"), SHEET)

    def test_the_same_tab_written_differently_is_no_new_sheet(self):
        # 「儲存」 puts the cTrader way of typing back for a new link.
        for typed, saved in ((SHEET.replace("edit?gid=42#gid=42", "edit?usp=sharing#gid=42"), SHEET),
                             (SHEET.replace("42", "43"), SHEET.replace("42", "43")),
                             (SHEET.replace("synthetic-sheet", "another"), SHEET.replace("synthetic-sheet", "another"))):
            self.settings.sheet_fields["service_account_file"].setText(str(self.key()))
            self.settings.sheet_fields["spreadsheet_url"].setText(SHEET)

            def finish(guide):
                guide.go(URL_STEP)
                guide.url.setText(typed)
                guide.next.click()
            self.run_guide(finish)
            self.assertEqual(self.field("spreadsheet_url"), saved)

    def test_finishing_it_reads_the_sheet_again_even_when_nothing_changed(self):
        # The sheet may just have been shared: the page went on showing the error.
        for again in (True, False):
            class Dialog:
                read_after_save = again

                def __init__(self, _app):
                    pass

                def exec(self):
                    return gui.QDialog.Accepted
            with patch.object(gui, "SettingsDialog", Dialog), patch.object(self.w, "read_sheet") as read:
                self.w.open_settings()
            self.assertEqual(read.call_count, int(again))

    def test_the_file_window_opened_from_it_is_above_it(self):
        guide = self.guide()
        dialog, _picker = self.settings._create_service_account_file_dialog(guide)
        self.addCleanup(dialog.deleteLater)
        self.assertIs(dialog.parentWidget(), guide)
        self.assertTrue(dialog.windowFlags() & Qt.WindowStaysOnTopHint)

    def test_the_phone_is_told_to_do_it_on_the_computer(self):
        self.assertTrue(self.guide().property("desktopOnly"))


if __name__ == "__main__":
    unittest.main()
