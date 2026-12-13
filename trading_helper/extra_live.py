"""側邊快捷: one more 目前持倉 window, for another 方案 (display only).

Opened from the small-window icon in 目前持倉's 方案 list (or by itself, when
顯示設定 says so); dragged on its own; × closes it.
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QToolButton, QVBoxLayout

from .compact_controls import LiveProfileCombo
from .live_pnl_view import LivePnlBar

SIZES = {"small": 0.85, "medium": 1.0, "large": 1.25}
SIZE_LABELS = (("small", "小"), ("medium", "中"), ("large", "大"))
WIDTH = 360


def live_scale(app) -> float:
    """側邊持倉大小 (顯示設定, the same for every 方案)."""
    try:
        return SIZES.get(app._shared_setting("side_live_size", "medium"), 1.0)
    except Exception:
        return 1.0


class LiveHeader:
    """The header + bar of a 目前持倉 window, drawn k times as large."""

    def __init__(self, layout, title, combo, button, bar):
        self.layout, self.title = layout, title
        self.combo, self.button, self.bar = combo, button, bar
        self.scale = 1.0

    def chrome(self) -> int:
        """Height of everything but the bar (48 at 中)."""
        k = self.scale
        return round(8 * k) + round(24 * k) + round(6 * k) + round(10 * k)

    def width(self) -> int:
        return round(WIDTH * self.scale)

    def height(self) -> int:
        return self.chrome() + max(round(128 * self.scale), self.bar.minimumHeight())

    def set_scale(self, k: float) -> None:
        self.scale = k
        self.layout.setContentsMargins(round(14 * k), round(8 * k), round(10 * k), round(10 * k))
        self.layout.setSpacing(round(6 * k))
        self.title.setStyleSheet(f"font-size: {round(13 * k)}px; font-weight: 600;")
        self.combo.set_scale(k)
        side = round(22 * k)
        self.button.setFixedSize(side, side)
        self.button.setStyleSheet(
            "QToolButton{background:transparent;border:none;border-radius:5px;"
            f"color:#c9b8ff;padding:0;font-size:{round(16 * k)}px;}}QToolButton:hover{{background:#2c2540;}}")
        self.bar.set_scale(k)


class ExtraLiveWindow(QFrame):
    def __init__(self, panel, profile):
        super().__init__(panel, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.panel = panel
        self.free_pos = None          # None: docked in the column beside the panel
        self._offset = None
        self._moved = False
        self.setObjectName("extraLiveFlyout")
        self.setWindowTitle("目前持倉")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        layout = QVBoxLayout(self)
        head = QHBoxLayout()
        title = QLabel("目前持倉", self)
        head.addWidget(title)
        # The 方案 name only: this window shows one 方案, no list.
        self.name = LiveProfileCombo(self)
        self.name.drag_passthrough = True
        head.addWidget(self.name, 1, Qt.AlignLeft | Qt.AlignBottom)
        self.close_button = QToolButton(self)
        self.close_button.setObjectName("extraLiveClose")
        self.close_button.setText("×")
        self.close_button.setToolTip("關閉這個持倉視窗")
        self.close_button.clicked.connect(lambda: self.panel.close_extra_live(self.profile))
        head.addWidget(self.close_button)
        layout.addLayout(head)
        self.bar = LivePnlBar(self, compact=True)
        layout.addWidget(self.bar)
        self.parts = LiveHeader(layout, title, self.name, self.close_button, self.bar)
        self.parts.set_scale(live_scale(panel.app))
        self.set_profile(profile)

    def set_profile(self, profile) -> None:
        self.profile = profile
        self.name.show_payload({"profile": profile, "choices": [profile]}, profile)

    def show_value(self, state, card) -> None:
        self.bar.set_state(state)
        self.bar.set_closed(None if state else card)
        self.fit()

    def fit(self) -> None:
        self.setFixedSize(self.parts.width(), self.parts.height())

    def docked(self) -> bool:
        return self.isVisible() and self.free_pos is None and self._offset is None

    # -- dragging: same rules as 目前持倉 (dropped on the panel / ball or a
    # double-click: back in the column; never past a screen edge) ----------
    def place(self) -> None:
        if self.free_pos is None:
            return
        self.fit()
        rect = QRect(self.free_pos, self.size())
        screen = (QGuiApplication.screenAt(rect.center()) or QGuiApplication.screenAt(self.free_pos)
                  or self.panel._valid_screen())
        if screen is None or rect.intersects(self.panel.frameGeometry()):
            self.free_pos = None
            return
        area = screen.availableGeometry()
        x = max(area.left(), min(rect.left(), area.right() - rect.width() + 1))
        y = max(area.top(), min(rect.top(), area.bottom() - rect.height() + 1))
        if QRect(QPoint(x, y), rect.size()).intersects(self.panel.frameGeometry()):
            self.free_pos = None
            return
        self.free_pos = QPoint(x, y)
        self.move(x, y)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press = event.globalPosition().toPoint()
            self._offset, self._moved = self._press - self.pos(), False

    def mouseMoveEvent(self, event):
        if self._offset is None:
            return
        point = event.globalPosition().toPoint()
        if not self._moved and (point - self._press).manhattanLength() \
                < QGuiApplication.styleHints().startDragDistance():
            return
        self._moved = True
        self.move(point - self._offset)

    def mouseReleaseEvent(self, event):
        if self._offset is None:
            return
        self._offset = None
        if self._moved:
            self.free_pos = self.pos()
            self.place()
        self.panel.layout_beside()

    def mouseDoubleClickEvent(self, event):
        self._offset = self.free_pos = None
        self.panel.layout_beside()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(245, 243, 250, 70), 0.7))
        painter.setBrush(QColor("#111116"))
        painter.drawRoundedRect(QRectF(0.35, 0.35, self.width() - 0.7, self.height() - 0.7), 10, 10)
