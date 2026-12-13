"""Keep a visible confirmation clickable when asynchronous notices overlap."""
import weakref
import shiboken6
from PySide6.QtCore import QObject, QTimer, Qt
from PySide6.QtWidgets import QApplication


class NoticeOrder(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.notices=weakref.WeakSet()
        self.suspended=weakref.WeakSet()
        self.modal=None
        self.timer=QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

    def add(self, box):
        if box in self.notices:
            return
        self.notices.add(box)
        box.finished.connect(lambda *_: self.suspended.discard(box))
        # Called from the box's showEvent: Qt shows the native window only
        # after that event. Hidden right there, Qt marks the box hidden but
        # Windows still shows its window - an empty frame that nothing
        # paints (the 2026-12-10 「白框」). Decide just after the show.
        QTimer.singleShot(0, self, self.refresh)

    def refresh(self):
        modal=QApplication.activeModalWidget()
        for box in list(self.notices):
            if not shiboken6.isValid(box):
                self.notices.discard(box);self.suspended.discard(box);continue
            if box is modal or box.windowModality()!=Qt.NonModal:
                continue
            if modal is not None and not box.isAncestorOf(modal) and box.isVisible():
                self.suspended.add(box);box.hide()
            elif modal is None and box in self.suspended:
                self.suspended.discard(box);box.show()
        if modal is not None and modal is not self.modal:
            modal.raise_()
            modal.activateWindow()
        self.modal=modal


def register(box):
    app=QApplication.instance()
    if not hasattr(app,'_notice_order'):
        app._notice_order=NoticeOrder(app)
    app._notice_order.add(box)
