"""2026-12-10 「白框」: a non-modal notice (已到獲利目標) shown while a modal
dialog (開啟平台) was open got hidden inside its own showEvent. Qt marked it
hidden, but Windows still showed its window: an empty frame on screen."""
from __future__ import annotations

import time
import unittest

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog

from trading_helper.gui import ThemedMessageBox


class NoticeUnderModalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def pump(self, rounds=10):
        for _ in range(rounds):
            self.app.processEvents()
            time.sleep(0.01)

    def test_notice_waits_unseen_behind_a_modal_then_shows(self):
        modal = QDialog()
        modal.setWindowModality(Qt.ApplicationModal)
        modal.show()
        self.pump()
        box = ThemedMessageBox(None)
        box.setWindowModality(Qt.NonModal)
        box.setWindowTitle("今日獲利目標已達成")
        box.setText("方案：測試\n本方案今日交易已完成，無須繼續進場。")
        box.addButton("確認", ThemedMessageBox.AcceptRole)
        box.show()
        self.pump()
        self.assertFalse(box.isVisible())
        self.assertFalse(box.windowHandle().isVisible())   # no empty frame
        modal.close()
        self.pump(30)
        self.assertTrue(box.isVisible())
        self.assertTrue(box.windowHandle().isVisible())
        box.close()


if __name__ == "__main__":
    unittest.main()
