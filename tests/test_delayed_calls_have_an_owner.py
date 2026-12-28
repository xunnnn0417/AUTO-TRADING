"""A delayed call stops with the window it belongs to (2026-12-28).

``QTimer.singleShot(0, self.method)`` still runs after that window is
deleted. It then touches a deleted label, and PySide goes on painting with
that error pending: an access violation, the whole program gone. With the
window named as the second argument Qt drops the call by itself.
"""
import ast
import unittest
from pathlib import Path

from PySide6.QtCore import QEvent, QTimer
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QApplication, QLabel, QWidget

SOURCE = Path(__file__).resolve().parents[1] / "trading_helper"


class DelayedCallsTests(unittest.TestCase):
    def test_every_delayed_call_names_its_window(self):
        without = []
        for path in sorted(SOURCE.glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if (isinstance(node, ast.Call) and ast.unparse(node.func).endswith("QTimer.singleShot")
                        and len(node.args) < 3 and ast.unparse(node.args[1]) != "loop.quit"):
                    without.append(f"{path.name}:{node.lineno}")
        self.assertEqual(without, [], "write QTimer.singleShot(ms, self, call)")

    def test_the_call_is_dropped_with_its_window(self):
        app = QApplication.instance() or QApplication([])
        seen = []
        for keep in (True, False):
            window = QWidget()
            label = QLabel("x", window)
            QTimer.singleShot(0, window, lambda: seen.append(label.text()))
            if not keep:
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()
            app.processEvents()
        self.assertEqual(seen, ["x"])

    def test_the_calibration_window_closed_at_once(self):
        """The case that ended the program: resized, then deleted, then the delayed call."""
        from trading_helper import gui

        app = QApplication.instance() or QApplication([])
        seen = []

        class Small(gui.CalibrationDialog):
            def __init__(self):                       # only what resizeEvent needs
                gui.ThemedDialog.__init__(self)
                self.result = QLabel("x", self)

            def _position_calibration_status(self):
                seen.append(self.result.height())     # raises when the label is gone

        window = Small()
        window.resize(300, 200)
        window.show()
        app.processEvents()
        self.assertTrue(seen)
        seen.clear()
        gui.CalibrationDialog.resizeEvent(window, QResizeEvent(window.size(), window.size()))
        window.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
        self.assertEqual(seen, [])


if __name__ == "__main__":
    unittest.main()
