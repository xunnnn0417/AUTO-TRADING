from __future__ import annotations

import copy
import math
import hashlib
import json
import os
import re
import sys
import threading
import time
import webbrowser
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable

import shiboken6
from PySide6.QtCore import QEvent, QEventLoop, QObject, QPoint, QRect, QTimer, Qt, Signal, QSize, QPointF, QRectF, QStringListModel, QSignalBlocker
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QCloseEvent,
    QIcon,
    QPainter,
    QPalette,
    QPixmap,
    QPen,
    QKeySequence,
    QShortcut,
    QStandardItem,
    QStandardItemModel,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCompleter,
    QButtonGroup,
    QCheckBox,
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QLayout,
    QListView,
    QMainWindow,
    QMenu,
    QMessageBox as QtMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy, QSpacerItem,
    QSpinBox,
    QStackedWidget,
    QTabWidget,
    QTabBar,
    QTextBrowser,
    QStyledItemDelegate,
    QStyle,
    QStyleOptionComboBox,
    QStylePainter,
    QStyleOptionViewItem,
    QToolButton,
    QVBoxLayout,
    QWidgetAction,
    QWidget,
)

from .automation import (
    PlatformAutomation, CTraderDecimalInputSuggestion, ContractConverted,
)
from .sheet_preferences import (
    PRODUCT_SETTING, TRADE_RULES, product_label, read_trade_settings, redraw_expected_sl,
    write_trade_setting,
)
from .auto_entry import (
    AutoEntryJournal, AutoEntryWorkflow, RecoveryRequired,
    DuplicateEntryDecisionRequired,
)
from .phase_timing_report import LocalPhaseTimingStore, timed_call, timed_operation
from .demo_broker_port import DemoUiBrokerPort
from .entry_status_report import (
    build_entry_status_report, summarize_interruption_reason,
)
from .expected_sl_adjustment import (
    choose_repeat_adjustment, choose_widened_sl, random_repeat_adjustment_range, rule_numbers,
    widened_sl_range,
)
from .config import APP_DIR
from .rest_close_retry import LOOK_AHEAD, RestCloseRetry
from .waiting_text import set_waiting_label
from . import crash_log
from . import random_targets
from .field_detection import inspect_uia_window
from .calibration_scan import CT_ENGLISH, CT_OPEN_PANEL, MT5_LANGUAGE, Candidate as ScanCandidate, ScanReport, inspect_all_targets
from .bulk_close_calibration import (
    targets as bulk_close_targets, is_bulk_key as is_bulk_close_key,
    inspect_bulk_targets, open_mt5_context, platform_windows as bulk_platform_windows,
    hover_mt5_bulk_actions, find_mt5_menu_item, last_mt5_menu_items,
    ctrader_account_type, find_ctrader_confirmation, ctrader_close_all_rect, NO_BULK_MENU,
)
from .calibration_confirm import (
    CalibrationConfirmationError, candidate_calibration_points,
    save_confirmed_points,
)
from .post_entry_scan import PostEntryReport, POST_ENTRY_TARGETS, inspect_post_entry
from .position_calibration import (
    POSITION_GRID_KEYS, POSITION_EDIT_KEYS,
    scan_position_grid, select_broker_main_window,
    select_modify_dialog, scan_open_modify_dialog,
)
from .ui_inspector import (
    CandidateOutline, CandidatePointMarker, hover_snapshot, process_id_for_window,
)
from .config import (
    ConfigStore, DEFAULT_CONFIG, ProfileStore, ctrader_learned, ctrader_mode_for_profile,
    set_ctrader_learned, set_ctrader_mode_for_profile,
)
from .test_mode import effective_test_symbol
from .margin_check import (
    DAY_HIGH_PRICE, MARGIN_SHEET_REFERENCES, LiveQuote, after_entry_message, block_message,
    check_margin, mt5_quote_factory, percent_text, read_ctrader_day_high,
)
from .models import InvalidInternalTakeProfit, NothingWritten, TradeInstruction, ValidationError, without_commas
from . import fill_progress
from .automation import REQUIRED_POINTS
from .sheets import (
    MISSING_SPREADSHEET_URL_MESSAGE, SheetReader, plain_sheet_error, plain_sheet_link, sheet_place,
    spreadsheet_gid_from_url,
)
from .trading_day import trading_day_key
from .compact_controls import SmallDisclosureButton
from . import platform_launch
from .ui_theme import (
    DIALOG_THEME, FILE_CHOOSER_THEME, MAIN_THEME, install_checkmark_only_indicator, themed_icon,
)
from .delayed_help import DelayedHoverHelp
from .calibration_status import completion
from .progress_ruler import (
    AccountRuler, SHEET_RULER_REFERENCES, SHEET_NORMAL_TRADE_REFERENCES, account_size_note,
    calculate_ruler_from_sheet, decimal_value, is_size_note, money,
)
from .window_chrome import (
    ClearButtonLineEdit, CompactTitleBar, FramelessNativeMixin,
    ThemedDialog, WindowChromeButton,
)
from .windows import (
    CTRADER_MAIN_TITLE,
    mt5_title_account,
    windows_scale,
    AutomationError,
    EmergencyController,
    EmergencyStopped,
    WindowController,
    WindowInfo,
    operation_busy,
    platforms_on_top,
    release_left_on_top,
)
from . import windows as _windows_module


class _CalibrationAbort:
    """Per-calibration stop flag; also usable as a WindowController's
    emergency object (MT5 bulk-close capture right-clicks through one)."""

    def __init__(self):
        self.event = threading.Event()

    def stop(self) -> None:
        self.event.set()

    def guard(self) -> None:
        if self.event.is_set():
            raise EmergencyStopped("已取消本次校準。")


PLATFORMS = ("cTrader", "MT5")
# Extra 場內／場外 choices: 其他裝置 = that side is traded by hand on another
# device (this computer only assists); 無 = that side does not exist.
SIDE_OTHER = "其他裝置"
SIDE_NONE = "無"


def platform_index(combo, text) -> int:
    """Index of a saved platform; blank never matches the separator row."""
    return combo.findText(text) if str(text or "").strip() else -1
APP_BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
APP_ICON = APP_BASE / "assets" / "app.ico"


def _service_account_email(path: str | Path) -> str:
    """Return only the public client email from a local service key file."""
    try:
        content = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return ""
    if not isinstance(content, dict):
        return ""
    return str(content.get("client_email", "")).strip()


# ("position_close_button", "已進場持倉平倉按鈕") is hidden on both platforms
# (使用者 2026-12-28): 平倉 uses the 「全關」 fields. A place saved before stays
# in the settings. To show the row again: put the pair back in both lists here
# and the key in position_calibration.POSITION_GRID_KEYS.
MT5_TARGETS = [
    ("positions_entry_price", "已進場持倉成交價"),
    ("new_order_button", "新訂單按鈕"),
    ("lot_input", "交易量輸入欄"),
    ("bid_price_left", "左側報價 Bid（賣價）"),
    ("ask_price_right", "右側報價 Ask（買價）"),
    ("trade_tab", "MT5 交易分頁"),
    ("sl_input", "止損價格輸入欄"),
    ("tp_input", "止盈價格輸入欄"),
    ("order_submit_buy", "Buy 市價送單鍵"),
    ("order_submit_sell", "Sell 市價送單鍵"),
    ("position_modify_confirm", "套用持倉 SL／TP"),
    ("position_sl_input", "持倉止損價格"),
    ("position_tp_input", "持倉止盈價格"),
    ("position_order_lot", "已進場持倉手數"),
    ("position_order_row", "持倉列表 SL 欄"),
]
CALIBRATION_TARGETS = {
    "GooeyTrade": [
        ("account_number", "帳號數字位置"),
        ("lot_input", "倉位／手數輸入欄"),
        ("sl_checkbox", "止損啟用勾選框"),
        ("sl_input", "止損點數輸入欄"),
        ("tp_checkbox", "止盈啟用勾選框"),
        ("tp_input", "止盈點數輸入欄"),
        ("buy_button", "買入方向按鈕"),
        ("sell_button", "賣出方向按鈕"),
        ("positions_entry_price", "持倉成交價"),
        ("position_sl_input", "持倉修改視窗的止損價格輸入欄"),
        ("position_tp_input", "持倉修改視窗的止盈價格輸入欄"),
        ("position_order_lot", "已進場持倉手數"),
        ("position_order_row", "持倉列表 TP 欄"),
    ],
    "cTrader": [
        ("account_number", "帳號數字位置"),
        ("lot_input", "倉位／手數輸入欄"),
        ("sl_checkbox", "止損啟用勾選框"),
        ("sl_input", "止損點數輸入欄"),
        ("tp_checkbox", "止盈啟用勾選框"),
        ("tp_input", "止盈點數輸入欄"),
        ("buy_button", "買入方向選擇鍵，不會送單"),
        ("sell_button", "賣出方向選擇鍵，不會送單"),
        ("order_submit_button", "確認進場送單鍵"),
        ("positions_entry_price", "持倉成交價"),
        ("position_sl_input", "持倉止損價格"),
        ("position_tp_input", "持倉止盈價格"),
        ("position_order_lot", "已進場持倉手數"),
        ("position_order_row", "持倉列表 TP 欄"),
        ("position_modify_confirm", "套用持倉 SL／TP"),
    ],
    "MT5": MT5_TARGETS,
    "BYBIT MT5": MT5_TARGETS,
    "原版MT5": MT5_TARGETS,
    "TradingView": [
        ("auto_scale_button", "自動適應價格按鈕"),
        ("long_tool", "多頭部位工具"),
        ("short_tool", "空頭部位工具"),
        ("position_placement", "部位放置／雙擊位置"),
        ("entry_input", "部位進場價輸入欄"),
        ("sl_input", "部位止損價輸入欄"),
        ("tp_input", "部位止盈價輸入欄"),
        ("confirm_button", "部位設定確認按鈕"),
    ],
}


for _bulk_platform in ('cTrader', 'MT5', 'BYBIT MT5', '原版MT5'):
    CALIBRATION_TARGETS[_bulk_platform] = list(CALIBRATION_TARGETS[_bulk_platform]) + list(bulk_close_targets(_bulk_platform))


def _left_button_down() -> bool:
    """Read-only: is the physical left mouse button held right now?"""
    import ctypes
    return bool(ctypes.WinDLL("user32").GetAsyncKeyState(0x01) & 0x8000)


def side_origin_panel(parent=None):
    """The side panel when the current action came from it, else None.

    Messages caused by something pressed in the side panel are shown at the
    side panel's edge instead of the middle of the screen - also answers
    that come back later (sheet updated, read done): the panel was the last
    window used and the message belongs to the main window (parent).
    """
    try:
        active = QApplication.activeWindow()
        for widget in QApplication.topLevelWidgets():
            panel = getattr(widget, "side_panel", None)
            if panel is None or not isinstance(panel, QWidget):
                continue
            from_panel = active is not None and (active is panel or active.parentWidget() is panel)
            later = (getattr(widget, "_side_last_origin", False) is True
                     and parent is not None and parent.window() is widget)
            if (getattr(widget, "_side_fill_active", False) is True
                    or getattr(widget, "_side_action_active", False) is True
                    or from_panel or later):
                return panel
    except Exception:
        return None
    return None


def side_started(app) -> bool:
    """The run that just ended was started in 側邊快捷. Its own end shows
    the main window again, minimised, and that showEvent clears
    _side_fill_active - so its questions (重複進場, 再填入兩邊, 換算手數)
    also look at _side_last_origin, kept until the main window is used."""
    return (getattr(app, "_side_fill_active", False) is True
            or getattr(app, "_side_last_origin", False) is True)


def run_as_side(app, side: bool, launch) -> None:
    """launch(); a run started again from a side-panel run's question is a
    side-panel run too: the main window stays away and its 快訊 shows at the
    bottom of the screen, not under the main window's 帳號進度
    (使用者 2026-12-16)."""
    if not side:
        launch()
        return
    app._side_fill_active = True
    try:
        launch()
    finally:
        if not app._active_tasks and not app._fill_waiting_for_sheet:
            app._side_fill_active = False


BESIDE_GAP = 8


def panel_flyouts(panel) -> list:
    """The side panel's own open windows (目前持倉, every extra one, ...)."""
    found = [getattr(panel, name, None) for name in ("live_flyout", "event_flyout", "warning_flyout")]
    extra = getattr(panel, "extra_live", None)
    found += list(extra.values()) if isinstance(extra, dict) else []
    return [flyout for flyout in found if flyout is not None and flyout.isVisible()]


def beside_panel_obstacles(panel, exclude=None) -> list:
    """What a popup beside the side panel must not cover: the panel, its
    open 目前持倉 / 重大事件 / 警示 panels (wherever they were dragged), and
    every other popup already placed beside it (notices, 重大消息)."""
    rects = [panel.frameGeometry()]
    rects += [flyout.frameGeometry() for flyout in panel_flyouts(panel)]
    for widget in QApplication.topLevelWidgets():
        if (widget is not exclude and widget.isVisible()
                and getattr(widget, "_beside_side_panel", False) is True):
            rects.append(widget.frameGeometry())
    return rects


def beside_panel_position(size, panel, *, exclude=None) -> QPoint:
    """Top-left for a popup of `size` left of the side panel, touching
    nothing in beside_panel_obstacles. Popups stack from the panel's top
    edge downwards, each right under the one before; a column that is full
    continues in a column further left."""
    frame = panel.frameGeometry()
    screen = QApplication.screenAt(frame.center()) or QApplication.primaryScreen()
    area = screen.availableGeometry()
    gap = BESIDE_GAP
    width, height = size.width(), size.height()
    obstacles = beside_panel_obstacles(panel, exclude)
    top = max(area.top() + gap, min(frame.top(), area.bottom() - height - gap))

    def free(x: int, y: int) -> bool:
        if y + height > area.bottom() - gap + 1:
            return False
        rect = QRect(x, y, width, height).adjusted(-gap // 2, -gap // 2, gap // 2, gap // 2)
        return not any(rect.intersects(other) for other in obstacles)

    # Open 目前持倉 / 重大事件 next to the panel count as part of it: the
    # popups make one column left of them (a flyout dragged away does not).
    edge = frame.left()
    flyouts = [flyout.frameGeometry() for flyout in panel_flyouts(panel)]
    moved = True
    while moved:
        moved = False
        for rect in flyouts:
            if rect.left() < edge <= rect.right() + 1 + 3 * gap:
                edge, moved = rect.left(), True
    right = edge - gap - width
    for _column in range(4):
        x = max(area.left() + gap, right)
        ys = sorted({top} | {other.bottom() + 1 + gap for other in obstacles
                             if other.bottom() + 1 + gap >= top})
        for y in ys:                                # topmost free place first
            if free(x, y):
                return QPoint(x, y)
        # This column is full: the next column left of everything here.
        column = [r for r in obstacles if r.right() >= x and r.left() < frame.left()]
        if not column or x <= area.left() + gap:
            break
        right = min(r.left() for r in column) - gap - width
    return QPoint(max(area.left() + gap, frame.left() - gap - width), top)


_BESIDE_ORDER = [0]


def place_beside_side_panel(box, panel) -> None:
    """Put a popup just left of the side panel, never on top of the panel's
    open 目前持倉 / 重大事件 or another popup that is already beside it:
    the panel lays them out in one column (目前持倉, notices, 重大事件)."""
    try:
        box.adjustSize()
        if not getattr(box, "_beside_side_panel", False):
            _BESIDE_ORDER[0] += 1
            box._beside_order = _BESIDE_ORDER[0]
        box._beside_side_panel = True
        box._beside_panel_owner = panel
        if hasattr(panel, "layout_beside"):
            panel.layout_beside(extra=box)
        else:
            box.move(beside_panel_position(box.frameGeometry().size(), panel, exclude=box))
    except Exception:
        pass


def _message_icon_pixmap(glyph: str, fill: str, edge: str, ink: str, size: int = 30) -> QPixmap:
    """Round message icon; the glyph is centred on its ink, not its font box."""
    from PySide6.QtGui import QFont, QFontMetricsF
    scale = 2
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.transparent)
    pixmap.setDevicePixelRatio(scale)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor(edge), 1))
    painter.setBrush(QColor(fill))
    painter.drawEllipse(QRectF(0.5, 0.5, size - 1, size - 1))
    font = QFont("Segoe UI")
    font.setPixelSize(18)
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QColor(ink))
    box = QFontMetricsF(font).tightBoundingRect(glyph)
    painter.drawText(QPointF(size / 2 - box.center().x(), size / 2 - box.center().y()), glyph)
    painter.end()
    return pixmap


class ThemedMessageBox(ThemedDialog):
    """Message box with the same titlebar and surface as other LAB dialogs."""

    Ok = QtMessageBox.Ok
    Open = QtMessageBox.Open
    Save = QtMessageBox.Save
    Cancel = QtMessageBox.Cancel
    Close = QtMessageBox.Close
    Yes = QtMessageBox.Yes
    No = QtMessageBox.No
    Abort = QtMessageBox.Abort
    Retry = QtMessageBox.Retry
    Ignore = QtMessageBox.Ignore
    Question = QtMessageBox.Question
    Information = QtMessageBox.Information
    Warning = QtMessageBox.Warning
    Critical = QtMessageBox.Critical
    AcceptRole = QtMessageBox.AcceptRole
    RejectRole = QtMessageBox.RejectRole
    DestructiveRole = QtMessageBox.DestructiveRole
    ActionRole = QtMessageBox.ActionRole

    _STANDARD_BUTTONS = (
        (QtMessageBox.Ok, "確定", QtMessageBox.AcceptRole),
        (QtMessageBox.Yes, "是", QtMessageBox.AcceptRole),
        (QtMessageBox.No, "否", QtMessageBox.RejectRole),
        (QtMessageBox.Cancel, "取消", QtMessageBox.RejectRole),
        (QtMessageBox.Retry, "重試", QtMessageBox.AcceptRole),
        (QtMessageBox.Abort, "中止", QtMessageBox.RejectRole),
        (QtMessageBox.Ignore, "忽略", QtMessageBox.AcceptRole),
        (QtMessageBox.Close, "關閉", QtMessageBox.RejectRole),
    )

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        if parent is not None and parent.window().windowFlags() & Qt.WindowStaysOnTopHint:
            self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
            self.setWindowModality(Qt.WindowModal)
        self.setMinimumWidth(420)
        self._clicked_button: QPushButton | None = None
        self._standard_by_button: dict[QPushButton, object] = {}
        self._button_by_standard: dict[int, QPushButton] = {}
        self._buttons: list[QPushButton] = []
        self._reject_buttons: list[QPushButton] = []
        self._body = QVBoxLayout(self)
        self._body.setContentsMargins(18, 14, 18, 12)
        self._body.setSpacing(13)
        message_row = QHBoxLayout()
        message_row.setSpacing(12)
        self._icon_label = QLabel(self)
        self._icon_label.setObjectName("messageIcon")
        self._icon_label.setFixedSize(30, 30)
        self._icon_label.setAlignment(Qt.AlignCenter)
        # The circle is drawn in the pixmap (setIcon), not by the style sheet.
        self._icon_label.setStyleSheet("background: transparent; border: 0;")
        message_row.addWidget(self._icon_label, 0, Qt.AlignTop)
        self._icon_label.hide()  # shown by setIcon(); never an empty circle
        text_stack = QVBoxLayout()
        text_stack.setSpacing(7)
        self._primary_text = QLabel(self)
        self._primary_text.setObjectName("messagePrimaryText")
        self._primary_text.setWordWrap(True)
        self._primary_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        text_stack.addWidget(self._primary_text)
        self._informative_text = QLabel(self)
        self._informative_text.setObjectName("messageInformativeText")
        self._informative_text.setWordWrap(True)
        self._informative_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._informative_text.hide()
        text_stack.addWidget(self._informative_text)
        message_row.addLayout(text_stack, 1)
        self._body.addLayout(message_row)
        self._auxiliary_layout = QVBoxLayout()
        self._auxiliary_layout.setSpacing(8)
        self._body.addLayout(self._auxiliary_layout)
        self._button_layout = QHBoxLayout()
        self._button_layout.setSpacing(8)
        self._button_layout.addStretch(1)
        self._body.addLayout(self._button_layout)
        self.setStyleSheet(DIALOG_THEME)
        self.install_chrome()
        self._side_panel = side_origin_panel(parent)
        if self._side_panel is not None:
            # Belongs to the side panel, not the main window: clicking
            # elsewhere must not send it behind other windows together with
            # the main window. It stays up with the (always-on-top) panel.
            self.setParent(self._side_panel, self.windowFlags() | Qt.WindowStaysOnTopHint)
            # The panel is hidden while platforms are operated: a notice
            # about what was pressed there brings the panel back with it.
            owner = getattr(self._side_panel, "app", None)
            toggle = getattr(owner, "side_panel_checkbox", None)
            if self._side_panel.isHidden() and toggle is not None and toggle.isChecked():
                try:
                    self._side_panel.show()
                    self._side_panel.dock()
                except Exception:
                    pass

    def showEvent(self, event) -> None:
        super().showEvent(event)
        from .notice_order import register
        register(self)
        self._fit_height()
        QTimer.singleShot(0, self, self._fit_height)
        if getattr(self, "_side_panel", None) is not None and not getattr(self, "_placed_beside", False):
            self._placed_beside = True
            place_beside_side_panel(self, self._side_panel)

    def _fit_height(self) -> None:
        """Wrapped text: Qt sizes the window for the text squeezed to a
        narrower width, which leaves an empty band above the buttons. Fit the
        height to the text at the real width (grows again if text grows)."""
        layout = self.layout()
        if layout is None or not layout.hasHeightForWidth() or not self.isVisible():
            return
        height = layout.totalHeightForWidth(self.width())
        if height > 0 and height != self.height():
            self.setMinimumHeight(height)
            self.resize(self.width(), height)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            QTimer.singleShot(0, self, self._fit_height)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        panel = getattr(self, "_beside_panel_owner", None)
        if panel is not None and hasattr(panel, "layout_beside"):
            # Closed: the notices under it move up.
            QTimer.singleShot(0, panel, panel.layout_beside)

    def setIcon(self, icon) -> None:
        glyph, severity = {
            QtMessageBox.Question: ("?", "question"),
            QtMessageBox.Information: ("i", "information"),
            QtMessageBox.Warning: ("!", "warning"),
            QtMessageBox.Critical: ("×", "critical"),
        }.get(icon, ("i", "information"))
        # Drawn, not typed: the glyph is centred on its ink so 「!」 and 「?」
        # sit exactly in the middle of the circle. 「!」「?」「i」 are all blue.
        fill, edge, ink = {
            "critical": ("#3b292b", "#704246", "#ffb8bc"),
            "information": ("#28313a", "#3d596b", "#b9e1f1"),
        }.get(severity, ("#263343", "#3a5879", "#b9d8ff"))
        self._icon_label.setText("")
        self._icon_label.setAccessibleName(glyph)
        self._icon_label.setPixmap(_message_icon_pixmap(glyph, fill, edge, ink))
        self._icon_label.show()
        self._icon_label.setProperty("severity", severity)
        self._icon_label.style().unpolish(self._icon_label)
        self._icon_label.style().polish(self._icon_label)

    def setWindowTitle(self, title: str) -> None:
        super().setWindowTitle(title)
        title_label = self.findChild(QLabel, "dialogTitle")
        if title_label is not None:
            title_label.setText(str(title))

    def setText(self, text: str) -> None:
        from .waiting_text import set_waiting_label
        set_waiting_label(self._primary_text, text)
        if self.isVisible():
            QTimer.singleShot(0, self, self._fit_height)

    def setInformativeText(self, text: str) -> None:
        from .waiting_text import set_waiting_label
        set_waiting_label(self._informative_text, text)
        self._informative_text.setVisible(bool(text))
        if self.isVisible():
            QTimer.singleShot(0, self, self._fit_height)

    def setCheckBox(self, checkbox: QCheckBox | None) -> None:
        if checkbox is not None:
            checkbox.setParent(self)
            install_checkmark_only_indicator(checkbox)   # white tick only
            self._auxiliary_layout.addWidget(checkbox)

    def addButton(self, text: str, role) -> QPushButton:
        button = QPushButton(str(text), self)
        button.setProperty(
            "messageRole",
            "accept" if role == QtMessageBox.AcceptRole else "normal",
        )
        button.clicked.connect(
            lambda checked=False, target=button: self._on_message_button(target)
        )
        self._buttons.append(button)
        if role == QtMessageBox.RejectRole:
            self._reject_buttons.append(button)
        self._button_layout.addWidget(button)      # after the stretch: right side
        return button

    def _on_message_button(self, button: QPushButton) -> None:
        self._clicked_button = button
        self.accept()

    def clickedButton(self) -> QPushButton | None:
        return self._clicked_button

    def said_no(self) -> bool:
        """Closed (X, Esc), answered with its 取消／否, or a notice with only
        one button: whoever answered it knows nothing goes on."""
        button = self._clicked_button
        return button is None or len(self._buttons) == 1 or button in self._reject_buttons

    def setDefaultButton(self, button_or_standard) -> None:
        button = (
            button_or_standard
            if isinstance(button_or_standard, QPushButton)
            else self._button_by_standard.get(int(button_or_standard))
        )
        if button is not None:
            button.setDefault(True)
            button.setAutoDefault(True)

    @classmethod
    def _show_standard(
        cls, parent, title: str, text: str, icon, buttons=None,
        default_button=None, button_texts: dict[int, str] | None = None,
        button_roles: dict[int, object] | None = None,
    ):
        button_flags = int(
            buttons if buttons is not None
            else QtMessageBox.Ok
        )
        box = cls(parent)
        box.setWindowTitle(str(title))
        box.setIcon(icon)
        box.setText(str(text))
        if (button_flags == int(QtMessageBox.Ok) and parent is not None
                and (parent.objectName() == "tradingHelperMain" or parent.property("phoneDialog") is True)):
            box.setProperty("phoneDialog", True)
        for standard, label, role in cls._STANDARD_BUTTONS:
            standard_value = int(standard)
            if not button_flags & standard_value:
                continue
            button_label = (button_texts or {}).get(standard_value, label)
            button = box.addButton(button_label, (button_roles or {}).get(standard_value, role))
            if box.property("phoneDialog") is True and button_flags == int(QtMessageBox.Ok):
                button.setProperty("phoneDismiss", True)
            box._standard_by_button[button] = standard
            box._button_by_standard[standard_value] = button
        if not box._buttons:
            button = box.addButton("確定", QtMessageBox.AcceptRole)
            box._standard_by_button[button] = QtMessageBox.Ok
            box._button_by_standard[int(QtMessageBox.Ok)] = button
        if default_button is None:
            default_button = (
                QtMessageBox.No
                if button_flags & int(QtMessageBox.No)
                else box._standard_by_button[box._buttons[0]]
            )
        box.setDefaultButton(default_button)
        QTimer.singleShot(0, box, lambda: (box.raise_(), box.activateWindow()))
        box.exec()
        result = box._standard_by_button.get(box.clickedButton())
        box.close()
        if result is not None:
            return result
        # Closed with ✕ / Esc: 取消 when the box has one, else 否.
        return QtMessageBox.Cancel if button_flags & int(QtMessageBox.Cancel) else QtMessageBox.No

    @staticmethod
    def question(
        parent, title, text, buttons=None, defaultButton=None,
        *, yes_text="是", no_text="否", cancel_text=None,
    ):
        """cancel_text: a third button. Then 「no_text」 is a choice that goes
        on, and the answer is Cancel for that button, ✕ and Esc."""
        texts = {int(QtMessageBox.Yes): yes_text, int(QtMessageBox.No): no_text}
        roles = None
        if cancel_text is not None:
            buttons = (QtMessageBox.Yes | QtMessageBox.No if buttons is None else buttons) | QtMessageBox.Cancel
            texts[int(QtMessageBox.Cancel)] = cancel_text
            roles = {int(QtMessageBox.No): QtMessageBox.ActionRole}
        return ThemedMessageBox._show_standard(
            parent, title, text, QtMessageBox.Question, buttons, defaultButton, texts, roles,
        )

    @staticmethod
    def information(parent, title, text, buttons=None, defaultButton=None):
        return ThemedMessageBox._show_standard(
            parent, title, text, QtMessageBox.Information, buttons, defaultButton
        )

    @staticmethod
    def warning(parent, title, text, buttons=None, defaultButton=None):
        return ThemedMessageBox._show_standard(
            parent, title, text, QtMessageBox.Warning, buttons, defaultButton
        )

    @staticmethod
    def critical(parent, title, text, buttons=None, defaultButton=None):
        return ThemedMessageBox._show_standard(
            parent, title, text, QtMessageBox.Critical, buttons, defaultButton
        )


QMessageBox = ThemedMessageBox

# 進場倒數 presets in 設定 (plus 自訂, 1-60 s).
ENTRY_COUNTDOWN_CHOICES = (10, 15, 20)
# 「訂單已結束」 card: just long enough to notice the TP/SL (the desktop and
# phone notices stay; this card is not a log).
AFTER_CLOSE_CARD_SECONDS = 30
# A one-side position not read for this long (its cTrader minimized) is read
# the way a close confirmation is: shown without focus, read, minimized.
SINGLE_STALE_SECONDS = 120


def _same_sheet_value(old, new) -> bool:
    old, new = str(old).strip(), str(new).strip()
    if old == new:
        return True
    a, b = decimal_value(old), decimal_value(new)
    return a is not None and a == b

# TradingView drawing is hidden for now (not used); while hidden it is off.
TRADINGVIEW_ENABLED = False


def next_profile_name(existing) -> str:
    """First unused 方案N (方案1, 方案2, ...) to prefill a new profile's name."""
    taken = {str(name).strip() for name in existing}
    number = 1
    while f"方案{number}" in taken:
        number += 1
    return f"方案{number}"


PROFILE_NAME_SIZES = ("5k", "10k", "25k", "50k", "100k", "200k")
PROFILE_NAME_KINDS = ("考試", "真金")


def profile_name_suggestions(text: str) -> list[str]:
    """考試商_金額 first, then 考試商_金額_考試／真金; nothing once complete."""
    text = text.strip()
    if not text:
        return []
    firm, sep, rest = text.partition("_")
    if not sep:
        return [f"{text}_{size}" for size in PROFILE_NAME_SIZES]
    size, sep, kind = rest.partition("_")
    if not sep:
        if size in PROFILE_NAME_SIZES:
            return [f"{text}_{k}" for k in PROFILE_NAME_KINDS]
        return [name for name in (f"{firm}_{s}" for s in PROFILE_NAME_SIZES)
                if name.lower().startswith(text.lower())]
    if size not in PROFILE_NAME_SIZES:
        return []
    return [name for name in (f"{firm}_{size}_{k}" for k in PROFILE_NAME_KINDS)
            if name.startswith(text) and name != text]


def attach_profile_name_suggestions(entry: QLineEdit) -> QCompleter:
    """Drop-down under the 方案名稱 box: pick one and the next step shows."""
    model = QStringListModel(entry)
    completer = QCompleter(model, entry)
    completer.setCaseSensitivity(Qt.CaseInsensitive)
    completer.setCompletionMode(QCompleter.UnfilteredPopupCompletion)
    completer.setMaxVisibleItems(8)
    completer.popup().setObjectName("profileNameSuggestions")
    completer.popup().setStyleSheet(
        "QListView { background: #141f2e; color: #e8eef6; border: 1px solid #26374b;"
        " outline: 0; padding: 2px; }"
        " QListView::item { padding: 4px 8px; }"
        " QListView::item:selected { background: #2b3f5c; color: #ffffff; }")
    entry.setCompleter(completer)

    def refresh(text: str) -> None:
        options = profile_name_suggestions(text)
        model.setStringList(options)
        if options and entry.hasFocus():
            completer.complete()
        else:
            completer.popup().hide()

    entry.textEdited.connect(refresh)
    # After a pick the box shows it, then the next choices appear.
    completer.activated.connect(
        lambda value: QTimer.singleShot(0, entry, lambda: refresh(entry.text())))
    return completer


SYMBOL_SPAN = "<span style=\"font-family:'Segoe UI Symbol'\">{}</span>"


def toast_rows_html(text: str, tail: str = "") -> str:
    """「標題：甲\n乙；下一行」 -> one centred part per 「；」:
    - 「標題：」 with items: one block (items start right after the colon),
      the block centred as a whole;
    - a plain line: that line centred on its own.
    tail (e.g. 「…另有 N 則…」) goes at the end of the last line."""
    import html
    segments = str(text).split("；")
    parts = []
    for index, segment in enumerate(segments):
        label, colon, rest = segment.partition("：")
        # A block only for 「標題：」 with several items under it; a single
        # 「甲：乙」 line (e.g. one balance) is a plain centred line.
        # 「標題\n甲：乙」 (the 「：」 is in a later line): plain centred
        # lines, not the title glued to 「甲：」 as one label.
        if not colon or len(label) > 24 or "\n" not in rest or "\n" in label:
            label, rest = "", segment
        items = [html.escape(item) for item in rest.split("\n")]
        if tail and index == len(segments) - 1:
            items[-1] += "　" + html.escape(tail)
        # 「✓」「⚠」 from a symbol font: the first line's ✓ was drawn as a box.
        items = [item.replace("✓", SYMBOL_SPAN.format("✓")).replace("⚠", SYMBOL_SPAN.format("⚠"))
                 for item in items]
        if label:
            parts.append(
                "<table align='center' cellspacing='0' cellpadding='1'><tr>"
                f"<td style='white-space:nowrap; vertical-align:top'>{html.escape(label + colon)}</td>"
                f"<td style='vertical-align:top'>{'<br>'.join(items)}</td></tr></table>")
        else:
            parts.append(f"<p align='center' style='margin:1px 0'>{'<br>'.join(items)}</p>")
    return "".join(parts)


TOAST_MAX_ROWS = 6   # more 「；」 rows: the first ones + 「…另有 N 則…」
SCREEN_TOAST_LIFT = 70   # side panel 快訊: this far above the screen's bottom edge


def _toast_logger(parent):
    for owner in (parent, getattr(parent, "app", None)):
        log = getattr(owner, "log", None)
        if callable(log):
            return log
    return None


class _FloatingToast(QLabel):
    """A see-through floating window does not paint a style sheet
    background (only the text showed, straight on the screen), so the pill
    is drawn here."""

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor("#4a4258"), 1))
        painter.setBrush(QColor("#24202e"))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 13, 13)
        painter.end()
        super().paintEvent(event)


# Per 方案: the 場內 SL/TP points LAB last set (at entry or by 同步) and the
# position they are on.
ENTERED_INTERNAL_KEY = "entered_internal_targets"


def _take_gap_unknown(app) -> bool:
    """The 場外 SL / TP just set are without the two brokers' price gap (an
    index only). Told once, with that result."""
    automation = getattr(app, "automation", None)
    if getattr(automation, "index_gap_unknown", False) is not True:
        return False
    automation.index_gap_unknown = False
    from .products import index_product
    return index_product(getattr(getattr(app, "instruction", None), "symbol", "")) is not None


GAP_UNKNOWN_TOAST_MS = 8000       # he has to look at the platform after it
ENTRY_DONE_TOAST_MS = 3000  # 進場完成快訊（電腦＋手機）：只瞄第一行點差


def _window_spot_visible(window, y: int) -> bool:
    """Is the middle of this window, y below its top edge, really on screen -
    not minimised, not hidden, no other program in front of it there?"""
    if not window.isVisible() or window.isMinimized():
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        rect = wintypes.RECT()
        if not user32.GetWindowRect(wintypes.HWND(int(window.winId())), ctypes.byref(rect)):
            return True
        point = wintypes.POINT((rect.left + rect.right) // 2,
                               rect.top + int(y * float(window.devicePixelRatioF())))
        user32.WindowFromPoint.argtypes = [wintypes.POINT]
        user32.WindowFromPoint.restype = wintypes.HWND
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(user32.WindowFromPoint(point)), ctypes.byref(owner))
        return owner.value == os.getpid()
    except Exception:
        return True


_SCREEN_TOASTS: list = []     # the 快訊 shown at the bottom of the screen


def _clear_of_other_screen_toasts(toast) -> None:
    """A 快訊 of the main window (while it is covered) and one of the side
    panel both go to the bottom middle of the screen: the later one was drawn
    on top of the one still shown. It goes above it."""
    spot = toast.frameGeometry()
    for other in list(_SCREEN_TOASTS):
        try:
            shown = shiboken6.isValid(other) and other is not toast and other.isVisible()
        except RuntimeError:
            shown = False
        if not shiboken6.isValid(other):
            _SCREEN_TOASTS.remove(other)
        elif shown and other.frameGeometry().adjusted(0, -6, 0, 6).intersects(spot):
            spot.moveBottom(other.frameGeometry().top() - 7)
    toast.move(spot.topLeft())
    if toast not in _SCREEN_TOASTS:
        _SCREEN_TOASTS.append(toast)


def toast_ms(text: str, ms: int) -> int:
    """How long a 快訊 stays: long text about 0.12 s per character more, at
    most 20 s; short notes (countdowns) keep their time."""
    return max(ms, min(20000, ms + 120 * (len(text) - 20))) if len(text) > 20 else ms


def flash_toast(parent: QWidget, text: str, ms: int = 2000, *, logged: bool = False,
                floating: bool = False) -> QLabel:
    """Pill under 帳號進度 (see toast_top); shows for ~2 s, then fades away.
    More than TOAST_MAX_ROWS rows: the rest is folded into one row that
    points to 紀錄 (where the whole text is written unless already logged)."""
    from PySide6.QtCore import QPropertyAnimation
    from PySide6.QtWidgets import QGraphicsOpacityEffect
    # From the side panel (pressed there, or shown for it): the side panel
    # is too narrow, so the 快訊 shows at the bottom middle of the screen.
    side = parent if hasattr(parent, "layout_beside") else (
        side_origin_panel(parent) if floating else None)
    if side is not None and not side.isVisible():
        side = None
    if side is not None:
        parent, floating = side, True
    cache_name = ("_screen_toast" if side is not None
                  else "_entry_success_toast" if floating else "_flash_toast")
    toast = getattr(parent, cache_name, None)
    if toast is None:
        toast = _FloatingToast() if floating else QLabel(parent)
        if floating:
            # WindowTransparentForInput: clicks pass through to the platform
            # under it - a 快訊 over a box LAB is filling never eats the click.
            toast.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                                 | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
            toast.setAttribute(Qt.WA_ShowWithoutActivating, True)
            toast.setAttribute(Qt.WA_TranslucentBackground, True)
            parent.destroyed.connect(toast.deleteLater)
        toast.setObjectName("flashToast")
        toast.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        # Floating: the same size and text, the pill painted by _FloatingToast.
        toast.setStyleSheet(
            "QLabel#flashToast { background: %s; border: 1px solid %s;"
            " border-radius: 13px; color: #ece8f4; padding: 4px 14px; font-size: 12px; }"
            % (("transparent", "transparent") if floating else ("#24202e", "#4a4258")))
        effect = QGraphicsOpacityEffect(toast)
        toast.setGraphicsEffect(effect)
        toast._fade = QPropertyAnimation(effect, b"opacity", toast)
        toast._fade.setDuration(300)
        toast._timer = QTimer(toast)
        toast._timer.setSingleShot(True)

        def fade() -> None:
            toast._fade.stop()
            toast._fade.setStartValue(1.0)
            toast._fade.setEndValue(0.0)
            toast._fade.start()

        toast._timer.timeout.connect(fade)
        toast._fade.finished.connect(
            lambda: toast.hide() if toast.graphicsEffect().opacity() < 0.05 else None)
        setattr(parent, cache_name, toast)
    # Long text wraps (「；」 = next line, 「\n」 = more items of the same
    # line, lined up after its 「：」) and stays up longer: about 0.12 s per
    # character on top of the given time, at most 20 s.
    text = str(text)
    # Every shown line counts: 「；」 rows and the 「\n」 items inside them.
    rows = [row.split("\n") for row in text.split("；")]
    total = sum(len(items) for items in rows)
    tail = ""
    if total > TOAST_MAX_ROWS:
        tail = f"…另有 {total - TOAST_MAX_ROWS} 則，完整內容在紀錄頁的操作紀錄"
        if not logged:
            log = _toast_logger(parent)
            if log is not None:
                log(text.replace(chr(10), "、"))
        kept, room = [], TOAST_MAX_ROWS
        for items in rows:
            if room <= 0:
                break
            kept.append("\n".join(items[:room]))
            room -= len(items[:room])
        text = "；".join(kept)
    ms = toast_ms(text, ms)
    toast.setWordWrap(False)
    toast.setMinimumSize(0, 0)
    toast.setMaximumSize(16777215, 16777215)
    if "；" in text or "\n" in text or tail:
        toast.setTextFormat(Qt.RichText)
        from .waiting_text import set_waiting_label
        set_waiting_label(toast, toast_rows_html(text, tail))
    else:
        toast.setTextFormat(Qt.PlainText)
        from .waiting_text import set_waiting_label
        set_waiting_label(toast, text)
    toast.adjustSize()
    if side is not None:
        area = (QApplication.screenAt(side.frameGeometry().center())
                or QApplication.primaryScreen()).availableGeometry()
        limit = max(200, min(1232, area.width() - 120))
    else:
        limit = max(200, parent.width() - 60)
    if toast.width() > limit:
        toast.setWordWrap(True)
        toast.setFixedWidth(limit)
        toast.setFixedHeight(toast.heightForWidth(limit))
    # The first line starts at the top of 帳號進度 (parent.toast_top()) and
    # more lines go downwards; too tall to fit there: moved up just enough.
    top_of = getattr(parent, "toast_top", None)
    top = None
    if callable(top_of):
        try:
            top = top_of()
        except Exception:
            top = None
    if top is None:                      # others: bottom centre, as before
        lift = 14 + 3 * toast.fontMetrics().lineSpacing()
        top = parent.height() - toast.height() - lift
    top = max(8, min(int(top), parent.height() - toast.height() - 8))
    toast.move((parent.width() - toast.width()) // 2, top)
    if side is None and floating and not _window_spot_visible(parent, top + toast.height() // 2):
        # The main window is minimised / behind the platforms: where it used
        # to be is the middle of the platforms (使用者 2026-12-11). Same
        # place as a 快訊 of the side panel.
        area = parent.screen().availableGeometry()
        toast.move(area.left() + (area.width() - toast.width()) // 2,
                   area.bottom() - toast.height() - SCREEN_TOAST_LIFT)
        _clear_of_other_screen_toasts(toast)
    elif side is not None:
        # Bottom middle of the screen the side panel is on; more lines grow
        # upwards.
        toast.move(area.left() + (area.width() - toast.width()) // 2,
                   area.bottom() - toast.height() - SCREEN_TOAST_LIFT)
        _clear_of_other_screen_toasts(toast)
    elif floating:
        geometry = parent.geometry()
        point = geometry.topLeft() + QPoint((geometry.width() - toast.width()) // 2, top)
        screen = parent.screen().availableGeometry()
        point.setX(max(screen.left() + 8, min(point.x(), screen.right() - toast.width() - 8)))
        point.setY(max(screen.top() + 8, min(point.y(), screen.bottom() - toast.height() - 8)))
        toast.move(point)
    toast._fade.stop()
    toast.graphicsEffect().setOpacity(1.0)
    toast.show()
    toast.raise_()
    toast._timer.start(ms)
    return toast


def themed_input_text(
    parent: QWidget, title: str, label_text: str, text: str = "",
    *, profile_name: bool = False,
) -> tuple[str, bool]:
    """Single-line text prompt using the application's own window chrome."""
    dialog = ThemedDialog(parent)
    dialog.setWindowTitle(title)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(18, 14, 18, 12)
    layout.setSpacing(12)
    label = QLabel(label_text, dialog)
    layout.addWidget(label)
    entry = QLineEdit(dialog)
    entry.setText(text)
    entry.selectAll()  # a prefilled suggestion is replaced by typing
    if profile_name:
        dialog._name_completer = attach_profile_name_suggestions(entry)
    layout.addWidget(entry)
    buttons = QHBoxLayout()
    buttons.addStretch(1)
    cancel = QPushButton("取消", dialog)
    accept = QPushButton("確定", dialog)
    accept.setDefault(True)
    cancel.clicked.connect(dialog.reject)
    accept.clicked.connect(dialog.accept)
    buttons.addWidget(cancel)
    buttons.addWidget(accept)
    layout.addLayout(buttons)
    dialog.resize(420, 190)
    dialog.setStyleSheet(DIALOG_THEME)
    dialog.install_chrome()
    accepted = dialog.exec() == QDialog.Accepted
    value = entry.text()
    dialog.close()
    return value, accepted


def manual_capture_confirmation_rect(
    x: int, y: int, control_rect: tuple[int, int, int, int] | None,
) -> tuple[tuple[int, int, int, int] | None, str]:
    """Return a real control frame; never invent a rectangle around a point."""
    if control_rect:
        left, top, right, bottom = map(int, control_rect)
        width, height = right-left, bottom-top
        if (left <= x < right and top <= y < bottom
                and 6 <= width <= 600 and 6 <= height <= 160):
            return (left, top, right, bottom), "UI 控制項外框"
    return None, "無法取得完整控件外框"


FIELD_LABELS = {
    "status": "狀態",
    "symbol": "商品代碼",
    "direction": "方向",
    "internal_lot": "場內手數",
    "internal_sl_points": "場內止損點數",
    "internal_tp_points": "場內止盈點數",
    "external_lot": "場外手數",
    "external_sl_points": "場外止損點數",
    "external_tp_points": "場外止盈點數",
    "estimated_price": "估算價格",
    "point_size": "每點價格",
    "price_digits": "價格小數位數",
    "internal_entry_price": "場內進場點位",
    "final_external_sl_price": "場外最終止損價",
    "final_external_tp_price": "場外最終止盈價",
    "daily_pnl": "每日獲利/虧損",
    "internal_balance": "場內餘額",
    "original_sl_points": "原本止損點數",
    "expected_sl_points": "預期止損點/%數",
    "expected_sl_percent": "預期止損%",
}


_TYPED_NUMBER_LABELS = {
    "daily_pnl": "每日獲利/虧損", "internal_balance": "場內餘額",
    "internal_entry_price": "場內進場點位", "expected_sl_points": "預期止損點/%數",
}
_TYPED_NUMBER_LIMIT = Decimal("1000000000")


def plain_task_error(exc) -> str:
    """What to show for an error of an operation: the two window errors that
    reached the screen in English, in plain words (other code still looks
    for the original text, and the record keeps it)."""
    text = plain_sheet_error(exc)
    for english, plain in (
            ("No visible window matched", "找不到綁定的平台視窗，請先打開平台；視窗、帳號或平台的語言換過，就到「編輯」重新綁定。"),
            ("綁定帳號對應 0 個主視窗", "開著的都不是綁定的那個帳號。請在平台換回綁定的帳號；要換成現在這個，就到「編輯」重新綁定。"),
            ("Window title pattern is empty", "還沒綁定平台視窗，請到「編輯」按「綁定場內視窗」或「綁定場外視窗」。"),
            ("Invalid window title pattern", "綁定的視窗名稱規則有誤，請到「編輯」重新綁定視窗。")):
        at = text.find(english)
        if at >= 0:
            return text[:at] + plain        # what stands before it (「場外 MT5：」) is kept
    return text


_FULLWIDTH_NUMBER = str.maketrans("０１２３４５６７８９．。﹒，－＋％～", "0123456789...,-+%~")


def halfwidth_number_text(text) -> str:
    """Digits and signs typed with a Chinese input method, as the plain ones
    every reader of a number box expects (「５０」 was taken, 「１２．５」 was
    「必須是數字」, 2026-12-25)."""
    return str(text).translate(_FULLWIDTH_NUMBER)


def keep_number_box_halfwidth(box) -> None:
    """Connected to a number box's textEdited: what was typed is shown plain."""
    text = box.text()
    plain = halfwidth_number_text(text)
    if plain != text:
        at = box.cursorPosition()
        box.setText(plain)
        box.setCursorPosition(at)


def typed_number_problem(key: str, value) -> str:
    """Why a number typed on the trade page is not used or written to the
    sheet ("" = fine). 「nan」, 「inf」 and 「1e30」 are numbers to Decimal: they
    were written to the sheet as they stood (2026-12-25)."""
    if value is None:
        return ""
    label = _TYPED_NUMBER_LABELS.get(key, key)
    if not value.is_finite():
        return f"{label} 必須是數字。"
    if abs(value) >= _TYPED_NUMBER_LIMIT:
        return f"{label} 的數字太大，請確認有沒有打錯。"
    if key == "internal_balance" and value <= 0:
        return "場內餘額 必須大於 0。"
    if key == "internal_entry_price" and value <= 0:
        return "場內進場點位必須大於 0。"
    return ""


def _comma_hint(raw: str) -> str:
    """After 「必須是數字」, for a comma that is not between thousands."""
    return f"「{raw[:20]}」的小數點請打「.」，不是逗號。" if "," in str(raw) else ""


def _checked_number(key: str, value):
    problem = typed_number_problem(key, value)
    if problem:
        raise AutomationError(problem)
    return value


def _resolve_relative_decimal(raw: str, base: Decimal | None) -> Decimal:
    text = without_commas(raw).strip()
    if text.startswith(("=+", "=-")):
        return (base or Decimal("0")) + Decimal(text[1:])
    return Decimal(text)


def direction_text(value: str) -> str:
    return {"BUY": "買入", "SELL": "賣出"}.get(value, value)


def readable_title_rule(pattern: str) -> str:
    """A saved window rule the way a person reads it (display only): the
    backslashes of the escaped title go (「\\-」, not 「\\s」 or 「\\d」, which
    mean something), 「.*」 is shown as 「…」."""
    return re.sub(r"\\([^A-Za-z0-9])", r"\1", str(pattern or "").replace(".*", "…"))


def _window_title_pattern(platform: str, title: str) -> str:
    if platform == "GooeyTrade":
        return "GooeyTrade"
    if platform == "cTrader":
        if "GooeyTrade" in title:
            return "GooeyTrade"
        return "cTrader"
    if platform in {"MT5", "BYBIT MT5", "原版MT5"}:
        parts = [part.strip() for part in title.split(" - ") if part.strip()]
        if len(parts) >= 2:
            return f"{re.escape(parts[0])}.*{re.escape(parts[1])}"
    if platform == "TradingView":
        return r"/\s*常用$"
    return re.escape(title)


def _platform_main_windows(app, platform: str) -> tuple[list, list]:
    """(every open window, those that are this platform's main window), told
    from the titles alone: nothing is focused or read."""
    rules = {WindowController._broker_main_title(platform, "")}
    if "MT5" not in platform.upper():
        rules.add(WindowController._broker_main_title(platform, "gooeytrade"))
    windows = list(app.windows.list_windows())
    return windows, [window for window in windows
                     if any(re.match(rule, str(window.title or ""), re.IGNORECASE) for rule in rules)]


def _platform_process_ids(app, platform: str) -> set[int]:
    """Process ids of this platform's open main windows. Empty: none is
    open, or its program cannot be told."""
    found = set()
    for window in _platform_main_windows(app, platform)[1]:
        pid = process_id_for_window(window.handle)
        if pid:
            found.add(pid)
    return found


def _platform_title_names(platform: str) -> tuple[str, ...]:
    return ("metatrader",) if "MT5" in platform.upper() else ("ctrader", "gooeytrade")


def _platform_may_be_open(app, platform: str) -> bool:
    """False only when the windows can be listed and none of them is this
    platform's: neither its main window nor one that carries its name (an
    MT5 that is not logged in is titled 「MetaTrader 5」)."""
    try:
        windows, mains = _platform_main_windows(app, platform)
    except Exception:
        return True
    names = _platform_title_names(platform)
    return bool(mains) or not windows or any(
        name in str(window.title or "").lower() for window in windows for name in names)


def recheck_products(app) -> None:
    """只填入 (no auto entry): nothing checks the product again before he
    presses Buy himself, so cTrader's order panel is read again even when it
    showed this product the last time."""
    seen = getattr(getattr(app, "automation", None), "product_seen", None)
    if isinstance(seen, dict):
        seen.clear()


def capture_over_wrong_program(app, platform: str, active) -> str:
    """Why the window under the pointer is not taken for a calibration point
    ("" = fine): this program itself, or a program that is not the platform.
    A window that carries the platform's own name is always taken - an MT5
    that is not logged in is titled 「MetaTrader 5」, not 「帳號 - …」."""
    under = process_id_for_window(active.handle)
    title = str(active.title or "")
    shown = title or "（無標題）"
    shown = shown if len(shown) <= 40 else shown[:39] + "…"
    if under and under == os.getpid():
        return ("游標停在對沖小幫手上，沒有儲存。"
                f"請把游標移到 {platform} 的欄位上，再等倒數結束。")
    if platform in {"GooeyTrade", "cTrader", "MT5", "BYBIT MT5", "原版MT5"}:
        if platform_launch.opened_as_admin(under):
            return platform_launch.as_admin_text(platform)
        other = platform_launch.not_the_desktop_program(platform, under, title)
        if other:
            return other + "沒有儲存。"
        if any(name in title.lower() for name in _platform_title_names(platform)):
            return ""
        allowed = _platform_process_ids(app, platform)
        if under and allowed and under not in allowed:
            return (f"游標不在 {platform} 的視窗上（游標下是「{shown}」），沒有儲存。"
                    f"請把游標移到 {platform} 的欄位上，再等倒數結束。")
        if not allowed and not _platform_may_be_open(app, platform):
            # It was saved all the same, for every 方案 (2026-12-25).
            return (f"找不到開著的 {platform}（游標下是「{shown}」），沒有儲存。"
                    f"請先打開 {platform}，把游標移到它的欄位上，再等倒數結束。")
    return ""


# MT5 fields a user may point at when the search does not find them. Nothing
# that sends or changes an order: those keys must be recognised (red Sell,
# blue Buy, native controls), at the search and again before every click. Nor
# 「交易」: only the row it stands in tells it from the one of 市場報價, and
# that row is what the search looks at.
MANUAL_FIELD_HINTS = {
    "new_order_button": "把游標停在 MT5 上面工具列的「新訂單」上（不會點擊）；按 ESC 或右鍵取消",
    "bid_price_left": "把游標停在新訂單視窗左邊的大報價數字正中間（不會點擊）；按 ESC 或右鍵取消",
    "ask_price_right": "把游標停在新訂單視窗右邊的大報價數字正中間（不會點擊）；按 ESC 或右鍵取消",
}
_MT5_NAMES = ("MT5", "BYBIT MT5", "原版MT5")


def _wrapped(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    return label


def manual_field_problem(key, active, x, y, kind, name, points, read_price) -> str:
    """Why the place pointed at cannot be this MT5 field ("" = fine). A wrong
    one is clicked at the next entry: MT5's ✕, or the chart's own Sell/Buy."""
    title = str(active.title or "")
    order_window = bool(re.search(r"\border\b|新訂單|訂單|订单|下單", title, re.I))
    if key in ("bid_price_left", "ask_price_right"):
        if not order_window:
            return "游標不在 MT5 的「新訂單」視窗上。請先在 MT5 按 F9 打開它，類型選「市場執行」。"
        if kind in ("Edit", "ComboBox"):
            return "這是輸入欄，不是報價。請停在下面兩個大的報價數字上。"
        other = points.get("ask_price_right" if key == "bid_price_left" else "bid_price_left")
        swapped = (f"如果是先前的 {'Ask' if key == 'bid_price_left' else 'Bid'} 指錯了："
                   "選那一欄，按「清除欄位」→「清除目前欄位」，再指一次。")
        if (isinstance(other, dict) and other.get("x_px") is not None
                and other.get("window_width") == active.width):
            if abs(x - active.left - int(other["x_px"])) < 40:
                return "這跟另一邊是同一個數字。Bid 是左邊的數字，Ask 是右邊的數字。" + swapped
            left = x - active.left < int(other["x_px"])
            if left != (key == "bid_price_left"):
                return "左右弄反了：Bid 是左邊的數字，Ask 是右邊的數字。" + swapped
        try:
            read_price()
        except EmergencyStopped:
            raise
        except Exception:
            return "這個位置讀不到報價數字。請把游標停在大數字的正中間，數字不要被擋住。"
        return ""
    if order_window:
        return "游標停在新訂單視窗上；這一欄在 MT5 的主視窗。"
    # Its own name must say so: MT5's ✕ and the chart's SELL are buttons too.
    seen = f"（現在讀到「{name}」）" if str(name or "").strip() else ""
    if (kind not in ("Button", "SplitButton", "MenuItem") or y - active.top > active.height * .3
            or not re.search(r"new[\s-]*order|新訂單|新订单", str(name or ""), re.I)):
        return "游標不在 MT5 上面工具列的「新訂單」按鈕上" + seen + "。請停在「新訂單」按鈕正中間。"
    return ""


BULK_CAPTURE_HINTS = {
    # (is cTrader, field suffix) -> what to hover during the countdown.
    # The countdown shows only the text before the first "；".
    (True, "button"): "把游標停在 cTrader 的「全部平倉」按鈕上（不會點擊）；按 ESC 或右鍵取消",
    (True, "confirm"): "先開好平倉確認視窗，把游標停在 Yes 上（不會點擊）；按 ESC 或右鍵取消",
    (False, "actions"): "已開啟 MT5 右鍵選單：把游標停在「批量操作」上（不會點擊）；按 ESC 或右鍵取消",
    (False, "all"): "子選單已展開：把游標往右移到「所有持倉平倉」上停住（不會點擊）；按 ESC 或右鍵取消",
}


def bulk_binding_role(app, platform: str, role: str) -> str:
    """Window binding to use when calibrating a bulk-close field.

    The close-all button/menu belongs to the platform, not to a side, so use
    the preferred side's binding and fall back to whichever side this
    platform is bound to (e.g. MT5 bound only as 場外).
    """
    store = getattr(app, "store", None)
    titles = (getattr(store, "data", {}) or {}).get("platforms", {}).get(
        platform, {}).get("window_title", {})
    if str(titles.get(role, "")).strip():
        return role
    other = "external" if role == "internal" else "internal"
    return other if str(titles.get(other, "")).strip() else role


def _bound_broker_main(app, platform: str, role: str, *, display_only=False) -> WindowInfo:
    """Use the saved role/account for read-only calibration and inspection."""
    profile = app.store.data["platforms"][platform]
    pattern = profile.get("window_title", {}).get(role, "")
    # Bindings are saved per 方案; a new or different 方案 starts unbound.
    side = "場內" if role == "internal" else "場外"
    name = getattr(getattr(app, "profiles", None), "active_name", "")
    scope = f"目前方案「{name}」" if name else "目前方案"
    not_bound = AutomationError(
        f"{scope}的{side}還沒綁定 {platform} 視窗。"
        f"請先打開 {platform}，在「編輯」頁按「綁定{side}視窗」，再回來校準。"
    )
    if not str(pattern or "").strip():
        raise not_bound
    if isinstance(app.windows, WindowController):
        account = profile.get("account_number", {}).get(role, "")
        options = {"expected_account": account} if account else {}
        locate = app.windows.find_broker_main_for_display if display_only else app.windows.find_broker_main
        try:
            return locate(pattern, platform=platform, **options)
        except EmergencyStopped:
            raise
        except AutomationError:
            # A 方案 that was never bound holds only the platform's name: it
            # said 「找不到綁定的平台視窗」.
            bound = getattr(app, "_window_role_is_bound", None)
            if callable(bound) and bound(platform, role) is False:
                raise not_bound from None
            raise
    return app.windows.find(pattern)


class _InlineFieldControls(QObject):
    """Keep small buttons placed inside a QLineEdit as it resizes:
    stacked toggles at the left edge, one action at the right (left of the
    corner warning badge)."""

    def __init__(self, entry, left_buttons, right_button):
        super().__init__(entry)
        self.entry, self.left, self.right = entry, left_buttons, right_button
        entry.installEventFilter(self)
        self.place()

    def eventFilter(self, watched, event):
        if watched is self.entry and event.type() in (QEvent.Resize, QEvent.Show):
            self.place()
        return False

    def place(self):
        height, width = self.entry.height(), self.entry.width()
        stack = sum(b.height() for b in self.left) + 1
        y = max(0, (height - stack) // 2)
        for button in self.left:
            button.move(3, y)
            y += button.height() + 1
        # 2 px inside the box: the hover background never covers its border.
        self.right.setFixedHeight(max(1, height - 4))
        self.right.move(max(0, width - 2 - self.right.width()), 2)


class _DayStartButton(QToolButton):
    """Flag in 每日獲利/虧損: its tooltip is built when shown, so it always
    names today's 初始餘額 (or says there is none yet)."""

    def __init__(self, parent, tip_source):
        super().__init__(parent)
        self._tip_source = tip_source

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            self.setToolTip(self._tip_source())
        return super().event(event)


def _entry_internal_targets(item, entry) -> dict | None:
    """The 場內 SL/TP points this entry used and the position they are on;
    None when no 場內 fill was confirmed."""
    entry = entry if isinstance(entry, dict) else {}
    fills, legs = entry.get("leg_fills"), entry.get("confirmed_legs")
    fill = fills.get("internal") if isinstance(fills, dict) else None
    price = str(fill.get("price") or "").strip() if isinstance(fill, dict) else ""
    if not price:
        return None
    ticket = legs.get("internal") if isinstance(legs, dict) else None
    return dict(sl=str(item.internal.sl_points), tp=str(item.internal.tp_points),
                entry=price, ticket=str(ticket or ""))


def _trade_entry(profile, item, spread, targets, tickets=None, half=False, at=None) -> dict:
    """What _record_trade_entry needs of a two-side entry (half: it stopped
    with one side filled)."""
    from .half_entry import trade_entry
    balance = getattr(item, "internal_balance", None)
    return trade_entry(profile, item, spread, targets, money(balance) if balance is not None else "",
                       tickets, half, at)


class UiSignals(QObject):
    log = Signal(str)
    status = Signal(str)
    error = Signal(str)
    instruction = Signal(object)
    sheet_note = Signal(str)
    ruler_sheet = Signal(object)
    trade_sheet_settings = Signal(object)
    balance_warning = Signal(object)
    balance_warning_cleared = Signal(object)
    trade_values_preview = Signal(object)
    sheet_value_error = Signal(object)
    sheet_validation = Signal(object)
    trade_settings_finished = Signal()
    operation_started = Signal()
    operation_finished = Signal()
    operation_minimized = Signal()
    entry_price_reset = Signal()
    parameter_inputs_reset = Signal(object)
    parameter_write_busy = Signal(bool)
    sheet_busy = Signal(str)
    stopped_note = Signal(str)     # a fill stopped by Esc / right click / the phone (快訊)
    parameter_write_retry = Signal()
    close_cash_refused = Signal()          # LAB's own 餘額 update after a close: not written, or not confirmed
    external_price_result = Signal(object)
    ctrader_decimal_suggestion = Signal(object)
    ctrader_learned = Signal(object)
    contract_converted = Signal(object)
    margin_reminder = Signal(object)
    duplicate_entry_decision = Signal(object)
    window_binding_result = Signal(object)
    auto_entry_result = Signal(object)
    remote_task_result = Signal(object)
    close_both_result = Signal(str)
    close_half = Signal(str)       # one side closed, the other not yet
    platform_launch_note = Signal(str)
    product_sl_note = Signal(str)   # 換商品後新抽的預期止損（快訊）
    platform_launch_progress = Signal(object)
    platform_launch_queued = Signal(object)
    platform_balances_read = Signal(object)
    platform_pnl_readback = Signal(object)
    parameters_written = Signal(object)
    platforms_missing_at_start = Signal(object)
    sheet_title = Signal(object)
    internal_balance_read = Signal(object)
    live_pnl = Signal(object)
    live_pnl_raw = Signal(object)  # read loop; becomes live_pnl after the card rule
    live_pnl_closed = Signal(object)
    entry_countdown = Signal(object)
    operation_hint_text = Signal(str)
    single_entry_done = Signal(object)
    internal_targets_set = Signal(object)   # (方案, 場內 SL/TP record) while syncing
    internal_targets_left = Signal(str)     # 場內 not changed and not as the program
    parameters_changed = Signal()  # a hand update really changed sheet values
    single_live_check = Signal(object)  # one-side (cTrader) position read back
    after_close_background = Signal(object)
    close_balance_watch = Signal(object)
    next_sl_prepared = Signal(object)
    close_selection_read = Signal(object)  # read-only holdings available for selection


class ProfileItemDelegate(QStyledItemDelegate):
    def initStyleOption(self, option: QStyleOptionViewItem, index) -> None:
        super().initStyleOption(option, index)
        option.text = f"☰  {option.text}"


class FolderNameDelegate(QStyledItemDelegate):
    """The names Windows shows for these folders (on disk they are English)."""
    def initStyleOption(self, option: QStyleOptionViewItem, index) -> None:
        super().initStyleOption(option, index)
        option.text = {"Downloads": "下載", "Desktop": "桌面", "Documents": "文件"}.get(option.text, option.text)


class ChevronCombo(QComboBox):
    """Native QComboBox behaviour, with an always-visible optical chevron.

    This only draws the dropdown affordance; it does not change the underlying
    model, popup, keyboard navigation, or selected text.
    """
    # Where a text too long for the box is cut (the 方案 list: in the middle).
    cut_at = Qt.ElideRight

    def wheelEvent(self, event) -> None:
        # A wheel turned with the pointer resting on a closed list changed
        # it: 階段 and 商品 went into the sheet, the platform and the 方案
        # were switched, nothing asked (2026-12-25). The open list has its
        # own wheel; here the page behind gets it.
        event.ignore()

    def _text_room(self, option) -> int:
        field = self.style().subControlRect(
            QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, self)
        return min(field.width(), self.width() - 34) - 2      # the chevron is drawn at the right edge

    def _text_too_long(self) -> bool:
        if self.currentIndex() < 0 or not self.currentText():
            return False
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        room = self._text_room(option)
        return room > 20 and self.fontMetrics().horizontalAdvance(self.currentText()) > room

    def paintEvent(self, event) -> None:
        x = self.width() - 15
        if self.property("centerCurrentText"):
            # Paint the native frame, retaining the real, non-editable combo.
            # Center the label and chevron as one group, with an 8px gap.
            option = QStyleOptionComboBox()
            self.initStyleOption(option)
            text = self.currentText() if self.currentIndex() >= 0 else self.placeholderText()
            option.currentText = ""
            painter = QStylePainter(self)
            painter.drawComplexControl(QStyle.CC_ComboBox, option)
            painter.drawControl(QStyle.CE_ComboBoxLabel, option)
            text = self.fontMetrics().elidedText(text, Qt.ElideRight,
                                                max(0, self.width() - 40))
            text_width = self.fontMetrics().horizontalAdvance(text)
            left = (self.width() - text_width - 16) / 2
            text_rect = QRectF(left, 0, text_width, self.height())
            x = left + text_width + 12
            group = QPalette.Active if self.isEnabled() else QPalette.Disabled
            painter.setPen(self.palette().color(group, QPalette.Text))
            painter.drawText(text_rect, Qt.AlignCenter, text)
        elif self._text_too_long():
            # A long 方案 name was cut in the middle (「這是一個非常」): the same
            # frame and label, with 「…」 where it ends.
            option = QStyleOptionComboBox()
            self.initStyleOption(option)
            option.currentText = self.fontMetrics().elidedText(
                option.currentText, self.cut_at, self._text_room(option))
            painter = QStylePainter(self)
            painter.drawComplexControl(QStyle.CC_ComboBox, option)
            painter.drawControl(QStyle.CE_ComboBoxLabel, option)
        else:
            super().paintEvent(event)
            painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        ink = QColor("#b2a9ba" if self.isEnabled() else "#6e6973")
        pen = QPen(ink, 1.5)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        y = self.height() / 2
        painter.drawLine(int(x - 4), int(y - 2), int(x), int(y + 2))
        painter.drawLine(int(x), int(y + 2), int(x + 4), int(y - 2))
        painter.end()


class ToolbarMenuButton(QToolButton):
    """Menu trigger with a restrained chevron, never a boxed split-button."""
    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor("#aba5ae" if self.isEnabled() else "#6e6973"), 1.4)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        x = self.width() - 11
        y = self.height() // 2
        painter.drawLine(x - 3, y - 1, x, y + 2)
        painter.drawLine(x, y + 2, x + 3, y - 1)
        painter.end()


class ExpectedSlWarningBadge(QLabel):
    """Draw a tiny warning mark directly, avoiding font-baseline offsets."""

    def __init__(self, parent: QWidget | None = None, *, color: str = "#fa5362") -> None:
        super().__init__("", parent)
        self._badge_color = color
        self.setObjectName("expectedSlWarningBadge")
        self.setFixedSize(12, 12)
        self.setAccessibleName("預期止損提醒")

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(self._badge_color))
        painter.drawEllipse(0, 0, self.width() - 1, self.height() - 1)

        center_x = (self.width() - 1) / 2
        center_y = (self.height() - 1) / 2
        pen = QPen(QColor("#ffffff"), 1.0)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.drawLine(QPointF(center_x, center_y - 2), QPointF(center_x, center_y))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(QRectF(center_x - 0.55, center_y + 0.9, 1.1, 1.1))
        painter.end()


class ProfileListView(QListView):
    """方案 list that can still be reordered by dragging, but a click with a
    small hand movement selects the 方案 instead of starting a drag (that
    closed the list without switching, so it took two clicks)."""

    DRAG_DISTANCE = 18

    def mousePressEvent(self, event):
        self._press_at = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        start = getattr(self, "_press_at", None)
        if (start is not None and event.buttons() & Qt.LeftButton
                and (event.position().toPoint() - start).manhattanLength() < self.DRAG_DISTANCE):
            return  # not a drag yet
        super().mouseMoveEvent(event)


class DraggableProfileCombo(ChevronCombo):
    orderChanged = Signal(list)
    # 「FTMO_100k_考試」／「FTMO_100k_實戰」: what tells them apart is at the end.
    cut_at = Qt.ElideMiddle

    def __init__(self):
        super().__init__()
        self._model = QStandardItemModel(self)
        self.setModel(self._model)
        view = ProfileListView()
        view.setDragDropMode(QAbstractItemView.InternalMove)
        view.setDefaultDropAction(Qt.MoveAction)
        view.setDragDropOverwriteMode(False)
        view.setSelectionMode(QAbstractItemView.SingleSelection)
        view.setItemDelegate(ProfileItemDelegate(view))
        self.setView(view)
        self._model.rowsMoved.connect(self._emit_order)
        self._model.layoutChanged.connect(self._emit_order)
        # A drag in this list is 「put a copy at the new place, then take the
        # old row away」. In between the name is there twice; and taking away
        # the row of the current 方案 made the next one current - LAB switched
        # 方案 by itself, and a drag downwards was never saved (2026-12-25).
        self._dragged_current = None
        self._model.rowsAboutToBeRemoved.connect(self._before_row_removed)
        self._model.rowsRemoved.connect(self._after_row_removed)

    def set_names(self, names: list[str]) -> None:
        self._model.clear()
        for name in names:
            item = QStandardItem(name)
            item.setDragEnabled(True)
            item.setDropEnabled(False)
            self._model.appendRow(item)

    def _names(self) -> list[str]:
        return [self.itemText(index) for index in range(self.count())]

    def _before_row_removed(self, *_) -> None:
        names = self._names()
        if len(set(names)) == len(names):
            return                      # not the second half of a drag
        self._dragged_current = self.currentText()
        self.blockSignals(True)         # the current 方案 stays what it is

    def _after_row_removed(self, *_) -> None:
        if self._dragged_current is None:
            return
        current, self._dragged_current = self._dragged_current, None
        index = self.findText(current)
        if index >= 0:
            self.setCurrentIndex(index)
        self.blockSignals(False)
        self.update()
        self._emit_order()

    def _emit_order(self) -> None:
        names = self._names()
        if len(set(names)) == len(names):      # never the half-way state of a drag
            self.orderChanged.emit(names)


class SheetNoteIndicator(QLabel):
    def __init__(self) -> None:
        super().__init__("")
        self._note = ""
        self.setFixedSize(22, 22)
        self.setAlignment(Qt.AlignCenter)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("試算表提醒")

        # Build the popup exactly once. Recreating it in paintEvent would
        # discard previous hover content whenever the titlebar repaints.
        self._popup = QWidget(None)
        self._popup.setWindowFlags(
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
        )
        self._popup.setFixedSize(520, 230)
        self._popup.setStyleSheet(
            "QWidget {"
            "background: #222;"
            "border: 1px solid #777;"
            "border-radius: 6px;"
            "}"
            "QPlainTextEdit {"
            "background: transparent;"
            "border: none;"
            "color: #f2f2f2;"
            "font-size: 13px;"
            "padding: 8px;"
            "}"
        )
        popup_layout = QVBoxLayout(self._popup)
        popup_layout.setContentsMargins(8, 8, 8, 8)
        self._popup_text = QPlainTextEdit()
        self._popup_text.setReadOnly(True)
        popup_layout.addWidget(self._popup_text)
        self._popup.installEventFilter(self)
        self._popup_text.installEventFilter(self)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._hide_if_left)
        self.set_note("")

    def paintEvent(self, event) -> None:
        """Draw centered circle and ! without relying on a font baseline."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        color = QColor("#d8d4db" if self.isEnabled() else "#77727d")
        painter.setPen(QPen(color, 1.3))
        painter.setBrush(Qt.NoBrush)
        center_x = self.width() / 2
        center_y = self.height() / 2
        painter.drawEllipse(2, 2, self.width() - 4, self.height() - 4)
        painter.setPen(QPen(color, 1.7, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(int(center_x), int(center_y - 4), int(center_x), int(center_y + 1))
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(int(center_x - 1), int(center_y + 4), 2, 2)
        painter.end()

    def set_note(self, value: str) -> None:
        self._note = str(value or "").strip()
        self.setEnabled(bool(self._note))
        self._popup_text.setPlainText(self._note)
        if not self._note:
            self._popup.hide()

    def enterEvent(self, event) -> None:
        self._hide_timer.stop()
        if self._note:
            self._show_popup()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._schedule_hide()
        super().leaveEvent(event)

    def eventFilter(self, watched, event) -> bool:
        if watched in {self._popup, self._popup_text}:
            if event.type() == QEvent.Enter:
                self._hide_timer.stop()
            elif event.type() == QEvent.Leave:
                self._schedule_hide()
        return super().eventFilter(watched, event)

    def _show_popup(self) -> None:
        point = self.mapToGlobal(self.rect().bottomLeft())
        screen = QApplication.screenAt(point) or QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            x = min(point.x(), area.right() - self._popup.width())
            y = point.y() + 8
            if y + self._popup.height() > area.bottom():
                y = self.mapToGlobal(self.rect().topLeft()).y() - self._popup.height() - 8
            point.setX(max(area.left(), x))
            point.setY(max(area.top(), y))
        self._popup.move(point)
        self._popup.show()
        self._popup.raise_()

    def _schedule_hide(self) -> None:
        self._hide_timer.start(180)

    def _hide_if_left(self) -> None:
        if self.underMouse() or self._popup.underMouse() or self._popup_text.underMouse():
            return
        self._popup.hide()


from .close_lifecycle import CloseLifecycleMixin, entered_again_after


class TradingHelperApp(CloseLifecycleMixin, FramelessNativeMixin, QMainWindow):
    # Emitted once the main window has really closed. main.py quits on this
    # instead of Qt's "last window closed": while the main window is hidden
    # for an operation, closing a parentless popup used to end the app.
    main_window_closed = Signal()

    def __init__(self):
        super().__init__()
        # Weekend symbol substitution is now armed only by the visible,
        # per-session test menu. Old launcher environment flags must not
        # silently bypass the instrument check while that menu is off.
        os.environ.pop("TRADING_HELPER_TEST_SYMBOL_OVERRIDE", None)
        os.environ.pop("TRADING_HELPER_TEST_SKIP_SYMBOL_CHECK", None)
        self.setWindowTitle("對沖小幫手")
        self.setObjectName("tradingHelperMain")
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        if APP_ICON.exists():
            self.setWindowIcon(QIcon(str(APP_ICON)))
        self.resize(1150, 630)
        self.setMinimumWidth(1020)
        self.setMinimumHeight(620)
        self.phase_timing_store = LocalPhaseTimingStore(
            APP_DIR / "diagnostics" / "workflow_phase_timings.jsonl"
        )
        self.store = ConfigStore()
        self.profiles = ProfileStore(self.store.data)
        self.store.data = self.profiles.load_profile()
        self.store.save()
        self._profile_switching = False
        self.reader = SheetReader()
        self.instruction: TradeInstruction | None = None
        self.sheet_instruction: TradeInstruction | None = None   # the sheet's own TP/SL (隨機前)
        self._random_used: TradeInstruction | None = None
        self.ruler_sheet_values: dict[str, dict[str, str]] | None = None
        self.ruler_sheet_status = "等待試算表資料"
        # A typed balance/P&L is a draft until that field's Enter key or
        # the existing 更新 button confirms it for the visual ruler.
        self._ruler_confirmed_parameters = {
            "internal_balance": "", "daily_pnl": "",
        }
        self.manual_entry_price: Decimal | None = None
        # A main-page price becomes the manual override only AFTER the sheet
        # read-back confirms the requested price; entering text isn't enough.
        self._primary_entry_price_pending: Decimal | None = None
        self._last_log_trading_day: str | None = None
        self._parameter_write_active = False
        self._trade_settings = None
        self._balance_warning_context = None
        self._balance_range_warning_latch = None
        self._expected_sl_warning_latch = None
        self._sheet_validation_warning = None
        self._display_trade_values = None
        self._trade_settings_busy = False
        self._parameter_write_pending = False
        # Only one fill operation may control broker windows at any time.
        self._fill_task_lock = threading.Lock()
        self._update_lock = threading.Lock()
        self._active_tasks = 0
        self._live_pause_tasks = 0
        self._update_in_progress = False
        self._allow_update_exit = False
        self._fill_confirmed_text: dict[str, str] = {}
        self._fill_waiting_for_sheet: dict | None = None
        self._parameter_write_active_signature: tuple[tuple[str, str], ...] | None = None
        self._parameter_write_pending_signature: tuple[tuple[str, str], ...] | None = None
        self._parameter_write_last_signature: tuple[tuple[str, str], ...] | None = None
        self.signals = UiSignals()
        self.signals.log.connect(self._append_log)
        self.signals.status.connect(self._set_status)
        # The phone first: the box below keeps the rest waiting until closed.
        self.signals.error.connect(self._tell_phone_error)
        self.signals.error.connect(self._show_error)
        self.signals.close_both_result.connect(self._show_close_both_result)
        self.signals.close_half.connect(self._show_close_half)
        self.signals.platform_launch_note.connect(self._show_platform_launch_note)
        self.signals.product_sl_note.connect(self._show_platform_launch_note)
        self.signals.platform_launch_progress.connect(self._show_platform_launch_progress)
        self.signals.platform_launch_queued.connect(self._open_platform_names)
        self.signals.platform_balances_read.connect(self._platform_balances_done)
        self.signals.platform_pnl_readback.connect(self._platform_pnl_readback_done)
        self.signals.parameters_written.connect(self._after_parameters_written)
        self.signals.platforms_missing_at_start.connect(self._ask_open_platforms_at_start)
        self.signals.sheet_title.connect(self._show_sheet_title)
        self.signals.internal_balance_read.connect(self._apply_internal_balance_read)
        self.signals.live_pnl.connect(self._show_live_pnl)
        self.signals.live_pnl_raw.connect(self._on_live_raw)
        self.signals.parameters_changed.connect(self._after_close_user_action)
        self.signals.single_live_check.connect(self._single_live_checked)
        self.signals.live_pnl_closed.connect(self._live_pnl_closed)
        self.signals.after_close_background.connect(self._after_close_background_done)
        self.signals.close_balance_watch.connect(self._close_balance_watch_read)
        self.signals.next_sl_prepared.connect(self._next_sl_done)
        from .close_selection import apply_selection
        self.signals.close_selection_read.connect(lambda payload: apply_selection(self, payload))
        # 場內 on another device: the summary follows the user's own 更新.
        self.signals.parameters_changed.connect(
            lambda: setattr(self, "_after_close_manual_armed",
                            time.monotonic() < getattr(self, "_after_close_manual_until", 0)))
        self._single_recheck: dict[str, str] = {}
        self._rest_close_done: set[str] = set()
        self._rest_close_countdown = None
        self._rest_close_timer = QTimer(self)
        self._rest_close_timer.setInterval(15_000)
        # Not inside the timer's own event: Windows does not let a timer fire
        # again while a box opened from it is still up, and the next try is due.
        self._rest_close_timer.timeout.connect(
            lambda: QTimer.singleShot(0, self, lambda: self._check_rest_close()))
        self._rest_close_retry = RestCloseRetry(
            None if QApplication.platformName() == "offscreen" else APP_DIR / "rest-close-again.json")
        self._rest_close_done.update(self._rest_close_retry.cancelled)
        self._rest_close_looks: dict[str, int] = {}
        self._rest_close_timer.start()
        # Holidays: each one told ONCE, also across restarts (kept on disk a
        # few days); the same 15 s timer keeps checking for new ones.
        self._special_day_notified: set[str] = self._load_special_day_notified()
        self._rest_close_timer.timeout.connect(lambda: self._check_special_days())
        QTimer.singleShot(1500, self, lambda: self._check_special_days())
        self.signals.ctrader_decimal_suggestion.connect(
            self._show_ctrader_decimal_suggestion
        )
        self.signals.contract_converted.connect(self._after_contract_converted)
        self.signals.duplicate_entry_decision.connect(
            self._show_duplicate_entry_decision
        )
        self.signals.instruction.connect(self._show_instruction)
        self.signals.sheet_note.connect(self._show_sheet_note)
        self.signals.ruler_sheet.connect(self._show_ruler_sheet)
        self.signals.trade_sheet_settings.connect(self._show_trade_sheet_settings)
        self.signals.balance_warning.connect(self._set_balance_warning)
        self.signals.balance_warning_cleared.connect(self._clear_balance_warning)
        self.signals.trade_values_preview.connect(self._show_trade_values_preview)
        self.signals.sheet_value_error.connect(self._sheet_value_error)
        self.signals.sheet_validation.connect(self._show_sheet_validation)
        self.signals.trade_settings_finished.connect(self._finish_trade_settings_write)
        self.signals.operation_started.connect(self._hide_for_operation)
        self.signals.operation_finished.connect(self._restore_after_operation)
        self.signals.operation_minimized.connect(self._minimize_after_operation)
        self.signals.window_binding_result.connect(self._on_window_binding_result)
        self.signals.auto_entry_result.connect(self._queue_auto_entry_result)
        self._window_binding_dialog = None
        self._auto_entry_receipt = None
        self.emergency = EmergencyController(self._emergency_callback)
        self.emergency.on_commit.append(self._entry_started)
        self.windows = WindowController(self.emergency)
        self.windows.cover_told = self._say_covered
        release_left_on_top()   # an operation cut short by LAB closing
        threading.Thread(target=self.windows.warm_ocr, daemon=True).start()
        self.automation = PlatformAutomation(
            self.store.data, self.windows, self.emergency, self.log,
            profile_name=self.profiles.active_name,
        )
        # A pip / index name a fill confirmed on screen is saved on THIS
        # thread (the fill runs in a worker).
        self.signals.ctrader_learned.connect(self._store_ctrader_learned)
        self.signals.margin_reminder.connect(self._show_margin_reminder)
        self.automation.learned_callback = self.signals.ctrader_learned.emit
        self.automation.kept_index_offset = AutoEntryJournal(
            APP_DIR / "demo_auto_entry_journal.json").kept_index_offset
        self._build()
        # Style only our test helper widgets; all existing business callbacks remain intact.
        self.setStyleSheet(MAIN_THEME)
        self.signals.entry_price_reset.connect(self.entry_price_input.clear)
        self.signals.entry_price_reset.connect(self.entry_price_value.clear)
        self.signals.parameter_inputs_reset.connect(self._clear_parameter_inputs)
        self.signals.parameter_write_busy.connect(self._set_parameter_write_busy)
        self.signals.parameter_write_retry.connect(self._retry_parameter_write)
        self.signals.close_cash_refused.connect(self._close_cash_refused)
        self.signals.external_price_result.connect(self._show_external_price_result)
        self.signals.operation_hint_text.connect(self.set_operation_hint_text)
        self.signals.single_entry_done.connect(self._show_single_entry_done)
        self.signals.internal_targets_set.connect(
            lambda value: self._remember_internal_targets(*value))
        self.signals.internal_targets_left.connect(
            lambda text: self._flash_with_phone(text, 8000, floating=True))
        # Google busy: told by the task's thread once, while it is tried on.
        self.signals.sheet_busy.connect(self._show_sheet_busy)
        self.signals.stopped_note.connect(
            lambda text: self._flash_with_phone(text, 4000, floating=True))
        self.reader.on_busy = self.signals.sheet_busy.emit
        self.signals.remote_task_result.connect(self._other_device_sync_finished)
        self.signals.remote_task_result.connect(self._manual_sync_finished)
        self.signals.remote_task_result.connect(self._close_task_over)
        self._build_operation_hint()
        self._dock_top()
        QApplication.instance().installEventFilter(self)
        QShortcut(QKeySequence("Esc"), self, activated=self.emergency.stop)
        self.log("對沖小幫手已啟動。目前禁止程式送出訂單。")
        # Some Windows launcher/chrome combinations apply startup placement
        # *after* QWidget.__init__. Reapply the compact size once shown.
        QTimer.singleShot(80, self, self._dock_top)
        self._startup_platform_check_pending = True
        QTimer.singleShot(350, self, self.read_sheet)
        from . import close_time_note
        close_time_note.load(None if QApplication.platformName() == "offscreen"
                             else APP_DIR / "close-time-notes.json")
        QTimer.singleShot(4000, self, self._prewarm_profile_sheets)
        self._mobile_resume_timer = QTimer(self)
        self._mobile_resume_timer.setSingleShot(True)
        self._mobile_resume_timer.timeout.connect(self._resume_mobile_remote)
        self._mobile_resume_timer.start(500)

    def _mobile_remote(self):
        from .remote_ui import RemoteController
        if getattr(self, "remote_controller", None) is None:
            self.remote_controller = RemoteController(self)
            notifications = getattr(getattr(self.remote_controller, "server", None), "notifications", None)
            if notifications is not None:
                # What the phone formats need from the desktop (read only).
                notifications.context = lambda: {
                    "rest_close": self.rest_close_schedule(),
                    "has_position": getattr(self, "live_pnl_state", None) is not None}
        return self.remote_controller

    def _resume_mobile_remote(self):
        # No listener or credentials are created until explicitly enabled.
        self._mobile_resume_timer.stop()
        if (self.store.path.parent / "mobile-remote.sqlite3").exists():
            try:
                controller = self._mobile_remote()
                if controller.store.setting("enabled") == "1":
                    if controller.server.http.isListening():
                        return
                    if controller._busy():
                        self._mobile_resume_timer.start(500)
                        return
                    controller.resume()
            except ValueError:
                self.log("手機連線未能恢復，請在管理選單重新開啟。")

    def open_mobile_remote(self):
        if self.can_update():
            try:
                self._mobile_remote().show_settings()
            except ValueError as exc:
                QMessageBox.warning(self, '手機連線', str(exc))

    OPERATION_HINT = "操作進行中｜按 ESC 或右鍵停止"

    def _entry_started(self) -> None:
        """Any thread: the first order (or 平倉) is about to be clicked - from
        here it is finished, never stopped half way."""
        word = "平倉" if getattr(self, "_active_task_name", "") == "兩邊平倉" else "進場"
        self.signals.operation_hint_text.emit(f"正在{word}｜完成前不能停止")

    def _say_covered(self, name) -> None:
        """Any thread: a click waits because of 「name」 / it is gone ('')."""
        running = getattr(self.emergency, "committed", False) is True
        if name:
            text = f"平台被「{name}」擋住，請把它移開" + ("" if running else "｜按 ESC 或右鍵停止")
        else:
            text = "操作進行中｜完成前不能停止" if running else self.OPERATION_HINT
        self.signals.operation_hint_text.emit(text)

    def _build_operation_hint(self) -> None:
        self._operation_restore_geometry = None
        self._operation_restore_maximized = False
        self._operation_screen = None
        self._calibration_dialog_active = False
        self.operation_hint = QLabel(self.OPERATION_HINT)
        self.operation_hint.setWindowFlags(
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
        )
        self.operation_hint.setAlignment(Qt.AlignCenter)
        self.operation_hint.setMinimumHeight(32)
        # Stays above the platform LAB puts on top during an operation.
        _windows_module.KEEP_ABOVE_PLATFORM[:] = [int(self.operation_hint.winId())]
        self.operation_hint.setStyleSheet(
            "QLabel {"
            "background: rgba(20, 20, 20, 210);"
            "color: white;"
            "padding: 6px 18px;"
            "border: 1px solid rgba(235, 232, 240, 90);"
            "border-radius: 5px;"
            "font-size: 12px;"
            "}"
        )
        self.operation_hint.adjustSize()

    def _hide_for_operation(self) -> None:
        news_dialog = getattr(self, '_news_alert_dialog', None)
        if news_dialog is not None and news_dialog.isVisible():
            self._pending_news_alerts = list(dict.fromkeys(
                self._news_popup_items + self._pending_news_alerts))[-20:]
            news_dialog.close()
            self._news_alert_timer.start()
        panel = getattr(self, "side_panel", None)
        if panel is not None:
            panel.hide()
        self._operation_main_was_shown = not self.isHidden()
        if not self.isHidden():
            self._operation_restore_geometry = self.geometry()
            self._operation_restore_maximized = self.isMaximized()
        screen = self.screen()
        self._operation_screen = screen
        self.hide()
        if screen is not None:
            area = screen.availableGeometry()
            self.operation_hint.adjustSize()
            self.operation_hint.move(
                area.x() + (area.width() - self.operation_hint.width()) // 2,
                area.y() + 4,
            )
        self.operation_hint.show()
        self.operation_hint.raise_()
        self._park_notices()

    def set_operation_hint_text(self, text: str) -> None:
        set_waiting_label(self.operation_hint, text)
        self.operation_hint.adjustSize()
        screen = self._operation_screen
        if screen is None or not shiboken6.isValid(screen):
            # Windows may replace the QScreen mid-operation (display wake).
            screen = self.screen()
        if screen is not None:
            area = screen.availableGeometry()
            self.operation_hint.move(
                area.x() + (area.width() - self.operation_hint.width()) // 2,
                area.y() + 4,
            )
        if self.operation_hint.isVisible():
            self.operation_hint.raise_()

    def _restore_after_operation(self) -> None:
        self._unpark_notices()
        self.operation_hint.hide()
        self.set_operation_hint_text(self.OPERATION_HINT)   # not the last one's words
        panel = getattr(self, "side_panel", None)
        if getattr(self, "_side_fill_active", False) is True:
            # Side-origin fills keep the broker visible. The collapsed
            # panel returns without activating or reopening the main UI,
            # but the main window comes back minimised: hiding it for good
            # removed its taskbar button until the sidebar's home button.
            if getattr(self, "_operation_main_was_shown", True):
                geometry = getattr(self, "_operation_restore_geometry", None)
                if geometry is not None:
                    self.setGeometry(geometry)
                self.showMinimized()
            self._operation_restore_geometry = None
            self._operation_restore_maximized = False
            self._operation_screen = None
            self._restore_side_panel_after_operation(panel)
            return
        if self._calibration_dialog_active:
            self.hide()
            self._operation_restore_geometry = None
            self._operation_restore_maximized = False
            self._operation_screen = None
            self._restore_side_panel_after_operation(panel)
            return
        if self._operation_restore_maximized:
            self.showMaximized()
        else:
            self.showNormal()
            if self._operation_restore_geometry is not None:
                self.setGeometry(self._operation_restore_geometry)
        self._operation_restore_geometry = None
        self._operation_restore_maximized = False
        self._operation_screen = None
        self.raise_()
        self.activateWindow()
        self._restore_side_panel_after_operation(panel)

    def _restore_side_panel_after_operation(self, panel) -> None:
        """Re-dock the sidebar; a docking error must not abort the caller's restore."""
        if panel is None or not self.side_panel_checkbox.isChecked():
            return
        try:
            panel.show()
            panel.dock()
        except Exception:
            crash_log.record("re-dock sidebar after operation")

    def _park_notices(self) -> None:
        """While the platforms are operated, our always-on-top notices must
        not cover a price or field the automation reads or clicks (2026-12-08:
        the MT5 quote could not be read during a phone entry). They move off
        screen - still open and still on the phone - and come back when the
        operation ends. Questions waiting for an answer (modal) stay put.
        Runs again every 0.2 s for notices that appear meanwhile."""
        parked = self.__dict__.setdefault("_parked_notices", {})
        screens = QApplication.screens()
        if not screens:
            return
        area = screens[0].virtualGeometry()
        keep = (self, getattr(self, "operation_hint", None), getattr(self, "side_panel", None))
        for widget in QApplication.topLevelWidgets():
            try:
                if (any(widget is other for other in keep) or not widget.isVisible()
                        or not isinstance(widget, (QDialog, _FloatingToast)) or widget.isModal()
                        or not widget.windowFlags() & Qt.WindowStaysOnTopHint
                        or not widget.frameGeometry().intersects(area)):
                    continue
                # A notice moved back meanwhile (re-laid out beside the side
                # panel) is parked again from its new place.
                parked[id(widget)] = (widget, widget.pos())
                widget.move(area.right() + 400, area.top())
            except RuntimeError:
                continue
        timer = getattr(self, "_park_timer", None)
        if timer is None:
            timer = self._park_timer = QTimer(self)
            timer.setInterval(200)
            timer.timeout.connect(self._park_notices)
        if not timer.isActive():
            timer.start()

    def _unpark_notices(self) -> None:
        timer = getattr(self, "_park_timer", None)
        if timer is not None:
            timer.stop()
        for widget, position in (self.__dict__.pop("_parked_notices", None) or {}).values():
            if shiboken6.isValid(widget):
                try:
                    widget.move(position)
                except RuntimeError:
                    pass

    def initialize_side_panel(self) -> None:
        self._get_event_calendar()  # Alerts also run when the sidebar is disabled.
        # Opening the helper parks the side panel at the screen edge; it only
        # expands when its tab is clicked.
        self.toggle_side_panel(self.side_panel_checkbox.isChecked(), collapsed=True)

    def toggle_side_panel(self, enabled: bool, *, collapsed: bool = False) -> None:
        from .side_panel import SideQuickPanel
        if not hasattr(self, "side_panel"):
            self.side_panel = None
        self.side_panel_checkbox.blockSignals(True)
        self.side_panel_checkbox.setChecked(enabled)
        self.side_panel_checkbox.blockSignals(False)
        if enabled:
            if self.side_panel is None:
                self.side_panel = SideQuickPanel(self)
            self.side_panel.start()
            if collapsed:
                self.side_panel.set_collapsed(True)
        elif self.side_panel is not None:
            self.side_panel.suspend()
        self.save_ui_state()

    def fill_both_from_side_panel(self) -> None:
        panel = getattr(self, "side_panel", None)
        if (panel is None or not panel.fill_button.isEnabled()
                or not self.can_update()):
            return
        self._side_fill_active = True
        self._side_last_origin = True
        panel.set_collapsed(True)
        try:
            self._launch_fill(("internal", "external"))
        finally:
            if not self._active_tasks and not self._fill_waiting_for_sheet:
                self._side_fill_active = False

    def showEvent(self, event) -> None:
        # Explicitly opening the main window returns subsequent operations
        # to its normal foreground behavior.
        self._side_fill_active = False
        super().showEvent(event)
        self._allow_taskbar_minimize()

    def _allow_taskbar_minimize(self) -> None:
        """Frameless windows lack the minimize style, so a click on the
        taskbar button only ever showed the window. With it, the second
        click hides it again like any other program."""
        if sys.platform != "win32" or QApplication.platformName() == "offscreen":
            return
        try:
            import ctypes
            user32 = ctypes.windll.user32
            hwnd = int(self.winId())
            style = user32.GetWindowLongW(hwnd, -16)  # GWL_STYLE
            wanted = style | 0x00020000 | 0x00080000  # WS_MINIMIZEBOX | WS_SYSMENU
            if wanted != style:
                user32.SetWindowLongW(hwnd, -16, wanted)
        except Exception:
            pass

    def _minimize_after_operation(self) -> None:
        # Completed operations must return the helper to the foreground.
        self._restore_after_operation()

    def _build(self) -> None:
        # Three independent, directly accessible workspaces. Trade is a
        # compact NON-SCROLLING page; lower-frequency controls live in Edit.
        self.main_pages = QStackedWidget(self)
        self.main_pages.setObjectName("mainPages")
        self.setCentralWidget(self.main_pages)
        central = QWidget()
        central.setObjectName("appSurface")
        self.trade_page = central
        self.main_pages.addWidget(central)
        main = QVBoxLayout(central)
        main.setContentsMargins(22, 14, 22, 10)
        main.setSpacing(9)

        # Phase 3: one compact, truly window-integrated titlebar. The main
        # scrollable content starts immediately beneath it, with no second
        # dashboard toolbar row.
        self.title_bar = CompactTitleBar(self)
        top_row = QHBoxLayout(self.title_bar)
        top_row.setContentsMargins(10, 2, 3, 2)
        top_row.setSpacing(5)
        self.setMenuWidget(self.title_bar)

        title = QLabel("對沖小幫手")
        title.setObjectName("appTitle")
        title.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        top_row.addWidget(title)
        top_row.addSpacing(6)
        self.page_nav: dict[str, QPushButton] = {}
        for title in ("交易", "編輯", "紀錄", "消息"):
            nav = QPushButton(title)
            nav.setObjectName("nav" + {"交易":"Trade","編輯":"Edit","紀錄":"Records","消息":"News"}[title])
            nav.setCheckable(True)
            nav.setChecked(title == "交易")
            nav.clicked.connect(lambda _checked=False, name=title: self.switch_workspace(name))
            top_row.addWidget(nav)
            self.page_nav[title] = nav
        self.news_badge = QLabel(self.page_nav['消息'])
        self.news_badge.setObjectName('unreadNewsDot')
        self.news_badge.setFixedSize(6, 6)
        self.news_badge.setStyleSheet('background:#ff516b; border:0; border-radius:3px;')
        self.news_badge.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.news_badge.setAccessibleName('有新的重大消息')
        self.page_nav['消息'].installEventFilter(self)
        self.news_badge.hide()
        self._pending_news_alerts = []
        self._news_alert_dialog = None
        self._news_alert_timer = QTimer(self)
        self._news_alert_timer.setInterval(1000)
        self._news_alert_timer.timeout.connect(lambda: self._show_pending_news_alert())
        top_row.addSpacing(5)
        label_profile = QLabel("目前方案")
        label_profile.setObjectName("moduleKicker")
        label_profile.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        top_row.addWidget(label_profile)
        self.profile_combo = DraggableProfileCombo()
        self.profile_combo.setObjectName("headerProfileCombo")
        self.profile_combo.setMinimumWidth(133)
        self.profile_combo.setMaximumWidth(215)
        # As wide as its names need (up to the limit above), also for a 方案
        # made or renamed later: the width was fixed at the first show.
        self.profile_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.profile_combo.set_names(self.profiles.names())
        self.profile_combo.setCurrentText(self.profiles.active_name)
        top_row.addWidget(self.profile_combo)

        self.profile_manage_button = ToolbarMenuButton()
        self.profile_manage_button.setObjectName("profile_manage_button")
        self.profile_manage_button.setText("管理")
        self.profile_manage_button.setIcon(themed_icon("gear", "#b8afb9", 16))
        self.profile_manage_button.setIconSize(QSize(16, 16))
        self.profile_manage_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.profile_manage_button.setToolTip("建立、重新命名或刪除目前方案")
        self.profile_manage_button.setPopupMode(QToolButton.InstantPopup)
        self.profile_manage_menu = QMenu(self.profile_manage_button)
        for label, icon_name, callback in (
            ("建立新方案", "plus", self.create_profile),
            ("重新命名目前方案", "edit", self.rename_profile),
        ):
            action = self.profile_manage_menu.addAction(
                themed_icon(icon_name, "#c4d6e8", 16), label
            )
            action.triggered.connect(callback)
        self.profile_manage_menu.addSeparator()
        delete_action = self.profile_manage_menu.addAction(
            themed_icon("trash", "#e69a9c", 16), "刪除目前方案"
        )
        delete_action.triggered.connect(self.delete_profile)
        self.profile_manage_button.setMenu(self.profile_manage_menu)
        self.profile_manage_menu.addSeparator()
        mobile_action = self.profile_manage_menu.addAction("手機連線")
        mobile_action.triggered.connect(self.open_mobile_remote)
        top_row.addWidget(self.profile_manage_button)
        top_row.addStretch(1)

        self.sheet_note_indicator = SheetNoteIndicator()
        top_row.addWidget(self.sheet_note_indicator)
        help_button = QPushButton("Help")
        help_button.setObjectName("headerHelpButton")
        help_button.setIcon(themed_icon("help"))
        help_button.setIconSize(QSize(16, 16))
        help_button.clicked.connect(self.open_help)
        top_row.addWidget(help_button)
        # 開啟平台: start each 方案's cTrader / MT5 the way it was bound.
        self.open_platforms_button = QPushButton("開啟平台")
        self.open_platforms_button.setObjectName("headerOpenPlatformsButton")
        self.open_platforms_button.setIcon(themed_icon("open-app"))
        self.open_platforms_button.setIconSize(QSize(16, 16))
        self.open_platforms_menu = QMenu(self.open_platforms_button)
        self.open_platforms_menu.setStyleSheet(
            "QMenu {background:#17151e;color:#eae4f2;border:1px solid #3c3548;"
            "border-radius:7px;padding:4px;} QMenu::item {padding:5px 16px;}"
            " QMenu::item:selected {background:#2c2638;}")
        self.open_current_platforms_action = self.open_platforms_menu.addAction("開啟目前方案的平台")
        self.open_current_platforms_action.triggered.connect(lambda: self.open_platforms(False))
        self.open_all_platforms_action = self.open_platforms_menu.addAction("開啟全部方案的平台")
        self.open_all_platforms_action.triggered.connect(lambda: self.open_platforms(True))
        self.open_platforms_menu.aboutToShow.connect(self._refresh_open_platforms_menu)
        self.open_platforms_button.clicked.connect(
            lambda: self.open_platforms_menu.popup(self.open_platforms_button.mapToGlobal(
                QPoint(0, self.open_platforms_button.height() + 2))))
        top_row.addWidget(self.open_platforms_button)
        sheet_url_button = QPushButton("打開試算表")
        self.sheet_url_button = sheet_url_button   # tooltip: the sheet's full name
        sheet_url_button.setObjectName("headerSheetButton")
        sheet_url_button.setIcon(themed_icon("link"))
        sheet_url_button.setIconSize(QSize(16, 16))
        sheet_url_button.clicked.connect(self.open_sheet_url)
        top_row.addWidget(sheet_url_button)

        self.auto_entry_on_fill_both = QCheckBox("兩邊自動進場")
        self.auto_entry_on_fill_both.setObjectName("auto_entry_on_fill_both")
        self.auto_entry_on_fill_both.setToolTip(
            "僅在按「填入兩邊」時生效；進場前先核對兩個帳戶身分與所有欄位，"
            "確認唯一持倉識別後才允許嘗試送單；Live 帳戶會建立真實倉位。"
            "任何結果不確定會停止，不會重送或自行平倉。"
        )
        # Restore the user's previously confirmed preference. This only
        # checks a box: starting the GUI never runs fill/order callbacks.
        self.auto_entry_on_fill_both.setChecked(
            bool(self.store.data["ui"].get("auto_entry_on_fill_both",False))
        )
        self.auto_entry_on_fill_both.toggled.connect(self._confirm_auto_entry_toggle)
        # A single-line safety toggle replaces the former full-width row.
        self.auto_entry_on_fill_both.setToolTip(
            self.auto_entry_on_fill_both.toolTip()
            + " 〔送單流程待設定〕"
        )
        # Toggle is placed in the compact trade action row below.

        self.display_settings_button = ToolbarMenuButton()
        self.display_settings_button.setObjectName("display_settings_button")
        self.display_settings_button.setText("顯示設定")
        self.display_settings_button.setIcon(themed_icon("sliders", "#b8afb9", 16))
        self.display_settings_button.setIconSize(QSize(16, 16))
        self.display_settings_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.display_settings_button.setToolTip(
            "TradingView 顯示設定及視窗置頂" if TRADINGVIEW_ENABLED else "顯示設定及視窗置頂")
        self.display_settings_button.setPopupMode(QToolButton.InstantPopup)
        display_menu = QMenu(self.display_settings_button)
        display_container = QWidget(display_menu)
        display_layout = QVBoxLayout(display_container)
        display_layout.setContentsMargins(14, 10, 14, 10)
        display_layout.setSpacing(10)
        self.tv_draw_internal = QCheckBox("TV 顯示場內", display_container)
        self.tv_draw_internal.setChecked(
            bool(self.store.data["ui"].get("tv_draw_internal", False))
        )
        self.tv_draw_internal.toggled.connect(lambda _: self.save_ui_state())
        display_layout.addWidget(self.tv_draw_internal)
        self.tv_draw_internal.setVisible(TRADINGVIEW_ENABLED)     # nothing to tick while it is switched off
        self.show_calibration_badges = QCheckBox(
            "顯示校準未完成紅點", display_container
        )
        self.show_calibration_badges.setChecked(
            bool(self.store.data["ui"].get("show_calibration_badges", True))
        )
        self.show_calibration_badges.toggled.connect(
            lambda _: self.save_ui_state()
        )
        self.show_calibration_badges.toggled.connect(
            lambda _: self._refresh_calibration_badges()
        )
        display_layout.addWidget(self.show_calibration_badges)
        self.side_panel_checkbox = QCheckBox("顯示側邊快捷", display_container)
        self.side_panel_checkbox.setChecked(
            bool(self.store.data["ui"].get("side_panel_enabled", True))
        )
        self.side_panel_checkbox.toggled.connect(self.toggle_side_panel)
        display_layout.addWidget(self.side_panel_checkbox)
        # 側邊快捷's 目前持倉 (the same for every 方案).
        self.side_live_two = QCheckBox("側邊同時顯示兩個持倉", display_container)
        self.side_live_two.setToolTip("兩個方案同時持倉時，自動多開一個持倉視窗。\n"
                                      "不勾選：要看時按「目前持倉」方案清單右邊的小視窗圖示。")
        self.side_live_two.setChecked(bool(self._shared_setting("side_live_two", True)))
        self.side_live_two.toggled.connect(self._side_live_two_changed)
        display_layout.addWidget(self.side_live_two)
        size_row = QWidget(display_container)
        size_layout = QHBoxLayout(size_row)
        size_layout.setContentsMargins(0, 2, 0, 2)
        size_layout.setSpacing(6)
        size_layout.addWidget(QLabel("側邊持倉大小", size_row))
        from .extra_live import SIZE_LABELS
        self.side_live_size_buttons = {}
        chosen = self._shared_setting("side_live_size", "medium")
        for key, caption in SIZE_LABELS:
            button = QPushButton(caption, size_row)
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setFixedSize(34, 28)
            button.setStyleSheet(
                "QPushButton{border-radius:6px;padding:0;min-height:0;font-size:12px;"
                "background:#1c1b23;color:#c9c3d6;border:1px solid #34303d;}"
                "QPushButton:hover{border-color:#6f5fae;}"
                "QPushButton:checked{background:#6f54d8;color:#ffffff;border-color:#8d77ea;}")
            button.setChecked(key == chosen)
            button.clicked.connect(lambda _=False, k=key: self._side_live_size_chosen(k))
            size_layout.addWidget(button)
            self.side_live_size_buttons[key] = button
        size_layout.addStretch(1)
        size_row.setFixedHeight(34)
        display_layout.addWidget(size_row)
        self.always_on_top = QCheckBox("保持最上層", display_container)
        self.always_on_top.setChecked(False)
        self.always_on_top.toggled.connect(self.set_always_on_top)
        display_layout.addWidget(self.always_on_top)
        for option in (self.tv_draw_internal, self.show_calibration_badges,
                       self.side_panel_checkbox, self.side_live_two, self.always_on_top):
            install_checkmark_only_indicator(option)
        display_action = QWidgetAction(display_menu)
        display_action.setDefaultWidget(display_container)
        display_menu.addAction(display_action)
        self.display_settings_button.setMenu(display_menu)
        top_row.addWidget(self.display_settings_button)
        top_row.addSpacing(3)

        self.chrome_minimize = WindowChromeButton("minimize", self.title_bar)
        self.chrome_maximize = WindowChromeButton("maximize", self.title_bar)
        self.chrome_close = WindowChromeButton("close", self.title_bar)
        self.chrome_minimize.clicked.connect(self.showMinimized)
        self.chrome_maximize.clicked.connect(self.toggle_maximized)
        self.chrome_close.clicked.connect(self.close_by_user)
        chrome_controls = QHBoxLayout()
        chrome_controls.setContentsMargins(0, 0, 0, 0)
        chrome_controls.setSpacing(1)
        chrome_controls.addWidget(self.chrome_minimize)
        chrome_controls.addWidget(self.chrome_maximize)
        chrome_controls.addWidget(self.chrome_close)
        top_row.addLayout(chrome_controls)

        self.profile_combo.currentTextChanged.connect(self.switch_profile)
        self.profile_combo.orderChanged.connect(self.reorder_profiles)

        # One unified market-information area: platform selectors above the
        # same panel's complete sheet data, instead of two stacked cards.
        platforms = QWidget()
        platforms.setObjectName("platformSelectorRow")
        platform_layout = QHBoxLayout(platforms)
        platform_layout.setContentsMargins(0, 1, 0, 2)
        platform_layout.setSpacing(18)
        self.internal_platform = ChevronCombo()
        self.internal_platform.addItems(PLATFORMS)
        self.internal_platform.insertSeparator(len(PLATFORMS))
        self.internal_platform.addItems((SIDE_OTHER, SIDE_NONE))
        self.internal_platform.setPlaceholderText("請選擇")
        self.internal_platform.setCurrentIndex(platform_index(self.internal_platform, self.store.data["ui"]["internal_platform"]))
        self.external_platform = ChevronCombo()
        self.external_platform.addItems(PLATFORMS)
        self.external_platform.insertSeparator(len(PLATFORMS))
        self.external_platform.addItems((SIDE_OTHER, SIDE_NONE))
        self.external_platform.setPlaceholderText("請選擇")
        self.external_platform.setCurrentIndex(platform_index(self.external_platform, self.store.data["ui"]["external_platform"]))
        self.internal_platform.currentTextChanged.connect(
            lambda _value: self._platform_selection_changed(self.internal_platform)
        )
        self.external_platform.currentTextChanged.connect(
            lambda _value: self._platform_selection_changed(self.external_platform)
        )
        self._platform_previous = {id(combo): combo.currentText()
                                   for combo in (self.internal_platform, self.external_platform)}
        # Match the exact same two equal-width columns used by the trade data.
        # Unlike the previous four independent widgets, these headers cannot
        # drift out of alignment when the window is resized.
        self._platform_selection_dots = {}
        for title, combo in (("場內", self.internal_platform),
                             ("場外", self.external_platform)):
            header_cell = QWidget(platforms)
            header_cell.setObjectName("tradePlatformCell")
            header_layout = QHBoxLayout(header_cell)
            header_layout.setContentsMargins(0, 0, 0, 0)
            header_layout.setSpacing(7)
            header_label = QLabel(title)
            header_label.setProperty("role", "caption")
            header_layout.addWidget(header_label)
            combo.setMinimumWidth(151)
            combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            header_layout.addWidget(combo, 1)
            dot = QLabel(combo)
            dot.setObjectName("platformSelectionRequiredDot")
            dot.setFixedSize(6, 6)
            dot.setStyleSheet("background-color:#fa5362;border-radius:3px;")
            dot.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            dot.setVisible(combo.currentIndex() < 0)
            combo.installEventFilter(self)
            self._platform_selection_dots[combo] = dot
            platform_layout.addWidget(header_cell, 1)

        # An inline section heading keeps Refresh on the very same baseline.
        # The QGroupBox remains for object identity / regressions, but its
        # painted title is replaced by this explicit, compact toolbar.
        data_box = QGroupBox("")
        data_box.setObjectName("dataCard")
        data_box.setMinimumHeight(320)
        data_box.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        data_shell = QVBoxLayout(data_box)
        data_shell.setContentsMargins(6, 3, 6, 5)
        data_shell.setSpacing(4)
        reload_header = QWidget(data_box)
        reload_header.setObjectName("reloadToolbar")
        reload_layout = QHBoxLayout(reload_header)
        reload_layout.setContentsMargins(0, 0, 0, 0)
        reload_layout.setSpacing(4)
        data_heading = QLabel("交易資訊", reload_header)
        data_heading.setObjectName("tradeDataHeading")
        reload_layout.addWidget(data_heading)
        # 有沒有持倉／距上次平倉多久 of the 方案 on screen (display only).
        self.position_status_label = QLabel("", reload_header)
        self.position_status_label.setObjectName("positionStatus")
        self.position_status_label.setTextFormat(Qt.RichText)
        self.position_status_label.setStyleSheet("font-size:12px;background:transparent;")
        reload_layout.addSpacing(16)
        reload_layout.addWidget(self.position_status_label)
        reload_layout.addStretch(1)
        data_shell.addWidget(reload_header)
        sheet_separator = QFrame(data_box)
        sheet_separator.setObjectName("dataSeparator")
        sheet_separator.setFrameShape(QFrame.HLine)
        data_shell.addWidget(sheet_separator)
        sheet_values = QWidget(data_box)
        sheet_values.setObjectName("sheetDataValues")
        data_layout = QVBoxLayout(sheet_values)
        # Keep the final SL row comfortably clear of the account-progress
        # section below, especially when the window is shown at compact size.
        data_layout.setContentsMargins(0, 0, 0, 2)
        data_layout.setSpacing(2)
        data_shell.addWidget(sheet_values, 1)
        self.data_labels: dict[str, QLabel] = {}

        def info_item(text: str, key: str) -> QWidget:
            """Only relocate the 11 existing QLabel values; retain every key."""
            row_widget = QWidget(sheet_values)
            row_widget.setObjectName("tradeDataPair")
            pair = QHBoxLayout(row_widget)
            pair.setContentsMargins(0, 0, 0, 0)
            pair.setSpacing(9)
            name_label = QLabel(text)
            name_label.setProperty("role", "caption")
            value = QLabel("-")
            value.setProperty("role", "value")
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.data_labels[key] = value
            pair.addWidget(name_label)
            pair.addStretch(1)
            pair.addWidget(value)
            return row_widget

        # Platform selectors are the first content row, with wider inputs.
        # Keep exactly two matched columns for the detailed data below.
        data_layout.addWidget(platforms)
        data_layout.addSpacing(0)
        # Three equally spaced, optically centered summary cells. Labels
        # and values share the same center; none are right-pinned anymore.
        summary_layout = QHBoxLayout()
        summary_layout.setSpacing(18)
        stage_cell = QWidget(sheet_values)
        stage_cell.setObjectName("centeredSummaryCell")
        stage_layout = QVBoxLayout(stage_cell)
        stage_layout.setContentsMargins(0, 2, 0, 3)
        stage_layout.setSpacing(3)
        stage_label = QLabel("階段")
        stage_label.setProperty("role", "caption")
        stage_label.setAlignment(Qt.AlignCenter)
        self.stage_selector = ChevronCombo()
        self.stage_selector.setObjectName("tradeStageSelector")
        self.stage_selector.setProperty("centerCurrentText", True)
        self.stage_selector.setPlaceholderText("尚未讀取")
        self.stage_selector.setMinimumWidth(0)
        self.stage_selector.setEnabled(False)
        self.stage_selector.currentTextChanged.connect(self._stage_selection_changed)
        stage_layout.addWidget(stage_label)
        stage_layout.addWidget(self.stage_selector)
        summary_layout.addWidget(stage_cell, 1)
        for text, key in (
            ("商品", "symbol"),
            ("表格方向", "sheet_direction"),
            ("原始 SL", "original_sl_points"),
        ):
            summary_cell = QWidget(sheet_values)
            summary_cell.setObjectName("centeredSummaryCell")
            summary_cell_layout = QVBoxLayout(summary_cell)
            summary_cell_layout.setContentsMargins(0, 2, 0, 3)
            summary_cell_layout.setSpacing(3)
            summary_name = QLabel(text)
            summary_name.setProperty("role", "caption")
            summary_name.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
            summary_value = QLabel("-")
            summary_value.setProperty("role", "value")
            summary_value.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
            self.data_labels[key] = summary_value
            summary_cell_layout.addWidget(summary_name)
            summary_cell_layout.addWidget(summary_value)
            if key == "symbol":
                # 商品 = 主要計算區 D2: picked here like 階段 (written back to
                # D2, then read again). A sheet without a D2 list keeps the text.
                self.product_selector = ChevronCombo()
                self.product_selector.setObjectName("tradeProductSelector")
                self.product_selector.setAccessibleName("商品")
                self.product_selector.setProperty("centerCurrentText", True)
                self.product_selector.setPlaceholderText("尚未讀取")
                self.product_selector.setMinimumWidth(0)
                self.product_selector.setEnabled(False)
                self.product_selector.hide()
                self.product_selector.currentIndexChanged.connect(self._product_selection_changed)
                summary_cell_layout.addWidget(self.product_selector)
            summary_layout.addWidget(summary_cell, 1)
        data_layout.addLayout(summary_layout)

        data_divider = QFrame(sheet_values)
        data_divider.setObjectName("infoInnerDivider")
        data_divider.setFrameShape(QFrame.HLine)
        data_layout.addWidget(data_divider)
        # The two detail lists retain matching column stretches beneath
        # the prominent platform-selection row and centered sheet summary.
        self.trade_detail_box = QWidget(sheet_values)
        self.trade_detail_box.setObjectName("tradeDetailBox")
        side_by_side = QHBoxLayout(self.trade_detail_box)
        side_by_side.setContentsMargins(0, 0, 0, 0)
        side_by_side.setSpacing(24)
        for entries in (
            (("方向", "internal_direction"), ("手數", "internal_lot"),
             ("止盈 TP", "internal_tp"), ("止損 SL", "internal_sl")),
            (("方向", "external_direction"), ("手數", "external_lot"),
             ("止盈 TP", "external_tp"), ("止損 SL", "external_sl")),
        ):
            side = QVBoxLayout()
            side.setSpacing(11)
            for text, key in entries:
                side.addWidget(info_item(text, key))
            side_by_side.addLayout(side, 1)
        data_layout.addWidget(self.trade_detail_box)
        for side in ("internal", "external"):      # same row height for all four rows
            for key in ("direction", "lot", "tp", "sl"):
                self.data_labels[f"{side}_{key}"].setTextFormat(Qt.RichText)   # 原值(刪除線) → 新值
        data_layout.addSpacing(16)
        data_box.setMinimumHeight(max(320, data_box.sizeHint().height() + 18))
        self.entry_price_input = QLineEdit()
        self.entry_price_input.returnPressed.connect(self.update_manual_entry_price)
        self.entry_price_value = QLabel("")
        # Trading cards are assembled into the final two-column layout below.

        parameter_box = QGroupBox("交易參數")
        parameter_box.setObjectName("parameterCard")
        parameter_box.setMinimumHeight(0)
        parameter_layout = QGridLayout(parameter_box)
        parameter_layout.setContentsMargins(4, 13, 4, 5)
        parameter_layout.setHorizontalSpacing(16)
        parameter_layout.setVerticalSpacing(9)
        self.internal_direction_input = ChevronCombo()
        self.internal_direction_input.addItem("買入", "BUY")
        self.internal_direction_input.addItem("賣出", "SELL")
        self.internal_direction_input.currentIndexChanged.connect(
            self.update_trade_direction
        )
        self.parameter_inputs: dict[str, QLineEdit] = {}
        self.parameter_update_button = QPushButton("更新")
        self.parameter_update_button.setIcon(themed_icon("refresh"))
        self.parameter_update_button.clicked.connect(self._confirm_ruler_inputs)
        self.parameter_update_button.clicked.connect(self.update_all_trade_parameters)
        self.daily_pnl_history_button = QPushButton("盈虧紀錄")
        self.daily_pnl_history_button.setIcon(themed_icon("history"))
        self.daily_pnl_history_button.setToolTip("每日獲利/虧損紀錄")
        self.daily_pnl_history_button.clicked.connect(self.show_daily_pnl_history)
        self.preview_sl_tp_button = QPushButton("查看止盈/損")
        self.preview_sl_tp_button.setIcon(themed_icon("eye"))
        self.preview_sl_tp_button.setToolTip("查看場內外止盈止損")
        self.preview_sl_tp_button.clicked.connect(self.show_internal_external_sl_tp)
        def parameter_cell(label_text: str, widget: QWidget) -> QWidget:
            cell = QWidget()
            layout = QHBoxLayout(cell)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(6)
            label = QLabel(label_text)
            label.setProperty("role", "caption")
            label.setMinimumWidth(91)
            layout.addWidget(label)
            layout.addWidget(widget, 1)
            return cell

        parameter_layout.addWidget(
            parameter_cell("場內多空", self.internal_direction_input),
            0,
            0,
        )
        parameter_fields = [
            ("場內餘額", "internal_balance"),
            ("每日獲利/虧損", "daily_pnl"),
            ("預期止損點/%數", "expected_sl_combined"),
            ("場內進場點位", "internal_entry_price"),
        ]
        positions = [(0, 1), (1, 0), (1, 1), (2, 0)]
        self.expected_sl_warning_badge = ExpectedSlWarningBadge(parameter_box)
        self.expected_sl_warning_badge.setCursor(Qt.PointingHandCursor)
        self.expected_sl_warning_badge.setToolTip(
            "預期止損距離比原始 SL 短，手數可能增加；請留意保證金限額。"
        )
        self.expected_sl_warning_badge.installEventFilter(self)
        self.expected_sl_warning_badge.hide()
        self.expected_sl_warning_container: QWidget | None = None
        self.balance_warning_badge = ExpectedSlWarningBadge(parameter_box)
        self.balance_warning_badge.setObjectName("internalBalanceWarningBadge")
        self.balance_warning_badge.setAccessibleName("場內餘額提醒")
        self.balance_warning_badge.setCursor(Qt.PointingHandCursor)
        self.balance_warning_badge.setToolTip(str(InvalidInternalTakeProfit()))
        self.balance_warning_badge.installEventFilter(self)
        self.balance_warning_badge.hide()
        self.balance_warning_container: QWidget | None = None
        self.pnl_warning_badge = ExpectedSlWarningBadge(parameter_box)
        self.pnl_warning_badge.setObjectName("dailyPnlWarningBadge")
        self.pnl_warning_badge.setAccessibleName("每日獲利/虧損提醒")
        self.pnl_warning_badge.setCursor(Qt.PointingHandCursor)
        self.pnl_warning_badge.installEventFilter(self)
        self.pnl_warning_badge.hide()
        self.pnl_warning_container: QWidget | None = None

        def parameter_cell(label_text: str, widget: QWidget) -> QWidget:
            cell = QWidget()
            layout = QHBoxLayout(cell)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(6)
            label = QLabel(label_text)
            label.setProperty("role", "caption")
            label.setMinimumWidth(91)
            layout.addWidget(label)
            layout.addWidget(widget, 1)
            return cell

        for (label, key), (row, column) in zip(parameter_fields, positions):
            entry = QLineEdit()
            entry.setFixedHeight(34)
            if key == "internal_entry_price":
                entry.setToolTip(
                    "主畫面的唯一手動進場價入口。輸入後按 Enter 或「更新」"
                    "寫回試算表；不會因此自動繪製 TV 或送單。"
                )
            if key in ("internal_balance", "daily_pnl"):
                entry.returnPressed.connect(
                    lambda key=key: self._confirm_ruler_field(key)
                )
            entry.returnPressed.connect(self._confirm_fill_text_inputs)
            entry.returnPressed.connect(self.update_all_trade_parameters)
            field_widget: QWidget = entry
            if key in ("expected_sl_combined", "internal_balance", "daily_pnl"):
                # Reserve a small clear area inside the edit so the corner
                # badge never covers the last digit of a right-aligned value.
                entry.setTextMargins(0, 0, 18, 0)
                field_widget = QWidget(parameter_box)
                field_widget.setObjectName({"expected_sl_combined": "expectedSlField",
                                            "daily_pnl": "dailyPnlField"}.get(key, "internalBalanceField"))
                field_layout = QGridLayout(field_widget)
                field_layout.setContentsMargins(0, 0, 0, 0)
                field_layout.setSpacing(0)
                field_layout.addWidget(entry, 0, 0)
                if key == "expected_sl_combined":
                    self.expected_sl_warning_container = field_widget
                    badge = self.expected_sl_warning_badge
                    entry.textChanged.connect(self._refresh_expected_sl_warning)
                elif key == "daily_pnl":
                    self.pnl_warning_container = field_widget
                    badge = self.pnl_warning_badge
                    # 旗子→: 目前餘額 − 今天的初始餘額 into this box.
                    self.day_start_button = _DayStartButton(entry, self._day_start_tooltip)
                    self.day_start_button.setObjectName("dayStartPnlButton")
                    self.day_start_button.setIcon(themed_icon("flag-start", "#9a90b0", 14))
                    self.day_start_button.setIconSize(QSize(14, 14))
                    self.day_start_button.setCursor(Qt.PointingHandCursor)
                    self.day_start_button.setFixedSize(30, 32)
                    self.day_start_button.setStyleSheet(
                        "QToolButton#dayStartPnlButton { background: transparent; border: 0;"
                        " border-radius: 5px; padding: 0; min-height: 0; }"
                        "QToolButton#dayStartPnlButton:hover { background: #1d1b24; }")
                    self.day_start_button.clicked.connect(lambda: self.fill_pnl_from_day_start("main"))
                    # Like the balance read key: a check after filling; editing
                    # the number or pressing 「更新」 brings the flag back.
                    entry.textChanged.connect(self._pnl_text_edited)
                    self.parameter_update_button.clicked.connect(
                        lambda: self._set_day_start_button_state("idle"))
                    entry.setTextMargins(0, 0, 48, 0)
                    self._day_start_inline = _InlineFieldControls(entry, (), self.day_start_button)
                    self.day_start_button.hide()
                else:
                    self.balance_warning_container = field_widget
                    badge = self.balance_warning_badge
                    # 「~」: a real button left of the box (in the label
                    # column, so the box lines up with the field below);
                    # the read icon stays inside the box at the right.
                    # (No 「−」 button: a typed 「-」 still works.)
                    self.balance_prefix_buttons = {}
                    for symbol, name in (("~", "balancePrefixTilde"),):
                        toggle = QToolButton()
                        toggle.setObjectName(name)
                        toggle.setText("~" if symbol == "~" else "\u2212")
                        toggle.setCheckable(True)
                        toggle.setFocusPolicy(Qt.NoFocus)   # Tab goes from box to box
                        toggle.setFixedSize(16, 16)  # square; two of them = box height
                        toggle.setCursor(Qt.PointingHandCursor)
                        toggle.setStyleSheet(
                            "QToolButton { padding: 0; margin: 0; min-height: 0; font-size: 12px;"
                            " border: 1px solid #4a4356; border-radius: 3px; background: #1d1b24; color: #d8d2e4; }"
                            "QToolButton:hover { background: #292733; border-color: #62568e; }"
                            "QToolButton:checked { background: #3a2f6e; border-color: #8a6fe0; color: #ffffff; }")
                        toggle.clicked.connect(lambda _c=False, s=symbol: self._toggle_balance_prefix(s))
                        self.balance_prefix_buttons[symbol] = toggle
                    entry.textChanged.connect(self._sync_balance_prefix_buttons)
                    self.read_balance_button = QToolButton(entry)
                    self.read_balance_button.setObjectName("readInternalBalance")
                    self.read_balance_button.setIcon(themed_icon("download", "#9a90b0", 14))
                    self.read_balance_button.setIconSize(QSize(14, 14))
                    self.read_balance_button.setCursor(Qt.PointingHandCursor)
                    self.read_balance_button.setFocusPolicy(Qt.NoFocus)   # as 「~」: Tab goes from box to box
                    self.read_balance_button.setFixedSize(30, 32)
                    # Flush with the box's right edge, no divider: part of the box.
                    self.read_balance_button.setStyleSheet(
                        "QToolButton#readInternalBalance { background: transparent; border: 0;"
                        " border-radius: 5px;"
                        " padding: 0; min-height: 0; }"
                        "QToolButton#readInternalBalance:hover { background: #1d1b24; }")
                    self.read_balance_button.setToolTip("讀取場內餘額")
                    self.read_balance_button.clicked.connect(lambda: self.balance_button_clicked("main"))
                    # Pressing 「更新」 directly also completes the filled value.
                    self.parameter_update_button.clicked.connect(
                        lambda: self._set_balance_button_state("idle")
                        if getattr(self, "_balance_button_state", "") == "ready" else None)
                    # Typing / deleting digits turns the check back into the read icon.
                    entry.textChanged.connect(self._balance_text_edited)
                    entry.setTextMargins(0, 0, 48, 0)
                    self._balance_inline = _InlineFieldControls(entry, (), self.read_balance_button)
                badge.setParent(field_widget)
                badge.setFixedSize(12, 12)
                field_widget.installEventFilter(self)
                if key == "internal_balance":
                    self.balance_intro_badge = ExpectedSlWarningBadge(field_widget, color="#5b9bf0")
                    self.balance_intro_badge.setObjectName("balanceIntroBadge")
                    self.balance_intro_badge.setAccessibleName("認識餘額與今日盈虧功能")
                    self.balance_intro_badge.setCursor(Qt.PointingHandCursor)
                    self.balance_intro_badge.setToolTip("認識餘額與今日盈虧功能")
                    self.balance_intro_badge.installEventFilter(self)
                    QApplication.instance().installEventFilter(self)
                    QTimer.singleShot(2000, self, self._offer_balance_intro)
                    self._balance_day_timer = QTimer(self)
                    self._balance_day_timer.setInterval(30_000)
                    self._balance_day_timer.timeout.connect(self._refresh_balance_read_state)
                    self._balance_day_timer.start()
            entry.textEdited.connect(lambda _text, box=entry: keep_number_box_halfwidth(box))
            self.parameter_inputs[key] = entry
            if key == "internal_balance":
                cell = parameter_cell(label, field_widget)
                caption = cell.layout().itemAt(0).widget()
                head = QWidget(cell)
                # Keys touch the box; the label column keeps the usual width
                # plus spacing, so the box still lines up with the one below.
                head.setFixedWidth(caption.minimumWidth() + cell.layout().spacing())
                cell.layout().setSpacing(0)
                head_layout = QHBoxLayout(head)
                head_layout.setContentsMargins(0, 0, 0, 0)
                head_layout.setSpacing(0)
                cell.layout().replaceWidget(caption, head)
                caption.setParent(head)
                caption.setMinimumWidth(0)
                head_layout.addWidget(caption)
                head_layout.addStretch(1)
                stack = QVBoxLayout()
                stack.setContentsMargins(0, 0, 0, 0)
                stack.setSpacing(2)
                stack.addStretch(1)      # the single 「~」 centred beside the box
                for toggle in self.balance_prefix_buttons.values():
                    stack.addWidget(toggle)
                stack.addStretch(1)
                head_layout.addLayout(stack)
                parameter_layout.addWidget(cell, row, column)
            else:
                parameter_layout.addWidget(
                    parameter_cell(label, field_widget), row, column
                )
        # Place compact secondary actions DIRECTLY next to the entry-price
        # field, sharing that row's visual baseline. No separate button row.
        param_inline = QWidget(parameter_box)
        param_inline.setObjectName("parameterInlineActions")
        inline_actions_layout = QHBoxLayout(param_inline)
        inline_actions_layout.setContentsMargins(0, 0, 0, 0)
        inline_actions_layout.setSpacing(7)
        self.preview_sl_tp_button.setObjectName("paramPreviewAction")
        self.parameter_update_button.setObjectName("paramUpdateAction")
        for action_button, width in (
            (self.preview_sl_tp_button, 114),
            (self.parameter_update_button, 72),
        ):
            action_button.setMinimumWidth(0)
            action_button.setMinimumWidth(width)
            action_button.setFixedHeight(31)
            action_button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            inline_actions_layout.addWidget(action_button, 2 if width == 114 else 1)
        parameter_layout.addWidget(param_inline, 2, 1)
        self.balance_audit_label = QLabel('尚未核對平台餘額')
        self.balance_audit_label.setObjectName("balanceAuditStatus")
        self.balance_audit_label.setFixedHeight(16)
        self.balance_audit_label.setStyleSheet('color:#99929f;font-size:10px;')
        parameter_layout.addWidget(self.balance_audit_label, 3, 0, 1, 2)
        self._balance_audit_timer = QTimer(self)
        self._balance_audit_timer.setInterval(1000)
        self._balance_audit_timer.timeout.connect(self._refresh_balance_audit)
        self._balance_audit_timer.start()
        self._operation_timer = QTimer(self)
        self._operation_timer.setInterval(100)
        self._operation_timer.timeout.connect(self._refresh_operation_controls)
        self._operation_timer.start()
        parameter_layout.setColumnStretch(0, 1)
        parameter_layout.setColumnStretch(1, 1)
        # Parameter controls will live above the fill actions on the right.

        actions = QGroupBox("交易操作")
        actions.setObjectName("actionsCard")
        action_layout = QGridLayout(actions)
        action_layout.setContentsMargins(4, 18, 4, 5)
        action_layout.setHorizontalSpacing(10)
        action_layout.setVerticalSpacing(9)
        self.parameter_locked_buttons: list[QPushButton] = [
            self.daily_pnl_history_button
        ]
        definitions: list[tuple[str, Callable[[], None], int, int]] = [
            ("讀取試算表", lambda: self.reload_sheet_pressed("main"), 0, 0),
            ("試算表設定", self.open_settings, 0, 1),
            ("綁定場內視窗", lambda: self.bind_role_window("internal"), 1, 0),
            ("綁定場外視窗", lambda: self.bind_role_window("external"), 1, 1),
            ("校準 cTrader", lambda: self.open_calibration("cTrader"), 2, 0),
            ("校準 MT5", lambda: self.open_calibration("MT5"), 2, 1),
            (
                "校準 TradingView",
                lambda: self.open_calibration("TradingView"),
                2,
                2,
            ),
            ("填入場內", lambda: self.fill_role("internal"), 3, 0),
            ("填入場外", lambda: self.fill_role("external"), 3, 1),
            ("填入兩邊", self.fill_both, 3, 2),
        ]
        # The ten established actions keep their original callbacks and
        # availability rules. Only their visual hierarchy and grid coordinates
        # change; "fill both" gets a full-width primary action area.
        positions = {
            "讀取試算表": (0, 0, 1, 3),
            "試算表設定": (0, 3, 1, 3),
            "綁定場內視窗": (1, 0, 1, 3),
            "綁定場外視窗": (1, 3, 1, 3),
            "校準 cTrader": (2, 0, 1, 2),
            "校準 MT5": (2, 2, 1, 2),
            "校準 TradingView": (2, 4, 1, 2),
            "填入場內": (0, 0, 1, 3),
            "填入場外": (0, 3, 1, 3),
            "填入兩邊": (1, 0, 1, 6),
        }
        action_icons = {
            "讀取試算表": "database",
            "試算表設定": "tune",
            "綁定場內視窗": "monitor",
            "綁定場外視窗": "monitor",
            "校準 cTrader": "crosshair",
            "校準 MT5": "crosshair",
            "校準 TradingView": "crosshair",
            "填入場內": "arrow-up-right",
            "填入場外": "arrow-up-right",
            "填入兩邊": "arrow-left-right",
        }
        self.action_buttons: dict[str, QPushButton] = {}
        for text, callback, row, column in definitions:
            button = QPushButton(text)
            self.action_buttons[text] = button
            button.clicked.connect(callback)
            if text == "填入兩邊":
                button.setObjectName("fillBothPrimary")
                # Preserve the original button's icon contract, but scale it
                # down to a minor glyph rather than a dashboard centerpiece.
                button.setIcon(themed_icon(action_icons[text], "#f7f5ff", 13))
                button.setIconSize(QSize(13, 13))
                button.setToolTip(
                    "依校準位置填寫場內與場外。若勾選「自動進場」，"
                    "通過雙邊帳戶與表單核對後會嘗試送單；Live 帳戶會建立真實倉位；未勾選時只填欄位。"
                )
            elif text not in {"填入場內", "填入場外"}:
                button.setIcon(themed_icon(action_icons[text]))
                button.setIconSize(QSize(16, 16))
                if text.startswith("校準"):
                    button.setProperty("variant", "accentOutline")
            grid_row, grid_col, row_span, col_span = positions.get(
                text, (row, column, 1, 1)
            )
            action_layout.addWidget(button, grid_row, grid_col, row_span, col_span)
            if text in {"填入場內", "填入場外", "填入兩邊"}:
                self.parameter_locked_buttons.append(button)
        if not TRADINGVIEW_ENABLED:
            tv_calibration = self.action_buttons["校準 TradingView"]
            tv_calibration.hide()
            for text, column in (("校準 cTrader", 0), ("校準 MT5", 3)):
                action_layout.removeWidget(self.action_buttons[text])
                action_layout.addWidget(self.action_buttons[text], 2, column, 1, 3)
        # 「同步 SL/TP」 and 「兩邊平倉」 sit right of 「填入兩邊」 (same outline look).
        action_layout.removeWidget(self.action_buttons["填入兩邊"])
        action_layout.addWidget(self.action_buttons["填入兩邊"], 1, 0, 1, 4)
        self.close_both_button = QPushButton("兩邊平倉")
        self.close_both_button.setObjectName("closeBothButton")
        self.close_both_button.setIcon(themed_icon("square-x", "#c9b8ff", 13))
        self.close_both_button.setIconSize(QSize(13, 13))
        self.close_both_button.setStyleSheet(
            "QPushButton#closeBothButton { background: transparent; color: #c9b8ff;"
            " border: 1px solid #6a55d8; border-radius: 7px; padding: 3px 8px; }"
            "QPushButton#closeBothButton:hover { background: #1f1a33; border-color: #8a75ee; color: #e1d8ff; }"
            "QPushButton#closeBothButton:disabled { background: #2a2027; color: #7f6c72; border-color: #4a3a40; }")
        self.close_both_button.setToolTip("選擇平倉方案（會先確認）")
        self.close_both_button.clicked.connect(lambda: self.close_both_sides())
        action_layout.addWidget(self.close_both_button, 1, 5, 1, 1)
        automation_row = QWidget(actions)
        automation_row.setObjectName("automationOptionRow")
        automation_layout = QHBoxLayout(automation_row)
        automation_layout.setContentsMargins(3, 0, 0, 2)
        automation_layout.setSpacing(4)
        self.auto_entry_on_fill_both.setText("自動進場")
        self.auto_entry_on_fill_both.setToolTip(
            "填入兩邊後自動進場；先核對兩側帳戶與表單。Live 會建立真實倉位。"
        )
        automation_layout.addWidget(self.auto_entry_on_fill_both)
        self.auto_fast_pair = QCheckBox("快速雙邊")
        self.auto_fast_pair.setObjectName("auto_fast_pair")
        self.auto_fast_pair.setToolTip(
            "支援 cTrader + MT5 已核對帳戶，場內場外可以互換。Live 會建立真實倉位。"
            "先檢查兩邊，再連續送出兩邊，之後核對成交。"
            "MT5 場內須在雙邊成交後依實際成交價修正 SL/TP。"
            "其中一邊未成交可能造成單邊曝險。"
        )
        self.auto_fast_pair.setText("快速")
        # Compatibility control only: rapid pair dispatch is now fixed policy.
        self.auto_fast_pair.setChecked(True)
        self.auto_fast_pair.setEnabled(False)
        self.auto_fast_pair.toggled.connect(self._keep_fast_pair_enabled)
        self.auto_fast_pair.setParent(self)
        self.auto_fast_pair.hide()
        self.auto_sync_sl_tp_after_entry = QCheckBox("同步 SL/TP")
        self.auto_sync_sl_tp_after_entry.setObjectName("auto_sync_sl_tp_after_entry")
        self.auto_sync_sl_tp_after_entry.setText("同步")
        self.auto_sync_sl_tp_after_entry.setChecked(
            bool(self.store.data["ui"].get(
                "auto_sync_sl_tp_after_entry", True
            ))
        )
        self.auto_sync_sl_tp_after_entry.toggled.connect(
            lambda enabled: self._confirm_future_auto_option(
                self.auto_sync_sl_tp_after_entry, enabled, "同步 SL/TP"
            )
        )
        automation_layout.addWidget(self.auto_sync_sl_tp_after_entry)
        self.auto_draw_tv_after_entry = QCheckBox("繪製 TV")
        self.auto_draw_tv_after_entry.setObjectName("auto_draw_tv_after_entry")
        self.auto_draw_tv_after_entry.setText("TV")
        self.auto_draw_tv_after_entry.setChecked(
            bool(self.store.data["ui"].get("auto_draw_tv_after_entry",False))
        )
        self.auto_draw_tv_after_entry.toggled.connect(
            lambda enabled: self._confirm_future_auto_option(
                self.auto_draw_tv_after_entry, enabled, "繪製 TV"
            )
        )
        automation_layout.addWidget(self.auto_draw_tv_after_entry)
        self.auto_draw_tv_after_entry.setVisible(TRADINGVIEW_ENABLED)
        # 進場前自動審核: when the expected SL repeats last time's, apply the
        # suggested new value and continue instead of asking each time.
        self.auto_adjust_repeat_sl = QCheckBox("自動調 SL", automation_row)
        self.auto_adjust_repeat_sl.setObjectName("autoAdjustRepeatSl")
        self.auto_adjust_repeat_sl.setStyleSheet("font-size: 10px; spacing: 3px;")
        install_checkmark_only_indicator(self.auto_adjust_repeat_sl)
        self.auto_adjust_repeat_sl.setChecked(
            self._shared_setting("auto_adjust_repeat_sl", self.store.data["ui"].get("auto_adjust_repeat_sl")) is True)
        self.auto_adjust_repeat_sl.setToolTip(
            "確認平倉且餘額更新後，依規則準備下一筆預期 SL，寫回並讀回確認；"
            "單邊與雙邊都適用，進場時不再等待這項寫入。")
        self.auto_adjust_repeat_sl.toggled.connect(self._toggle_auto_adjust_repeat_sl)
        self._auto_adjust_value = self.auto_adjust_repeat_sl.isChecked()
        self.auto_adjust_repeat_sl.toggled.connect(
            lambda value: setattr(self, "_auto_adjust_value", bool(value)))
        automation_layout.addWidget(self.auto_adjust_repeat_sl)
        # 試算表規則 and 隨機 TP/SL on a second row, so no text is cut.
        rule_row = QWidget(actions)
        rule_row.setObjectName("tradeRuleOptionRow")
        rule_layout = QHBoxLayout(rule_row)
        rule_layout.setContentsMargins(3, 0, 0, 2)
        rule_layout.setSpacing(4)
        self.trade_rule_checkboxes = {}
        for cell, (label, detail, _off_detail) in TRADE_RULES.items():
            choice = QCheckBox(label)
            choice.setObjectName("tradeRule_" + cell)
            choice.setStyleSheet("font-size:10px;spacing:3px;")
            choice.setToolTip(detail + "確認後寫回目前試算表，不會下單。")
            install_checkmark_only_indicator(choice)
            choice.setEnabled(False)
            choice.toggled.connect(lambda checked, target=cell: self._confirm_trade_rule(target, checked))
            self.trade_rule_checkboxes[cell] = choice
            rule_layout.addWidget(choice)
        # 隨機 TP/SL 點數 (per 方案; the range is in the 設定 beside 休市平倉).
        self.random_tpsl_checkbox = QCheckBox("隨機 TP/SL 點數", rule_row)
        self.random_tpsl_checkbox.setObjectName("randomTpSl")
        self.random_tpsl_checkbox.setStyleSheet("font-size:10px;spacing:3px;")
        install_checkmark_only_indicator(self.random_tpsl_checkbox)
        self.random_tpsl_checkbox.setChecked(
            random_targets.config(self.store.data["ui"]).get("enabled") is True)
        self.random_tpsl_checkbox.setToolTip(
            "每筆交易把試算表的止盈、止損點數隨機改一次（止損只縮小），場外照原本的差距跟著換算。"
            "範圍在休市平倉旁的齒輪設定；試算表不會被改。")
        self.random_tpsl_checkbox.toggled.connect(self._toggle_random_tpsl)
        rule_layout.addWidget(self.random_tpsl_checkbox)
        rule_layout.addStretch(1)
        for option in (
            self.auto_entry_on_fill_both, self.auto_fast_pair,
            self.auto_sync_sl_tp_after_entry, self.auto_draw_tv_after_entry,
        ):
            option.setStyleSheet("font-size: 10px; spacing: 3px;")
            install_checkmark_only_indicator(option)
        # The optional stages form a strict prerequisite chain:
        # entry -> synchronization -> TradingView.
        self._refresh_auto_option_dependencies()
        rest_separator = QFrame(automation_row)
        rest_separator.setObjectName("restCloseSeparator")
        rest_separator.setFrameShape(QFrame.VLine)
        rest_separator.setFixedHeight(17)
        rest_separator.setFixedWidth(1)
        rest_separator.setStyleSheet("background-color:#5a5465;")
        automation_layout.addWidget(rest_separator)
        self.rest_close_checkbox = QCheckBox("休市平倉", automation_row)
        self.rest_close_checkbox.setObjectName("restCloseEnabled")
        self.rest_close_checkbox.setStyleSheet("font-size: 10px; spacing: 3px;")
        install_checkmark_only_indicator(self.rest_close_checkbox)
        self.rest_close_checkbox.setChecked(
            self.store.data["ui"].get("rest_close_enabled") is True
        )
        self.rest_close_checkbox.setToolTip(
            "勾選後，休市前會自動把場內、場外兩邊的全部持倉平倉；"
            "時間到先倒數 10 秒，可以取消。時間在齒輪裡設定。"
        )
        self.rest_close_checkbox.toggled.connect(self._toggle_rest_close)
        automation_layout.addWidget(self.rest_close_checkbox)
        self.rest_close_settings_button = QToolButton(automation_row)
        self.rest_close_settings_button.setObjectName("restCloseSettingsButton")
        self.rest_close_settings_button.setIcon(themed_icon("gear", size=14))
        self.rest_close_settings_button.setAutoRaise(True)
        self.rest_close_settings_button.setCursor(Qt.PointingHandCursor)
        # Icon only, flat and borderless so it blends in until hovered.
        self.rest_close_settings_button.setStyleSheet(
            "QToolButton{background:transparent;border:none;padding:0 1px;}"
            "QToolButton:hover{background:rgba(255,255,255,18);border-radius:4px;}"
        )
        self.rest_close_settings_button.setToolTip(
            "設定：進場／平倉倒數秒數、休市前平倉。只存設定，不會下單或平倉。"
        )
        self.rest_close_settings_button.clicked.connect(self.open_rest_close_settings)
        automation_layout.addWidget(self.rest_close_settings_button)
        automation_layout.addStretch(1)
        # Main fill actions come before the optional automation preferences.
        action_layout.setRowMinimumHeight(2, 10)
        action_layout.addWidget(automation_row, 3, 0, 1, 6)
        action_layout.addWidget(rule_row, 4, 0, 1, 6)
        # Manual follow-up controls will be separate from this grid.

        future = QGroupBox("手動進場後操作")
        future.setObjectName("afterEntryCard")
        future.setMaximumHeight(90)
        future_layout = QHBoxLayout(future)
        future_layout.setContentsMargins(13, 17, 13, 12)
        future_layout.setSpacing(8)
        sync_sl_tp_button = QPushButton("手動同步場外 SL/TP")
        sync_sl_tp_button.setObjectName("manualSyncSlTp")
        sync_sl_tp_button.setIcon(themed_icon("refresh"))
        sync_sl_tp_button.clicked.connect(self.sync_external_sl_tp)
        self.parameter_locked_buttons.append(sync_sl_tp_button)
        sync_sl_tp_button.setText("同步 SL/TP")
        sync_sl_tp_button.setToolTip("手動同步場外 SL/TP")
        sync_sl_tp_button.setIcon(themed_icon("refresh", "#c9b8ff", 13))
        sync_sl_tp_button.setIconSize(QSize(13, 13))
        sync_sl_tp_button.setStyleSheet(
            self.close_both_button.styleSheet().replace("closeBothButton", "manualSyncSlTp"))
        action_layout.addWidget(sync_sl_tp_button, 1, 4, 1, 1)
        self._sync_sl_tp_button = sync_sl_tp_button
        self.close_both_button.installEventFilter(self)
        tradingview_button = QPushButton("手動繪製 TV")
        tradingview_button.setObjectName("manualDrawTv")
        tradingview_button.setIcon(themed_icon("chart"))
        tradingview_button.clicked.connect(self.draw_tradingview)
        future_layout.addWidget(tradingview_button)
        tradingview_button.setVisible(TRADINGVIEW_ENABLED)
        self.parameter_locked_buttons.append(tradingview_button)
        # The manual actions are integrated below the main fill buttons.

        log_box = QGroupBox("操作紀錄")
        log_box.setObjectName("activityCard")
        log_layout = QVBoxLayout(log_box)
        log_layout.setContentsMargins(13, 16, 13, 11)
        self.log_text = QPlainTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setMinimumHeight(150)
        self.log_text.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.log_text.setStyleSheet("font-family: Consolas; font-size: 11px;")
        log_layout.addWidget(self.log_text)
        # Move existing controls, preserving their original clicked handlers,
        # enabled/disabled rules, and all existing config keys.
        self.edit_page = QWidget()
        self.edit_page.setObjectName("editWorkspace")
        edit_layout = QVBoxLayout(self.edit_page)
        edit_layout.setContentsMargins(16, 12, 16, 12)
        edit_layout.setSpacing(11)
        edit_caption = QLabel("試算表、視窗綁定與欄位校準")
        edit_caption.setObjectName("workspaceCaption")
        edit_layout.addWidget(edit_caption)
        sheet_settings = QGroupBox("試算表設定")
        sheet_settings.setObjectName("editSheetGroup")
        sheet_settings_layout = QHBoxLayout(sheet_settings)
        sheet_settings_layout.setContentsMargins(12, 16, 12, 12)
        window_settings = QGroupBox("視窗綁定")
        window_settings.setObjectName("editWindowGroup")
        window_settings_layout = QHBoxLayout(window_settings)
        window_settings_layout.setContentsMargins(12, 16, 12, 12)
        calibration = QGroupBox("欄位校準")
        calibration.setObjectName("editCalibrationGroup")
        calibration_layout = QHBoxLayout(calibration)
        calibration_layout.setContentsMargins(12, 16, 12, 12)

        # "Read sheet" becomes a prominent everyday action on Trade.
        reload_button = self.action_buttons["讀取試算表"]
        action_layout.removeWidget(reload_button)
        reload_button.setText("重新讀取試算表")
        reload_button.setObjectName("reloadSheetButton")
        self.reload_sheet_button = reload_button

        # Every button the same width; each group just wraps its buttons, so
        # the three groups line up evenly (TradingView calibration is gone).
        edit_button_width = 150
        for group in (sheet_settings, window_settings, calibration):
            group.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        for label in ("試算表設定",):
            button = self.action_buttons[label]
            action_layout.removeWidget(button)
            button.setFixedWidth(edit_button_width)
            sheet_settings_layout.addWidget(button)
        for label in ("綁定場內視窗", "綁定場外視窗"):
            button = self.action_buttons[label]
            action_layout.removeWidget(button)
            button.setFixedWidth(edit_button_width)
            window_settings_layout.addWidget(button)
        for label in ("校準 cTrader", "校準 MT5", "校準 TradingView"):
            button = self.action_buttons[label]
            action_layout.removeWidget(button)
            button.setFixedWidth(edit_button_width)
            calibration_layout.addWidget(button)
        # Compact desktop tools: three unrelated groups share one toolbar
        # row instead of three full-width dashboard slabs.
        edit_controls_row = QHBoxLayout()
        edit_controls_row.setSpacing(14)
        for panel in (sheet_settings, window_settings, calibration):
            edit_controls_row.addWidget(panel, 0, Qt.AlignTop)
        edit_controls_row.addStretch(1)
        edit_layout.addLayout(edit_controls_row)

        # Previously the manual entry override had a working Return handler,
        # but was never added to any visible layout. Restore access here.
        manual_price_group = QGroupBox("手動場內進場價（選填）")
        manual_price_group.setObjectName("editManualEntryGroup")
        manual_price_group.setMaximumWidth(690)
        manual_price_layout = QHBoxLayout(manual_price_group)
        manual_price_layout.setContentsMargins(12, 16, 12, 11)
        manual_price_layout.setSpacing(8)
        manual_price_layout.addWidget(QLabel("價格"))
        self.entry_price_input.setPlaceholderText("留空使用自動辨識")
        self.entry_price_input.setToolTip(
            "自動辨識不到場內實際成交價時，可用此價格替代。"
            "按「套用進場價」會寫回 Google 試算表，並啟動 TradingView 繪製；"
            "不會送出交易訂單。平常可保持空白。"
        )
        manual_price_layout.addWidget(self.entry_price_input, 1)
        apply_manual_price = QPushButton("套用進場價")
        apply_manual_price.setObjectName("applyManualEntryPrice")
        apply_manual_price.clicked.connect(self.update_manual_entry_price)
        manual_price_layout.addWidget(apply_manual_price)
        manual_price_layout.addWidget(self.entry_price_value)
        edit_layout.addWidget(manual_price_group)
        # Same editable price already exists on the trading page. Keep the
        # legacy widget/handler for migration, but do not show two entrances.
        manual_price_group.hide()
        edit_layout.addStretch(1)
        self.main_pages.addWidget(self.edit_page)

        self.records_page = QWidget()
        self.records_page.setObjectName("recordsWorkspace")
        record_layout = QVBoxLayout(self.records_page)
        record_layout.setContentsMargins(16, 0, 16, 12)
        record_layout.setSpacing(0)
        self.daily_pnl_history_button.setFixedWidth(138)
        self.daily_pnl_history_button.setFixedHeight(31)
        # Deferred redesign: keep data/handler, hide obsolete entry point.
        record_layout.addWidget(self.daily_pnl_history_button)
        self.daily_pnl_history_button.hide()
        log_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        from .close_history import CloseHistory, history_widget
        self.close_history = CloseHistory(self.store.path.parent / "close_history.json")
        self.record_tabs = QTabWidget(self.records_page)
        self.record_tabs.setStyleSheet("QTabWidget::pane{border:0;}QTabBar::tab{background:transparent;color:#9f98ad;padding:10px 18px;border-bottom:2px solid transparent;}QTabBar::tab:selected{color:#eeeaf5;border-bottom-color:#9a84e5;}")
        self.close_history_view = history_widget(self.close_history, app=self)
        self.record_tabs.addTab(self.close_history_view, "交易紀錄")
        self.record_tabs.addTab(log_box, "操作紀錄")
        self.record_tabs.currentChanged.connect(lambda _index: self.close_history_view.refresh())
        record_layout.addWidget(self.record_tabs)
        self.activity_log_box = log_box
        self.main_pages.addWidget(self.records_page)
        self.records_page.installEventFilter(self)

        from .event_feed import EventFeedView
        self.news_page = QWidget()
        self.news_page.setObjectName('newsWorkspace')
        news_layout = QVBoxLayout(self.news_page)
        news_layout.setContentsMargins(20, 12, 20, 16)
        self.news_feed = EventFeedView(self._get_event_calendar, self.news_page)
        news_layout.addWidget(self.news_feed)
        self.main_pages.addWidget(self.news_page)
        QTimer.singleShot(0, self, self._update_activity_log_height)

        # Two-column trading view: references on the left, editable inputs
        # and actions on the right. All original callbacks are preserved.
        self.reload_sheet_button.setText("重新讀取")
        self.reload_sheet_button.setToolTip(
            "重新讀取目前選定方案的試算表交易資料，不會自動下單。"
        )
        reload_layout.addWidget(self.reload_sheet_button)
        future.setMaximumHeight(82)
        future_layout.setContentsMargins(4, 14, 4, 4)

        body = QWidget(central)
        body.setObjectName("tradeThreeZoneBody")
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(26)
        left_zone = QWidget(body)
        left_zone.setObjectName("tradeLeftZone")
        left_layout = QVBoxLayout(left_zone)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(14)
        left_layout.addWidget(data_box, 0, Qt.AlignTop)
        # Room under the SL row: 帳號進度 sits level with 目前持倉 on the right.
        # (sized at run time so its top line is level with 目前持倉's).
        # Start with the space that levelled the two last time: no jump of
        # 帳號進度 / 目前持倉 right after start-up (_align_live_pnl corrects it).
        self._ruler_spacer = QSpacerItem(0, self._remembered_spacer("ruler"),
                                         QSizePolicy.Minimum, QSizePolicy.Fixed)
        left_layout.addItem(self._ruler_spacer)
        # Remaining left-side space is used for a single read-only timeline.
        # Firm limits and point-value conversion are never assumed.
        self.ruler_section = QWidget(left_zone)
        self.ruler_section.setObjectName("accountRulerSection")
        ruler_layout = QVBoxLayout(self.ruler_section)
        # More room between the top line and 「帳號進度」 (line moved up).
        ruler_layout.setContentsMargins(7, 12, 6, 0)
        ruler_layout.setSpacing(2)
        ruler_heading = QHBoxLayout()
        ruler_heading.setContentsMargins(0, 0, 0, 0)
        self.ruler_title = QLabel("帳號進度", self.ruler_section)
        self.ruler_title.setObjectName("accountRulerTitle")
        ruler_heading.addWidget(self.ruler_title)
        ruler_heading.addStretch(1)
        self.ruler_settings_button = QPushButton("來源", self.ruler_section)
        self.ruler_settings_button.setObjectName("accountRulerSettings")
        self.ruler_settings_button.clicked.connect(self._edit_ruler_settings)
        # Source mapping remains inspectable in code, not on the main UI.
        self.ruler_settings_button.hide()
        ruler_layout.addLayout(ruler_heading)
        self.account_ruler = AccountRuler(self.ruler_section)
        self.account_ruler.setObjectName("accountRulerScale")
        ruler_layout.addWidget(self.account_ruler)
        self.ruler_win_label = QLabel("再止盈幾單結束　—", self.ruler_section)
        self.ruler_loss_label = QLabel("再止損幾單結束　—", self.ruler_section)
        self.ruler_win_label.setObjectName("rulerWinCount")
        self.ruler_loss_label.setObjectName("rulerLossCount")
        self.ruler_win_label.setMinimumHeight(16)
        self.ruler_loss_label.setMinimumHeight(16)
        # Keep both accessible QLabel values for tests and tooltips, but
        # draw the two hints at the corresponding dynamic interval midpoints
        # inside AccountRuler. No duplicate fixed footer rows.
        self.ruler_win_label.hide()
        self.ruler_loss_label.hide()
        left_layout.addWidget(self.ruler_section, 0, Qt.AlignTop)
        left_layout.addStretch(1)
        # Do NOT repaint the ruler on textChanged. Enter commits the one
        # field, while the existing 更新 button commits both draft fields.
        self._refresh_ruler()

        divider = QFrame(body)
        divider.setObjectName("tradeVerticalDivider")
        divider.setFrameShape(QFrame.VLine)

        right_zone = QWidget(body)
        right_zone.setObjectName("tradeRightZone")
        right_layout = QVBoxLayout(right_zone)
        # Optically align the parameter heading with the custom data heading.
        right_layout.setContentsMargins(0, 8, 0, 0)
        # 8 between the rows + 8 extra between the two cards (= 16 as
        # before); only the line above 目前持倉 comes 8 px closer.
        right_layout.setSpacing(8)
        right_layout.addWidget(parameter_box, 0, Qt.AlignTop)
        right_layout.addSpacing(8)
        right_layout.addWidget(actions, 0, Qt.AlignTop)
        right_layout.addWidget(future, 0, Qt.AlignTop)
        # The card only held the sync button (now in the automation row).
        future.hide()
        # 目前持倉: live hedge P/L, its heading level with 「帳號進度」.
        self.live_pnl_section = QWidget(right_zone)
        # Same top line as 帳號進度 (theme draws it for this object name).
        self.live_pnl_section.setObjectName("accountRulerSection")
        self.live_pnl_section.setAttribute(Qt.WA_StyledBackground, True)
        live_layout = QVBoxLayout(self.live_pnl_section)
        live_layout.setContentsMargins(7, 12, 6, 0)
        live_layout.setSpacing(2)
        live_heading = QHBoxLayout()
        live_title = QLabel("目前持倉", self.live_pnl_section)
        live_title.setObjectName("accountRulerTitle")  # same look as 帳號進度
        live_heading.addWidget(live_title)
        # Which 方案's position is shown - one choice shared by the main
        # screen, the side panel and the phone.
        from .compact_controls import LiveProfileCombo
        self.live_pnl_profile = LiveProfileCombo(self.live_pnl_section)
        self.live_pnl_profile.setObjectName("liveProfileSelectorMain")
        self.live_pnl_profile.setAccessibleName("目前持倉方案")
        self.live_pnl_profile.textActivated.connect(self.set_live_preference)
        try:
            self.live_pnl_profile.show_payload(None, self.profiles.active_name)
        except Exception:
            pass
        live_heading.addWidget(self.live_pnl_profile, 1, Qt.AlignLeft | Qt.AlignBottom)
        live_layout.addLayout(live_heading)
        from .live_pnl_view import LivePnlBar
        self.live_pnl_bar = LivePnlBar(self.live_pnl_section)
        self.live_pnl_bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        live_layout.addWidget(self.live_pnl_bar, 1)
        # Spacer sized at start-up so both top lines sit at one height.
        self._live_pnl_spacer = QSpacerItem(0, self._remembered_spacer("live"),
                                            QSizePolicy.Minimum, QSizePolicy.Fixed)
        right_layout.addItem(self._live_pnl_spacer)
        # Fills down to the bottom (no blank strip under it).
        right_layout.addWidget(self.live_pnl_section, 1)
        self.ruler_section.installEventFilter(self)
        self.live_pnl_section.installEventFilter(self)

        self.live_pnl_state = None
        self._start_live_pnl()
        QTimer.singleShot(3000, self, self._prefetch_ctrader_tabs)
        # Controls need slightly more width than read-only reference values.
        body_layout.addWidget(left_zone, 47)
        body_layout.addWidget(divider)
        body_layout.addWidget(right_zone, 53)
        main.addWidget(body, 1)

        self.recent_status = QLabel("就緒")
        self.recent_status.setObjectName("tradeRecentStatus")
        self.recent_status.setMinimumHeight(20)
        self.recent_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        main.addWidget(self.recent_status, 0)

        # Full descriptions appear after hovering for 2 seconds.
        # The short labels remain uncluttered without hiding functionality.
        self._hover_help = DelayedHoverHelp(self, delay_ms=2000)
        details = (
            (self.auto_entry_on_fill_both,
             "按「填入兩邊」會依已儲存位置填寫場內、場外欄位。"
             "對目前選取的兩個帳戶執行自動進場；Live 可能建立真實倉位。"
             "任何持倉資料不確定會停止，不會重複送單。"),
            (self.auto_sync_sl_tp_after_entry,
             "在雙邊自動進場核對完成後，先確認場內保護，"
             "再以場內實際成交價同步場外 SL/TP，並再次讀回核對。"
             "Live 帳戶會修改真實持倉的止盈止損。"),
            (self.auto_draw_tv_after_entry,
             "在雙邊進場且 SL/TP 同步確認後，自動繪製 TradingView 部位；"
             "前置核對失敗就不繪製。"),
            (sync_sl_tp_button,
             "手動執行既有的「同步場外止盈止損」。"
             "此操作可作用於既有持倉，與上面的自動化勾選無關；"
             "不代表同步場內與場外兩邊。"),
            (tradingview_button,
             "立即手動執行既有 TradingView 部位繪圖。"
             "是否同時繪製場內由右上角「顯示設定」決定；"
             "不受「繪製 TV」自動選項影響。"),
            (self.action_buttons["填入兩邊"],
             "根據目前方案與校準位置，依序填寫場內、場外欄位。"
             "若勾選「自動進場」，會在雙邊帳戶與表單核對通過後嘗試送單；"
             "未勾選時只填欄位。"),
            (self.parameter_update_button,
             "使用目前輸入的交易參數更新試算表相關欄位。"
             "請先檢查所選方案與數值，這不是下單按鈕。"),
            (self.preview_sl_tp_button,
             "顯示場內與場外止盈、止損資訊；原本的查看／複製流程保留。"),
            (self.reload_sheet_button,
             "重新從目前設定的試算表讀取交易資料，不會自動下單。"),
            (apply_manual_price,
             "在「編輯」頁手動套用場內進場價；留空時恢復自動辨識。"
             "亦可在價格輸入框按 Enter 執行。"),
        )
        for widget, description in details:
            self._hover_help.register(widget, description)
        self.profile_combo.setToolTip(self.profile_combo.currentText())
        self.profile_combo.currentTextChanged.connect(self.profile_combo.setToolTip)
        self._setup_calibration_badges()

    def _setup_calibration_badges(self) -> None:
        """Show the same small red dot for incomplete setup actions."""
        self._calibration_badge_labels = {}
        targets = [
            self.page_nav["編輯"],
            self.action_buttons["試算表設定"],
            self.action_buttons["綁定場內視窗"],
            self.action_buttons["綁定場外視窗"],
            self.action_buttons["校準 cTrader"],
            self.action_buttons["校準 MT5"],
            self.action_buttons["校準 TradingView"],
        ]
        for button in targets:
            dot = QLabel(button)
            dot.setObjectName("calibrationIncompleteDot")
            dot.setFixedSize(6, 6)
            dot.setStyleSheet("background-color:#fa5362;border-radius:3px;")
            dot.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            dot.move(max(2, button.width()-9), 3)
            dot.hide()
            button.installEventFilter(self)
            self._calibration_badge_labels[button] = dot
        self._refresh_calibration_badges()

    def _refresh_calibration_badges(self) -> None:
        """Inspect saved setup values only; never scan or contact a broker."""
        for combo, dot in getattr(self, "_platform_selection_dots", {}).items():
            dot.move(max(2, combo.width()-9), 3)
            dot.setVisible(combo.currentIndex() < 0)
            if dot.isVisible():
                dot.raise_()
        badges = getattr(self, "_calibration_badge_labels", None)
        if not badges:
            return
        enabled = bool(self.show_calibration_badges.isChecked())
        incomplete = {}
        for platform in ("cTrader", "MT5", "TradingView"):
            points = self.store.data["platforms"].get(
                platform, {}
            ).get("points", {})
            # Optional bulk-close fields remind like every other stage.
            keys = [key for key,_ in CALIBRATION_TARGETS[platform]]
            done,total = completion(points, keys)
            # Hidden TradingView never asks for calibration (no red dot).
            incomplete[platform] = done < total and (platform != "TradingView" or TRADINGVIEW_ENABLED)
            self.action_buttons["校準 " + platform].setToolTip(
                f"已儲存校準：{done}/{total}；"
                "僅代表位置已儲存，不代表實際交易欄位驗收。"
            )
        # Both sides chosen and a broker is not one of them (其他裝置／無):
        # there is nothing to calibrate for it, so no red dot.
        sides = (self.internal_platform.currentText(), self.external_platform.currentText())
        if all(sides):
            for platform in PLATFORMS:
                if platform not in sides:
                    incomplete[platform] = False
        sheet = self.store.data.get("sheet", {})
        sheet_incomplete = (
            not str(sheet.get("spreadsheet_url", "")).strip()
            or sheet.get("mode") != "service_account"
            or not _service_account_email(
                str(sheet.get("service_account_file", "")).strip()
            )
        )
        internal_platform = self.internal_platform.currentText()
        external_platform = self.external_platform.currentText()
        # 其他裝置／無 has no window on this computer to bind.
        internal_incomplete = internal_platform not in (SIDE_OTHER, SIDE_NONE) and not self._window_role_is_bound(
            internal_platform, "internal"
        )
        external_incomplete = external_platform not in (SIDE_OTHER, SIDE_NONE) and not self._window_role_is_bound(
            external_platform, "external"
        )
        states = {
            self.page_nav["編輯"]: (
                any(incomplete.values()) or sheet_incomplete
                or internal_incomplete or external_incomplete
            ),
            self.action_buttons["試算表設定"]: sheet_incomplete,
            self.action_buttons["綁定場內視窗"]: internal_incomplete,
            self.action_buttons["綁定場外視窗"]: external_incomplete,
            self.action_buttons["校準 cTrader"]: incomplete["cTrader"],
            self.action_buttons["校準 MT5"]: incomplete["MT5"],
            self.action_buttons["校準 TradingView"]: incomplete["TradingView"],
        }
        for button, dot in badges.items():
            dot.move(max(2, button.width()-9), 3)
            dot.setVisible(enabled and states[button])
            if dot.isVisible():
                dot.raise_()

    def _window_role_is_bound(self, platform: str, role: str) -> bool:
        profile = self.store.data.get("platforms", {}).get(platform) or {}
        if not isinstance(profile, dict):          # (a file edited by hand)
            return False
        explicit = profile.get("window_bound")
        if isinstance(explicit, dict) and role in explicit:
            return bool(explicit[role])
        titles = profile.get("window_title")
        title = str(titles.get(role, "") if isinstance(titles, dict) else "").strip()
        if not title:
            return False
        default_title = str(
            DEFAULT_CONFIG.get("platforms", {})
            .get(platform, {})
            .get("window_title", {})
            .get(role, "")
        ).strip()
        if title != default_title:
            return True
        accounts = profile.get("account_number")
        account = str(accounts.get(role, "") if isinstance(accounts, dict) else "").strip()
        return bool(account)

    def _get_event_calendar(self):
        # One lazy, app-owned service also works with the sidebar disabled.
        if getattr(self, '_event_calendar', None) is None:
            from .calendar_events import EconomicCalendar
            self._event_calendar = EconomicCalendar(
                self.store.path.parent / 'diagnostics' / 'economic-calendar.json', self,
                rest_settings=lambda: self.store.data.get('ui', {}).get('rest_reminder', {}))
            self._event_calendar.announcements.connect(self._queue_news_alerts)
            self._event_calendar.start()
        return self._event_calendar

    def _queue_news_alerts(self, items) -> None:
        if (self.isVisible() and self.main_pages.currentWidget() is self.news_page
                and not any(item.source == '測試消息' for item in items)):
            return  # Already reading the shared feed.
        self._pending_news_alerts = list(dict.fromkeys(self._pending_news_alerts + list(items)))[-20:]
        if not self._pending_news_alerts:
            return
        self.news_badge.move(max(0, self.page_nav['消息'].width()-8), 2)
        self.news_badge.show()
        self.news_badge.raise_()
        self._news_alert_timer.start()
        self._show_pending_news_alert()

    def _show_pending_news_alert(self) -> None:
        if not self._pending_news_alerts:
            self._news_alert_timer.stop()
            return
        if (self._active_tasks or self._parameter_write_active or self._trade_settings_busy
                or self._update_in_progress or self._calibration_dialog_active
                or self._fill_waiting_for_sheet or self.operation_hint.isVisible()
                or QApplication.activeModalWidget() is not None):
            return
        if self._news_alert_dialog is not None and self._news_alert_dialog.isVisible():
            return
        from .calendar_events import format_event_time
        items, self._pending_news_alerts = self._pending_news_alerts, []
        self._news_popup_items = items
        self._news_alert_timer.stop()
        if self._news_alert_dialog is not None:
            self._news_alert_dialog.deleteLater()
        # A Windows-owned tool window can lift its owner in the Z order.
        # Keep the notification independent; only "查看消息" opens the app.
        dialog = QMessageBox()
        dialog._side_panel = None  # not caused by a side-panel action; placed below
        self._news_alert_dialog = dialog
        dialog.setWindowTitle('重大消息提醒')
        dialog.setMaximumWidth(520)
        dialog.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        dialog.setWindowModality(Qt.NonModal)
        dialog.setAttribute(Qt.WA_ShowWithoutActivating, True)
        dialog.setIcon(QMessageBox.Warning)
        dialog._primary_text.setTextFormat(Qt.PlainText)
        service = self._get_event_calendar()
        groups = {}
        for item in items:
            # Scheduled titles have a controlled prefix, time, then headline.
            prefix = item.title.split(' · ',1)[0]
            phase = (item.reminder_kind or ('release' if prefix == '公布時間已到' else 'before')) if item.scheduled else 'news'
            groups.setdefault((item.when,phase),[]).append(item)
        lines = []
        for (when,phase), members in groups.items():
            prefix = members[0].title.split(' · ',1)[0] if phase != 'news' else '重大消息'
            header = f'{prefix} · {format_event_time(when)}'
            if len(members)>1:
                header += f' · {len(members)} 則'
            names = [item.title.split(' · ',2)[-1] if item.scheduled else service.title(item.title)
                     for item in members]
            lines.append(header+'\n'+'\n'.join('• '+name for name in dict.fromkeys(names)))
        dialog.setText('\n\n'.join(lines))
        view = dialog.addButton('查看消息', QMessageBox.ActionRole)
        dialog.addButton('知道了', QMessageBox.AcceptRole)
        def finished(_result):
            if dialog.clickedButton() is view:
                self.showNormal()
                self.raise_()
                self.activateWindow()
                self.switch_workspace('消息')
            if self._pending_news_alerts:
                self._news_alert_timer.start()
        dialog.finished.connect(finished)
        dialog.adjustSize()
        panel = getattr(self, 'side_panel', None)
        expanded = panel is not None and panel.isVisible() and not panel.collapsed
        screen = panel.screen() if panel is not None and panel.isVisible() else self.screen()
        if expanded:
            # Beside the panel at its top, never on a notice already there.
            place_beside_side_panel(dialog, panel)
            dialog._placed_beside = True
        elif screen is not None:
            area = screen.availableGeometry()
            dialog.move(area.center().x()-dialog.width()//2, area.center().y()-dialog.height()//2)
        dialog.show()
        dialog.raise_()

    def switch_workspace(self, name: str) -> None:
        """Change only the visible view; keep the current trade state intact."""
        names = {"交易": 0, "編輯": 1, "紀錄": 2, "消息": 3}
        if name not in names:
            return
        self.main_pages.setCurrentIndex(names[name])
        if name == '消息':
            self.news_badge.hide()
            self._pending_news_alerts.clear()
            self._news_alert_timer.stop()
            if self._news_alert_dialog is not None:
                self._news_alert_dialog.close()
        for key, button in self.page_nav.items():
            button.blockSignals(True)
            button.setChecked(key == name)
            button.blockSignals(False)

    def toggle_maximized(self) -> None:
        """Native-style titlebar maximize/restore; keep existing window state."""
        if self.isMaximized():
            self.showNormal()
            restore_geometry = getattr(self, "_main_restore_geometry", None)
            if restore_geometry is not None:
                self.setGeometry(restore_geometry)
        else:
            self._main_restore_geometry = self.geometry()
            self.showMaximized()
        self.chrome_maximize.update()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange and self.isActiveWindow():
            # The user is back in the main window: its answers appear here.
            self._side_last_origin = False
        if event.type() == QEvent.WindowStateChange and hasattr(self, "chrome_maximize"):
            self.chrome_maximize.update()
            if (event.oldState() & Qt.WindowMinimized) and not self.isMinimized():
                for delay in (0, 200):
                    QTimer.singleShot(delay, self, self._paint_again)

    def _paint_again(self) -> None:
        """Back from the taskbar: draw everything once more, so the window is
        never left blank (使用者 2026-12-10 「點開是白色」)."""
        if self.isMinimized() or not self.isVisible():
            return
        self.update()
        try:
            import ctypes
            from ctypes import wintypes
            ctypes.windll.user32.RedrawWindow(
                wintypes.HWND(int(self.winId())), None, None, 0x1 | 0x80)  # INVALIDATE | ALLCHILDREN
        except Exception:
            pass
        self._align_live_pnl()     # not done while minimised

    def _dock_top(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        if self.isMaximized():
            return
        width = min(1150, max(1020, area.width() - 45))
        # Follow actual content density instead of preserving 150px blank
        # footer on BOTH columns; still respect the minimum readable height.
        height = min(630, max(610, area.height() - 75))
        remembered = self.store.data.get("ui", {}).get("main_window_height")
        if isinstance(remembered, int) and 600 <= remembered <= area.height() - 20:
            height = remembered  # the height the content settled at last time
        self.resize(width, height)
        actual_width = self.width()
        self.move(
            area.x() + max(0, (area.width() - actual_width) // 2),
            area.y() + 8,
        )

    def log(self, message: str) -> None:
        self.signals.log.emit(message)

    def _append_log(self, message: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {message}"
        if hasattr(self, "recent_status"):
            # one line high: a second line would show as its upper half
            self.recent_status.setText(" ".join(part.strip() for part in line.splitlines() if part.strip()))
            self.recent_status.setToolTip("完整操作紀錄位於「紀錄」頁面")
        current = self.log_text.toPlainText()
        divider = self._trading_day_divider()
        if divider and current:
            self.log_text.setPlainText(f"{line}\n{divider}\n{current}")
        elif divider:
            self.log_text.setPlainText(f"{divider}\n{line}")
        else:
            self.log_text.setPlainText(f"{line}\n{current}" if current else line)

    def _trading_day_divider(self) -> str:
        settings = self.store.data.get("ui", {}).get("trading_day_separator", {})
        if not settings or not settings.get("enabled", True):
            return ""
        day, season, reset_hour = trading_day_key(
            datetime.now().astimezone(),
            summer_reset_hour=int(settings.get("summer_reset_hour", 6)),
            winter_reset_hour=int(settings.get("winter_reset_hour", 7)),
        )
        if self._last_log_trading_day == day:
            return ""
        previous = self._last_log_trading_day
        self._last_log_trading_day = day
        if previous is None:
            return ""
        return f"──── 交易日 {day} 開始（{season}，{reset_hour:02d}:00）────"

    def _set_status(self, value: str) -> None:
        return

    def _tell_phone_error(self, message: str) -> None:
        remote = getattr(self, "remote_controller", None)
        if remote is not None:
            remote._error(message)

    def _show_error(self, message: str) -> None:
        # A rejected write must never activate an unconfirmed manual price.
        self._primary_entry_price_pending = None
        # Never fill using values after a rejected/rolled-back sheet write.
        if self._fill_waiting_for_sheet is not None:
            self._fill_waiting_for_sheet = None
            self.log("已取消待執行填寫：試算表更新失敗。")
        kind = self._daily_end_kind(message)
        if kind:
            # The matching sheet read already delivered one shared notice.
            # Keep the ValidationError / entry guard; omit only this duplicate.
            if getattr(self, "_sheet_end_notice", None) != (self._trade_settings_context(), kind):
                QMessageBox.information(self, *self._daily_end_copy(self.profiles.active_name, kind))
            return
        if (message.startswith("試算表讀取失敗：") and
                getattr(self, "_sheet_failure_notice", None) == self._trade_settings_context()):
            return  # Profile-switch failure already used the shared toast.
        if message.startswith(MISSING_SPREADSHEET_URL_MESSAGE):
            QMessageBox.information(self, "請先完成方案設定", message)
            return
        self.log(message)
        if message.startswith("交易數值需調整："):
            reason = message.removeprefix("交易數值需調整：").split("\n", 1)[0]
            title, text = self._trade_value_message(reason)
            if is_size_note(reason):
                # Until the sheet is changed every read finds it: one window
                # a day (as 今日獲利目標已達成), then a 快訊.
                shown = self.__dict__.setdefault("_daily_end_shown", set())
                key = (self.profiles.active_name, self._trading_day_now(), reason)
                if key in shown:
                    self._flash_with_phone(text, 5000)
                    return
                shown.add(key)
            QMessageBox.warning(self, title, text)
        elif message == str(InvalidInternalTakeProfit()):
            QMessageBox.warning(self, "請調整交易數值", message)
        elif getattr(self, "_refill_offer", False):
            # Failed while filling the forms (nothing sent): ask whether to
            # fill both sides again instead of making the user start over.
            self._refill_offer = False
            box = QMessageBox(self)
            box.setWindowTitle("填入沒有完成")
            box.setIcon(QMessageBox.Critical)
            box.setText(summarize_interruption_reason(message, next_step=True)
                        + "\n\n還沒有送出任何單。要再填入兩邊一次嗎？")
            again = box.addButton("再填入兩邊", QMessageBox.AcceptRole)
            box.addButton("關閉", QMessageBox.RejectRole)
            box.setDefaultButton(again)
            # Read before exec(): while it is open the main window comes
            # back (minimised) and that clears _side_fill_active.
            side = side_started(self)
            box.exec()
            if box.clickedButton() is again:
                # From 側邊快捷 it is filled again the side-panel way.
                QTimer.singleShot(0, self, self.fill_both_from_side_panel if side else self.fill_both)
        else:
            QMessageBox.critical(self, "操作未完成", summarize_interruption_reason(message, next_step=True))

    def _show_duplicate_entry_decision(self, data: dict) -> None:
        """GUI-thread-only question, never an implicit send/retry."""
        request=data.get("request")
        side = side_started(self)
        if not side:
            self.showNormal()
            self._dock_top()
            self.raise_()
            self.activateWindow()
        if not request:
            QMessageBox.warning(
                self,"請人工確認持倉",
                "缺少上次進場資料，無法繼續；本次未送單。"
            )
            return
        manual_needed=not bool(data.get("retryable"))
        if manual_needed and not data.get("manual_review_possible"):
            QMessageBox.warning(
                self, "上次結果不明",
                "上次進場結果不明。請先核對兩邊持倉與交易紀錄；本次未送單。"
            )
            return
        dialog=QMessageBox(self)
        dialog.setWindowTitle("發現上次進場紀錄")
        dialog.setProperty("phoneDialog", True)
        dialog.setIcon(QMessageBox.Question)
        entry = data.get("entry") or {}
        # (pressed nothing: the stop came before the first send key)
        dialog.setText("上次進場在送單前就停了，沒有送出訂單。"
                       if entry.get("status") == "pre_submit_aborted" and not manual_needed
                       else "這個方案已有上次進場紀錄。")
        typed_today = (not manual_needed and self.auto_entry_on_fill_both.isChecked()
                       and self._manual_cash_today())
        record_time = str(entry.get("time") or "").strip()
        record_prefix = f"上次時間：{record_time}\n" if record_time else ""
        if manual_needed:
            dialog.setInformativeText(
                record_prefix
                + "請先核對持倉與交易紀錄：\n"
                "兩邊有單：核對／同步；兩邊空倉：重新進場。\n"
                "只有一邊有單：取消，先處理單邊持倉。"
            )
        elif typed_today:
            dialog.setInformativeText(
                record_prefix
                + "本次交易參數與已有的進場紀錄相同。\n\n"
                "今天的場內餘額是你自己輸入的，所以不會重新讀取。\n"
                "要用畫面上的數值繼續進場嗎？確認後會重新核對帳戶、手數、止盈止損與持倉；通過才送單。"
            )
        else:
            dialog.setInformativeText(
                record_prefix
                + "本次交易參數與已有的進場紀錄相同。\n\n"
                "要先重新讀取場內餘額、計算今日盈虧，再繼續進場嗎？\n"
                "確認後會更新所需數值，重新核對帳戶、手數、止盈止損與持倉；通過才送單。"
            )
        adjust=dialog.addButton("取消進場",QMessageBox.RejectRole)
        proceed=dialog.addButton(
            "核對持倉並繼續" if manual_needed else "用目前數值繼續進場" if typed_today else "重新讀取後繼續進場",
            QMessageBox.AcceptRole
        )
        if manual_needed:
            acknowledgement=QCheckBox(
                "已核對兩邊持倉與交易紀錄。"
            )
            dialog.setCheckBox(acknowledgement)
            proceed.setEnabled(False)
            acknowledgement.toggled.connect(proceed.setEnabled)

        def forget_older_stop():
            # Decided the moment the key is taken, in both forms of the
            # question. An Esc heard while it was open (nothing was running)
            # is older than this answer and no longer counts: it read the
            # balance and then did not enter, with one line at the bottom. A
            # stop that comes AFTER the answer still counts. (Dropped after
            # the window had closed, it also wiped a 停止 pressed right after
            # 「繼續」, and the entry went on to the order key, 2026-12-26.)
            if self.emergency.event.is_set() and not self._active_tasks:
                self.emergency.reset()
        proceed.clicked.connect(forget_older_stop)
        dialog.setDefaultButton(adjust)
        dialog.exec()
        if dialog.clickedButton() is not proceed:
            self.log("已選擇返回主畫面調整數值，沒有重新送單。")
            return
        if manual_needed and not acknowledgement.isChecked():
            QMessageBox.warning(
                self, "還沒核對",
                "請先核對兩邊持倉與交易紀錄。"
            )
            return
        current_url=str(self.store.data["sheet"].get("spreadsheet_url","")).strip()
        if (self.profiles.active_name != request["profile_name"]
            or current_url != request["sheet_url"]
            or self.instruction != request["item"]
            or self.internal_platform.currentText() != request["internal_platform"]
            or self.external_platform.currentText() != request["external_platform"]
        ):
            QMessageBox.warning(
                self, "交易參數已改變",
                "方案、平台或數值已改變。請重新填入並核對。"
            )
            return
        approved=(
            data["key"], data["entry"]["status"],
            str(data["entry"].get("time","")),
            str(data["entry"].get("details","")),
        )
        if not manual_needed:
            if self._begin_balance_reentry(data, approved):
                remote = getattr(self, "remote_controller", None)
                if (remote is not None and remote.dialog is dialog and remote.active is not None
                        and remote.active.get("action") == "dialog"):
                    remote.active["dialog_started_tasks"] = True
            return
        options={
            "sync_sl_tp":request["sync_sl_tp"],
            "draw_tv":request["draw_tv"],
            "draw_internal":request["draw_internal"],
            "fast_pair":bool(request.get("fast_pair", False)),
            "duplicate_confirmation":approved,
        }
        if self.emergency.event.is_set():
            # 停止 pressed after 「核對持倉並繼續」 (an older one was dropped
            # when the key was taken): starting the entry wiped it and the
            # order key was reached (2026-12-26).
            self._say_reentry_stopped()
            return
        if manual_needed:
            options["manual_reconciliation_confirmed"]=True
            self.log(
                "使用者已確認核對兩邊持倉與進場紀錄；"
                "仍需重新檢查帳戶與空倉，才能進場。"
            )
        self.log("使用者確認處理上次進場紀錄；先填入欄位，再重新檢查帳戶與持倉。")
        if request.get("fields_filled"):
            task=lambda: self._auto_entry_after_fill_both_pending(
                request["internal_platform"],request["external_platform"],
                request["item"],**options,
            )
        else:
            task=lambda: self._fill_both_task(
                request["internal_platform"],request["external_platform"],
                True, sync_sl_tp=options["sync_sl_tp"],
                draw_tv=options["draw_tv"],
                draw_internal=options["draw_internal"],
                fast_pair=options["fast_pair"],
                duplicate_confirmation=approved,
                manual_reconciliation_confirmed=bool(
                    options.get("manual_reconciliation_confirmed",False)
                ),
            )
        run_as_side(self, side, lambda: self._start("重新確認進場",task,stop_counts=True))

    def _balance_context(self):
        return (self._trade_settings_context(), self._trading_day_now(),
                self.internal_platform.currentText(), self.external_platform.currentText(),
                self.stage_selector.currentText(), repr(self.store.data.get("platforms", {})))

    def _balance_reentry_context(self):
        item = self.instruction
        sl = self.parameter_inputs["expected_sl_combined"].text().strip()
        price = self.parameter_inputs["internal_entry_price"].text().strip()
        try:
            sl = self._parse_expected_sl_combined(sl)[0] if sl else getattr(item, "expected_sl_points", None)
            price = Decimal(without_commas(price)) if price else getattr(item, "internal_entry_price", None)
        except (ValueError, InvalidOperation, AutomationError):
            pass  # changed/invalid text never matches the previously verified values
        return (self._balance_context(), self.auto_entry_on_fill_both.isChecked(),
                self.auto_sync_sl_tp_after_entry.isChecked(),
                self.auto_draw_tv_after_entry.isChecked(), self.tv_draw_internal.isChecked(),
                self.internal_direction_input.currentData(), sl, price)

    def _cancel_balance_reentry(self):
        self._balance_reentry_pending = None

    def _begin_balance_reentry(self, data, approved):
        if (getattr(self, "_balance_read_running", False)
                or getattr(self, "_balance_reentry_pending", None)
                or self._parameter_write_active or self._fill_waiting_for_sheet):
            QMessageBox.information(self, "正在讀取或更新", "請等目前操作完成後再試一次。")
            return
        if not self.auto_entry_on_fill_both.isChecked():
            return
        if self.emergency.event.is_set():
            # A stop after the answer (one from before it was dropped when
            # the key was pressed): nothing is read, nothing goes on.
            self._say_reentry_stopped()
            return
        typed_today = self._manual_cash_today()
        side = side_started(self)
        self._balance_reentry_pending = dict(data=data, approved=approved, side=side,
                                            context=self._balance_reentry_context(),
                                            manual_cash=typed_today,
                                            input_texts={key: self.parameter_inputs[key].text()
                                                         for key in ("expected_sl_combined", "internal_entry_price")})
        if typed_today:
            # Today's balance is the person's own number: nothing is read, the
            # values on the screen are checked again and the entry goes on.
            # (It answered 「沒有自動重讀餘額…請先自己更新餘額」 and stopped;
            # updating changed nothing, so the same question and the same
            # answer came back for ever, 2026-12-26.)
            self.log("今天的場內餘額是手動輸入的：沒有重新讀取，用畫面上的數值重新核對後繼續進場。")
            QTimer.singleShot(0, self, self._continue_balance_reentry)
            return True
        self._pnl_from_start_pending = True
        origin = "phone" if self._phone_started_fill() else "side" if side else "main"
        self.read_internal_balance(origin)
        return self._balance_reentry_pending is not None

    def _say_reentry_stopped(self):
        # (said where it is seen: it was one line at the bottom only)
        text = "已按停止，這次沒有繼續進場。"
        self.log(text)
        self._flash_with_phone(text, 4000, logged=True, floating=True)

    def _continue_balance_reentry(self):
        pending = getattr(self, "_balance_reentry_pending", None)
        if pending is None:
            return
        self._balance_reentry_pending = None
        stopped = self.emergency.event.is_set()
        if (stopped or pending["context"] != self._balance_reentry_context()
                or (self._day_start_record() is None and not pending.get("manual_cash"))
                or self._active_tasks
                or self._parameter_write_active or self._fill_task_lock.locked()):
            if stopped:
                self._say_reentry_stopped()
                return
            text = "條件已改變或初始餘額未確認，這次沒有繼續進場；請再按一次「填入兩邊」。"
            self.log(text)
            self._flash_with_phone(text, 4000, logged=True, floating=True)
            return
        try:
            candidate = self._instruction_with_parameter_overrides(self._require_instruction())
        except (AutomationError, InvalidOperation, ValidationError, ValueError) as exc:
            QMessageBox.warning(self, "本次未繼續進場", str(exc))
            return
        request = pending["data"]["request"]
        self._fill_waiting_for_sheet = dict(
            roles=("internal", "external"),
            platforms={"internal": request["internal_platform"], "external": request["external_platform"]},
            expected=candidate, fields=("internal_balance", "daily_pnl"),
            sheet_ready=False, balance_reentry=pending)
        self._confirm_fill_text_inputs()
        self.update_all_trade_parameters()
        if not self._parameter_write_active and self._fill_waiting_for_sheet is not None:
            self._fill_waiting_for_sheet["sheet_ready"] = True
            QTimer.singleShot(0, self, self._resume_fill_after_sheet_update)

    def _resume_balance_reentry(self, pending):
        if self.emergency.event.is_set():
            self._say_reentry_stopped()     # (it was logged as 「…數值已改變」)
            return
        if (pending["context"][:-2] != self._balance_reentry_context()[:-2]
                or any(self.parameter_inputs[key].text().strip()
                       and self.parameter_inputs[key].text() != value
                       for key, value in pending.get("input_texts", {}).items())):
            self.log("重新讀取進場已取消：方案、平台、選項或數值已改變。")
            return
        request = pending["data"]["request"]
        run_as_side(self, pending.get("side") is True, lambda: self._start("重新確認進場", lambda: self._fill_both_task(
            request["internal_platform"], request["external_platform"], True,
            sync_sl_tp=request["sync_sl_tp"], draw_tv=request["draw_tv"],
            draw_internal=request["draw_internal"], fast_pair=request.get("fast_pair", False),
            refreshed_confirmation=pending["approved"]), stop_counts=True))

    def _store_ctrader_learned(self, data: dict[str, str]) -> None:
        """GUI thread: keep what a fill confirmed on a cTrader screen (its pip,
        an index's full name) for the 方案 it was confirmed in, only."""
        if (
            self.profiles.active_name != data["profile_name"]
            or self.store.data["sheet"].get("spreadsheet_url", "").strip()
                != str(data["sheet_url"]).strip()
        ):
            return
        set_ctrader_learned(
            self.store.data, data["profile_name"], data["kind"],
            data["platform"], data["role"], data["symbol"], data["value"],
        )
        self.save_config()
        if data["kind"] == "contract" and not data["value"]:
            self._refresh_random_tpsl()      # forgotten: the sheet's own lots again

    def _show_ctrader_decimal_suggestion(self, data: dict[str, str]) -> None:
        """GUI-thread-only user consent to switch THIS exact scheme."""
        name = data["profile_name"]
        url = data["sheet_url"]
        if (
            self.profiles.active_name != name
            or self.store.data["sheet"].get("spreadsheet_url", "").strip()
                != url
        ):
            self.log(
                "偵測到 cTrader 小數寫入問題，但方案名稱或表格已變更；"
                "未詢問或修改另一方案。"
            )
            return
        answer = QMessageBox.question(
            self,
            "cTrader 點數輸入不一致",
            f"輸入 {data['expected']}，讀回 {data['actual']}。"
            "改用點數換算並重試？只改目前方案；本次不會下單。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
            yes_text="改用點數換算",
            no_text="維持原設定",
        )
        if answer == QMessageBox.Yes:
            set_ctrader_mode_for_profile(
                self.store.data, self.profiles.active_name, "gooey"
            )
            self.save_config()
            self.log(
                f"方案「{name}」已改用「券商版 cTrader 方式」點數換算輸入；"
                "本次填寫已中止，請重新填入與核對。"
            )
        else:
            self.log(
                f"方案「{name}」保留原本 cTrader 輸入方式；"
                "本次填寫已停止。"
            )

    def _set_parameter_write_busy(self, busy: bool) -> None:
        if not busy and self._fill_waiting_for_sheet is not None:
            # A successful write must have generated an authoritative
            # instruction via _show_instruction before any fill can start.
            QTimer.singleShot(0, self, self._resume_fill_after_sheet_update)
        self._refresh_operation_controls()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            # A number field has its own Enter: updating here as well did it
            # twice - two 「必須是數字」 boxes, or 「沒有新的修改」 said while the
            # first one was still writing (2026-12-25).
            # (This window's own focus child: the program-wide one is the
            # closed message box for a moment after a 「必須是數字」.)
            if self.focusWidget() not in tuple(self.parameter_inputs.values()):
                self.update_all_trade_parameters()
            event.accept()
            return
        super().keyPressEvent(event)

    def _update_activity_log_height(self) -> None:
        page = getattr(self, "records_page", None)
        box = getattr(self, "activity_log_box", None)
        if page is None or box is None:
            return
        height = max(180, round(page.contentsRect().height() * 2 / 3))
        box.setFixedHeight(height)

    # ---- 目前持倉 (live hedge P/L, read-only) -------------------------------
    def _start_live_pnl(self) -> None:
        from .live_pnl import LivePnlMonitor
        self._live_ctx = None
        self._live_resolved = {}
        self._live_resolving = None
        self._live_ctx_timer = QTimer(self)
        self._live_ctx_timer.setInterval(500)
        self._live_ctx_timer.timeout.connect(self._refresh_live_context)
        from .single_live import SingleLive
        offscreen = QApplication.platformName() == "offscreen"
        self.single_live = SingleLive(None if offscreen else APP_DIR / "single-live.json")
        # A two-side entry's ticket remembered as 單邊 (before this fix): drop
        # it at once, before the price watch can ask to close it.
        hedge = self._hedge_tickets()
        for name, target in list(self.single_live.targets.items()):
            if str(target.get("ticket")) in hedge:
                self.single_live.remove(name)
        # 方案 -> "tp"/"sl" waiting for the platform check. One told before a
        # restart and never answered: the next unreadable check asks again
        # (on the computer, no new phone alert).
        from .single_live import awaiting_outcomes
        self._single_pending = awaiting_outcomes(self.single_live.targets)
        self._single_checking = False
        if offscreen:
            return  # tests: never touch a real MT5 terminal
        from .close_inventory import CloseInventory
        self._close_inventory = CloseInventory(self)
        self._close_inventory.start()
        self._single_live_timer = QTimer(self)
        self._single_live_timer.setInterval(100)
        self._single_live_timer.timeout.connect(self._single_live_tick)
        self._single_live_timer.start()
        self._single_check_timer = QTimer(self)
        self._single_check_timer.setInterval(3000)
        self._single_check_timer.timeout.connect(lambda: self._single_live_check())
        self._single_check_timer.start()
        QTimer.singleShot(0, self, self._grow_for_live_pnl)
        QTimer.singleShot(2500, self, self._check_platforms_at_start)
        self._live_ctx_timer.start()
        self._live_pnl_monitor = LivePnlMonitor(
            lambda: self._live_ctx, self.signals.live_pnl_raw.emit,
            closed=self.signals.live_pnl_closed.emit,
            store_path=str(APP_DIR / "live-targets.json"))
        self._live_pnl_monitor.start()

    def _prewarm_profile_sheets(self) -> None:
        """Background, read only: open every 方案's sheet (and its 運算區 /
        主要計算區 tabs) once after start, so the first switch to a 方案 does
        not spend 3-10 s opening it. Nothing is read or written; errors are
        ignored (the switch then opens it as before)."""
        if QApplication.platformName() == "offscreen":
            return   # tests: never open real sheets
        from .products import INDEX_CALC_TAB
        tabs = tuple(dict.fromkeys((INDEX_CALC_TAB, *SHEET_RULER_REFERENCES)))
        configs = []
        for name in self.profiles.names():
            try:
                configs.append(copy.deepcopy(self.profiles.load_profile(name)["sheet"]))
            except Exception:
                continue

        def run():
            for config in configs:
                try:
                    self.reader.prewarm(config, tabs)
                except Exception:
                    continue
            self._read_close_notes_now(configs)
        threading.Thread(target=run, name="sheet-prewarm", daemon=True).start()

    def _keep_close_notes_fresh(self) -> None:
        """休市平倉 check (timer): the 關單時間 of every 方案 that has it on is
        read again now and then, soon after a read that failed - also when the
        stage was changed in the sheet while LAB stayed open."""
        from . import close_time_note
        tried = self.__dict__.setdefault("_close_note_tried", {})
        due, seen = [], set()
        for name, config in self._rest_close_schemes():
            key = close_time_note.sheet_key(config)
            # First seen: the read at start-up (or after 設定) is on its way.
            if key and key not in seen and close_time_note.needs_read(
                    config, tried.setdefault(key, time.time())):
                due.append(name)
                tried[key] = time.time()
            seen.add(key)
        if due:
            self._refresh_close_notes(due)

    def _close_note_stage_seen(self, values) -> None:
        """運算區 B1 / B4 of the sheet read just now: another stage (考試 /
        真金) has its own 關單時間, so it counts right away."""
        from . import close_time_note
        calc = (values or {}).get("運算區") or {}
        config = self.store.data
        entry = close_time_note.with_stage(
            close_time_note.note_for(config), calc.get("B1"), calc.get("B4"))
        if entry is None:
            return
        key = close_time_note.sheet_key(config)
        close_time_note.is_newest(key, close_time_note.read_number())
        close_time_note.remember(key, entry)
        self.log("試算表換了平台，重新讀取備註的關單時間。" if entry.get("stale")
                 else f"試算表階段已是「{calc.get('B4')}」，關單時間跟著換。")
        self._refresh_close_notes([self.profiles.active_name])

    def _refresh_close_notes(self, names=None) -> None:
        """Background, read only: each 方案's sheet note 「關單時間:」 again
        (after 試算表設定 is saved). Tests never open real sheets."""
        if QApplication.platformName() == "offscreen":
            return
        configs = []
        for name in (names if names is not None else self.profiles.names()):
            try:
                data = self.store.data if name == self.profiles.active_name else self.profiles.load_profile(name)
                configs.append(copy.deepcopy(data["sheet"]))
            except Exception:
                continue
        threading.Thread(target=self._read_close_notes_now, args=(configs,),
                         name="close-notes", daemon=True).start()

    def _read_close_notes_now(self, configs) -> None:
        """Worker thread: 運算區 B1／B4 and the firm tab's A28 of each sheet."""
        from . import close_time_note
        seen = set()
        for config in configs:
            key = close_time_note.sheet_key({"sheet": config})
            if not key or key in seen:
                continue
            seen.add(key)
            old = close_time_note.note_for({"sheet": config}) or {}
            started = close_time_note.read_number()
            entry = close_time_note.read_note(self.reader, config)
            if not close_time_note.is_newest(key, started):
                continue        # a later read or the stage just seen is in use
            if entry.get("status") == "error" and old.get("rule"):
                self.log(f"試算表備註讀取失敗，關單時間先用上次的「{old['rule']}」，等等再讀一次"
                         f"（{entry.get('error', '')}）。")
            entry = close_time_note.after_read(close_time_note.note_for({"sheet": config}), entry)
            close_time_note.remember(key, entry)
            if (old.get("status"), old.get("rule"), old.get("stage")) != (
                    entry.get("status"), entry.get("rule"), entry.get("stage")):
                what = {"ok": f"關單時間:{entry.get('rule')}", "missing": "備註沒寫關單時間",
                        "invalid": f"關單時間格式不對（{entry.get('rule')}）",
                        "error": f"讀取失敗（{entry.get('error', '')}）"}.get(entry.get("status"), "")
                self.log(f"試算表備註（{entry.get('tab') or '—'}，{entry.get('stage') or '—'}）：{what}")

    def _prefetch_ctrader_tabs(self) -> None:
        """Background, read only: find the bound cTrader windows' Orders /
        Positions tabs now, so 填入場內 does not spend ~2 s on it."""
        roles = [role for role, combo in (("internal", getattr(self, "internal_platform", None)),
                                          ("external", getattr(self, "external_platform", None)))
                 if combo is not None and combo.currentText() == "cTrader"]
        if not roles or QApplication.platformName() == "offscreen":
            return

        def work():
            from .demo_broker_port import DemoUiBrokerPort
            for role in roles:
                try:
                    window = _bound_broker_main(self, "cTrader", role, display_only=True)
                    DemoUiBrokerPort.find_ctrader_tabs(window.handle)
                except Exception:
                    pass
        threading.Thread(target=work, name="ctrader-tabs", daemon=True).start()

    def _grow_for_live_pnl(self) -> None:
        """A bit taller, so 帳號進度 can sit level with 目前持倉 (only when
        the screen has the room; a maximized window is left alone)."""
        if self.isMaximized() or self.isFullScreen():
            return
        screen = self.screen()
        if screen is None:
            return
        area = screen.availableGeometry()
        # As short as the content allows: no blank strip at the bottom.
        remembered = self.store.data.get("ui", {}).get("main_window_height")
        floor = remembered if isinstance(remembered, int) else 660
        wanted = min(max(floor, 620), area.height() - 20)
        if self.height() != wanted:
            top = max(area.top(), min(self.y(), area.bottom() - wanted))
            self.setGeometry(self.x(), top, self.width(), wanted)
        QTimer.singleShot(50, self, self._align_live_pnl)

    def _refresh_live_context(self) -> None:
        """GUI thread: what the read loop may use (it never touches widgets).
        Every 方案 with exactly one MT5 side takes part: the loop shows the
        active one, or another 方案 that holds a position."""
        busy = bool(getattr(self, "_live_pause_tasks", self._active_tasks) or self._update_in_progress)
        active = self.profiles.active_name
        now = time.monotonic()
        if (now - getattr(self, "_live_configs_at", -1e9) > 30
                or getattr(self, "_live_configs_active", None) != active):
            configs = {}
            for name in self.profiles.names():
                try:
                    configs[name] = self.profiles.load_profile(name) if name != active else None
                except Exception:
                    continue
            self._live_configs, self._live_configs_at, self._live_configs_active = configs, now, active
        entries, unresolved = [], []
        for name, config in self._live_configs.items():
            if name == active:
                config = self.store.data
                kinds = {role: getattr(self, role + "_platform").currentText()
                         for role in ("internal", "external")}
            else:
                ui = config.get("ui", {})
                kinds = {role: ui.get(role + "_platform", "") for role in ("internal", "external")}
            roles = [role for role, kind in kinds.items() if kind == "MT5"]
            if len(roles) != 1:
                continue  # needs exactly one MT5 side
            role = roles[0]
            mt5 = config.get("platforms", {}).get("MT5", {})
            pattern = str(mt5.get("window_title", {}).get(role, "") or "")
            account_no = str(mt5.get("account_number", {}).get(role, "") or "")
            if not pattern.strip():
                continue
            key = (name, role, pattern, account_no)
            resolved = self._live_resolved.get(key)
            if resolved is not None:
                from .live_pnl import _window_alive
                if not _window_alive(resolved[2]):
                    # Terminal closed (or reopened with a new window): look again.
                    self._live_resolved.pop(key, None)
                    resolved = None
            if resolved is None:
                unresolved.append((key, pattern, account_no))
                continue
            terminal, account, handle = resolved
            other_kind = kinds["external" if role == "internal" else "internal"]
            entries.append({"profile": name, "mt5_role": role, "terminal": terminal, "account": account,
                            "hwnd": handle, "single": other_kind in (SIDE_OTHER, SIDE_NONE),
                            "other_none": other_kind == SIDE_NONE,
                            "instruction": self.instruction if name == active else None})
        if unresolved and not busy and (self._live_resolving is None or now > self._live_resolving):
            self._live_resolving = now + 30  # one try per 30 s

            def resolve(items=unresolved):
                from .auto_entry import DemoAccount
                from .mt5_native_readonly import terminal_path_for_window
                for key, pattern, account_no in items:
                    try:
                        if isinstance(self.windows, WindowController):
                            options = {"expected_account": account_no} if account_no else {}
                            main = self.windows.find_broker_main_for_display(pattern, platform="MT5", **options)
                        else:
                            main = self.windows.find(pattern)
                        found = mt5_title_account(main.title)
                        if not found:
                            continue
                        account = DemoAccount("MT5", *found, None, True)
                        self._live_resolved[key] = (terminal_path_for_window(main), account, int(main.handle))
                    except Exception:
                        pass  # not open / not readable: that 方案 just takes no part
            threading.Thread(target=resolve, daemon=True).start()
        shown = getattr(self, "_live_prefer", None) or (getattr(self, "live_pnl_payload", None) or {}).get("profile")
        self._live_ctx = ({"busy": busy, "active": active, "prefer": shown,
                           "extra": list(getattr(self, "_live_extra", ()) or ()),
                           "names": list(self.profiles.names()),
                           "profiles": entries} if entries else None)

    def _side_live_two_changed(self, checked) -> None:
        self._set_shared_setting("side_live_two", bool(checked))
        panel = getattr(self, "side_panel", None)
        if panel is not None:
            panel.show_two_changed(bool(checked))

    def _side_live_size_chosen(self, key) -> None:
        self._set_shared_setting("side_live_size", key)
        panel = getattr(self, "side_panel", None)
        if panel is not None:
            panel.apply_live_size()

    def set_live_extra(self, names) -> None:
        """方案 shown in the side panel's extra 目前持倉 windows: their amounts
        are read too."""
        self._live_extra = list(names)
        if getattr(self, "_live_ctx", None):
            self._live_ctx = dict(self._live_ctx, extra=list(names))
        self._on_live_raw(None, rerun=True)

    def set_live_preference(self, name) -> None:
        """Main screen / side panel / phone chose which 方案's position to
        show; all three follow (the read loop publishes the new choice)."""
        self._live_prefer = name or None
        if getattr(self, "_live_ctx", None):
            self._live_ctx = dict(self._live_ctx, prefer=self._live_prefer)
        # Picking another position must not discard the closed result: the
        # user can switch back to it until its own countdown expires.
        self._start_after_close_countdown(self._after_close_cards().get(name))
        self._on_live_raw(None, rerun=True)

    # Every screen shares a selector containing live and recently closed
    # profiles. Each closed result has its own 30-second countdown when
    # another position is open, or after a hand update otherwise. Switching
    # the selector keeps results; a new position replaces only its own card.
    def _after_close_cards(self):
        """One result per profile; after_close_card aliases the latest result."""
        cards = self.__dict__.setdefault("_closed_cards", {})
        latest = getattr(self, "after_close_card", None)
        if latest is not None:
            cards.setdefault(latest["profile"], latest)
        return cards

    def _close_before_is_over(self, name) -> bool:
        """方案 `name` has a new position: what is kept of its close before
        ends - the record and the 「訂單已結束」 card. -> was the card there."""
        self.__dict__.setdefault("_close_followups", {}).pop(name, None)
        card = self._after_close_cards().get(name)
        if card is None:
            return False
        self._remove_after_close_card(card, "偵測到新持倉")
        return True

    def _remove_after_close_card(self, card, reason) -> None:
        if reason in ("偵測到新持倉", "刪除方案"):
            self.__dict__.setdefault("_close_followups", {}).pop(card["profile"], None)
        cards = self._after_close_cards()
        name = card["profile"]
        if cards.get(name) is not card:
            return
        from . import pip_diag
        pip_diag.note("card_dismissed", profile=name, reason=reason)
        del cards[name]
        if getattr(self, "after_close_card", None) is card:
            self.after_close_card = next(reversed(cards.values()), None)
        counting = self.__dict__.setdefault("_closed_card_counting", {})
        if counting.get(name) is card:
            counting.pop(name)

    def _other_positions_open(self, card=None) -> bool:
        card = card or getattr(self, "after_close_card", None) or {}
        choices = (getattr(self, "_live_raw", None) or {}).get("choices") or []
        return any(name != card.get("profile") for name in choices)

    def _start_after_close_countdown(self, card=None) -> None:
        if card is None:
            return
        counting = self.__dict__.setdefault("_closed_card_counting", {})
        if counting.get(card["profile"]) is card:
            return
        counting[card["profile"]] = card
        revision = card.get("_countdown_revision", 0) + 1
        card["_countdown_revision"] = revision
        from . import pip_diag
        pip_diag.note("card_countdown_started", profile=card.get("profile"))
        QTimer.singleShot(int(AFTER_CLOSE_CARD_SECONDS * 1000),
                          self, lambda: self._expire_after_close_card(card)
                          if card.get("_countdown_revision") == revision else None)

    def _after_close_user_action(self) -> None:
        """The user updated a value / switched 方案 by hand."""
        card = (self._after_close_cards().get(self.profiles.active_name)
                or self.shown_after_close_card())
        self._start_after_close_countdown(card)

    def dismiss_after_close_card(self, reason: str = "手動更新／切換") -> None:
        card = self.shown_after_close_card()
        if card is not None:
            self._remove_after_close_card(card, reason)
            self._refresh_after_close_card()

    def _expire_after_close_card(self, card) -> None:
        if self._after_close_cards().get(card["profile"]) is card:
            self._remove_after_close_card(card, "倒數 30 秒到")
            self._refresh_after_close_card()

    def _refresh_after_close_card(self) -> None:
        # Rebuilt from the MT5 read and the one-side positions as they are
        # now - never from the last payload, which may still list a one-side
        # position that has just closed (MT5 then sends nothing new).
        self._on_live_raw({"profile": self.profiles.active_name, "choices": [], "state": None},
                          rerun=True)

    def _merge_single_live(self, raw):
        """Add one-side (cTrader) positions to the read loop's payload."""
        single = getattr(self, "single_live", None)
        targets = getattr(single, "targets", None)
        if not targets:
            return raw
        from .single_live import target_state
        raw = dict(raw or {"profile": self.profiles.active_name, "choices": [], "state": None})
        choices = list(raw.get("choices") or [])
        choices += [name for name in targets if name not in choices]
        # The one 目前持倉 is about to show (same rule), so its amounts are
        # the ones read: one shown but not read would stand still.
        shown = self._live_shown_name(
            choices + [name for name in self._after_close_cards() if name not in choices],
            raw.get("profile"))
        if shown not in targets and raw.get("state") is None and raw.get("profile") not in targets:
            # Nothing else has a price (a closed card, MT5 not read yet).
            raw["profile"] = next(iter(targets))
            raw["state"] = target_state(targets[raw["profile"]], single.quote())
        if shown in targets:
            target = targets[shown]
            symbol = target.get("symbol") or (
                str(self.instruction.symbol)
                if shown == self.profiles.active_name and self.instruction is not None else "")
            if symbol:
                self._single_gap_once(shown, target, symbol)
                single.follow(symbol, str(target.get("mt5_terminal") or ""))
            if raw.get("profile") != shown and raw.get("state") is not None:
                # What MT5 read belongs to another 方案: keep it for that one.
                raw["states"] = dict({raw["profile"]: raw["state"]}, **(raw.get("states") or {}))
            raw["profile"], raw["state"] = shown, target_state(target, single.quote())
        # One quote stream: it follows the shown one-side position, else the
        # first one in an extra 目前持倉 window.
        extra = [name for name in getattr(self, "_live_extra", None) or () if name in targets and name != shown]
        if extra and shown not in targets:
            first = targets[extra[0]]
            if first.get("symbol"):
                single.follow(str(first["symbol"]), str(first.get("mt5_terminal") or ""))
        others = [name for name in targets if name != raw.get("profile")]
        if others:
            raw["states"] = dict(raw.get("states") or {},
                                 **{name: target_state(targets[name], single.quote()) for name in others})
        raw["choices"] = choices
        return raw

    def _live_shown_name(self, choices, fallback):
        """Which 方案 目前持倉 shows: picked by hand / the newest position,
        else the open 方案, else what it showed, else what MT5 read."""
        previous = (getattr(self, "live_pnl_payload", None) or {}).get("profile")
        return next((name for name in (getattr(self, "_live_prefer", None),
                                       self.profiles.active_name, previous, fallback)
                     if name in choices), fallback)

    def _single_gap_once(self, profile, target, symbol) -> None:
        """An index position LAB did not fill itself (found already open, or
        saved before 2026-12-10): no gap was measured at its fill. Use this
        方案's latest measured gap of the same product (price_gap_log, within
        4 hours) and its own 場外 MT5, so 目前持倉 follows the platform's
        price. Once per position; gold: nothing."""
        if target.get("gap_checked"):
            return
        target["gap_checked"] = True
        target.setdefault("symbol", str(symbol))
        from .products import index_product, index_quote_offset
        from .single_live import product_key
        if index_product(symbol) is None or target.get("offset"):
            self.single_live.save()
            return
        if profile == self.profiles.active_name and not target.get("mt5_terminal"):
            terminal = self._other_side_mt5_terminal(target.get("role", "internal"))
            if terminal:
                target["mt5_terminal"] = terminal
        found = None
        try:
            import json as _json
            limit = time.time() - 4 * 3600
            lines = (APP_DIR / "price_gap_log.jsonl").read_text(encoding="utf-8").splitlines()
            for line in reversed(lines[-400:]):
                row = _json.loads(line)
                if (row.get("profile") != profile or row.get("error") or "gap" not in row
                        or product_key(row.get("product")) != product_key(symbol)):
                    continue
                when = time.mktime(time.strptime(row["time"], "%Y-%m-%d %H:%M:%S"))
                if when >= limit:
                    found = row
                break
        except (OSError, ValueError, KeyError):
            found = None
        offset = (index_quote_offset(symbol, row_gap, found.get("fill"))
                  if found is not None and target.get("mt5_terminal")
                  and (row_gap := found.get("gap")) is not None else None)
        if offset is not None:
            target["offset"] = float(offset)
            self.log(f"方案「{profile}」目前持倉：用 {found['time'][11:16]} 量到的兩家價差 "
                     f"{float(offset):+.2f} 點，換成平台自己的價格。")
        else:
            self.log(f"方案「{profile}」目前持倉：沒有 4 小時內量到的兩家價差，"
                     "金額照 MT5 價格算，可能跟平台差幾十點。")
        self.single_live.save()

    def _on_live_raw(self, raw, rerun=False) -> None:
        """Read loop result -> what every screen shows (card rule above)."""
        if not rerun:
            self._live_raw_mt5 = raw
        source = getattr(self, "_live_raw_mt5", None) if rerun else raw
        raw = self._merge_single_live(source if source is not None else raw) or {}
        choices = list(raw.get("choices") or [])
        cards = self._after_close_cards()
        previous = getattr(self, "_live_prev_choices", None)
        if rerun and previous is not None:
            # A position gone on a re-run (a one-side position closed; MT5's
            # read loop sends nothing then) is forgotten, so the next entry
            # on that 方案 counts as new and replaces its 「已結束」 card.
            self._live_prev_choices = [name for name in previous if name in choices]
        if not rerun:
            self._live_prev_choices = list(choices)
            new = [name for name in choices if previous is not None and name not in previous]
            if new:
                # A new position supersedes only its own earlier result.
                for name in new:
                    self._close_before_is_over(name)
                self._live_prefer = new[0]
                if getattr(self, "_live_ctx", None):
                    self._live_ctx = dict(self._live_ctx, prefer=self._live_prefer)
        self._live_raw = raw
        models = self.__dict__.setdefault("_live_models", {})
        for name in list(models):
            if name not in choices:
                models.pop(name)
        for name, other in (raw.get("states") or {}).items():
            if name in choices:
                models[name] = other
        if raw.get("profile") in choices:
            models[raw["profile"]] = raw.get("state")
        for card in cards.values():
            if self._other_positions_open(card):
                self._start_after_close_countdown(card)
        choices += [name for name in cards if name not in choices]
        shown = self._live_shown_name(choices, raw.get("profile"))
        context = getattr(self, "_live_ctx", None)
        if context and shown in choices and context.get("prefer") != shown:
            self._live_ctx = dict(context, prefer=shown)     # MT5 reads the one shown
        value = {"profile": shown, "choices": choices,
                 "state": None if shown in cards else models.get(shown)}
        self.signals.live_pnl.emit(value)

    def shown_after_close_card(self, value=None):
        """The 「訂單已結束」 card for the shown 方案 while it has no position."""
        value = value if value is not None else getattr(self, "live_pnl_payload", None) or {}
        if value.get("state") is not None:
            return None
        return self._after_close_cards().get(value.get("profile") or self.profiles.active_name)

    def _show_live_pnl(self, value) -> None:
        """value: {"profile", "choices", "state"} after the card rule. Main
        screen, side panel and phone all show the same 方案."""
        self.live_pnl_payload = value
        state = (value or {}).get("state")
        self.live_pnl_state = state
        section = getattr(self, "live_pnl_section", None)
        if section is None:
            return
        # Always shown; without a position it just says so (or, after a
        # TP/SL close, the 「訂單已結束」 card).
        self.live_pnl_bar.set_state(state)
        self.live_pnl_bar.set_closed(self.shown_after_close_card(value))
        self.live_pnl_profile.show_payload(value, self.profiles.active_name)

    def _align_live_pnl(self) -> None:
        """目前持倉's top line level with 帳號進度's (idempotent: once they
        match nothing changes, so it cannot run away)."""
        ruler = getattr(self, "ruler_section", None)
        live = getattr(self, "live_pnl_section", None)
        if (ruler is None or live is None or not ruler.isVisible() or not live.isVisible()
                or self.isMinimized()):
            return
        # 帳號進度 must never be cut off at the bottom. While it is squeezed
        # the positions are not real, so first grow the window by exactly
        # what is missing (capped by the screen) and align afterwards.
        # A column that cannot fit what it asks for (its spacer included)
        # squeezes the card above instead of moving the line down - then the
        # two never meet. Grow first in that case too.
        missing = max(ruler.sizeHint().height() - ruler.height(),
                      *(self._zone_short(section) for section in (ruler, live)))
        if missing > 0:
            screen = self.screen()
            if screen is not None and not self.isMaximized() and not self.isFullScreen():
                area = screen.availableGeometry()
                height = min(self.height() + missing, area.height() - 20)
                before = self.height()
                if height > before:
                    top = max(area.top(), min(self.y(), area.bottom() - height))
                    self.setGeometry(self.x(), top, self.width(), height)
                    if self.height() > before:
                        # Remember it: next start opens at this height straight away.
                        self.store.data.setdefault("ui", {})["main_window_height"] = self.height()
                        return          # the resize runs this again
            # Could not grow (screen / window refused): still level the two
            # top lines instead of leaving them apart.
        pairs = ((ruler, self._ruler_spacer), (live, self._live_pnl_spacer))
        # Where each top line would be with no extra space above it.
        # (the spacer's ACTUAL height, consistent with where the section is now)
        natural = [section.mapTo(self, QPoint(0, 0)).y() - spacer.geometry().height()
                   for section, spacer in pairs]
        target = max(natural)
        for (section, spacer), top in zip(pairs, natural):
            if spacer.sizeHint().height() != target - top:
                spacer.changeSize(0, target - top, QSizePolicy.Minimum, QSizePolicy.Fixed)
                section.parentWidget().layout().invalidate()
        self.store.data.setdefault("ui", {})["live_align_spacers"] = {
            "ruler": target - natural[0], "live": target - natural[1]}
        self._trim_bottom_blank(ruler, live)

    def _remembered_spacer(self, which: str) -> int:
        saved = (self.store.data.get("ui", {}) or {}).get("live_align_spacers") or {}
        try:
            return max(0, min(400, int(saved.get(which, 0))))
        except (TypeError, ValueError, AttributeError):
            return 0

    BOTTOM_GAP = 10       # space left between the lowest section and the status line

    @staticmethod
    def _zone_short(section) -> int:
        """How much taller the column holding this section wants to be."""
        zone = section.parentWidget()
        layout = zone.layout() if zone is not None else None
        if layout is None:
            return 0
        return layout.sizeHint().height() - zone.height()

    def _trim_bottom_blank(self, ruler, live) -> None:
        """No blank strip between 帳號進度 / 目前持倉 and the status line at
        the bottom: the window gets shorter by the extra space (and keeps
        that height for the next start). Growing is _align_live_pnl's job."""
        status = getattr(self, "recent_status", None)
        if status is None or self.isMaximized() or self.isFullScreen():
            return
        used = max(section.mapTo(self, QPoint(0, 0)).y() + section.sizeHint().height()
                   for section in (ruler, live))
        blank = status.mapTo(self, QPoint(0, 0)).y() - used - self.BOTTOM_GAP
        # Never take the room a column still needs (e.g. the space that
        # levels 帳號進度 with 目前持倉 before the layout has placed it).
        blank = min(blank, *(-self._zone_short(section) for section in (ruler, live)))
        if blank <= 4:
            return
        height = max(600, self.height() - blank)
        if height < self.height():
            self.setGeometry(self.x(), self.y(), self.width(), height)
            self.store.data.setdefault("ui", {})["main_window_height"] = height

    # ---- 目前持倉 for one side priced from MT5 (cTrader) ----------------------
    def _single_live_tick(self) -> None:
        single = getattr(self, "single_live", None)
        if single is None or not single.targets:
            return
        from .single_live import hit
        quote = single.quote()
        for profile, target in list(single.targets.items()):
            if target.get("awaiting"):
                # Already told: wait for the platform read or the user's
                # answer - never alert again at every touch of the line.
                continue
            outcome = hit(target, quote)
            if outcome and profile not in self._single_pending:
                self._single_live_hit(profile, outcome)
        self._on_live_raw(None, rerun=True)

    def _single_side_text(self, target, outcome) -> str:
        side = "場內" if target.get("role") == "internal" else "場外"
        return side + ("止盈" if outcome == "tp" else "止損")

    def _single_live_hit(self, profile, outcome) -> None:
        """The MT5 price reached a line: say so now, then check the platform."""
        target = self.single_live.targets.get(profile)
        if target is None:
            return
        self._single_pending[profile] = outcome
        target["awaiting"] = outcome        # told once; a restart keeps that
        self.single_live._save()
        text = self._single_side_text(target, outcome)
        title = f"{text[:2]}好像已經{text[2:]}了"
        body = (f"方案「{profile}」：從價格看 {target.get('platform', '')} 應該已經平倉，"
                "稍等一下，正在確認是不是真的平倉了…")
        self._push_trade_message(title, body)
        self._single_notice_box(profile, title, body)
        self._single_live_check(profile)

    def _single_notice_box(self, profile, title, body, *, live=False, buttons=(("確認", None),)):
        """Computer notice in the middle of the screen (non-blocking). live:
        the running 目前持倉 bar of this 方案 inside it."""
        from .live_pnl_view import LivePnlBar
        boxes = self.__dict__.setdefault("_single_boxes", {})
        old = boxes.pop(profile, None)
        if old is not None:
            old.close()
        dialog = ThemedDialog()
        dialog.setWindowTitle(title)
        dialog.setProperty("phoneDialog", True)
        dialog.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        layout = QVBoxLayout(dialog)
        label = QLabel(body, dialog)
        label.setWordWrap(True)
        layout.addWidget(label)
        if live:
            bar = LivePnlBar(dialog)
            bar.setMinimumSize(420, LivePnlBar.BASE_HEIGHT)
            layout.addWidget(bar)
            update = lambda value, b=bar: b.set_state((value or {}).get("state")) \
                if (value or {}).get("profile") == profile else None
            update(getattr(self, "live_pnl_payload", None))
            self.signals.live_pnl.connect(update)
            dialog.finished.connect(lambda _r: self.signals.live_pnl.disconnect(update))
        row = QHBoxLayout()
        row.addStretch(1)
        for text, action in buttons:
            button = QPushButton(text, dialog)
            button.clicked.connect(dialog.accept)
            if action is not None:
                button.clicked.connect(action)
            row.addWidget(button)
        layout.addLayout(row)
        dialog.setStyleSheet(DIALOG_THEME)
        dialog.install_chrome()
        dialog.setMinimumWidth(520)
        boxes[profile] = dialog
        dialog.finished.connect(lambda _r, p=profile, d=dialog: boxes.pop(p, None)
                                if boxes.get(p) is d else None)
        dialog.show()
        dialog.raise_()
        return dialog

    def _single_live_check(self, profile=None, *, discover=False) -> None:
        """Worker, read-only: each one-side position on its platform. Only
        when the Positions list is already showing (never clicks a tab)."""
        single = getattr(self, "single_live", None)
        if single is not None and self._single_checking and (discover or profile is not None):
            # A check asked for (a TP / SL just reached, discovery) waits for
            # the running one instead of being dropped.
            QTimer.singleShot(2000, self, lambda: self._single_live_check(profile, discover=discover))
            return
        if single is None or self._single_checking:
            return
        if self._active_tasks and profile is None:
            return  # never during a trade operation
        hedge = self._hedge_tickets()
        for name, target in list(single.targets.items()):
            if str(target.get("ticket")) in hedge:
                # Taken by mistake from another 方案's two-side entry.
                single.remove(name)
                self.log(f"方案「{name}」的單邊持倉其實是雙邊進場的單（{target.get('ticket')}），已不再當成單邊追蹤。")
        names = [profile] if profile else list(single.targets)
        jobs = []
        for name in names:
            target = single.targets.get(name)
            if target is None:
                continue
            try:
                config = self.store.data if name == self.profiles.active_name \
                    else self.profiles.load_profile(name)
            except Exception:
                continue
            jobs.append((name, dict(target), config))
        # A one-side cTrader position already open (e.g. before a restart):
        # look for it now and then (every ~15 s), read-only.
        now = time.monotonic()
        if discover or (profile is None and now - getattr(self, "_single_discover_at", -1e9) >= 15):
            if not discover:
                self._single_discover_at = now
            for name, role, platform, config in self._single_side_profiles():
                if name not in single.targets and (profile is None or name == profile):
                    jobs.append((name, {"role": role, "platform": platform, "ticket": None,
                                        "discover": True}, config))
        if not jobs:
            return
        self._single_checking = True
        self._single_check_jobs = jobs
        # Price reached TP / SL and the platform has not confirmed it yet: a
        # check that must not be skipped, like the close confirmation - a
        # minimized cTrader is shown without focus, read, minimized again.
        pending = getattr(self, "_single_pending", None) or {}
        # Its platform kept minimized (or off the Positions tab), a position
        # closed by hand was never seen closing: 2026-12-08 a 真金 one stayed
        # on 目前持倉 for over an hour. After SINGLE_STALE_SECONDS without a
        # good read, read it like a close confirmation (at most that often).
        seen = self.__dict__.setdefault("_single_seen_at", {})
        forced = self.__dict__.setdefault("_single_forced_at", {})
        stale = set()
        for name, target, _config in jobs:
            if target.get("discover") or name in pending:
                continue
            seen.setdefault(name, now)
            if (now - seen[name] >= SINGLE_STALE_SECONDS
                    and now - forced.get(name, -1e9) >= SINGLE_STALE_SECONDS):
                forced[name] = now
                stale.add(name)
        must = {name for name, target, _config in jobs
                if not target.get("discover") and (name in pending or name in stale)}

        def work():
            from types import SimpleNamespace
            try:
                for name, target, config in jobs:
                    result = {"profile": name, "ticket": target["ticket"],
                              "discover": target.get("discover", False),
                              "role": target["role"], "platform": target["platform"],
                              "must": name in must}
                    port = None
                    try:
                        proxy = SimpleNamespace(config=config, windows=self.automation.windows,
                                                emergency=self.automation.emergency)
                        port = DemoUiBrokerPort(proxy, lambda _t: None)
                        port.view_only = True
                        port.restore_minimized = name in must
                        result["positions"] = list(port.snapshot_positions(
                            target["platform"], target["role"]))
                    except Exception as exc:
                        result["error"] = str(exc)
                    finally:
                        if port is not None:
                            port.put_back_minimized()
                    self.signals.single_live_check.emit(result)
            finally:
                self._single_checking = False
        threading.Thread(target=work, daemon=True).start()

    def _hedge_tickets(self) -> set[str]:
        """Tickets opened by a TWO-side entry (any 方案): never a 單邊 position,
        even when a one-side 方案 shares that account (e.g. 真金 and 測試)."""
        try:
            data = AutoEntryJournal(APP_DIR / "demo_auto_entry_journal.json")._all()
        except Exception:
            return set()
        tickets = set()
        for entry in (data or {}).values():
            if isinstance(entry, dict):
                confirmed = entry.get("confirmed_legs") or {}
                one_leg = len(confirmed) == 1 and set(confirmed) <= {"internal", "external"}
                pair_evidence = (entry.get("confirmed_both") or entry.get("rescued_role")
                                 or entry.get("sl_tp_synchronized"))
                # run_single used to finish with one confirmed leg and its
                # exact ticket as details. Pair completion uses "first/second";
                # incomplete/unknown pair entries must retain their protection.
                legacy_single = (entry.get("entry_kind") is None
                                 and entry.get("status") == "complete" and one_leg
                                 and str(entry.get("details", ""))
                                 == str(next(iter(confirmed.values()))))
                if (one_leg and not pair_evidence
                        and (entry.get("entry_kind") == "single" or legacy_single)):
                    continue
                tickets.update(str(t) for t in confirmed.values() if t)
        return tickets

    def _single_side_profiles(self):
        """[(方案, role, platform, config)] with one real non-MT5 side and 無 /
        其他裝置 on the other."""
        rows = []
        active = self.profiles.active_name
        for name in self.profiles.names():
            try:
                if name == active:
                    config = self.store.data
                    kinds = {r: getattr(self, r + "_platform").currentText()
                             for r in ("internal", "external")}
                else:
                    config = self.profiles.load_profile(name)
                    ui = config.get("ui", {})
                    kinds = {r: ui.get(r + "_platform", "") for r in ("internal", "external")}
            except Exception:
                continue
            real = [r for r, k in kinds.items() if k in PLATFORMS and "MT5" not in k.upper()]
            other = [r for r, k in kinds.items() if k in (SIDE_OTHER, SIDE_NONE)]
            if len(real) == 1 and len(other) == 1:
                rows.append((name, real[0], kinds[real[0]], config))
        return rows

    def _single_live_checked(self, result) -> None:
        profile = result.get("profile")
        single = getattr(self, "single_live", None)
        if result.get("discover"):
            positions = result.get("positions") or []
            recheck = self._single_recheck.pop(profile, None)
            if recheck and positions:
                card = self._close_followup_card(profile)
                if card is not None and result.get("role") == "internal" and "error" not in result:
                    self._apply_closed_internal_check(card, {"open": True})
                self.__dict__.setdefault("_same_balance_values", {}).pop(profile, None)
            if recheck and not positions:
                readable = "error" not in result and isinstance(result.get("positions"), (list, tuple))
                card = self._close_followup_card(profile)
                if readable and result.get("role") == "internal" and card is not None:
                    self._apply_closed_internal_check(card, {"confirmed_at": time.time()})
                value = self.__dict__.setdefault("_same_balance_values", {}).pop(profile, None)
                if value is not None:
                    if card is not None:
                        self._show_same_balance_notice(profile, value)
                    elif readable:
                        self._after_close_notice("場內已平倉 · 餘額尚未更新",
                            f"方案「{profile}」：已確認沒有持倉，餘額仍與進場前相同，沒有寫回試算表。\n"
                            + self.CLOSE_BALANCE_HAND_NOTE)
                    else:
                        self._after_close_notice("場內平倉待確認 · 餘額未更新",
                            f"方案「{profile}」：無法確認持倉，請先查看平台；本次沒有寫回試算表。")
                else:
                    self._after_close_notice("場內平倉待確認 · 餘額未更新",
                                             f"方案「{profile}」：無法確認持倉，請先查看平台。")
                return
            hedge = self._hedge_tickets()
            positions = [p for p in positions if str(getattr(p, "ticket", "")) not in hedge]
            if single is None or profile in single.targets or not positions:
                return
            from .single_live import (DEFAULT_EXTRA, display_contract, sheet_extras,
                                      target_from_position)
            item = self.instruction if profile == self.profiles.active_name else None
            extras = sheet_extras(item) if item is not None else (DEFAULT_EXTRA, DEFAULT_EXTRA)
            position = positions[0]
            contract = display_contract(getattr(position, "symbol", ""), item, result["role"])
            target = target_from_position(profile=profile, role=result["role"],
                                          platform=result["platform"], position=position,
                                          contract=contract,
                                          extras=extras) if contract is not None else None
            if target is not None:
                symbol = str(getattr(position, "symbol", "") or "GOLD")
                single.add(target, symbol)
                self._single_gap_once(profile, target, symbol)
                single.follow(symbol, str(target.get("mt5_terminal") or ""))
                self.log(f"方案「{profile}」找到已開著的 {result['platform']} 單邊持倉，目前持倉開始顯示。")
                self._on_live_raw(getattr(self, "_live_raw_mt5", None))
                if recheck:
                    # Balance unchanged and the position is still there: it did
                    # not close. Show it again and ask, as for a missed TP/SL.
                    side = self._single_side_text(target, recheck)[:2]
                    title = f"價格到了，但{side}還沒平倉"
                    body = (f"方案「{profile}」：餘額沒有變，{target.get('platform', '')} 的持倉還在，"
                            f"要平掉{side}嗎？")
                    self._push_trade_message(title, body)
                    self._single_notice_box(profile, title, body, live=True, buttons=(
                        (f"平掉{side}", self.close_both_sides), ("先不要", None)))
            return
        if self._active_tasks and getattr(self, "_active_task_name", "") == "兩邊平倉":
            # A read started just before closing can finish during the close.
            # Let that operation establish ownership before applying its result.
            QTimer.singleShot(250, self, lambda: self._single_live_checked(result))
            return
        target = single.targets.get(profile) if single is not None else None
        if target is None or str(target.get("ticket")) != str(result.get("ticket")):
            return
        pending = self._single_pending.get(profile)
        text = self._single_side_text(target, pending) if pending else ""
        positions = result.get("positions")
        unreadable = (not isinstance(positions, (list, tuple))
                      or any(not getattr(p, "ticket", None) for p in positions))
        if "error" in result or unreadable:
            if pending and result.get("must") is False:
                # An ordinary read (e.g. cTrader minimized) that started before
                # the TP / SL: the must-not-skip read for it comes next.
                return
            if pending:
                self._single_pending.pop(profile, None)
                platform = target.get("platform", "")
                ticket = target.get("ticket")
                # The user looks at the platform and answers: 已平倉 ends
                # this 目前持倉 like a platform-confirmed close; 還沒平倉
                # keeps following it (asked again at the next TP / SL).
                self._single_notice_box(
                    profile, f"{text}：請確認有沒有平倉",
                    f"方案「{profile}」：價格已經到{text[2:]}線，但讀不到 {platform} 的持倉"
                    f"（{platform} 縮小中或不在持倉分頁）。\n"
                    f"請到 {platform} 看一下：\n"
                    "・已平倉：結束目前持倉，讀取場內餘額並更新試算表\n"
                    "・還沒平倉：繼續顯示目前持倉，碰到止盈／止損再提醒",
                    buttons=(("已平倉，更新餘額",
                              lambda p=profile, t=ticket, o=pending: self._single_user_closed(p, t, o)),
                             ("還沒平倉",
                              lambda p=profile, t=ticket: self._single_user_still_open(p, t))))
            return
        # A good read of this 方案's platform (open or not): the position's
        # state is known now.
        self.__dict__.setdefault("_single_seen_at", {})[profile] = time.monotonic()
        positions = [p for p in positions if str(p.ticket) == str(target["ticket"])]
        if not positions:
            # Closed on the platform (TP / SL, or by hand). Absence was
            # confirmed by the platform, independently of the quote sampler.
            # A missed quote must not skip the close lifecycle.
            self._single_live_closed(profile, pending)
            return
        # Still open: follow SL / TP moved on the platform.
        position = positions[0]
        sign = 1 if target["long"] else -1
        moved = False
        # A moved SL / TP takes its money along (目前持倉's amounts, the
        # close estimate): this side's own price distance x lot x contract.
        # Signed, so a SL moved past the entry shows a locked-in gain.
        if position.sl is not None and abs(float(position.sl) - target["sl_price"]) > 1e-9:
            extra = (target["sl_price"] - target["sl_line"]) * sign
            target["sl_price"] = float(position.sl)
            target["sl_line"] = target["sl_price"] - sign * extra
            target["sl_money"] = (target["sl_price"] - target["entry"]) * sign * target["size"]
            moved = True
        if position.tp is not None and abs(float(position.tp) - target["tp_price"]) > 1e-9:
            extra = (target["tp_line"] - target["tp_price"]) * sign
            target["tp_price"] = float(position.tp)
            target["tp_line"] = target["tp_price"] + sign * extra
            target["tp_money"] = (target["tp_price"] - target["entry"]) * sign * target["size"]
            moved = True
        if target.pop("awaiting", None) is not None:
            moved = True        # the platform shows it still open: TP / SL may tell again
        if moved:
            single._save()      # a restart keeps the moved lines and amounts
        if pending:
            self._single_pending.pop(profile, None)
            side = text[:2]
            title = f"價格到了，但{side}還沒平倉"
            body = (f"方案「{profile}」：{target.get('platform', '')} 讀到持倉還在，"
                    f"要平掉{side}嗎？")
            self._push_trade_message(title, body)
            self._single_notice_box(profile, title, body, live=True, buttons=(
                (f"平掉{side}", self.close_both_sides), ("先不要", None)))

    def _single_live_closed(self, profile, outcome) -> None:
        """End one 單邊 目前持倉 that has closed: the same close lifecycle
        (結束圖卡, 餘額讀取與寫回, 交易紀錄) whoever established it."""
        single = getattr(self, "single_live", None)
        target = single.targets.get(profile) if single is not None else None
        if target is None:
            return
        single.remove(profile)
        self._single_pending.pop(profile, None)
        for key in ("_single_seen_at", "_single_forced_at"):
            self.__dict__.get(key, {}).pop(profile, None)
        boxes = getattr(self, "_single_boxes", {})
        if profile in boxes:
            boxes.pop(profile).close()
        info = {"ticket": target["ticket"], "profile": profile,
                "outcome": outcome or "closed", "side": target.get("role")}
        if outcome in ("tp", "sl") and target.get("role") in ("internal", "external"):
            # Display only: this side's sheet amount (「約」); a 場內
            # balance read back later replaces it with the real change.
            info["pnl"] = {target["role"]: (target.get("tp_money" if outcome == "tp" else "sl_money"), True)}
        self._live_pnl_closed(info)

    def _single_user_still_open(self, profile, ticket) -> None:
        """「還沒平倉」: keep following it; TP / SL may tell again."""
        single = getattr(self, "single_live", None)
        target = single.targets.get(profile) if single is not None else None
        if target is None or str(target.get("ticket")) != str(ticket):
            return
        if target.pop("awaiting", None) is not None:
            single._save()

    def _single_user_closed(self, profile, ticket, outcome) -> None:
        """「已平倉，更新餘額」: only for the position that was asked about."""
        single = getattr(self, "single_live", None)
        target = single.targets.get(profile) if single is not None else None
        if target is None or str(target.get("ticket")) != str(ticket):
            return
        self.log(f"方案「{profile}」：使用者確認單邊持倉已平倉（{ticket}），結束目前持倉並讀取餘額。")
        self._single_live_closed(profile, outcome)

    def _close_followup_context(self, name, config=None):
        from .close_followup import binding_context
        if config is None:
            config = self.store.data if name == self.profiles.active_name else self.profiles.load_profile(name)
        # Active selectors may not have been saved yet.
        config = copy.deepcopy(config)
        if name == self.profiles.active_name:
            config.setdefault("ui", {}).update(internal_platform=self.internal_platform.currentText(),
                                                external_platform=self.external_platform.currentText())
        return binding_context(config, self._trading_day_now())

    def _close_followup_card(self, name=None, config=None):
        name = name or self.profiles.active_name
        card = self.__dict__.setdefault("_close_followups", {}).get(name)
        if card is None:
            return None
        try:
            if card.get("followup_context") != self._close_followup_context(name, config):
                return None
        except Exception:
            return None
        return card

    def _closed_result_card(self, *, restore=False):
        card = self.shown_after_close_card()
        return card if card and card["profile"] == self.profiles.active_name else None

    def _close_counter_side(self, name=None):
        name = name or self.profiles.active_name
        try:
            external = (self.external_platform.currentText() if name == self.profiles.active_name else
                        self.profiles.load_profile(name).get("ui", {}).get("external_platform"))
        except Exception:
            external = None
        return "internal" if external == SIDE_NONE else "external"

    def _apply_internal_pnl(self, card, after) -> None:
        """場內本筆盈虧 = balance read back - balance before (display only).
        Unchanged / unknown balances keep what the close event gave."""
        if not card:
            return
        from .trade_pnl import balance_change, amount_text
        before = card.get("balance_before_retry")
        if before is None:
            history = getattr(self, "close_history", None)
            before = (history.row(card.get("close_id")) or {}).get("balance_before") if history else None
        change = balance_change(before, after)
        if change is not None:
            card["pnl_internal"] = amount_text(change)

    def _update_visible_closed_card(self, card, **values):
        if card is None or self.shown_after_close_card() is not card:
            return False
        restart = card.get("balance_recovery_pending") or card.get("expected_recovery_balance") is not None
        card.update(values, balance_recovery_pending=False)
        card.pop("balance_status", None)
        if restart:
            card["_countdown_revision"] = card.get("_countdown_revision", 0) + 1
            self.__dict__.setdefault("_closed_card_counting", {}).pop(card["profile"], None)
            self._start_after_close_countdown(card)
        self._refresh_after_close_card()
        return True

    def _apply_closed_internal_check(self, card, result, *, requeue=True):
        if self._close_followup_card(card["profile"]) is not card:
            return
        if card.get("internal_closed_confirmed_at"):
            return
        at = result.get("confirmed_at")
        if isinstance(at, (int, float)) and math.isfinite(at) and at > 0:
            card["internal_closed_confirmed_at"] = at
            card["internal_close_state"] = "closed"
            card.pop("closure_note", None)
            stamp = datetime.fromtimestamp(at, timezone(timedelta(hours=8)))
            self.log(f"場內平倉確認｜方案：{card['profile']}｜確認時間：{stamp:%Y/%m/%d %H:%M:%S}")
        else:
            card["internal_close_state"] = "open" if result.get("open") else "unknown"
            card["closure_note"] = ("場內平倉尚待確認 · 仍有持倉" if result.get("open") else
                                    "場內平倉尚待確認 · 請確認平台持倉分頁")
            if result.get("open") and card.get("balance_recovery_pending"):
                card["balance_status"] = "open"
        self._record_close_card(card)
        self._refresh_after_close_card()
        if requeue and card.get("balance_verified"):
            self._queue_next_sl(card, lambda: self._send_after_close_summary() if card["profile"] == self.profiles.active_name else None)

    CLOSE_PNL_KEEP_SECONDS = 120

    def _entry_tickets(self, name, row_id=None) -> dict:
        """{side: position} of that row, or of the 方案's 持倉中 row."""
        history = getattr(self, "close_history", None)
        if history is None:
            return {}
        return (history.row(row_id or history.open_entry(name)) or {}).get("tickets") or {}

    def _half_told_later(self, text) -> str:
        """What follows by itself after 「還有一邊沒平掉」 ("" = nothing is sure)."""
        if getattr(self, "_close_both_rest", False):
            return "\n會自動再試；平掉了會再通知。"
        name = text.rsplit("｜", 1)[0] if "｜" in text else self.profiles.active_name
        role = "internal" if text.rsplit("｜", 1)[-1].startswith("場內") else "external"
        known = " MT5 還沒平（" in text and self._entry_tickets(name).get(role)
        return "\n平掉了會再通知。" if known else ""

    def _note_sides_left_open(self, text) -> None:
        """A close press is over: which side did it leave open, and which
        position is that - its end is told when MT5 reports it. Kept on the
        交易紀錄 row: LAB restarted, the 方案 renamed or the day changed, it
        was forgotten and made a second row (2026-12-28)."""
        from .close_both import close_result_status
        sides = {}
        for line in text.splitlines():
            if line.strip():
                name = line.rsplit("｜", 1)[0] if "｜" in line else self.profiles.active_name
                role = "internal" if line.rsplit("｜", 1)[-1].startswith("場內") else "external"
                sides.setdefault(name, {})[role] = close_result_status(line)
        history = getattr(self, "close_history", None)
        for name, found in sides.items():
            open_ones = [role for role, status in found.items() if status == "review"]
            card = self._close_followup_card(name)
            if not open_ones or "closed" not in found.values() or card is None or history is None:
                continue            # (tried again, still open: what is waited for stays the same)
            tickets = self._entry_tickets(name, card.get("close_id"))
            card["left_open"] = {role: str(tickets.get(role) or "") for role in open_ones}
            self._record_close_card(card)
        self._close_press_over()

    def _close_press_over(self) -> None:
        """The press has told its result, or was stopped (ESC) before it did:
        what MT5 reported meanwhile and that press did not close is told now."""
        self._close_press_at = None
        waiting, self._left_closed_meanwhile = getattr(self, "_left_closed_meanwhile", []), []
        for name, info in waiting:
            if self._left_open_row(name, info)[1] is not None:
                self._live_pnl_closed(info)

    def _close_task_over(self, result) -> None:
        if (result or {}).get("name") == "兩邊平倉":
            self._close_press_over()

    def _left_open_row(self, name, info) -> tuple:
        history, ticket = getattr(self, "close_history", None), str((info or {}).get("ticket") or "")
        if history is not None and ticket:
            for role in ("internal", "external"):
                row = history.left_row(name, role, ticket)
                if row is not None:
                    return role, row
        return "", None

    def _left_side_closed(self, name, info) -> str:
        """The side an earlier close press left open is closed now: its money,
        its notice and (場內) the balance, on the row of that trade.
        "" = this is another position."""
        role, row = self._left_open_row(name, info)
        if row is None:
            return ""
        if time.monotonic() - (getattr(self, "_close_press_at", None) or -1e9) < 180:
            # Being closed by LAB right now: that press tells its own result
            # (its money is kept for it), or it is told when the press is over.
            self.__dict__.setdefault("_left_closed_meanwhile", []).append((name, info))
            if info.get("pnl"):
                self.__dict__.setdefault("_pending_close_pnl", {})[name] = (
                    time.time(), str(info.get("ticket")), {role: info["pnl"].get(role)})
            return "pressed"
        card = self._card_of_row(name, row)
        self._left_side_ends(card, row, (role,), {role: (info.get("pnl") or {}).get(role)})
        self._record_close_card(card)
        self._left_side_answered(name, role, card)
        self._refresh_after_close_card()
        read = role == "internal" and self._left_balance_missing(name, card, info)
        if read:
            card["left_closed"] = role                  # the balance notice speaks of it
        self._say_left_side_closed(name, role, card, wait=read)
        if read:
            self._read_left_balance(name, card, info)
        return role

    def _card_of_row(self, name, row) -> dict:
        """The close card of that 交易紀錄 row. Gone (LAB restarted, the day
        changed): made again from the row, for its balance; not shown."""
        card = self._close_followup_card(name)
        if card is not None and card.get("close_id") == row["id"]:
            return card
        card = dict(row, close_id=row["id"], profile=name, manual_operation=True,
                    observed_at=row.get("closed_at") or time.time(),
                    ticket=row.get("ticket") or "manual-" + str(time.time_ns()),
                    balance_recovery_pending=not row.get("balance"))
        history = self.close_history
        if not any(r.get("profile") == name and (r.get("recorded_at") or 0) > (row.get("recorded_at") or 0)
                   for r in history.rows()):
            try:
                card["followup_context"] = self._close_followup_context(name)
                self.__dict__.setdefault("_close_followups", {})[name] = card
            except Exception:
                pass            # a 方案 that is gone: only the row
        return card

    def _left_side_answered(self, name, role, card) -> None:
        """「只平到一邊…仍有持倉」 asked to look at this side: it goes once
        nothing it asked about is open, and what follows is told on its own."""
        batch = self.__dict__.get("_close_result_batch") or {}
        if card.get("close_id") not in batch.get("ids", ()):
            return
        batch["ids"].discard(card["close_id"])
        batch.get("still_open", set()).discard((name, role))
        box = batch.get("box")
        others = set(batch.get("profiles", ())) - {name}        # still reading their balance: told in it
        if (not batch.get("still_open") and others <= set(batch.get("updates", ()))
                and box is not None and shiboken6.isValid(box)):
            box.done(0)

    def _left_balance_missing(self, name, card, info) -> bool:
        """Is the balance after that close still to be read and written?"""
        if (self._close_followup_card(name) is not card or self.close_history.open_entry(name)
                or name not in self.profiles.names() or is_test_profile(name)):
            return False            # (entered again since: that trade's close reads it)
        if self._balance_has_close(card, info):
            return False            # read just before MT5 told of the close
        internal = (self.internal_platform.currentText() if name == self.profiles.active_name
                    else self._profile_config(name).get("ui", {}).get("internal_platform"))
        return internal in ("cTrader", "MT5")

    def _balance_has_close(self, card, info) -> bool:
        """The balance on the card may have been read while 場內 was still
        open (an entry commission, another order, a deposit moved it): only
        when it moved by exactly what MT5 paid is this close in it. (Else
        the sheet stayed without the trade's money, 2026-12-28.)"""
        from .trade_pnl import to_decimal
        value, approx = (info.get("pnl") or {}).get("internal") or (None, True)
        paid, now = None if approx else to_decimal(value), to_decimal(card.get("balance"))
        if paid is None or now is None:
            return False
        row = self.close_history.row(card.get("close_id")) or {}
        return any(before is not None and abs(now - before - paid) < Decimal("0.01")
                   for before in (to_decimal(card.get("balance_before_retry")), to_decimal(row.get("balance_before"))))

    def _left_balance_running(self, name) -> bool:
        """A balance read or its update is under way for that 方案."""
        if time.monotonic() < self.__dict__.get("_close_bg_running", {}).get(name, 0):
            return True
        told = getattr(self, "_after_close_notify_at", None)
        return name == self.profiles.active_name and bool(
            self._close_followup_mine() or self._parameter_write_active or self._parameter_write_pending
            or (told is not None and time.monotonic() - told < 60))

    def _read_left_balance(self, name, card, info, left=240) -> None:
        name = card.get("profile") or name                  # (it follows a rename)
        if (getattr(self, "_deferred_close_balance", None) or (None,))[0] is card:
            return                  # is read as soon as LAB is free
        if left > 0 and self._left_balance_running(name):
            # That read may have begun before 場內 ended: looked at again
            # when it is done.
            QTimer.singleShot(500, self, lambda: self._read_left_balance(name, card, info, left - 1))
            return
        if not self._left_balance_missing(name, card, info):
            return
        self.__dict__.get("_close_balance_watches", {}).pop(name, None)     # this read takes its place
        if card.get("balance"):
            # From while 場內 was still open: what is compared with now, not
            # the result.
            card.update(balance="", tp="", sl="", balance_verified=False, balance_recovery_pending=True)
            card.pop("balance_before_retry", None)
            self._record_close_card(card, daily_pnl="")
            self._refresh_after_close_card()
        if name == self.profiles.active_name:
            self._after_close_outcome = "closed"
            self._after_close_update("場內也平掉了")
        else:
            self._after_close_background(name, "closed")

    @staticmethod
    def _left_side_ends(card, row, roles, pnl=None) -> None:
        """The sides an earlier press left open are closed: same row, same card."""
        from .trade_pnl import apply_event
        card["left_open"] = {role: ticket for role, ticket in (row.get("left_open") or {}).items() if role not in roles}
        apply_event(card, pnl)
        if "internal" in roles:
            card.setdefault("internal_closed_confirmed_at", time.time())
            card["internal_close_state"] = "closed"
            if str(card.get("closure_note", "")).startswith("場內平倉尚待確認"):
                card.pop("closure_note")

    def _say_left_side_closed(self, name, role, card, wait=False) -> None:
        """One notice (wait: together with the balance that is read now)."""
        from .live_pnl_view import closed_clock
        from .trade_pnl import notice_line
        side = "場內" if role == "internal" else "場外"
        title = f"{side}也平掉了"
        body = "\n".join(part for part in (f"{name}｜{side}已平倉 · {closed_clock({'observed_at': time.time()})}",
                                           notice_line(card)) if part)
        self._send_held_close(name)
        if wait:
            item = self.__dict__.setdefault("_held_closes", {})[name] = (card.get("close_id"), title, body)
            QTimer.singleShot(self.CLOSE_PUSH_WAIT_MS, self, lambda: self._send_held_close(name, item))
        else:
            self._push_trade_message(title, body, ttl=3600)
        if not getattr(self, "_active_tasks", 0):       # never over a platform LAB is working in
            self._flash_with_phone(f"{title}\n{body}", 5000, floating=True)

    def _keep_close_pnl(self, name, info) -> None:
        """本筆盈虧 read from MT5 for a close the helper made: onto that 方案's
        manual close card now, or kept until the close result makes it."""
        card = self._close_followup_card(name)
        ticket = str(info.get("ticket"))
        history = getattr(self, "close_history", None)
        row_id = None if history is None or history.open_entry(name) else (card or {}).get("close_id") or "-"
        exact = [role for role, item in info["pnl"].items() if item and not item[1]]
        known = str(self._entry_tickets(name, row_id).get(exact[0]) or "") if len(exact) == 1 else ""
        if known and known != ticket:
            return                  # another order of the same account: not this trade's money
        if (card is not None and card.get("manual_operation")
                and ((known and row_id) or str(card.get("ticket")) == ticket or str(card.get("ticket", "")).startswith("manual-"))
                and time.time() - card.get("observed_at", 0) < self.CLOSE_PNL_KEEP_SECONDS
                and not entered_again_after(self, name, card)):      # (the next trade's money is not that card's)
            from .trade_pnl import apply_event
            apply_event(card, info["pnl"])
            self._record_close_card(card)
            self._refresh_after_close_card()
            return
        self.__dict__.setdefault("_pending_close_pnl", {})[name] = (time.time(), ticket, info["pnl"])

    def _take_pending_close_pnl(self, name, card) -> None:
        """A close result's card picks up the P/L MT5 reported just before."""
        kept = self.__dict__.get("_pending_close_pnl", {}).pop(name, None)
        if not kept or time.time() - kept[0] >= self.CLOSE_PNL_KEEP_SECONDS:
            return
        if (str(card.get("ticket")) != kept[1] and not str(card.get("ticket", "")).startswith("manual-")
                and kept[1] not in self._entry_tickets(name, card.get("close_id")).values()):
            return
        from .trade_pnl import apply_event
        apply_event(card, kept[2])

    def _live_pnl_closed(self, _info) -> None:
        """TP/SL hit: read the new balance with 「~」 (P/L follows), press
        更新, and once the sheet is re-read tell the phone how many trades
        are left - the same words as on 帳號進度."""
        from .half_entry import closed_in_mt5, own_side_only
        _info = own_side_only(self, _info)
        opened_in = str((_info or {}).get("profile") or "")
        outcome = (_info or {}).get("outcome")
        name = opened_in or self.profiles.active_name
        profiles = getattr(self, "_close_both_result_profiles", None)
        tickets = getattr(self, "_close_both_closed_tickets", None)
        same_ticket = tickets is not None and (name, str((_info or {}).get("ticket"))) in tickets
        owned_card = self._close_followup_card(name)
        # The helper's own close stands for what ends in this 方案 only until
        # the 方案 is entered again. (兩邊平倉, the next entry, and its 止損
        # 100 s after that close: taken for the close - no balance, no 每日
        # 盈虧, no notice, no push, 2026-12-26.)
        entered_again = (self.__dict__.get("_entered_at", {}).get(name, -1e9)
                         > getattr(self, "_close_both_at", -1e9))
        manual_owned = bool(owned_card and owned_card.get("manual_operation")
                            and (_info or {}).get("side", "external") in owned_card.get("manual_closed_sides", ())
                            and time.time() - owned_card.get("observed_at", 0) < 120
                            and not entered_again_after(self, name, owned_card))
        in_its_time = (outcome is None or (outcome == "closed" and tickets is None)) and not entered_again
        helper_close = ((same_ticket or manual_owned or in_its_time)
                        and time.monotonic() - getattr(self, "_close_both_at", -1e9) < 120
                        and (profiles is None or name in profiles)
                        )
        left = self._left_side_closed(name, _info)
        if left:
            return          # an earlier close press had left it open: its row, balance and notice are done
        mine = {str(t) for t in self._entry_tickets(name).values() if t}
        history = getattr(self, "close_history", None)
        for role in ("internal", "external") if history is not None else ():
            row = history.left_row(name, role)
            mine |= {row["left_open"][role]} - {""} if row else set()
        if (mine and str((_info or {}).get("ticket")) not in mine
                and mine & set((_info or {}).get("still_open") or ())):
            # Another order of the same account (its own 止盈／止損 too): the
            # one LAB has open, or left open, is still there.
            self.log(f"「{name}」：平掉的是另一張單，目前這筆還在；紀錄和餘額不動。")
            return
        if outcome is None and (_info or {}).get("pnl"):
            # MT5's own deals of a close the helper made (一鍵／休市前平倉):
            # kept for the 本筆盈虧 of that close's card.
            self._keep_close_pnl(name, _info)
        if outcome is None and closed_in_mt5(self, name, _info):
            return
        if helper_close and outcome is None:
            self.log("持倉是一鍵平倉關掉的：平倉結果後再讀場內餘額。")
            return
        by_hand = outcome is None and (_info or {}).get("by_hand")
        known = str(self._entry_tickets(name).get(by_hand) or "") if by_hand else ""
        if known and known != str(_info.get("ticket") or ""):
            # Another order in the same account, or the trade before told late:
            # the trade LAB has open goes on, there is no result to read.
            self.log(f"「{name}」：平掉的是另一張單，不是目前這筆；紀錄和餘額不動。")
            return
        if known:
            # Closed by hand on the platform: it ends this trade like a 止盈／
            # 止損 does (its 交易紀錄 row stayed 「持倉中」, 使用者 2026-12-28).
            _info = dict(_info, outcome="closed", side=by_hand)
        else:
            by_hand = ""
        self._after_close_switched = ""
        # Every screen: 「訂單已結束」 card (rules at dismiss_after_close_card).
        # A confirmed single-side close also gets a neutral result when the
        # quote sampler did not observe a TP / SL hit.
        outcome = (_info or {}).get("outcome")
        if outcome in ("tp", "sl", "closed"):
            cards = self._after_close_cards()
            previous = cards.get(opened_in or self.profiles.active_name)
            same_result = previous is not None and (previous.get("ticket") == (_info or {}).get("ticket")
                or (helper_close and previous.get("manual_operation") and time.time() - previous.get("observed_at", 0) < 120))
            self.after_close_card = {"profile": opened_in or self.profiles.active_name,
                                     "ticket": (_info or {}).get("ticket"), "outcome": outcome,
                                     "side": (_info or {}).get("side", "external"),
                                     "balance": "", "tp": "", "sl": ""}
            if same_result:
                self.after_close_card.update({k: v for k, v in previous.items()
                                              if k not in ("profile", "ticket", "outcome", "side")})
                if outcome == "closed" and previous.get("outcome") in ("tp", "sl"):
                    self.after_close_card["outcome"] = previous["outcome"]
            confirmed = (_info or {}).get("internal_closed_confirmed_at")
            if (_info or {}).get("side") == "internal":
                confirmed = time.time()
            if previous and previous.get("ticket") == self.after_close_card["ticket"]:
                confirmed = previous.get("internal_closed_confirmed_at") or confirmed
            if isinstance(confirmed, (int, float)) and math.isfinite(confirmed) and confirmed > 0:
                self.after_close_card["internal_closed_confirmed_at"] = confirmed
                if str(self.after_close_card.get("closure_note", "")).startswith("場內平倉尚待確認"):
                    # taken over from the card before, where 場內 was still open
                    self.after_close_card.pop("closure_note")
                    self.after_close_card["internal_close_state"] = "closed"
                if (not previous or previous.get("ticket") != self.after_close_card["ticket"]
                        or not previous.get("internal_closed_confirmed_at")):
                    stamp = datetime.fromtimestamp(confirmed, timezone(timedelta(hours=8)))
                    self.log(f"場內平倉確認｜方案：{self.after_close_card['profile']}"
                             f"｜確認時間：{stamp:%Y/%m/%d %H:%M:%S}")
            cards[self.after_close_card["profile"]] = self.after_close_card
            card = self.after_close_card
            if by_hand:
                card.update(close_reason="手動平倉", closed_by_hand=True)
            card["counter_side"] = self._close_counter_side(card["profile"])
            from .trade_pnl import apply_event
            apply_event(card, (_info or {}).get("pnl"))
            # The close joins the 交易紀錄 row written at entry (same 方案).
            history = getattr(self, "close_history", None)
            entry = history.open_entry(card["profile"]) if history is not None else None
            card.setdefault("close_id", entry or str(time.time_ns()))
            card.setdefault("observed_at", time.time())
            self._record_close_card(card)
            try:
                card["followup_context"] = self._close_followup_context(card["profile"])
            except Exception:
                pass  # A removed profile may still have a queued closing event.
            if not card.get("internal_closed_confirmed_at"):
                try:
                    internal = (self.internal_platform.currentText() if card["profile"] == self.profiles.active_name
                                else self.profiles.load_profile(card["profile"]).get("ui", {}).get("internal_platform"))
                except Exception:
                    internal = None
                if internal in ("cTrader", "MT5"):
                    card["closure_note"] = "場內平倉尚待確認"
                elif internal == SIDE_OTHER:
                    card["closure_note"] = "場內在其他裝置，請確認是否已平倉"
            self.__dict__.setdefault("_close_followups", {})[card["profile"]] = card
            from . import pip_diag
            pip_diag.note("card_shown", profile=self.after_close_card["profile"], outcome=outcome,
                          other_positions=self._other_positions_open())
            # Another 方案 has a position: gone after a while. With none, it
            # waits for the user's next hand update to start counting.
            if self._other_positions_open():
                self._start_after_close_countdown(self.after_close_card)
        self._refresh_after_close_card()
        if helper_close:
            self.log("本筆一鍵平倉已有餘額更新流程，保留結束圖卡，不重複更新。")
            return
        if (outcome in ("tp", "sl", "closed") and same_result
                and previous.get("balance") and not previous.get("balance_recovery_pending")):
            self.log("本筆平倉結果已更新，保留圖卡資料，不重複讀取餘額。")
            return
        if outcome in ("tp", "sl", "closed") and not same_result:
            self._say_closed_now(card)
        if opened_in and opened_in != self.profiles.active_name:
            # The balance belongs to the 方案 that opened the trade: update it
            # in the background with that 方案's own binding and sheet - the
            # open 方案 and its screens stay as they are.
            if opened_in not in self.profiles.names():
                self._after_close_notice("目前持倉已結束",
                                         f"找不到開單的方案「{opened_in}」，沒有自動更新餘額。")
                return
            self._after_close_background(opened_in, outcome)
            return
        self._after_close_outcome = outcome
        self._after_close_update()

    def _say_closed_now(self, card) -> None:
        """A close is shown on the computer and the phone page the moment it
        is noticed. The phone notice waits for the balance (_after_close_notice):
        one per close, not two (使用者 2026-12-23), after CLOSE_PUSH_WAIT_MS on
        its own. Not when there is no balance to read: that notice then comes
        at once."""
        name = card["profile"]
        try:
            internal = (self.internal_platform.currentText() if name == self.profiles.active_name
                        else self._profile_config(name).get("ui", {}).get("internal_platform"))
        except Exception:
            return
        if internal not in ("cTrader", "MT5") or is_test_profile(name) or name not in self.profiles.names():
            return
        from .live_pnl_view import closed_clock
        from .trade_pnl import notice_line
        side = "場內" if card.get("side") == "internal" else "場外"
        title = {"tp": f"{side}止盈 · 已平倉", "sl": f"{side}止損 · 已平倉"}.get(
            card.get("outcome"), f"{side}手動平倉" if card.get("closed_by_hand") else f"{side}已平倉")
        body = "\n".join(part for part in (
            f"{name} · {closed_clock(card)}", notice_line(card),
            ("" if card.get("internal_closed_confirmed_at") else "場內平倉確認中 · ") + "餘額更新中") if part)
        self._send_held_close(name)         # an earlier close still waiting
        item = self.__dict__.setdefault("_held_closes", {})[name] = (card.get("close_id"), title, body)
        QTimer.singleShot(self.CLOSE_PUSH_WAIT_MS, self, lambda: self._send_held_close(name, item))
        if not getattr(self, "_active_tasks", 0):
            # Never over a platform LAB is working in; the card shows it anyway.
            self._flash_with_phone(f"{title}\n{body}", 6000, logged=True, floating=True)

    def _send_held_close(self, name, item=None) -> None:
        held = self.__dict__.get("_held_closes", {})
        if name in held and item in (None, held[name]):
            _close_id, title, body = held.pop(name)
            self._push_trade_message(title, body)

    def _join_held_close(self, card) -> bool:
        """True: this notice also tells the close that was waiting for it."""
        held = self.__dict__.get("_held_closes", {})
        if card is None:                    # nobody knows whose it is: the closes first
            for name in list(held):
                self._send_held_close(name)
            return False
        name = card.get("profile")
        if name in held and held[name][0] == card.get("close_id"):
            del held[name]
            return True
        self._send_held_close(name)
        return False

    # ---- after a TP / SL close ---------------------------------------------
    SAME_BALANCE_RETRIES = 5      # 5 more reads, 3 s apart: about 15 s
    SAME_BALANCE_GAP_MS = 3000
    CLOSE_BALANCE_RETRY_NOTE = ("請先到平台確認。之後按「讀取餘額」，讀到更新後的數值時，"
                               "會自動寫回並讀回確認，同步結束圖卡與紀錄。")
    # A close LAB has no record of (closed by hand on the platform): nothing
    # is written by itself afterwards, so it is not promised (2026-12-26).
    CLOSE_BALANCE_HAND_NOTE = "請先到平台確認。平倉後按「讀取餘額」，再按打勾寫回試算表。"

    @staticmethod
    def _other_device_line(internal: str, external: str) -> str:
        if SIDE_OTHER not in (internal, external):
            return ""
        side = "場內" if internal == SIDE_OTHER else "場外"
        return f"\n請確認其他裝置那一邊（{side}）是不是也平倉了；沒平倉的話請視情況處理。"

    def _after_close_update(self, reason: str = "目前持倉已結束（碰到止盈或止損）") -> None:
        self.log(f"{reason}，自動讀取場內餘額並更新。")
        # Another 方案's close may still be followed up here (its balance had
        # not changed yet, then he switched): it goes on in the background
        # before this one takes its place. (It was dropped without a word and
        # that 方案's sheet never got its result, 2026-12-26.)
        self._close_followup_left()
        manager = getattr(self, "_sheet_balance_sync_manager", None)
        if manager is not None:
            manager.invalidate()   # the balance changed: the next phone open re-syncs
        internal = self.internal_platform.currentText()
        if internal == SIDE_OTHER:
            # 場內 is on another device: its balance cannot be read here.
            self._after_close_manual_until = time.monotonic() + 1800
            self._balance_before_close = None
            self._after_close_notice(
                "目前持倉已結束",
                "場外已經平倉。\n場內在其他裝置上，請確認那邊也平倉了，"
                "再輸入場內餘額並按更新；更新後會告訴你止盈／止損還剩幾單。", result=self._close_followup_card())
            return
        # 手動模式 (typed today) still updates after a close: the update is
        # relative (new balance; 每日盈虧 = typed value + this change), so the
        # typed numbers stay the base. Only 「目前 − 初始」 is not re-done.
        manager = getattr(self, "_sheet_balance_sync_manager", None)
        if manager is not None and manager.busy:
            manager.drop_held()  # 平倉 reads the sheet again and tells its own
            manager.finish()  # the close lifecycle owns the next balance read
        card = self._close_followup_card()
        if internal in ("cTrader", "MT5") and card is not None:
            before = self._sheet_internal_balance()
            if before is not None:
                card.setdefault("balance_before_retry", str(before))
            if not self.can_update() or getattr(self, "_balance_read_running", False):
                pending = getattr(self, "_deferred_close_balance", None)
                if pending is None or pending[0] is not card:
                    pending = (card, time.monotonic() + 120, reason)
                    self._deferred_close_balance = pending
                    self._resume_deferred_close_balance(pending)
                return
        if internal not in ("cTrader", "MT5") or not self.can_update():
            self._after_close_notice("目前持倉已結束", "可以準備下一單。"
                                     + self._other_device_line(internal, self.external_platform.currentText()))
            return
        if is_test_profile(self.profiles.active_name):
            # 「測試」: its sheet is never updated by itself - no question.
            self.parameter_inputs["internal_balance"].clear()
            self.log("測試方案：平倉後不自動讀取場內餘額。")
            return
        # The sheet still holds the balance from before this trade: if the
        # new read is the same, the platform may not have updated yet.
        self._balance_before_close = (decimal_value(card.get("balance_before_retry"))
                                     if card is not None else None)
        if self._balance_before_close is None:
            self._balance_before_close = self._sheet_internal_balance()
        if card is not None and self._balance_before_close is not None:
            card["balance_before_retry"] = str(self._balance_before_close)
        self._same_balance_retries = self.SAME_BALANCE_RETRIES
        entry = self.parameter_inputs["internal_balance"]
        entry.setText("~")
        # Whose close this is and which run of it: a 方案 switch hands it to
        # the background update, a newer run takes over from an older one.
        self._close_followup_owner = self.profiles.active_name
        self._close_followup_until = time.monotonic() + self.CLOSE_FOLLOWUP_SECONDS
        self._close_followup_run = getattr(self, "_close_followup_run", 0) + 1
        self._close_balance_retry_pending = False
        self.read_internal_balance("auto")

    CLOSE_FOLLOWUP_SECONDS = 90
    CLOSE_FOLLOWUP_NOTE = "平倉後正在自動讀取場內餘額並更新每日盈虧，請等它完成。"

    def _close_followup_live(self) -> bool:
        """The balance after a close is being read for the 方案 on the screen
        and will be written by itself. (Never for longer than a minute and a
        half, whatever happens to that read.)"""
        return (getattr(self, "_close_followup_owner", None) is not None
                and time.monotonic() < getattr(self, "_close_followup_until", 0))

    def _close_followup_mine(self) -> bool:
        """... and it is the 方案 on the screen whose balance is being read."""
        return (self._close_followup_live()
                and getattr(self, "_close_followup_owner", None) == self.profiles.active_name)

    def reload_sheet_pressed(self, origin=None) -> None:
        """「重新讀取」 (main window, side panel, phone). While the balance
        after a close is being read it waits like the other keys: the sheet
        was being read again just when that balance came, so the result was
        not written (「請先讀取試算表」) - and then told as written."""
        if self._close_followup_mine():
            self._publish_balance_note(origin or self._note_origin(), self.CLOSE_FOLLOWUP_NOTE, duration=4000)
            return
        self.read_sheet()

    CLOSE_BACKGROUND_SECONDS = 120

    def _close_background_pending(self, name=None) -> bool:
        """This 方案's balance after a close is being read and written in the
        background, or was a moment ago and the screen has not been read
        again since: what the screen shows (balance, lots) is not the
        sheet's."""
        name = name or getattr(getattr(self, "profiles", None), "active_name", None)
        return (time.monotonic() < self.__dict__.get("_close_bg_running", {}).get(name, 0)
                or (name is not None and self.__dict__.get("_stale_after_background") == name))

    def _reload_after_background(self, name: str, left: int = 240) -> None:
        if self.__dict__.get("_stale_after_background") != name:
            return
        if name != self.profiles.active_name:
            self._stale_after_background = None        # opening it reads it
            return
        manager = getattr(self, "_sheet_balance_sync_manager", None)
        if left > 0 and (self._active_tasks or self._next_sl_busy()
                         or getattr(self, "_trade_settings_busy", False)
                         or self._parameter_write_active or self._parameter_write_pending
                         or getattr(self, "_sheet_read_pending", False)
                         or getattr(manager, "busy", False)):
            QTimer.singleShot(500, self, lambda: self._reload_after_background(name, left - 1))
            return
        self._stale_after_background = None
        self.log(f"方案「{name}」的餘額剛在背景更新：重新讀取試算表，畫面才會跟試算表一樣。")
        self.read_sheet()

    def _close_followup_left(self) -> bool:
        """True: the 方案 was switched while its close was being followed up
        here. The rest is done in the background with ITS binding and ITS
        sheet. (It went on with the 方案 now on the screen: that one's balance
        was written to its own sheet twice and told as the result of the
        close, and the sheet of the 方案 that closed was never updated,
        2026-12-26.)"""
        owner = getattr(self, "_close_followup_owner", None)
        if owner is None or owner == self.profiles.active_name:
            return False
        self._close_followup_owner = None
        self._close_balance_retry_pending = False
        self._same_balance_retries = 0
        self._balance_before_close = None
        entry = self.parameter_inputs["internal_balance"]
        if entry.text().strip() == "~":
            entry.clear()
        if owner not in self.profiles.names():
            self._after_close_notice("目前持倉已結束",
                                     f"找不到開單的方案「{owner}」，沒有自動更新餘額。")
            return True
        card = self._close_followup_card(owner)
        self.log(f"方案「{owner}」平倉後的餘額還沒更新完就換了方案：改在背景用它自己的綁定和試算表更新。")
        self._after_close_background(owner, card.get("outcome") if card else None)
        return True

    def _retry_close_balance_read(self, run=None) -> None:
        if run is not None and run != getattr(self, "_close_followup_run", 0):
            return                       # a newer read after this close took over
        self._close_balance_retry_pending = False
        if self._close_followup_left():
            return
        if getattr(self, "_balance_read_running", False):
            # 「重新讀取」 is reading the balance this moment: after it. (The
            # read was dropped without a word and the close never updated.)
            self._close_balance_retry_pending = True
            QTimer.singleShot(500, self, lambda: self._retry_close_balance_read(run))
            return
        self.read_internal_balance("auto")

    def _close_cash_refused(self) -> None:
        """The sheet was not written, or that is not known (its own words are
        already on the screen). The next read told 「餘額已更新」 over the old
        balance; now it tells that only when the balance has moved."""
        if getattr(self, "_after_close_notify_at", None) is None:
            return
        self._after_close_notify_at = None
        card = self._close_followup_card()
        if card is not None:
            before = self._cash_reference_values()[0]
            if card.get("balance_before_retry") is None and before is not None:
                card["balance_before_retry"] = str(before)
            card.update(balance_recovery_pending=True, balance_status="error")
            self._refresh_after_close_card()

    def _close_cash_not_written(self, why: str) -> None:
        # Nothing was written: the next sheet read is not the read back of
        # this update. (It was told as 「餘額已更新」 with the old balance.)
        self._after_close_notify_at = None
        card = self._close_followup_card()
        if card is not None:
            card.update(balance_recovery_pending=True, balance_status="error")
            self._refresh_after_close_card()
        entry = self.parameter_inputs["internal_balance"]
        if entry.text().strip() == "~":
            entry.clear()
        self._after_close_notice("平倉後餘額尚未更新",
                                 f"{why}\n沒有自動寫回場內餘額與每日盈虧；請重新讀取試算表後，再按「讀取餘額」。",
                                 result=card)

    def _write_close_cash(self, value) -> None:
        """After a close LAB writes 場內餘額 and 每日盈虧 (what the sheet holds
        plus this change) itself, and nothing else. It put 「~餘額」 in the
        box and pressed 更新: a 每日盈虧 or 預期止損 being typed was written
        with it, a half-typed one stopped it without a word (the card stayed
        at 更新中), and a balance read by hand meanwhile took the 「~」 away -
        the trade's result was then left out of 每日盈虧 (2026-12-26)."""
        if ((self.instruction is not None or self._balance_warning_active())
                and self._cash_reference_values()[0] is None):
            self._close_cash_not_written("試算表的場內餘額是空的或不是數字，算不出這筆賺賠。請先在試算表填好場內餘額。")
            return
        try:
            balance, pnl = self._resolve_internal_balance_delta_input("~" + format(value, "f"))
            _checked_number("internal_balance", balance)
            _checked_number("daily_pnl", pnl)
        except (AutomationError, InvalidOperation) as exc:
            self._close_cash_not_written(str(exc))
            return
        entry = self.parameter_inputs["internal_balance"]
        if entry.text().strip() == "~":
            entry.clear()
        self.log(f"平倉後讀到場內餘額 {value}：自動寫回場內餘額與每日盈虧。")
        self._update_cash_by_itself({"internal_balance": balance, "daily_pnl": pnl}, "場內餘額")

    def _update_cash_by_itself(self, values, label: str = "") -> None:
        """An update LAB makes by itself (after a close, after 開啟平台)
        writes its own 場內餘額 / 每日盈虧 and nothing that stands in another
        box."""
        names = {"internal_balance": "場內餘額", "daily_pnl": "每日獲利/虧損"}
        texts = {key: format(value, "f") for key, value in values.items()}
        self._auto_parameter_update = True
        try:
            if (self._parameter_write_active or self._parameter_write_pending or self._next_sl_busy()
                    or getattr(self, "_trade_settings_busy", False)):
                # Another update is being written this very moment: behind
                # it, the way it always went (through the boxes).
                for key, text in texts.items():
                    self.parameter_inputs[key].setText(text)
                self.parameter_inputs["internal_balance"].returnPressed.emit()
                return
            self._write_trade_parameter_values(texts, label or "、".join(names[key] for key in texts))
        finally:
            self._auto_parameter_update = False

    def _resume_deferred_close_balance(self, pending) -> None:
        if getattr(self, "_deferred_close_balance", None) is not pending:
            return
        card, deadline, reason = pending
        if self._close_followup_card(card["profile"]) is not card:
            self._deferred_close_balance = None
            return
        if time.monotonic() >= deadline:
            self._deferred_close_balance = None
            card.update(balance_recovery_pending=True, balance_status="error")
            self._refresh_after_close_card()
            self._after_close_notice("平倉後餘額尚未更新", "目前操作尚未結束，請稍後重新讀取餘額。", result=card)
        elif not self.can_update() or getattr(self, "_balance_read_running", False):
            QTimer.singleShot(250, self, lambda: self._resume_deferred_close_balance(pending))
        else:
            self._deferred_close_balance = None
            if card["profile"] == self.profiles.active_name:
                self._after_close_update(reason)
            else:
                self._after_close_background(card["profile"], card.get("outcome"))

    def _after_close_same_balance(self, profile: str, value) -> None:
        """Still the pre-trade balance after ~15 s: nothing written. Say so,
        then (one-side 方案) look at the position once more."""
        card = self._close_followup_card(profile)
        noted = card.pop("internal_settled_before", None) if card is not None else None
        if noted is not None and 0 <= time.monotonic() - noted <= self.CLOSE_SETTLED_NOTE_SECONDS:
            if (card.get("internal_closed_confirmed_at")
                    and card.get("internal_close_state") != "open"):
                # Half closed before (場內 done, its balance written and read
                # back), the other side closed now: the same balance is the
                # right one. It was told as 「餘額尚未更新，請重新讀取」 and
                # then read every 10 s for 30 minutes.
                self.log(f"方案「{profile}」：這次只平了另一邊；場內先前已平倉，餘額 {value} 已經寫回，沒有新的變動。")
                card["balance_verified"] = True
                card.pop("closure_note", None)       # 「場內平倉尚待確認」: it is confirmed
                if not self._update_visible_closed_card(card):
                    card["balance_recovery_pending"] = False
                    card.pop("balance_status", None)
                    self._refresh_after_close_card()
                self._record_close_card(card)
                self._after_close_notice("場內先前已平倉", f"方案「{profile}」：餘額與每日盈虧先前已更新，沒有新的變動。",
                                         result=card)
                return
        self.log(f"方案「{profile}」平倉後讀到的場內餘額 {value} 跟進場前一樣，沒有寫回試算表。")
        if card is not None:
            card.update(balance_recovery_pending=True, balance_before_retry=str(value),
                        balance_status="open" if card.get("internal_close_state") == "open" else "same")
            self._refresh_after_close_card()
            self._watch_close_balance(profile, card, value)
        single = [row for row in self._single_side_profiles() if row[0] == profile]
        if single and not (card and card.get("internal_closed_confirmed_at")):
            self.__dict__.setdefault("_same_balance_values", {})[profile] = value
            self._single_recheck[profile] = getattr(self, "_after_close_outcome", None) or "tp"
            self._publish_balance_note("phone", f"方案「{profile}」：餘額尚未更新，正在確認場內持倉。")
            self._single_live_check(profile, discover=True)
            return
        self._record_close_card(card)
        self._show_same_balance_notice(profile, value)

    # 「場內先前已平倉」 holds for the balance check of that press only (it
    # takes about 15 s); later than this it is checked as any other close.
    CLOSE_SETTLED_NOTE_SECONDS = 120

    def _close_card_of_this_trade(self, name, card) -> bool:
        """False when LAB itself recorded a newer entry for this 方案 than
        this close record: the record is an older trade's (it stays when the
        new position was never seen on the screen)."""
        history = getattr(self, "close_history", None)
        try:
            row = history.row(history.open_entry(name)) if history is not None else None
            return not row or float(row.get("entry_at") or 0) <= float(card.get("observed_at") or 0)
        except Exception:
            return False

    # Still the pre-trade balance: the 場內 may be closed by hand later.
    CLOSE_BALANCE_WATCH_SECONDS = 1800   # keep looking for 30 minutes
    CLOSE_BALANCE_WATCH_GAP_MS = 10000

    def _watch_close_balance(self, profile, card, value) -> None:
        """Look at that 方案's 場內 Balance again every 10 s (read-only:
        nothing is clicked or brought forward). Once it differs from the
        pre-trade balance, run the normal after-close update - the same as
        pressing 「讀取餘額」. Stops when the card goes (new position,
        dismissed), the balance was updated another way, or after 30 min."""
        watches = self.__dict__.setdefault("_close_balance_watches", {})
        if (watches.get(profile) or {}).get("card") is card:
            return  # already watching this close
        watch = {"card": card, "value": Decimal(str(value)).quantize(Decimal("0.01")),
                 "until": time.monotonic() + self.CLOSE_BALANCE_WATCH_SECONDS}
        watches[profile] = watch
        self.log(f"方案「{profile}」：之後每 {self.CLOSE_BALANCE_WATCH_GAP_MS // 1000} 秒唯讀再看一次場內餘額"
                 f"（最多 {self.CLOSE_BALANCE_WATCH_SECONDS // 60} 分鐘），場內一平倉就自動更新。")
        QTimer.singleShot(self.CLOSE_BALANCE_WATCH_GAP_MS, self,
                          lambda: self._close_balance_watch_tick(profile, watch))

    def _close_balance_watch_live(self, profile, watch) -> bool:
        watches = self.__dict__.get("_close_balance_watches", {})
        card = watch["card"]
        live = (watches.get(profile) is watch
                and self._close_followup_card(profile) is card
                and card.get("balance_recovery_pending")
                and time.monotonic() <= watch["until"])
        if not live and watches.get(profile) is watch:
            watches.pop(profile, None)
        return bool(live)

    def _close_balance_watch_tick(self, profile, watch) -> None:
        if not self._close_balance_watch_live(profile, watch):
            return
        from .operation_state import busy
        if busy(self) or getattr(self, "_deferred_close_balance", None) is not None:
            # Another read / update / entry is running: look next time.
            QTimer.singleShot(self.CLOSE_BALANCE_WATCH_GAP_MS, self,
                              lambda: self._close_balance_watch_tick(profile, watch))
            return
        active = profile == self.profiles.active_name
        try:
            if active:
                config = self.store.data
                platform = self.internal_platform.currentText()
            else:
                config = self.profiles.load_profile(profile)
                platform = str(config.get("ui", {}).get("internal_platform", ""))
        except Exception:
            self.__dict__.get("_close_balance_watches", {}).pop(profile, None)
            return
        if platform not in ("cTrader", "MT5"):
            self.__dict__.get("_close_balance_watches", {}).pop(profile, None)
            return

        def task() -> None:
            result = {"profile": profile, "watch": watch}
            try:
                value = (self._read_internal_balance_value(platform) if active
                         else self._read_profile_balance(profile, config, platform))
                result["value"] = str(value)
            except Exception as exc:
                result["error"] = str(exc)[:200]
            self.signals.close_balance_watch.emit(result)

        threading.Thread(target=task, daemon=True).start()

    def _close_balance_watch_read(self, result) -> None:
        profile, watch = result.get("profile"), result.get("watch")
        if watch is None or not self._close_balance_watch_live(profile, watch):
            return
        value = decimal_value(result.get("value"))
        if value is None or abs(value.quantize(Decimal("0.01")) - watch["value"]) < Decimal("0.01"):
            # Unreadable now, or still the same: look again later.
            QTimer.singleShot(self.CLOSE_BALANCE_WATCH_GAP_MS, self,
                              lambda: self._close_balance_watch_tick(profile, watch))
            return
        self.__dict__.get("_close_balance_watches", {}).pop(profile, None)
        card = watch["card"]
        self.log(f"方案「{profile}」場內餘額變了（{watch['value']} → {value}），"
                 "場內應該已經平倉：自動讀取並更新餘額。")
        if profile == self.profiles.active_name:
            self._after_close_update("場內餘額已變動（場內已平倉）")
        else:
            self._after_close_background(profile, card.get("outcome"))

    def _show_same_balance_notice(self, profile, value):
        card = self._close_followup_card(profile)
        if card and card.get("internal_closed_confirmed_at"):
            title, detail = "場內已平倉 · 餘額尚未更新", "已確認場內無持倉。"
        elif card and card.get("internal_close_state") == "open":
            title, detail = "場內尚未平倉 · 餘額未更新", "已確認場內持倉仍在。"
        else:
            title, detail = "場內平倉待確認 · 餘額未更新", "目前無法確認場內持倉，請到平台查看。"
        self._after_close_notice(title, f"方案「{profile}」：{detail}\n"
                                f"重讀約 15 秒，場內餘額仍為 {money(Decimal(str(value)))}，"
                                "與進場前相同，沒有寫回試算表。\n"
                                + (self.CLOSE_BALANCE_RETRY_NOTE if card else self.CLOSE_BALANCE_HAND_NOTE),
                                result=card)

    def _after_close_background(self, name: str, outcome) -> None:
        """Another 方案 opened the trade: read its 場內 balance with ITS
        binding, write ITS sheet, read back - stop and only notify on any
        doubt. Read-only on the platform."""
        try:
            config = self.profiles.load_profile(name)
        except Exception as exc:
            self._after_close_notice("目前持倉已結束", f"讀不到方案「{name}」的設定，沒有自動更新餘額：{exc}")
            return
        ui = config.get("ui", {})
        internal, external = str(ui.get("internal_platform", "")), str(ui.get("external_platform", ""))
        other_line = self._other_device_line(internal, external)
        if internal == SIDE_OTHER:
            self._after_close_notice(
                "目前持倉已結束",
                f"方案「{name}」：場外已經平倉。\n場內在其他裝置上，請確認那邊也平倉了，"
                "再切到這個方案輸入場內餘額並按更新。")
            return
        if internal not in ("cTrader", "MT5"):
            self._after_close_notice("目前持倉已結束", f"方案「{name}」：可以準備下一單。" + other_line)
            return
        if is_test_profile(name):
            self.log(f"測試方案「{name}」：平倉後不自動讀取場內餘額。")
            return
        self.log(f"方案「{name}」平倉：在背景用它自己的綁定讀取場內餘額並更新它的試算表。")
        self._after_close_outcome = outcome
        close_card = self._close_followup_card(name, config)
        from .balance_audit import audit, profile_context, context_key
        audit_context = profile_context(self,name,config)
        audit(self)[0].begin(context_key(audit_context))
        # Until it is over nothing is filled from this 方案's screen (see
        # _close_background_pending); never for longer than two minutes.
        self.__dict__.setdefault("_close_bg_running", {})[name] = time.monotonic() + self.CLOSE_BACKGROUND_SECONDS
        threading.Thread(target=self._after_close_background_task,
                         args=(name, config, internal, other_line, close_card, audit_context), daemon=True).start()

    def _read_profile_balance(self, name: str, config: dict, platform: str) -> Decimal:
        """Read-only 場內 balance of another 方案 through its own binding."""
        from types import SimpleNamespace
        from .balance_reader import read_ctrader_balance, read_mt5_balance
        context = SimpleNamespace(store=SimpleNamespace(data=config), windows=self.windows,
                                  profiles=SimpleNamespace(active_name=name))
        main = _bound_broker_main(context, platform, "internal", display_only=True)
        if platform == "cTrader":
            return read_ctrader_balance(main)
        from .demo_broker_port import DemoAccount
        from .mt5_native_readonly import terminal_path_for_window
        match = mt5_title_account(main.title)
        expected = config["platforms"]["MT5"].get("account_number", {}).get("internal", "")
        if not match or (expected and match[0] != str(expected)):
            raise AutomationError("MT5 場內視窗的帳號和綁定的不一樣，沒有讀取餘額。")
        account = DemoAccount("MT5", *match, None, True)
        return read_mt5_balance(account, terminal_path=terminal_path_for_window(main))

    def _after_close_background_task(self, name, config, platform, other_line, card=None, audit_context=None) -> None:
        result = {"profile": name, "other_line": other_line, "audit_context": audit_context}
        if card is not None:
            result["close_card"] = card
        try:
            sheet = copy.deepcopy(config["sheet"])
            row, old_balance, old_pnl = self._profile_sheet_cash(sheet)
            if old_pnl is None:
                shown = [str(text).strip() for text in self.reader.read_field_values(
                    sheet, ["daily_pnl"], source_row=row).values()]
                if any(shown):
                    # 「載入中...」, 「-120 元」: counted as 0, the day's result was lost.
                    raise ValidationError(f"試算表的每日獲利/虧損不是數字（現在是「{shown[0][:20]}」），"
                                          "算不出今天的盈虧，沒有自動寫回。請先在試算表改成數字。")
                old_pnl = Decimal("0")
            if old_balance is None:
                # The whole balance was written as today's profit.
                raise ValidationError("試算表的場內餘額是空的或不是數字，算不出這筆賺賠，沒有自動寫回。"
                                      "請先在試算表填好場內餘額。")
            result["balance_before_retry"] = str(old_balance)
            value = None
            for attempt in range(self.SAME_BALANCE_RETRIES + 1):
                value = Decimal(str(self._read_profile_balance(name, config, platform))).quantize(Decimal("0.01"))
                if old_balance is None or abs(value - Decimal(str(old_balance))) >= Decimal("0.01"):
                    break
                if attempt < self.SAME_BALANCE_RETRIES:
                    time.sleep(self.SAME_BALANCE_GAP_MS / 1000)
            else:
                result.update(kind="same", value=str(value))
                if card is not None:
                    from .close_followup import read_internal_closure
                    result["close_check"] = read_internal_closure(config, platform, self.windows, self.automation.emergency)
                self.signals.after_close_background.emit(result)
                return
            pnl = old_pnl + (value - Decimal(str(old_balance or 0)))
            values = {"internal_balance": format(value, "f"), "daily_pnl": format(pnl, "f")}
            result["sheet_touched"] = True      # from here on the screen's numbers may be old, also after an error
            targets = self.reader.write_field_values(sheet, values, source_row=row)
            readback = self.reader.read_field_values(sheet, list(values), source_row=row)
            for field, expected in values.items():
                actual = str(readback.get(targets[field], "")).strip()
                if decimal_value(actual) != decimal_value(expected):
                    raise ValidationError(f"{field} 寫回後讀到「{actual}」，跟預期 {expected} 不一樣")
            warnings = self.reader.read_a1_values(sheet, ["A20", "E12"])
            ruler_values = {}
            for tab_name, cells in SHEET_RULER_REFERENCES.items():
                cells = tuple(cells) + SHEET_NORMAL_TRADE_REFERENCES.get(tab_name, ())
                ruler_values[tab_name] = self.reader.read_a1_values(
                    {**sheet, "worksheet": tab_name, "_worksheet_name_override": True}, list(cells))
            state, _reason = calculate_ruler_from_sheet(ruler_values, balance=value, daily_pnl=pnl)
            told = "；".join(str(v).strip() for v in warnings.values() if str(v).strip())
            told = self._size_instead(told, ruler_values.get("運算區", {}).get("B2"), value, pnl)
            result.update(kind="done", value=str(value), pnl=str(pnl), state=state, warnings=told)
        except Exception as exc:
            result.update(kind="error", error=plain_sheet_error(exc)[:300])
        if card is not None:
            from .close_followup import read_internal_closure
            result["close_check"] = read_internal_closure(config, platform, self.windows, self.automation.emergency)
        self.signals.after_close_background.emit(result)

    def _after_close_background_done(self, result) -> None:
        name = result.get("profile", "")
        running = self.__dict__.setdefault("_close_bg_running", {})
        first = not result.get("_seen")
        result["_seen"] = True
        if first:
            running.pop(name, None)
            # Renamed while it ran: the card (it follows a rename) knows the
            # name of now. (KeyError: the result was written and never told.)
            renamed = self.__dict__.get("_profile_renamed", {})
            now = (result.get("close_card") or {}).get("profile") or name
            seen = set()
            while now not in self.profiles.names() and now in renamed and now not in seen:
                seen.add(now)
                now = renamed[now]
            if now != name:
                running.pop(now, None)
                result["profile"] = name = now
            if ((result.get("kind") == "done" or result.get("sheet_touched"))
                    and name == self.profiles.active_name
                    and (self.instruction is not None or getattr(self, "_sheet_read_pending", False))):
                # It is the 方案 on the screen (he went away and came back):
                # its sheet has the new balance - other lots - and the screen
                # the old ones, which 填入 typed. Read again; no fill until
                # then. (Nothing read on the screen: nothing stale, and 填入
                # asks for a read anyway.)
                self._stale_after_background = name
                QTimer.singleShot(0, self, lambda: self._reload_after_background(name))
        captured = result.get('audit_context')
        if captured is not None:
            from .balance_audit import audit, context_key, profile_context
            store, _ = audit(self)
            key = context_key(captured)
            if name not in self.profiles.names():
                # Deleted while it ran (KeyError on the next lines: nothing
                # was told).
                store.fail(key)
                if first:
                    written = result.get("kind") == "done"
                    self._after_close_notice(
                        "目前持倉已結束",
                        f"找不到開單的方案「{name}」（已刪除）。"
                        + (f"它的試算表已寫回場內餘額 {result.get('value', '')}。" if written
                           else "沒有自動更新餘額。"))
                return
            current = context_key(profile_context(self,name,self._profile_config(name)))
            if current == key and result.get('kind') == 'done':
                store.sample(key,result['value'],result['pnl'],True)
                store.verify(key,result['value'],result['pnl'])
            else:
                store.fail(key)
        if result.get("close_card") is not None:
            if self._close_followup_card(name) is not result["close_card"]:
                return
            self._apply_closed_internal_check(result["close_card"], result.get("close_check", {}))
            if result.get("balance_before_retry") is not None:
                result["close_card"]["balance_before_retry"] = result["balance_before_retry"]
        kind = result.get("kind")
        if kind == "same":
            self._after_close_same_balance(name, result["value"])
            return
        if kind == "error":
            card = self._close_followup_card(name)
            if card is not None:
                card.update(balance_recovery_pending=True, balance_status="error")
                self._refresh_after_close_card()
            self._after_close_notice(
                "目前持倉已結束",
                f"方案「{name}」自動更新餘額沒有完成，已停止：{result.get('error', '')}\n"
                "請切到這個方案手動讀取並更新。", result=card)
            return
        card = self._close_followup_card(name) or self._after_close_cards().get(name)
        if card is not None:
            card["balance_verified"] = True
            told = result.get("warnings", "")
            if (not self._daily_end_kind(told) and not is_size_note(told)
                    and self._queue_next_sl(card, lambda: self._after_close_background_done(result))):
                return
        try:
            self._mark_day("pnl_changed_day", name)
        except Exception:
            pass
        state = result.get("state")
        card = self._close_followup_card(name) or self._after_close_cards().get(name)
        side = card.get("counter_side", self._close_counter_side(name)) if card else self._close_counter_side(name)
        lines = [f"方案「{name}」：場內餘額 {money(Decimal(result['value']))}"]
        tp = sl = ""
        if state is not None:
            from .trade_notice import count_lines
            tp_line, sl_line = count_lines(state, side)
            lines += [tp_line, sl_line]
            tp, sl = tp_line.split(" · ", 1)[-1], sl_line.split(" · ", 1)[-1]
        if result.get("warnings"):
            lines.append("表格有警示：" + result["warnings"])
        if card is not None:
            self._apply_internal_pnl(card, result["value"])
            self._update_visible_closed_card(card, balance=money(Decimal(result["value"])), tp=tp, sl=sl)
            card["balance_recovery_pending"] = False
            if card.get("closure_note"):
                lines.append(card["closure_note"])
        self._record_close_card(card, balance=money(Decimal(result["value"])), tp=tp, sl=sl, daily_pnl=result.get("pnl", "—"))
        self.log(f"方案「{name}」的場內餘額已在背景更新並讀回確認：{result['value']}。")
        kind = self._daily_end_kind(result.get("warnings", ""))
        if kind:
            title, body = self._daily_end_copy(name, kind)
            if card and card.get("internal_closed_confirmed_at"):
                body += "\n最後一筆持倉已結束，場內餘額與每日獲利／虧損已更新。"
            else:
                body += "\n場內餘額與每日獲利／虧損已更新；場內平倉尚待確認。"
            self._after_close_notice(title, body + result.get("other_line", ""), result=card)
            return
        self._after_close_notice("目前持倉已結束 · 餘額已更新", "\n".join(lines) + result.get("other_line", ""),
            passive=self._passive_close_success(card, needs_attention=bool(
                result.get("warnings") or result.get("other_line") or state is None)), result=card)

    @staticmethod
    def _passive_close_success(card, *, needs_attention=False) -> bool:
        at = (card or {}).get("internal_closed_confirmed_at")
        return (not needs_attention and (card or {}).get("next_sl_status") not in ("error", "waiting", "unavailable")
                and isinstance(at, (int, float))
                and math.isfinite(at) and at > 0)

    def _after_close_notice(self, title, body, *, passive=False, result=None) -> None:
        """TP/SL close: phone push AND a computer notice (same words)."""
        from .trade_notice import result_presentation, decorate_notice
        from .trade_pnl import notice_line
        pnl_line = notice_line(result)
        if pnl_line and not body.startswith("本筆盈虧"):
            # First line: the phone push only shows the top of the text.
            body = pnl_line + "\n" + body
        if result is not None and result.get("next_sl_status") == "updated":
            body += f"\n下一筆預期 SL：{result.get('next_sl_previous', '')} → {result['next_sl_value']}（已寫回、讀回確認）。"
        if (result is not None and result.get("next_sl_status") in ("error", "waiting", "unavailable")
                and self.auto_adjust_repeat_sl.isChecked()):
            body += "\n下一筆預期 SL 尚未準備完成，請重新讀取餘額，或手動設定 SL 並更新。"
        card = result
        batch = self.__dict__.get('_close_result_batch')
        if (card and batch and card.get('close_id') in batch['ids']
                and card.get('close_reason') in ('手動平倉','休市前平倉')):
            self._join_held_close(card)
            daily_end = title in (self._daily_end_copy('', 'profit')[0], self._daily_end_copy('', 'loss')[0])
            self._update_close_result_batch(card, body, attention=title if daily_end else '', confirm=daily_end)
            return
        if card is not None:
            # A retried next-SL preparation re-runs the summary; the same
            # close must not pop (and push) the identical notice twice.
            shown = f"{title}\n{body}"
            if card.get("shown_notice") == shown:
                return
            card["shown_notice"] = shown
        self._send_close_push()         # not about its balance: the result first
        joined = self._join_held_close(card)
        presentation = result_presentation(result)
        if presentation:
            from .live_pnl_view import closed_clock
            clock = closed_clock(result)
            if clock:       # 平倉時間 on the notice too, computer and phone
                presentation["label"] += " · " + clock
        whose = f"{card['profile']} · " if joined and card["profile"] not in body else ""
        self._push_trade_message(title, (whose + presentation["label"] + "\n" if presentation else "") + body)
        box = QMessageBox(None)
        box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        box.setIcon(QMessageBox.Information)
        box.setWindowTitle(title)
        box.setProperty("phoneDialog", True)
        box.setText(body)
        if presentation:
            decorate_notice(box, body, presentation)
        box.addButton("確認", QMessageBox.AcceptRole).setProperty("phoneDismiss", True)
        notices = self.__dict__.setdefault("_after_close_notices", [])
        notices.append(box)
        box.finished.connect(lambda _r, b=box: notices.remove(b) if b in notices else None)
        # TP/SL may happen while the user is away; retain until acknowledged.
        # Non-modal keeps the balance/readback pipeline running meanwhile.
        box.setWindowModality(Qt.NonModal)
        box.show()

    def _show_close_result_box(self, batch, body):
        box = QMessageBox(None)
        box.setWindowTitle(batch['title'])
        box.setIcon(QMessageBox.Information)
        box.setProperty('phoneDialog', True)
        box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        box.setWindowModality(Qt.NonModal)
        box.setText(body)
        box.addButton('確認', QMessageBox.AcceptRole).setProperty('phoneDismiss', True)
        batch['box'] = box
        box.finished.connect(lambda *_: batch.pop('box', None))
        notices = self.__dict__.setdefault('_after_close_notices', [])
        notices.append(box)
        box.finished.connect(lambda *_: notices.remove(box) if box in notices else None)
        box.show()

    def _show_close_result_toast(self, batch, body):
        host = getattr(self,'side_panel',None) if batch['side'] else self
        previous = getattr(self,'_side_action_active',False)
        self._side_action_active = batch['side']
        try:
            flash_toast(host or self, body, 6000, floating=True)
        finally:
            self._side_action_active = previous

    # One phone notice per close (使用者 2026-12-23): the result waits for the
    # balance, which is read back 8–25 s later. No longer than this: before
    # the result card may go (AFTER_CLOSE_CARD_SECONDS).
    CLOSE_PUSH_WAIT_MS = 28000

    def _close_push_can_wait(self, text, profiles) -> bool:
        """Everything is closed and every 方案 gets a balance notice; anything
        to check is told at once, on its own."""
        from .close_both import close_result_status
        if not profiles or any(close_result_status(line) == "review" for line in text.splitlines() if line.strip()):
            return False
        try:
            return all(not is_test_profile(name) and name in self.profiles.names()
                       and self._profile_config(name).get("ui", {}).get("internal_platform") in ("cTrader", "MT5")
                       for name in profiles)
        except Exception:
            return False

    def _send_close_push(self, batch=None) -> None:
        """The waiting result, with every balance known by now."""
        batch = batch if batch is not None else self.__dict__.get('_close_result_batch') or {}
        if not batch.pop('waiting', False):
            return
        from .live_pnl_view import closed_clock
        rows, told = [], batch['told']
        for row in batch['body'].splitlines():
            name = row.split('｜', 1)[0]
            detail, attention, card = told.get(name, ('', '', None))
            clock = closed_clock(card) if card else ''
            rows.append(row + (' · ' + clock if clock else ''))
            if detail and len(batch['profiles']) > 1:       # a phone notice is short: the money only
                detail = '\n'.join(detail.splitlines()[:2] + ([attention] if attention else []))
            if name in batch['profiles']:
                rows.append(detail or '餘額與每日盈虧更新中…')
        self._push_trade_message(batch['title'], '\n'.join(rows))

    def _update_close_result_batch(self, card, detail, *, attention='', confirm=False):
        batch = self._close_result_batch
        if batch.get('waiting'):
            batch['told'][card['profile']] = (detail, attention, card)
            if all(name in batch['told'] for name in batch['profiles']):
                self._send_close_push(batch)
        elif not batch.get('review') or attention:
            self._push_trade_message(batch['title'], detail)
        else:           # the push that something is still open stands alone; the balance is on every screen
            self.log(f"{batch['title']}：{detail}".replace("\n", "；"))
        if card.get('balance_verified') and not card.get('balance_recovery_pending'):
            state = '餘額與每日盈虧已更新、讀回確認'
        elif card.get('balance_status') == 'open':
            state = '場內尚未平倉，未更新餘額'
        else:
            state = '餘額尚未更新，請重新讀取'
        if card.get('next_sl_status') in ('error','waiting','unavailable'):
            state += '；下一筆 SL 尚待處理'
        if card.get('closure_note'):
            state += '；'+card['closure_note']
        if attention:
            state += '；'+attention+'，今日不再進場'
        batch['updates'][card['profile']] = state
        body = batch['body']+'\n\n'+'\n'.join(
            name+'｜'+batch['updates'].get(name,'餘額與每日盈虧更新中…') for name in batch['profiles'])
        box = batch.get('box')
        if box is not None and shiboken6.isValid(box):
            box.setText(body)
        elif confirm:
            self._show_close_result_box(batch, body)
        elif not batch['rest']:
            self._publish_balance_note('phone', body, duration=6000)
            self._show_close_result_toast(batch, body)

    def _push_trade_message(self, title, body, tag="", ttl=0) -> None:
        """ttl: seconds it is still delivered to a phone without a connection
        (0: ten minutes)."""
        self.log(f"{title}：{body}".replace("\n", "；"))
        remote = getattr(self, "remote_controller", None)
        server = getattr(remote, "server", None)
        notifications = getattr(server, "notifications", None)
        if notifications is not None:
            try:
                notifications.notify_all(title, body, **({"tag": tag} if tag else {}),
                                         **({"ttl": ttl} if ttl else {}))
            except Exception as exc:
                self.log(f"手機通知沒送出：{exc}")

    def _send_after_close_summary(self) -> None:
        reason = self._balance_range_warning_detail()
        kind = self._daily_end_kind(reason)
        card = self._close_followup_card() or self._closed_result_card()
        if card is not None:
            card["balance_verified"] = True
            if self._queue_next_sl(card, lambda: self._send_after_close_summary()
                    if card["profile"] == self.profiles.active_name else self._after_close_background(card["profile"], card.get("outcome"))):
                return
        if card is not None:
            balance_value, pnl_value = self._cash_reference_values()
            self._apply_internal_pnl(card, balance_value)
            self._record_close_card(card, balance=money(balance_value) if balance_value is not None else "", daily_pnl=str(pnl_value) if pnl_value is not None else "—")
            card["balance_recovery_pending"] = False
            if card.get("expected_recovery_balance") is not None:
                self._balance_read_message = "平倉後餘額與每日盈虧已更新並讀回確認。"
                if self.shown_after_close_card() is card:
                    self._balance_read_message += "結束圖卡已同步。"
                if card.get("internal_closed_confirmed_at"):
                    self._balance_read_message += "\n場內平倉確認時間已同步至紀錄。"
                if card.get("closure_note"):
                    self._balance_read_message += "\n" + card["closure_note"]
        if kind:
            confirmed = bool(card and card.get("internal_closed_confirmed_at"))
            other_line = self._other_device_line(self.internal_platform.currentText(),
                                                 self.external_platform.currentText())
            title, body = self._daily_end_copy(self.profiles.active_name, kind)
            if confirmed and not other_line:
                body += "\n最後一筆持倉已結束，場內餘額與每日獲利／虧損已更新。"
            elif confirmed:
                body += "\n場內持倉已結束，場內餘額與每日獲利／虧損已更新。"
            else:
                body = (f"方案：{self.profiles.active_name}\n" +
                        ("今日獲利目標已達成，請勿繼續進場。" if kind == "profit" else
                         "已達每日最大虧損限制，請於下一交易日再繼續。") +
                        "\n場內平倉尚待確認；場內餘額與每日獲利／虧損已更新。")
            balance = self._cash_reference_values()[0]
            if card is not None and balance is not None:
                self._update_visible_closed_card(card, balance=money(Decimal(str(balance))), tp="", sl="")
            self._after_close_notice(title, body + other_line, result=card)
            return
        state = self.account_ruler.state
        if state is None:
            if card is not None:
                balance = self._cash_reference_values()[0]
                self._update_visible_closed_card(card, balance=money(balance) if balance is not None else "", tp="", sl="")
            self._after_close_notice("餘額已更新 · 交易資料待確認", "場內餘額已讀回，交易數值尚待確認；請查看表格提示。", result=card)
            return
        from .trade_notice import count_lines
        tp_line, sl_line = count_lines(state, self._close_counter_side())
        self._record_close_card(card, balance=money(state.balance) if state.balance is not None else "", daily_pnl=str(self._cash_reference_values()[1] or Decimal("0")), tp=tp_line.split(" · ",1)[-1], sl=sl_line.split(" · ",1)[-1])
        if card is not None:
            self._update_visible_closed_card(card, balance=money(state.balance) if state.balance is not None else "",
                                            tp=tp_line.split(" · ", 1)[-1], sl=sl_line.split(" · ", 1)[-1])
        before = getattr(self, "_balance_before_close", None)
        same = (before is not None and state.balance is not None
                and abs(Decimal(str(state.balance)) - Decimal(str(before))) < Decimal("0.01"))
        balance = ""
        if state.balance is not None:
            # First lines: the phone notice only shows the top of the text.
            balance = f"場內餘額 {money(state.balance)}" + ("（與進場前相同）" if same else "") + "\n"
            if same:
                balance += "讀取後餘額跟進場前一致，場內有可能沒有同時平倉，請注意。\n"
        if same:
            self.log("提醒：平倉後讀到的場內餘額與進場前相同，場內可能沒有同時平倉。")
        self._after_close_notice(
            "目前持倉已結束 · 餘額已更新",
            balance + tp_line + "\n" + sl_line
            + ("\n" + card["closure_note"] if card and card.get("closure_note") else "")
            + (getattr(self, "_after_close_switched", "") and "\n" + self._after_close_switched)
            + ("\n請確認「其他裝置」那一邊是不是也平倉了；沒平倉的話請視情況處理。"
               if SIDE_OTHER in (self.internal_platform.currentText(),
                                 self.external_platform.currentText()) else ""),
            passive=self._passive_close_success(card, needs_attention=bool(reason or same
                         or SIDE_OTHER in (self.internal_platform.currentText(),
                                           self.external_platform.currentText()))), result=card)

    @staticmethod
    def _daily_end_kind(reason: str) -> str:
        """Use only explicit sheet verdicts, never infer completion from TP/SL."""
        text = str(reason or "")
        if "今日已達到每日最大虧損" in text:
            return "loss"
        if "已達到獲利目標" in text:
            return "profit"
        return ""

    @staticmethod
    def _daily_end_copy(profile: str, kind: str) -> tuple[str, str]:
        title = "今日獲利目標已達成" if kind == "profit" else "已達每日最大虧損限制"
        body = ("本方案今日交易已完成，無須繼續進場。" if kind == "profit" else
                "本方案今日交易已結束，請於下一交易日再繼續。")
        return title, (f"方案：{profile}\n" if profile else "") + body

    # Every event of the whole program comes through here (the filter is on
    # the application): what it never acts on leaves at once. A list of 25
    # trade records is some 14,000 events to build (2026-12-25).
    _FILTERED_EVENTS = frozenset((
        QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.KeyPress,
        QEvent.Move, QEvent.Show, QEvent.Resize,
    ))

    def eventFilter(self, watched, event) -> bool:
        if event.type() not in self._FILTERED_EVENTS:
            return False
        import shiboken6
        popup = getattr(self, "_balance_intro_popup", None)
        if (popup is not None and shiboken6.isValid(popup) and popup.isVisible()
                and event.type() == QEvent.MouseButtonPress):
            point = event.globalPosition().toPoint()
            if not QRect(popup.mapToGlobal(QPoint()), popup.size()).contains(point):
                popup.hide()
        if (watched in (getattr(self, "ruler_section", None), getattr(self, "live_pnl_section", None))
                and event.type() in (QEvent.Move, QEvent.Show, QEvent.Resize)):
            QTimer.singleShot(0, self, self._align_live_pnl)
        if (watched is getattr(self, "balance_intro_badge", None)
                and event.type() == QEvent.MouseButtonRelease
                and event.button() == Qt.LeftButton):
            self._show_balance_intro()
            return True
        if (watched is getattr(self, "close_both_button", None)
                and event.type() in (QEvent.Resize, QEvent.Show)
                and getattr(self, "_sync_sl_tp_button", None) is not None):
            # At least as wide as 「兩邊平倉」, wider when its text needs it.
            sync = self._sync_sl_tp_button
            sync.setFixedWidth(max(watched.width(), sync.sizeHint().width()))
        if (watched is getattr(self, 'page_nav', {}).get('消息')
                and hasattr(self, 'news_badge') and event.type() in (QEvent.Resize, QEvent.Show)):
            self.news_badge.move(max(0, watched.width()-8), 2)
        if (watched in (getattr(self, "balance_warning_badge", None), getattr(self, "pnl_warning_badge", None))
                and event.type() == QEvent.MouseButtonRelease
                and event.button() == Qt.LeftButton):
            self._show_balance_warning()
            event.accept()
            return True
        badges = getattr(self, "_calibration_badge_labels", {})
        platform_dots = getattr(self, "_platform_selection_dots", {})
        if watched in platform_dots and event.type() in (QEvent.Resize, QEvent.Show):
            platform_dots[watched].move(max(2, watched.width()-9), 3)
            platform_dots[watched].raise_()
        if watched is getattr(self, "records_page", None) and event.type() == QEvent.Resize:
            QTimer.singleShot(0, self, self._update_activity_log_height)
        if (
            watched is getattr(self, "expected_sl_warning_badge", None)
            and event.type() == QEvent.MouseButtonRelease
            and event.button() == Qt.LeftButton
        ):
            self._show_expected_sl_warning()
            event.accept()
            return True
        if (
            watched in (getattr(self, "expected_sl_warning_container", None),
                        getattr(self, "balance_warning_container", None),
                        getattr(self, "pnl_warning_container", None))
            and event.type() in (QEvent.Resize, QEvent.Show)
        ):
            self._position_parameter_warnings()
        if watched in badges and event.type() in (
            QEvent.Resize, QEvent.Show,
        ):
            dot = badges[watched]
            dot.move(max(2, watched.width()-9), 3)
            dot.raise_()
        if (
            event.type() == QEvent.KeyPress
            and event.key() in (Qt.Key_Return, Qt.Key_Enter)
            and QApplication.activeModalWidget() is None
            and isinstance(watched, QWidget)
            and (watched is self or self.isAncestorOf(watched))
            and not isinstance(watched, QLineEdit)
        ):
            # A number field has its own Enter, and the key then travels up
            # through its parents - which are not fields: the update ran a
            # second time (two 「必須是數字」 boxes, or 「沒有新的修改」 said
            # while the first one was still writing; 2026-12-25).
            if self.focusWidget() not in tuple(getattr(self, "parameter_inputs", {}).values()):
                self.update_all_trade_parameters()
            event.accept()
            return True
        return super().eventFilter(watched, event)

    def _queue_auto_entry_result(self, report: dict) -> None:
        """Qt thread: wait for operation_minimized, then show the receipt."""
        if _take_gap_unknown(self):
            # In place, before remote_ui reads it: computer, phone and push alike.
            report["message"] = (str(report.get("message") or "").rstrip("\n") + "\n" + self.GAP_UNKNOWN).lstrip("\n")
            report["gap_unknown"] = True
            if isinstance(report.get("push"), dict):
                report["push"] = dict(report["push"], body="\n".join(
                    part for part in (report["push"].get("body"), self.GAP_UNKNOWN) if part))
        self._remember_successful_expected_sl(report)
        QTimer.singleShot(
            450, self, lambda payload=dict(report): self._show_auto_entry_result(payload)
        )

    @staticmethod
    def _expected_sl_repeat_signature(
        profile_name: str, sheet_url: str, instruction: TradeInstruction,
    ) -> str:
        from .post_close_sl import repeat_context
        return repeat_context(profile_name, sheet_url, instruction)

    def _toggle_auto_adjust_repeat_sl(self, checked: bool) -> None:
        ui = self.store.data.setdefault("ui", {})
        old = self._shared_setting("auto_adjust_repeat_sl", ui.get("auto_adjust_repeat_sl")) is True
        if checked:
            box = QMessageBox(self)
            box.setWindowTitle("自動調 SL")
            box.setIcon(QMessageBox.Question)
            box.setText("確認平倉且餘額更新後，若預期 SL 與上次相同，會自動準備下一筆並寫回、讀回確認。單邊與雙邊都適用。")
            box.setInformativeText("原始 SL 至上次減 1 隨機取兩位小數，排除上次 ±0.15，最遠原始 SL −2.5（指數按點數倍數放大）；可能增加手數與保證金占用。")
            keep = box.addButton("先不要", QMessageBox.RejectRole)
            enable = box.addButton("開啟自動調 SL", QMessageBox.AcceptRole)
            box.setDefaultButton(keep)
            box.exec()
            if box.clickedButton() is not enable:  # ✕/Esc = no
                self.auto_adjust_repeat_sl.blockSignals(True)
                self.auto_adjust_repeat_sl.setChecked(old)
                self.auto_adjust_repeat_sl.blockSignals(False)
                self._auto_adjust_value = bool(old)
                return
        ui["auto_adjust_repeat_sl"] = bool(checked)
        try:
            self._set_shared_setting("auto_adjust_repeat_sl", bool(checked))  # all 方案
            self.save_config()
        except OSError:
            ui["auto_adjust_repeat_sl"] = old
            self.auto_adjust_repeat_sl.blockSignals(True)
            self.auto_adjust_repeat_sl.setChecked(old)
            self.auto_adjust_repeat_sl.blockSignals(False)
            self._auto_adjust_value = bool(old)
            QMessageBox.warning(self, "儲存失敗", "自動調 SL 設定未儲存，請重試。")

    def _maybe_adjust_repeated_expected_sl(
        self, instruction: TradeInstruction, *, roles: tuple[str, ...],
        dirty: tuple[str, ...] | list[str],
    ) -> tuple[TradeInstruction | None, bool]:
        """Ask before repeating an unchanged expected stop before filling.
        (None, False): the question was answered 取消 or closed - no entry."""
        auto_entry = getattr(self, "auto_entry_on_fill_both", None)
        if (
            "expected_sl_combined" in dirty
            or auto_entry is None or not auto_entry.isChecked()
            or instruction.expected_sl_points is None
            or instruction.original_sl_points is None
        ):
            return instruction, False

        ui = self.store.data.setdefault("ui", {})
        sheet_url = str(self.store.data["sheet"].get("spreadsheet_url", ""))
        context = self._expected_sl_repeat_signature(
            self.profiles.active_name, sheet_url, instruction
        )
        if ui.get("last_auto_entry_sl_context") != context:
            return instruction, False
        try:
            previous = Decimal(str(ui.get("last_auto_entry_sl_points", "")))
        except InvalidOperation:
            return instruction, False
        if previous != instruction.expected_sl_points:
            return instruction, False

        auto = getattr(self, "auto_adjust_repeat_sl", None)
        if auto is not None and auto.isChecked():
            card = self._close_followup_card()
            if card is not None and card.get("next_sl_status") in ("updated", "unchanged"):
                return instruction, False  # prepared after the close: no question
            # Not prepared (helper was closed at the close, cancelled, …):
            # the same SL would repeat - ask as without 自動調 SL.
        scale = instruction.point_multiplier
        bounds = random_repeat_adjustment_range(
            instruction.original_sl_points, previous, scale=scale
        )
        if bounds is None:
            return instruction, False
        proposed = choose_repeat_adjustment(
            instruction.original_sl_points, previous, scale=scale
        )
        if proposed is None:
            return instruction, False
        step, radius, widen = rule_numbers(scale)

        answer = QMessageBox.question(
            self,
            "預期 SL 與上次相同",
            f"這次仍是 {previous} 點，建議改為 {proposed} 點。\n"
            f"規則：原始 {instruction.original_sl_points} 至上次減 {step}，"
            f"在 {bounds[0]}～{bounds[1]} 隨機取小數兩位，排除上次 ±{radius}，最遠原始 SL −{widen}。\n"
            "調整可能增加手數與保證金占用。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
            yes_text="調整並繼續",
            no_text="維持原值",
            cancel_text="取消",
        )
        if answer == QMessageBox.Cancel:
            # ✕ / Esc used to count as 「維持原值」 and both orders were sent
            # (2026-12-25): like the other questions before an entry, it stops.
            return None, False
        if answer != QMessageBox.Yes:
            return instruction, False
        return replace(instruction, expected_sl_points=proposed), True

    def _remember_successful_expected_sl(self, report: dict) -> None:
        saved=report.get("_repeat_expected_sl")
        if not report.get("success") or not isinstance(saved,dict):return
        name=saved.get("profile") or self.profiles.active_name
        try:
            config=self._profile_config(name)
            if saved.get("sheet_url") is not None and str(config["sheet"].get("spreadsheet_url","")).strip()!=saved["sheet_url"]:return
            if name==self.profiles.active_name:
                item=getattr(self,"instruction",None)
                if item is None or saved.get("context")!=self._expected_sl_repeat_signature(name,str(config["sheet"].get("spreadsheet_url","")),item):return
            elif not saved.get("profile"):
                return
            ui=config.setdefault("ui",{})
            ui["last_auto_entry_sl_context"]=saved["context"]
            ui["last_auto_entry_sl_points"]=str(saved.get("points",""))
            from .post_close_sl import preparation_scope
            ui["last_auto_entry_sl_scope"]=preparation_scope(config)
            if name==self.profiles.active_name:
                self.store.data.setdefault("ui",{}).update({key:ui[key] for key in ("last_auto_entry_sl_context","last_auto_entry_sl_points","last_auto_entry_sl_scope")})
                self.save_config()
            else:self.profiles.update_other_profile(name,config)
        except Exception as exc:self.log(f"未能記錄上次止損點數：{exc}")

    def _entered_internal_targets(self) -> dict:
        """What LAB last set this 方案's 場內 SL/TP to, and the position it is
        on (同步 SL/TP compares with it)."""
        saved = self.store.data.get("ui", {}).get(ENTERED_INTERNAL_KEY, {})
        if isinstance(saved, dict) and "entry" not in saved:
            saved = saved.get(self.profiles.active_name)     # kept by name before 12-21
        return dict(saved) if isinstance(saved, dict) else {}

    def _remember_internal_targets(self, profile, targets) -> None:
        """Saved with that 方案 right away: a restart, another 方案 being open
        or a new 方案 name must not lose it."""
        if not isinstance(targets, dict) or not profile:
            return
        try:
            if profile == self.profiles.active_name:
                self.store.data.setdefault("ui", {})[ENTERED_INTERNAL_KEY] = dict(targets)
                self.save_config()
            else:
                config = self.profiles.load_profile(profile)
                config.setdefault("ui", {})[ENTERED_INTERNAL_KEY] = dict(targets)
                self.profiles.update_other_profile(profile, config)
        except (OSError, KeyError, ValueError) as exc:
            self.log(f"場內 SL/TP 的紀錄沒有存到：{exc}")

    def _record_trade_entry(self, entry) -> None:
        if not isinstance(entry, dict):
            return
        # 同步 SL/TP changes 場內 first only when the program's values
        # changed after this entry (使用者 2026-12-18).
        targets = entry.get("internal_targets")
        self._remember_internal_targets(entry.get("profile"), targets)
        history = getattr(self, "close_history", None)
        if history is None:
            return
        ticket = str((targets or {}).get("ticket") or "")
        from .half_entry import for_record, joined
        if joined(self, entry):         # the other side was added: the same row
            self._entry_row_for = (entry.get("profile"), ticket)
            return
        # The same two fills reported again (人工核對 after a failed 同步).
        if ticket and self.__dict__.get("_entry_row_for") == (entry.get("profile"), ticket):
            return
        try:
            history.record_entry(entry["profile"], internal_dir=entry.get("internal_dir"),
                                 external_dir=entry.get("external_dir"),
                                 balance_before=entry.get("balance_before") or "",
                                 spread=entry.get("spread") or "",
                                 tickets=entry.get("tickets") or entry.get("side_ticket"),
                                 **(for_record(self, entry) if entry.get("half") else {}))
            self._entry_row_for = (entry.get("profile"), ticket)
            # What ends in this 方案 from now on is this trade (entered_again_after).
            self.__dict__.setdefault("_entered_at", {})[entry["profile"]] = time.monotonic()
            # ... and the close before is over, as when the live display
            # notices the new position (it can miss a quick one). Drawn a
            # moment later: by then the new position is usually there.
            if self._close_before_is_over(entry["profile"]):
                QTimer.singleShot(1500, self, self._refresh_after_close_card)
            view = getattr(self, "close_history_view", None)
            if view is not None and view.isVisible():
                view.refresh()
        except (ValueError, OSError, KeyError) as exc:
            self.log(f"交易紀錄沒有寫入：{exc}")

    def _show_auto_entry_result(self, report: dict) -> None:
        """Show a topmost entry result and any explicitly approved next action."""
        self._remember_successful_expected_sl(report)
        # Also when something after the fills failed (e.g. 場外 SL/TP): the
        # positions are there, and the next 同步 needs to know 場內.
        if report.get("_trade_entry"):
            self._record_trade_entry(report["_trade_entry"])
        if report.get("_half_closed"):
            from .half_entry import closed
            closed(self, report["_half_closed"])
        earlier = getattr(self, "_auto_entry_receipt", None)
        if earlier is not None:
            earlier.close()
        # A confirmed entry with nothing left to do (two sides, one side with
        # 無, a missing side added) is a 3-second 快訊 on the computer AND the
        # phone. Everything else stays as a box on both until 關閉: never a
        # box on one and a flash on the other (使用者 2026-12-08).
        if (report.get("success") and "test_followup" not in report
                and not isinstance(report.get("reentry_request"), dict)
                and not isinstance(report.get("incident_action_request"), dict)
                and report.get("single_confirmed_role") not in ("internal", "external")):
            text = str(report['title']) + "\n" + str(report.get('message') or '已完成。')
            self._auto_entry_receipt = None
            # 只是瞄一眼第一行的點差，不用停太久（使用者 2026-12-07）。
            shown = GAP_UNKNOWN_TOAST_MS if report.get("gap_unknown") else ENTRY_DONE_TOAST_MS
            flash_toast(self, text, shown, floating=True)
            self._publish_balance_note("phone", text, duration=shown)
            return
        # An independent window remains visible when the main LAB window
        # is automatically minimized after fill-both.
        dialog = ThemedDialog()
        dialog.setObjectName("autoEntryResultDialog")
        dialog.setProperty("phoneDialog", True)
        dialog.setWindowFlags(Qt.Dialog | Qt.WindowStaysOnTopHint)
        dialog.setWindowTitle(str(report.get("title") or "開倉結果待確認"))
        layout = QVBoxLayout(dialog)
        details = QTextBrowser(dialog)
        details.setObjectName("autoEntryResultBody")
        details.setReadOnly(True)
        details.setPlainText(str(report.get("message") or "尚無可用的核對結果。"))
        layout.addWidget(details)
        actions = QHBoxLayout()
        reentry_request=report.get("reentry_request")
        if isinstance(reentry_request,dict):
            reenter=QPushButton("重新進場兩邊",dialog)
            reenter.setObjectName("autoEntryReentryButton")
            reenter.clicked.connect(
                lambda checked=False, request=dict(reentry_request):
                    self._start_user_approved_reentry(request)
            )
            actions.addWidget(reenter)
            reminder=QLabel(
                "請先確認考試商規則允許現在重新進場",dialog
            )
            reminder.setObjectName("autoEntryReentryReminder")
            reminder.setWordWrap(True)
            actions.addWidget(reminder,1)
        actions.addStretch()
        button = QPushButton(
            "關閉",dialog
        )
        button.setObjectName("autoEntryResultConfirmButton")
        button.clicked.connect(dialog.accept)
        role = report.get("single_confirmed_role")
        incident_request=report.get("incident_action_request")
        if (role in ("internal","external")
                and isinstance(incident_request,dict)):
            confirmed_label = "場內" if role == "internal" else "場外"
            missing_label = "場外" if role == "internal" else "場內"
            for option,title in (
                ("close",f"平掉{confirmed_label}"),
                ("reenter",f"補進{missing_label}"),
            ):
                choice=QPushButton(title,dialog)
                choice.setObjectName(
                    "autoEntryIncidentCloseButton" if option=="close"
                    else "autoEntryIncidentReentryButton"
                )
                choice.clicked.connect(
                    lambda checked=False, action=option,
                           info=dict(incident_request):
                        self._start_user_approved_incident_action(action,info)
                )
                actions.addWidget(choice)
            reminder=QLabel(
                "操作前會重查持倉；補進前請確認考試商規則。",
                dialog,
            )
            reminder.setObjectName("autoEntryIncidentActionReminder")
            reminder.setWordWrap(True)
            actions.addWidget(reminder,1)
        elif role in ("internal","external"):
            unavailable=QLabel(
                "帳戶或單號不完整，暫時無法平倉／補進。",
                dialog,
            )
            unavailable.setWordWrap(True)
            actions.addWidget(unavailable,1)
        actions.addStretch()
        actions.addWidget(button)
        layout.addLayout(actions)
        dialog.setStyleSheet(DIALOG_THEME)
        dialog.install_chrome()
        # Every 開倉結果 notice: the box wraps its lines exactly - each line
        # on one row, no empty space below (very long text still wraps).
        details.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        details.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        details.ensurePolished()
        document = details.document()
        document.setTextWidth(-1)
        pad = 2 * details.frameWidth() + 2 * int(document.documentMargin()) + 6
        width = int(document.idealWidth()) + pad
        if width <= 860:
            details.setLineWrapMode(QTextBrowser.NoWrap)
        else:  # very long text: wrap at a sensible width instead
            width = 860
            details.setLineWrapMode(QTextBrowser.FixedPixelWidth)
            details.setLineWrapColumnOrWidth(width - pad)
            document.setTextWidth(width - pad)
        details.setMinimumWidth(width)   # grows with the (wide) window
        details.setFixedHeight(int(document.size().height()) + 2 * details.frameWidth() + 6)
        dialog.setMinimumSize(0, 0)
        dialog.adjustSize()
        size = dialog.sizeHint()
        # Always a wide rectangle like the original (at least 520 wide).
        size.setWidth(max(size.width(), 520))
        title = getattr(dialog, "_chrome_title_label", None)
        if title is not None:   # the whole title fits too, with room for ✕
            title.ensurePolished()
            size.setWidth(max(size.width(),
                              QFontMetrics(title.font()).horizontalAdvance(title.text()) + 96))
        dialog.setFixedSize(size)
        self._auto_entry_receipt = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        QApplication.alert(dialog, 5000)

    def _start_user_approved_incident_action(
        self, action: str, request: dict,
    ) -> None:
        """Run only the one-sided action the user explicitly selected."""
        if action not in ("close","reenter"):
            return
        item=request.get("item")
        internal_platform=str(request.get("internal_platform") or "")
        external_platform=str(request.get("external_platform") or "")
        selected_symbol=item.symbol if item is not None else None
        account_ids=request.get("account_ids")
        receipt=getattr(self,"_auto_entry_receipt",None)
        try:
            current_item=self._require_instruction()
        except (AutomationError, ValueError):
            current_item=None
        if (item is None or not internal_platform or not external_platform
                or not isinstance(account_ids,dict)
                or not account_ids.get("internal")
                or not account_ids.get("external")
                or self.profiles.active_name!=request.get("profile_name")
                or str(self.store.data["sheet"].get("spreadsheet_url","")).strip()
                    !=request.get("sheet_url")
                or current_item != item
                or self.internal_platform.currentText()!=internal_platform
                or self.external_platform.currentText()!=external_platform
                or selected_symbol!=request.get("symbol")):
            QMessageBox.warning(
                receipt or self,"進場資料已改變",
                "方案、試算表、商品、平台或數值已變更。\n"
                "請重新核對；本次未平倉或補進。"
            )
            return
        if receipt is not None:
            receipt.close()
        title="異常後平倉" if action=="close" else "異常後補進"
        self._start(
            title,
            lambda:self._execute_user_approved_incident_action(
                action,dict(request)
            ),
            restore_after=True,
        )

    def _close_confirmed_side(self, position, role) -> str:
        """「平掉場內／場外」: close with the platform's own 全關, the same way
        as 「兩邊平倉」. The caller has just read that this position is the only
        one there, and reads afterwards that it is gone. "": 全關 is not
        calibrated, nothing was pressed."""
        from .auto_entry import side_word
        from .close_both import ReadTooOld, missing_calibration
        points=self.store.data["platforms"][position.platform].get("points",{})
        if missing_calibration(position.platform,points):
            return ""
        entry=(role,side_word(role),position.platform,points)
        # The mouse is held for the whole operation already (_start).
        try:
            text,confirm=self._close_one_side(entry,only=str(position.ticket))
        except ReadTooOld:          # nothing pressed: read again and once more
            text,confirm=self._close_one_side(entry,only=str(position.ticket))
        return confirm() if confirm is not None else text

    def _execute_user_approved_incident_action(
        self, action: str, request: dict,
    ) -> None:
        """Recheck current Demo state, then perform one explicitly selected action."""
        if action not in ("close","reenter"):
            raise RecoveryRequired("異常處理選項無效，未操作。")
        item=request["item"]
        internal_platform=request["internal_platform"]
        external_platform=request["external_platform"]
        journal=AutoEntryJournal(APP_DIR / "demo_auto_entry_journal.json")
        port=DemoUiBrokerPort(
            self.automation,self.log,
            draw_internal=bool(request.get("draw_internal",False)),
        )
        flow=AutoEntryWorkflow(
            port,journal,self.emergency.guard,self.log,
            timing_store=getattr(self,"phase_timing_store",None),
        )
        trade_entry=half_closed=None
        if action=="close":
            role=request["confirmed_role"]
            port.close_whole_side=self._close_confirmed_side
            closed=flow.run_single_leg_close_test(
                item,internal_platform,external_platform,
                request["profile_name"],request["sheet_url"],
                role=role,
                expected_ticket=request["confirmed_ticket"],
                expected_account_ids=request["account_ids"],
                require_other_empty=True,
                operation="user",
            )
            half_closed=dict(profile=request["profile_name"],role=role,ticket=closed.ticket,
                             platforms=dict(internal=internal_platform,external=external_platform))
            title="已平倉並確認兩邊皆無持倉"
            message=(
                f"已確認關閉{'場內' if role == 'internal' else '場外'}的訂單 {closed.ticket}。"
                "兩邊帳戶目前都沒有該次配對持倉。"
            )
        else:
            role=(
                "external" if request["confirmed_role"]=="internal"
                else "internal"
            )
            internal,external=flow.run_single_leg_test(
                item,internal_platform,external_platform,
                request["profile_name"],request["sheet_url"],
                role=role,sync_sl_tp=True,
                expected_other_ticket=request["confirmed_ticket"],
                expected_account_ids=request["account_ids"],
                draw_tv=bool(request.get("draw_tv",False)),
                draw_internal=bool(request.get("draw_internal",False)),
                operation="user",
            )
            title="缺少的一邊已補進並核對"
            message=(
                f"場內訂單：{internal.ticket}\n"
                f"場外訂單：{external.ticket}\n"
                "兩邊持倉已重新讀回；場外 SL／TP 同步已核對。"
                + ("\nTradingView 繪圖已完成。"
                   if request.get("draw_tv") else "")
            )
            from .automation import internal_record
            from .entry_status_report import entry_spread
            trade_entry=_trade_entry(
                request["profile_name"],item,
                entry_spread({"leg_fills":{
                    side:{"price":str(pos.entry_price),"direction":pos.direction}
                    for side,pos in (("internal",internal),("external",external))}}),
                internal_record(item,internal),
                tickets=dict(internal=internal.ticket,external=external.ticket))
        signal=getattr(
            getattr(self,"signals",None),"auto_entry_result",None
        )
        if signal is not None:
            signal.emit({
                "title":title,"message":message,"success":True,
                "single_confirmed_role":None,
                "internal_platform":internal_platform,
                "external_platform":external_platform,
                **({"_trade_entry":trade_entry} if trade_entry else {}),
                **({"_half_closed":half_closed} if half_closed else {}),
            })
        self.log(f"使用者選取的異常處理完成：{title}。")

    def _start_user_approved_reentry(self, request: dict) -> None:
        """Resume the ordinary dual-entry workflow after explicit user choice."""
        item=request.get("item")
        internal_platform=str(request.get("internal_platform") or "")
        external_platform=str(request.get("external_platform") or "")
        receipt=getattr(self,"_auto_entry_receipt",None)
        try:
            current_item=self._require_instruction()
        except (AutomationError, ValueError):
            current_item=None
        if (item is None or not internal_platform or not external_platform
                or self.profiles.active_name!=request.get("profile_name")
                or str(self.store.data["sheet"].get("spreadsheet_url","")).strip()
                    !=request.get("sheet_url")
                or current_item!=item
                or item.symbol!=request.get("symbol",item.symbol)
                or self.internal_platform.currentText()!=internal_platform
                or self.external_platform.currentText()!=external_platform):
            QMessageBox.warning(
                receipt or self,"進場資料已改變",
                "方案、試算表、商品、平台或數值已變更。\n"
                "請重新核對；本次未重新進場。"
            )
            return
        if receipt is not None:
            receipt.close()
        self._start(
            "重新進場",
            lambda:TradingHelperApp._fill_approved_reentry(self,request),
            restore_after=False,
        )

    def _fill_approved_reentry(self, request: dict) -> None:
        # Resume the normal workflow with the verified instruction's symbol.
        self._fill_both_task(
            request["internal_platform"],request["external_platform"],True,
            sync_sl_tp=True,
            draw_tv=bool(request.get("draw_tv",False)),
            draw_internal=bool(request.get("draw_internal",False)),
            fast_pair=True,authorized_reentry_id=f"{time.time_ns()}",
        )

    def _show_external_price_result(self, result: dict[str, str]) -> None:
        dialog = ThemedDialog(self)
        dialog.setWindowTitle("場外止盈止損")
        dialog.setProperty("phoneDialog", True)
        dialog.setProperty("noticeText", "場外手數不符，未開單。\n" + "\n".join(label+"："+result.get(key, "") for label,key in (("場內進場價","entry"),("場外止損價","sl"),("場外止盈價","tp"))))
        layout = QGridLayout(dialog)
        lot_text = result.get("detected_lot") or "無法辨識"
        message = (
            f"場外手數不符：預期 {result.get('expected_lot', '')}，讀到 {lot_text}。\n"
            "未開單。請核對下方價格後手動輸入。"
        )
        layout.addWidget(QLabel(message), 0, 0, 1, 3)
        rows = [
            ("場內進場價", result.get("entry", "")),
            ("場外止損價", result.get("sl", "")),
            ("場外止盈價", result.get("tp", "")),
        ]
        for row, (label, value) in enumerate(rows, start=1):
            value_input = QLineEdit(value)
            value_input.setReadOnly(True)
            copy_button = QPushButton("複製")
            copy_button.setProperty("phoneCopyText", str(value))
            copy_button.setProperty("phoneCopyLabel", label)
            copy_button.clicked.connect(
                lambda checked=False, text=value: QApplication.clipboard().setText(text)
            )
            layout.addWidget(QLabel(label), row, 0)
            layout.addWidget(value_input, row, 1)
            layout.addWidget(copy_button, row, 2)
        close_button = QPushButton("關閉")
        close_button.setProperty("phoneDismiss", True)
        close_button.clicked.connect(dialog.accept)
        layout.addWidget(close_button, len(rows) + 1, 2)
        dialog.setStyleSheet(DIALOG_THEME)
        dialog.install_chrome()
        dialog.exec()

    def set_always_on_top(self, enabled: bool) -> None:
        # Qt may recreate a frameless native HWND when this flag changes.
        # Preserve both the user's compact placement and maximized state.
        was_maximized = self.isMaximized()
        previous_geometry = self.geometry()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, enabled)
        if was_maximized:
            self.showMaximized()
        else:
            self.showNormal()
            self.setGeometry(previous_geometry)
        self.raise_()
        self.activateWindow()

    def _emergency_callback(self) -> None:
        self._fill_waiting_for_sheet = None
        self._balance_reentry_pending = None
        self._fill_confirmed_text.clear()
        self.signals.status.emit("已停止")
        self.log("緊急停止：已取消所有待執行的滑鼠與鍵盤操作。")

    def can_update(self) -> bool:
        with self._update_lock:
            return (not self._update_in_progress and self._active_tasks == 0
                    and self._fill_waiting_for_sheet is None
                    and not self._parameter_write_active and not self._parameter_write_pending
                    and not getattr(getattr(self, "_sheet_balance_sync_manager", None), "active", False)
                    and not self._next_sl_busy())

    def begin_update(self) -> bool:
        with self._update_lock:
            if (self._update_in_progress or self._active_tasks
                    or self._fill_waiting_for_sheet is not None
                    or self._parameter_write_active or self._parameter_write_pending):
                return False
            self._update_in_progress = True
            return True

    def end_update(self) -> None:
        with self._update_lock:
            self._update_in_progress = False

    def _test_profile_symbol(self) -> str:
        """方案「測試」: the crypto shown in the bound MT5 window (ETHUSD /
        BTCUSD), read-only from its title. Gold or unknown -> normal checks."""
        for role in ("external", "internal"):
            combo = getattr(self, f"{role}_platform", None)
            if combo is None or combo.currentText() != "MT5":
                continue
            try:
                title = str(_bound_broker_main(self, "MT5", role, display_only=True).title or "")
            except Exception:
                continue
            match = re.search(r"(?<![A-Z])(ETHUSD|BTCUSD)", title.upper())
            if match:
                self.log(f"方案「測試」：本次用 {match.group(1)} 測試，略過商品代碼檢查。")
                return match.group(1)
        return ""

    def _start(
        self,
        name: str,
        task: Callable[[], None],
        *,
        hide_during: bool = True,
        restore_after: bool = True,
        pause_live: bool = True,
        read_only: bool = False,
        stop_counts: bool = False,
    ) -> None:
        """stop_counts: this task is the continuation of an answer the user
        gave (an older stop was dropped when the key was taken), so a stop
        that is set now was pressed AFTER it: it is never wiped here, and an
        entry does not start."""
        if read_only:
            # Same concurrency as the live display: no action lock, status
            # completion, foreground changes or emergency reset for a UI read.
            threading.Thread(target=task, name="close-selection-read", daemon=True).start()
            return
        is_fill = name in (
            "填入場內", "填入場外", "填入兩邊", "重新確認進場",
            "重新進場",
            "異常後平倉", "異常後補進",
            "測試場內重新進場", "測試場外重新進場",
            "測試場內關單", "測試場外關單",
            "倒數進場（場內）", "倒數進場（場外）",
        )
        broker_operation = is_fill or name in (
            "繪製 TradingView", "同步場外止盈止損", "同步到場外", "假日測試"
        )
        if stop_counts and is_fill and self.emergency.event.is_set():
            self._say_reentry_stopped()
            return
        pause_live = pause_live or broker_operation  # platform operations always pause
        if broker_operation and self._balance_warning_active():
            self._show_balance_warning()
            return
        if broker_operation and getattr(self, "_trade_settings_busy", False):
            QMessageBox.warning(self, "正在更新設定", "設定讀回完成後，請再操作。")
            return
        # Only the side this task touches must be a real platform; the other
        # side may be 其他裝置 / 無 (traded by hand elsewhere, or absent).
        platform_attrs = (
            ("internal_platform",)
            if name in ("填入場內", "繪製 TradingView", "倒數進場（場內）")
            else ("external_platform",)
            if name in ("填入場外", "倒數進場（場外）", "同步到場外")
            else ("internal_platform", "external_platform")
        )
        no_platform = [
            attr.split("_")[0] for attr in platform_attrs
            if getattr(self, attr, None) is not None
            and getattr(self, attr).currentText() not in PLATFORMS
        ] if broker_operation else []
        if no_platform:
            QMessageBox.warning(self, "請選擇平台", self._no_platform_reason(
                no_platform, "同步" if "同步" in name else "填入" if "填入" in name else "操作"))
            return
        if broker_operation and "同步" in name:
            # 場外 is the side a 同步 always works on (場內 is only read or
            # changed in some cases, and says so itself when it is).
            unbound = TradingHelperApp._unbound_window_reason(
                self, ["external"] if getattr(self, "external_platform", None) is not None else [])
            if unbound:
                QMessageBox.warning(self, "請先綁定視窗", unbound)
                return
        # One operation on the platform windows at a time: two 同步 started in
        # the same instant (or a 同步 with a fill) both ran, each clicking in
        # the other's windows (2026-12-25).
        takes_lock = is_fill or name in ("繪製 TradingView", "同步場外止盈止損", "同步到場外")
        if takes_lock and not self._fill_task_lock.acquire(blocking=False):
            self.log("已有填寫任務執行中，已忽略重複操作。" if is_fill
                     else "平台操作還在進行，已忽略這次操作。")
            return
        with self._update_lock:
            if self._update_in_progress:
                if takes_lock:
                    self._fill_task_lock.release()
                return
            self._active_tasks += 1
            if pause_live:
                self._live_pause_tasks = getattr(self, "_live_pause_tasks", 0) + 1
            self._active_task_name = name
        # A fill / close may need to bring a platform window to the front.
        inventory = getattr(self, '_close_inventory', None)
        if inventory is not None and (broker_operation or name == '兩邊平倉'):
            inventory.invalidate()
        sync = getattr(self, "_sheet_balance_sync_manager", None)
        if sync is not None and (broker_operation or name == '兩邊平倉'):
            sync.invalidate()   # a trade may change the balance: re-sync next time
        platform_launch.keep_foreground(False)
        task_profile_name = self.profiles.active_name
        task_sheet_url = str(
            self.store.data["sheet"].get("spreadsheet_url", "")
        ).strip()
        if self.emergency.event.is_set() and not stop_counts:
            self.emergency.reset()
            self.signals.status.emit("就緒")
            self.log("已解除緊急停止，開始執行新的操作。")

        def worker() -> None:
            suggestion = None
            duplicate_data = None
            converted = None
            outcome = "completed"
            if hide_during:
                self.signals.operation_started.emit()
            self.signals.status.emit(name.upper())
            def run_broker_task() -> None:
                # The platform being operated stays above every other window
                # until the operation ends (an always-on-top window such as
                # the Jarvis card made LAB stop without clicking, 2026-12-15).
                # operation-busy.json for the same time: the Jarvis card
                # moves away instead of coming up over the platform.
                if broker_operation and isinstance(self.windows, WindowController):
                    with self.windows.broker_window_session(), operation_busy(name), platforms_on_top():
                        task()
                elif name == "兩邊平倉":
                    with operation_busy(name), platforms_on_top():
                        task()
                else:
                    task()

            def run_task() -> None:
                # 方案「測試」: weekend/rest tests on ETHUSD/BTCUSD use the same
                # flow, only the instrument-name check is relaxed (LAB test mode).
                symbol = (self._test_profile_symbol()
                          if broker_operation and is_test_profile(task_profile_name) else "")
                if symbol:
                    from .test_mode import test_symbol_scope
                    with test_symbol_scope(symbol):
                        run_broker_task()
                else:
                    run_broker_task()
            try:
                mouse_tasks = is_fill or name in (
                    "繪製 TradingView", "同步場外止盈止損", "同步到場外"
                )
                if mouse_tasks:
                    from .mouse_guard import PhysicalMouseGuard
                    try:
                        with PhysicalMouseGuard(self.emergency):
                            self.log(
                                "滑鼠保護中：暫停實體滑鼠輸入，"
                                "程式仍可操作；按 Esc 緊急停止。"
                            )
                            run_task()
                    finally:
                        self.log("滑鼠保護已解除。")
                else:
                    run_task()
                if not self.emergency.event.is_set():
                    self.signals.status.emit("就緒")
            except EmergencyStopped as exc:
                outcome = "stopped"
                self.signals.status.emit("已停止")
                # A stopped fill was silent: the window just came back. Every
                # send of these three is inside the entry, which gives its
                # own receipt - without one, nothing was sent.
                # A one-side entry (倒數進場) sends by itself: said only
                # when its port counted no press of a send key.
                presses = getattr(getattr(self, "_single_entry_port", None), "click_attempts", None)
                one_side_sent_nothing = (name.startswith("倒數進場") and presses == 0
                                         and not isinstance(presses, bool))
                if ((name in ("填入兩邊", "填入場內", "填入場外") or one_side_sent_nothing)
                        and not getattr(exc, "_auto_entry_result_emitted", False)):
                    self.signals.stopped_note.emit("已停止，沒有送出訂單。")
                elif name == "兩邊平倉" and getattr(exc, "_nothing_closed", False):
                    # 倒數平倉 stopped on the computer / side panel said nothing
                    self.signals.stopped_note.emit("已停止，沒有平倉。")
            except DuplicateEntryDecisionRequired as exc:
                outcome = "waiting"
                self.signals.status.emit("待確認")
                duplicate_data={
                    "key":exc.key,
                    "entry":exc.entry,
                    "retryable":exc.retryable,
                    "manual_review_possible":exc.manual_review_possible,
                    "request":exc.request,
                }
                self.log(
                    "發現已存在的自動進場紀錄，等待使用者決定是否調整數值。"
                )
            except ContractConverted as exc:
                # Nothing was sent: the lots are remade for this platform's
                # own contract and the same fill starts again by itself.
                outcome = "waiting"
                self.signals.status.emit("換算手數")
                self.log(str(exc))
                converted = {
                    "profile_name": task_profile_name,
                    "sheet_url": task_sheet_url,
                    "message": str(exc),
                    "request": exc.fill_request,
                    "role": exc.role,
                    "lot": exc.lot,
                }
            except CTraderDecimalInputSuggestion as exc:
                outcome = "waiting"
                self.signals.status.emit("待確認")
                self.log(str(exc))
                suggestion = {
                    "profile_name": task_profile_name,
                    "sheet_url": task_sheet_url,
                    "role_text": exc.role_text,
                    "label": exc.label,
                    "expected": exc.expected,
                    "actual": exc.actual,
                }
            except InvalidInternalTakeProfit as exc:
                outcome = "failed"
                reason = getattr(exc, "sheet_reason", "")
                self.signals.status.emit("請確認每日獲利/虧損" if self._pnl_warning(reason)
                                         else "請確認場內倉位" if is_size_note(reason) else "請修改場內餘額")
                self.log("試算表已讀取，交易數值需調整。")
                # The sheet's own reason (A20) when it has one; else the generic note.
                if not getattr(exc, "_stale_sheet_read", False):
                    self._emit_task_error(exc, "交易數值需調整：" + reason if reason else str(exc))
            except Exception as exc:
                outcome = "failed"
                self.signals.status.emit("錯誤")
                self.log(f"錯誤：{exc}")
                # An entry receipt already contains the uncertainty and
                # next steps; avoid showing two competing error popups.
                if not (getattr(exc, "_auto_entry_result_emitted", False)
                        or getattr(exc, "_stale_sheet_read", False)):
                    self._emit_task_error(exc, ("試算表讀取失敗：" if getattr(exc, "_sheet_switch_failure", False) else "") + plain_task_error(exc))
            finally:
                if is_fill or name == "兩邊平倉":
                    self.emergency.release()     # entry / close over: stopping works again
                if self.emergency.event.is_set() and outcome == "completed":
                    outcome = "stopped"
                with self._update_lock:
                    self._active_tasks -= 1
                    if pause_live:
                        self._live_pause_tasks -= 1
                    waiting_platforms = None
                    if not self._active_tasks:
                        waiting_platforms = getattr(self, "_platform_after_task", None)
                        self._platform_after_task = None
                if waiting_platforms:
                    self.signals.platform_launch_queued.emit(waiting_platforms)
                if takes_lock:
                    self._fill_task_lock.release()
                result_signal = getattr(self.signals, "remote_task_result", None)
                if result_signal is not None:
                    result_signal.emit({"name": name, "status": outcome})
                if hide_during:
                    if restore_after:
                        self.signals.operation_finished.emit()
                    else:
                        self.signals.operation_minimized.emit()
                # Emit after the restore signal so the dialog isn't hidden
                # behind the broker platform while Qt shows the question.
                if suggestion is not None and not self.emergency.event.is_set():
                    self.signals.ctrader_decimal_suggestion.emit(suggestion)
                if duplicate_data is not None and not self.emergency.event.is_set():
                    self.signals.duplicate_entry_decision.emit(duplicate_data)
                if converted is not None and not self.emergency.event.is_set():
                    self.signals.contract_converted.emit(converted)

        threading.Thread(target=worker, daemon=True).start()

    def _platform_selection_changed(self, changed=None) -> None:
        previous = self.__dict__.setdefault("_platform_previous", {})
        non_platform = (SIDE_OTHER, SIDE_NONE)
        if (changed is not None
                and self.internal_platform.currentText() in non_platform
                and self.external_platform.currentText() in non_platform):
            # Both 其他裝置／無: nothing for this computer to do. Put it back.
            with QSignalBlocker(changed):
                changed.setCurrentIndex(platform_index(changed, previous.get(id(changed), "")))
            QMessageBox.warning(self, "請選擇平台", "至少要有一邊是 cTrader 或 MT5。")
        for combo in (self.internal_platform, self.external_platform):
            previous[id(combo)] = combo.currentText()
        binding = getattr(self, "_window_binding_dialog", None)
        if changed is not None and binding is not None:
            # It stayed open saying 「平台：cTrader｜場內」 and only said 「平台
            # 已變更」 after the wait for a click (2026-12-26).
            role = "internal" if changed is self.internal_platform else "external"
            if (binding.property("boundRole") == role
                    and binding.property("boundPlatform") != changed.currentText()):
                binding.close()
                self._window_binding_dialog = None
        self._refresh_calibration_badges()
        self.save_ui_state()

    def _trade_settings_context(self) -> tuple:
        sheet = self.store.data["sheet"]
        return (self.profiles.active_name, sheet.get("spreadsheet_url", ""),
                sheet.get("gid", ""), sheet.get("worksheet", ""),
                getattr(self, "_sheet_generation", 0))

    def _show_trade_sheet_settings(self, payload: tuple) -> None:
        context, settings, error = payload
        if context != self._trade_settings_context():
            return
        self._trade_settings = settings
        selector = self.stage_selector
        selector.blockSignals(True)
        selector.clear()
        if settings is not None:
            selector.addItems(settings.stage_options)
            selector.setCurrentIndex(selector.findText(settings.stage))
        selector.setPlaceholderText("尚未讀取")
        selector.blockSignals(False)
        selector.setToolTip(error or "切換階段會寫回 A4，並重新讀取計算結果。")
        products = settings.product_options if settings is not None else ()
        product = self.product_selector
        with QSignalBlocker(product):
            # Shown as GOLD / NAS100 …; each item keeps its exact D2 text.
            if products != tuple(product.itemData(i) for i in range(product.count())):
                product.clear()
                for name in products:
                    product.addItem(product_label(name), name)
            product.setCurrentIndex(product.findData(settings.product) if products else -1)
        product.setToolTip(error or "切換商品會寫回 D2，預期止損在該商品的適合範圍隨機改一次，再重新讀取計算結果。")
        # No D2 list (old sheet / CSV): the product stays read-only text.
        product.setVisible(bool(products))
        self.data_labels["symbol"].setVisible(not products)
        for cell, checkbox in self.trade_rule_checkboxes.items():
            checkbox.blockSignals(True)
            checkbox.setChecked(bool(settings and settings.rules[cell]))
            checkbox.blockSignals(False)
        self._refresh_trade_settings_enabled()

    def _refresh_trade_settings_enabled(self) -> None:
        ready = self._trade_settings is not None and not self._trade_settings_busy
        self.stage_selector.setEnabled(ready)
        self.product_selector.setEnabled(ready and bool(self._trade_settings.product_options))
        for checkbox in self.trade_rule_checkboxes.values():
            checkbox.setEnabled(ready)

    def _stage_selection_changed(self, value: str) -> None:
        if self._trade_settings is not None and value != self._trade_settings.stage:
            self._after_close_user_action()
            self._confirm_trade_setting("A4", value)

    def _product_selection_changed(self, index: int) -> None:
        settings = self._trade_settings
        value = self.product_selector.itemData(index) if index >= 0 else None
        if settings is not None and value and value != settings.product:
            self._after_close_user_action()
            self._confirm_trade_setting(PRODUCT_SETTING, value)

    def _confirm_trade_rule(self, cell: str, checked: bool) -> None:
        self._confirm_trade_setting(cell, checked)

    def _confirm_trade_setting(self, cell: str, value) -> None:
        expected = self._trade_settings
        context = self._trade_settings_context()
        # Keep the last read-back value until the sheet write is verified.
        self._show_trade_sheet_settings((context, expected, ""))
        if expected is None or self._trade_settings_busy:
            return
        if self._active_tasks or self._parameter_write_active or self._update_in_progress:
            QMessageBox.information(self, "操作進行中", "請等目前操作完成後，再調整交易設定。")
            return
        rules = expected.rules if expected is not None else {}
        # 固定場內止盈 / 最小交易日目標 override 來回打: never leave both on.
        turn_off_first = [c for c in ("E14", "B6") if rules.get(c)] if cell == "C2" and value else []
        also_off_c2 = cell in ("E14", "B6") and bool(value) and bool(rules.get("C2"))
        if cell not in ("A4", PRODUCT_SETTING):
            label, detail, off_detail = TRADE_RULES[cell]
            action = "啟用" if value else "關閉"
            title = "調整交易規則"
            message = f"{action}「{label}」？\n" + (detail if value else off_detail)
            yes_text = action + "並更新"
            if also_off_c2:
                message += "\n「來回打」會被蓋過，會同時關閉。"
            if turn_off_first:
                names = "、".join("「" + TRADE_RULES[c][0] + "」" for c in turn_off_first)
                message = (f"{names}開著時，來回打會被蓋過、不會生效。\n"
                           f"要關掉{names}，再開啟來回打嗎？\n" + detail)
                yes_text = "關掉並開啟來回打"
            answer = QMessageBox.question(
                self, title, message,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                yes_text=yes_text, no_text="取消",
            )
            if answer != QMessageBox.Yes:
                return
        sheet = copy.deepcopy(self.store.data["sheet"])
        sides = {"internal": self.internal_platform.currentText(),
                 "external": self.external_platform.currentText()}
        self._trade_settings_busy = True
        self._sheet_balance_sync().drop_held()   # this read tells its own
        self._refresh_trade_settings_enabled()
        self._set_parameter_write_busy(True)
        self.internal_platform.setEnabled(False)
        self.external_platform.setEnabled(False)

        def task():
            fresh = None
            try:
                if context != self._trade_settings_context():
                    raise ValidationError("方案已切換，本次未更新設定。")
                for other in turn_off_first:
                    fresh = write_trade_setting(self.reader, sheet, fresh or expected, other, False)
                fresh = write_trade_setting(self.reader, sheet, fresh or expected, cell, value)
                if cell == PRODUCT_SETTING:
                    self._redraw_expected_sl_after_product(sheet, value, sides)
                if also_off_c2:
                    fresh = write_trade_setting(self.reader, sheet, fresh, "C2", False)
                # A verified setting survives a later invalid trade calculation.
                self.signals.trade_sheet_settings.emit((context, fresh, ""))
                self._read_sheet_task(retries=2, recheck=context)
                self.log(f"已更新並讀回交易設定：{cell}。")
            except InvalidInternalTakeProfit:
                raise
            except Exception as exc:
                told = getattr(exc, "sheet_reason", "")
                if self._daily_end_kind(told) or is_size_note(told):
                    raise
                self.instruction = None
                from .sheets import no_edit_permission_text
                message = ("設定已更新，交易數值尚未確認；請重新讀取試算表。"
                           if fresh is not None
                           # (「請重新讀取」 could never help: said what does)
                           else no_edit_permission_text(exc) or "交易設定更新未確認，請重新讀取試算表後再操作。")
                self.signals.trade_sheet_settings.emit((context, fresh, message))
                self.log(f"{message} 原因：{exc}")
                failure = ValidationError(message)
                failure._recheck = getattr(exc, "_recheck", None)
                raise failure from exc
            finally:
                self.signals.trade_settings_finished.emit()
        self._start("更新交易設定", task, hide_during=False)

    def _redraw_expected_sl_after_product(self, sheet: dict, product: str,
                                          sides: dict | None = None) -> None:
        """(Task thread) A new 商品 never keeps the old 商品's 預期止損: draw a
        new one from that 商品's own range (the 「!」 suggestion range)."""
        label = product_label(product)
        chart_note = self._mt5_chart_note(product, label, sides or {})
        try:
            drawn = redraw_expected_sl(self.reader, sheet, product)
        except Exception as exc:
            self.log(f"已換成 {label}，但預期止損沒有改到：{exc}")
            self.signals.error.emit(f"已換成 {label}，但預期止損（E6）沒有改到，請確認後再進場。\n{plain_sheet_error(exc)}")
            return
        if drawn is None:
            self.log(f"已換成 {label}；試算表沒有可用的原始止損，預期止損未改。")
            if chart_note:
                self.signals.product_sl_note.emit(f"已換成 {label}；{chart_note}")
            return
        value, (low, high) = drawn
        self.signals.product_sl_note.emit(
            f"已換成 {label}，預期止損隨機改為 {value} 點（範圍 {low}～{high}）"
            + (f"；{chart_note}" if chart_note else ""))

    def _mt5_chart_note(self, product: str, label: str, sides: dict) -> str:
        """(Task thread, read only) MT5 opens a new order on a chart of the
        product: when an MT5 side has no chart of the new 商品, say so now,
        not at 填入兩邊. Only window titles are read; nothing is clicked."""
        from .demo_broker_port import DemoUiBrokerPort
        from .products import index_from_sheet
        index = index_from_sheet(product)
        code = index.code if index is not None else (
            "XAUUSD" if product in ("黃金", "GOLD", "XAUUSD") else "")
        windows = getattr(self, "windows", None)
        if not code or not hasattr(windows, "mt5_charts"):
            return ""
        matches = DemoUiBrokerPort.mt5_symbol_matcher(code)
        missing = []
        for role, side in (("internal", "場內"), ("external", "場外")):
            platform = str(sides.get(role) or "")
            if "MT5" not in platform.upper():
                continue
            try:
                profile = self.store.data["platforms"][platform]
                window = windows.find_broker_main_for_display(
                    profile["window_title"][role], platform=platform,
                    expected_account=profile.get("account_number", {}).get(role, ""))
                charts = windows.mt5_charts(window)
            except Exception:
                continue          # MT5 not open: nothing to say yet
            if charts and not any(matches(symbol) for _, symbol in charts):
                # LAB opens the chart itself at 填入兩邊 when MT5 lists it.
                listed = getattr(windows, "mt5_new_chart_items", lambda _handle: ())(window.handle)
                if not any(matches(name) for _command, name in listed):
                    missing.append(side)
        if not missing:
            return ""
        return (f"{'、'.join(missing)} MT5 還沒有 {label} 的圖表，"
                "進場前請先在 MT5 開一個（任何週期都可以）。"
                "按 Ctrl+M 叫出商品清單，把它拖到圖表區放開就會打開")

    def _finish_trade_settings_write(self) -> None:
        self._trade_settings_busy = False
        self._refresh_trade_settings_enabled()
        self._set_parameter_write_busy(self._parameter_write_active)
        self.internal_platform.setEnabled(True)
        self.external_platform.setEnabled(True)
        manager = self._sheet_balance_sync()
        if manager.held and not manager.busy:
            manager.show_held()     # no 餘額 check followed this setting

    def _emit_task_error(self, exc, message: str) -> None:
        """(Any thread) 交易數值 of a plain sheet read may only be wrong until
        today's 餘額／盈虧 are written: see _sheet_value_error."""
        context = getattr(exc, "_recheck", None)
        if context is None:
            self.signals.error.emit(message)
        else:
            self.signals.sheet_value_error.emit((context, message))

    def _sheet_value_error(self, payload: tuple) -> None:
        """Read 場內餘額 and 今日盈虧 first, ask for a fix only if the values
        are still wrong afterwards (yesterday's 盈虧 is often the reason)."""
        context, message = payload
        manager = self._sheet_balance_sync()
        if not manager.will_check(context):
            self.signals.error.emit(message)
            return
        self._primary_entry_price_pending = None      # as _show_error does
        summary = message.split("\n", 1)[0]
        self.log(f"試算表數值尚待確認（{summary}），先核對場內餘額與今日盈虧。")
        manager.hold("error", context, lambda: self.signals.error.emit(message))

    def request_full_refresh(self, source="main") -> None:
        if self._close_followup_mine():
            # (the phone page opened while the balance after a close is being
            # read: that update reads the balance and the sheet itself)
            self.log("平倉後正在自動更新餘額：這次不另外重新同步。")
            return
        self._sheet_balance_sync().request(source)

    def _sheet_balance_sync(self):
        manager = getattr(self, "_sheet_balance_sync_manager", None)
        if manager is None:
            from .sheet_balance_sync import SheetBalanceSync
            manager = self._sheet_balance_sync_manager = SheetBalanceSync(self)
        return manager

    def read_sheet(self) -> None:
        if getattr(self, "_trade_settings_busy", False):
            return
        manager = self._sheet_balance_sync()
        if (manager.busy and manager.context == self._trade_settings_context()
                and manager.phase != "starting"):
            return
        switching = getattr(self, "_profile_sheet_notice", None) is not None
        self._sheet_generation = getattr(self, "_sheet_generation", 0) + 1
        context = self._trade_settings_context()
        config = copy.deepcopy(self.store.data["sheet"])
        manager.begin_sheet(context)
        manager.drop_held()
        self._sheet_read_pending = True
        self.instruction = None
        if switching:
            self._profile_sheet_notice = context
            self._publish_balance_note(self._note_origin(), f"{context[0]}：正在讀取方案資料…")
        self._show_trade_sheet_settings((self._trade_settings_context(), None, "正在讀取試算表。"))
        self.ruler_sheet_values = None
        self.ruler_sheet_status = "正在讀取兩個試算表分頁"
        self._refresh_ruler()
        # Google Sheets reads do not touch platform windows or the MT5 SDK.
        def task():
            try:
                self._read_sheet_task(include_trade_settings=True, recheck=context,
                                      settings_context=context, settings_config=config)
            except Exception as exc:
                if context != self._trade_settings_context():
                    exc._stale_sheet_read = True
                if not getattr(exc, "_sheet_values_reported", False):
                    exc._sheet_switch_failure = switching
                    self.signals.ruler_sheet.emit((None, "試算表讀取失敗，請重新讀取。",
                        context[0], config.get("spreadsheet_url", ""), (context, None),
                        {"failed": True}))
                raise
        self._start("讀取中", task, hide_during=False, pause_live=False)

    def _day_end_or_size(self, config: dict, reason: str) -> str:
        """(Task thread) 「已達到獲利目標」／「今日已達到每日最大虧損」 on a sheet
        set to another account size is not about today: what to change there
        instead. Anything else stays as the sheet says it."""
        if not self._daily_end_kind(reason):
            return reason
        try:
            cells = self.reader.read_a1_values(config, ["A6", "B2", "C6"])
        except Exception:
            return reason
        return self._size_instead(reason, cells.get("B2"), cells.get("C6"), cells.get("A6"))

    @staticmethod
    def _size_instead(reason: str, size, balance, pnl) -> str:
        kind = TradingHelperApp._daily_end_kind(reason)
        note = account_size_note(size, balance, kind=kind, pnl=pnl) if kind else ""
        if not note:
            return reason
        # (E12 may say something of its own: that stays)
        return "；".join([note] + [part for part in reason.split("；")
                                   if part.strip() and not TradingHelperApp._daily_end_kind(part)])

    def _read_sheet_task(self, retries: int = 0, *, include_trade_settings: bool = False,
                         settings_context=None, settings_config=None, recheck=None) -> None:
        # recheck: the 方案 context whose 餘額／今日盈虧 are checked after this
        # read; a value it rejects is told after that check, not before.
        settings_context = settings_context or self._trade_settings_context()
        settings_config = copy.deepcopy(settings_config or self.store.data["sheet"])
        # Stage/rules and calculated trading values have independent validity.
        if include_trade_settings:
            try:
                settings = read_trade_settings(self.reader, settings_config)
                self.signals.trade_sheet_settings.emit((settings_context, settings, ""))
            except Exception as exc:
                self.log(f"階段與交易規則讀取失敗：{exc}")
                self.signals.trade_sheet_settings.emit((settings_context, None, "讀取失敗，請重新讀取試算表。"))
        self.log("正在讀取 Google 試算表。")
        item = None
        for attempt in range(retries + 1):
            try:
                item = self.reader.read(settings_config)
                break
            except ValidationError as exc:
                if attempt >= retries:
                    if settings_context != self._trade_settings_context():
                        exc._stale_sheet_read = True
                        raise
                    if hasattr(exc, "display_values"):
                        self.instruction = None
                        reason = "" if isinstance(exc, InvalidInternalTakeProfit) else str(exc)
                        try:
                            notes = self.reader.read_a1_values(settings_config, ["A20", "E12"])
                            sheet_reason = "；".join(str(notes.get(c, "")).strip()
                                                    for c in ("A20", "E12") if str(notes.get(c, "")).strip())
                            sheet_reason = self._day_end_or_size(settings_config, sheet_reason)
                            reason = sheet_reason or reason
                        except Exception:
                            sheet_reason = ""
                        hint = getattr(self.reader, "other_tab_hint", None)
                        hint = hint(settings_config) if callable(hint) else ""
                        told = bool(self._daily_end_kind(sheet_reason)) or is_size_note(sheet_reason)
                        if not isinstance(hint, str) or told:
                            hint = ""
                        if reason and hint:
                            reason = reason.rstrip("。") + hint
                        exc.sheet_reason = sheet_reason
                        if told:
                            exc.args = ("交易數值需調整：" + sheet_reason,)
                        elif hint and not isinstance(exc, InvalidInternalTakeProfit):
                            # The first thing he sees: it was only said at
                            # 填入兩邊, after 「方向必須是 BUY／SELL…」. (The
                            # take-profit one is told by its exact words.)
                            exc.args = (str(exc).rstrip("。") + hint,)
                        self.signals.balance_warning.emit(settings_context)
                        self.signals.trade_values_preview.emit((settings_context, exc.display_values, reason))
                        self._read_ruler_sheet(settings_config, settings_context, reason=reason)
                        exc._sheet_values_reported = True
                        exc._recheck = recheck
                    raise
                self.log("試算表公式尚未更新完成，稍後重讀。")
                time.sleep(0.7)
        if item is None:
            raise ValidationError("讀取試算表失敗。")
        if settings_context != self._trade_settings_context():
            return
        self.signals.balance_warning_cleared.emit(settings_context)
        try:
            # Same rows read() just fetched: one request less, same moment.
            note_reader = getattr(self.reader, "read_a1_values_after_read", self.reader.read_a1_values)
            note_values = note_reader(settings_config, ["A12", "A20", "E12"])
            self.signals.sheet_note.emit(note_values.get("A12", ""))
            warnings = [str(note_values.get(cell, "")).strip() for cell in ("A20", "E12")]
            reason = "；".join(message for message in warnings if message)
            reason = self._day_end_or_size(settings_config, reason)
            self.signals.sheet_validation.emit((settings_context, reason))
            if reason and not self._daily_end_kind(reason):
                message = "交易數值需調整："+reason+"\n數值已保留，請調整並更新後再操作。"
                if recheck is None:
                    self.signals.error.emit(message)
                else:
                    self.signals.sheet_value_error.emit((recheck, message))
        except ValidationError as exc:
            self.signals.sheet_note.emit("")
            if settings_context != self._trade_settings_context():
                exc._stale_sheet_read = True
                raise
            self.instruction = None
            self.signals.balance_warning.emit(settings_context)
            self.log(f"試算表警示未確認：{exc}")
            raise
        if settings_context != self._trade_settings_context():
            return
        # A task that runs before _show_instruction already gets the drawn TP/SL.
        self.instruction = self._random_preview(item)
        self._random_preview_of = (item, self.instruction)
        self.manual_entry_price = None
        self.signals.entry_price_reset.emit()
        self.signals.instruction.emit(item)
        try:                                   # hover text of 「打開試算表」
            title = self.reader.spreadsheet_title(copy.deepcopy(self.store.data["sheet"]))
            self.signals.sheet_title.emit((self.profiles.active_name, title))
        except Exception:
            pass
        self._read_ruler_sheet(settings_config, settings_context, verified_instruction=item, reason=reason)
        self.log(
            f"已讀取第 {item.source_row} 列：{item.symbol}，"
            f"場內{direction_text(item.internal_direction)}／"
            f"場外{direction_text(item.external_direction)}。"
        )

    def _read_ruler_sheet(self, sheet_config: dict, context: tuple,
                         *, verified_instruction: TradeInstruction | None = None,
                         reason: str = "") -> None:
        # Read-only supplementary cells from two tabs in the SAME workbook.
        # Failure here never prevents normal trading information from loading.
        ruler_values: dict[str, dict[str, str]] = {}
        ruler_error = ""
        try:
            tabs = {
                tab_name: tuple(dict.fromkeys(
                    tuple(cells) + SHEET_NORMAL_TRADE_REFERENCES.get(tab_name, ())
                    + MARGIN_SHEET_REFERENCES.get(tab_name, ())))
                for tab_name, cells in SHEET_RULER_REFERENCES.items()
            }
            # Both tabs in ONE request: 槓桿 (運算區 B31) and 手數 (主要計算區 E8)
            # are then the same moment of the sheet.
            together = getattr(self.reader, "read_tabs_a1_values", None)
            if together is not None:
                ruler_values = together(sheet_config, tabs)
            else:
                for tab_name, cells in tabs.items():
                    ruler_values[tab_name] = self.reader.read_a1_values(
                        {**sheet_config, "worksheet": tab_name,
                         "_worksheet_name_override": True}, list(cells))
        except Exception as exc:
            ruler_error = f"進度尺資料無法讀取：{plain_sheet_error(exc)[:180]}"
        self.signals.ruler_sheet.emit((
            ruler_values if not ruler_error else None,
            ruler_error,
            context[0],
            sheet_config.get("spreadsheet_url", ""),
            (context, verified_instruction),
            {"reason": reason},
        ))

    def _show_instruction(self, item: TradeInstruction) -> None:
        self._display_trade_values = None
        self._watch_margin_quote(item)
        values = {
            "symbol": item.symbol,
            "sheet_direction": direction_text(item.sheet_direction),
            "internal_direction": direction_text(item.internal_direction),
            "external_direction": direction_text(item.external_direction),
            "internal_lot": str(item.internal.lot),
            "internal_sl": str(item.internal.sl_points),
            "internal_tp": str(item.internal.tp_points),
            "external_lot": str(item.external.lot),
            "external_sl": str(item.external.sl_points),
            "external_tp": str(item.external.tp_points),
            "original_sl_points": ""
            if item.original_sl_points is None
            else str(item.original_sl_points),
        }
        for key, value in values.items():
            self.data_labels[key].setText(value)
        # 隨機 TP/SL 點數: trading uses the drawn values from here on.
        self.sheet_instruction = item
        used = self._randomize_instruction(item)
        preview = getattr(self, "_random_preview_of", None)
        if self.instruction is item or (preview and preview[0] is item and self.instruction is preview[1]):
            self.instruction = used
            self._random_used = used
        self._show_trade_targets(item, used)
        self._refresh_random_tpsl_dot()
        self.internal_direction_input.blockSignals(True)
        self.internal_direction_input.setCurrentIndex(
            0 if item.internal_direction == "BUY" else 1
        )
        pending = getattr(self, "_pending_direction", None)
        if pending is not None and pending[0] == self._trade_settings_context():
            # Keep showing the 方向 picked during the read; it is written next.
            self.internal_direction_input.setCurrentIndex(0 if pending[1] == "BUY" else 1)
        self.internal_direction_input.blockSignals(False)
        parameter_values = {
            "daily_pnl": item.daily_pnl,
            "internal_balance": item.internal_balance,
            "expected_sl_combined": self._format_expected_sl_placeholder(item),
            "internal_entry_price": item.internal_entry_price,
        }
        for key, value in parameter_values.items():
            self.parameter_inputs[key].setPlaceholderText("" if value is None else str(value))
        self._refresh_expected_sl_warning()
        pending_price = self._primary_entry_price_pending
        if pending_price is not None and item.internal_entry_price == pending_price:
            self.manual_entry_price = pending_price
            self._primary_entry_price_pending = None
            self.log("場內進場價已寫回並讀回確認，可供手動同步或繪製 TV 使用。")
        # An authoritative sheet refresh replaces old preview overrides.
        self._ruler_confirmed_parameters = {
            "internal_balance": "", "daily_pnl": "",
        }
        self._refresh_ruler()
        if self._fill_waiting_for_sheet is not None:
            self._fill_waiting_for_sheet["sheet_ready"] = True
        self._resume_fill_after_sheet_update()

    def _show_ruler_sheet(self, payload: tuple) -> None:
        """Apply cross-tab values on UI thread only for the matching profile."""
        values, error, profile_name, sheet_url, *verified = payload
        if profile_name != self.profiles.active_name or sheet_url != self.store.data["sheet"].get("spreadsheet_url", ""):
            return
        if verified and verified[0][0] != self._trade_settings_context():
            return
        meta = verified[1] if len(verified) > 1 else {}
        self.ruler_sheet_values = values
        self._remember_random_limit_lines(
            values, profile_name, sheet_url, verified[0][1] if verified else None)
        self._close_note_stage_seen(values)
        if verified:
            self._sheet_read_pending = False
        self.ruler_sheet_status = error or ""
        if verified and verified[0][1] is not None:
            self._clear_verified_input_warnings(verified[0][1])
            self._refresh_expected_sl_warning()
        self._refresh_ruler()
        context = self._trade_settings_context()
        switching = getattr(self, "_profile_sheet_notice", None) == context
        if switching:
            self._profile_sheet_notice = None
        kind = self._daily_end_kind(meta.get("reason", ""))
        self._sheet_end_notice = (context, kind) if kind else None
        sync = self._sheet_balance_sync()
        # 今日盈虧 in the sheet may still be yesterday's: 場內餘額 is read next.
        checking = bool(verified and not meta.get("failed") and sync.will_check(context))
        if verified and not meta.get("failed") and not meta.get("reason"):
            sync.drop_held()        # this read is fine (a rejected value follows as its own signal)
        if switching:
            if meta.get("failed"):
                self._sheet_failure_notice = context
                text = (f"{profile_name}：試算表讀取失敗，暫停進場，請重新讀取。"
                        if str(self.store.data["sheet"].get("spreadsheet_url", "")).strip()
                        # (a 方案 with no link yet was told to read again)
                        else f"{profile_name}：還沒貼試算表網址，暫停進場。請到「編輯 → 試算表設定」貼上網址。")
            elif kind:
                title, body = self._daily_end_copy("", kind)
                text = f"{profile_name}：試算表已重新讀取。{title}，{body}"
            else:
                text = f"{profile_name}：試算表已重新讀取。" + ("交易資料尚待確認，暫停進場。" if meta.get("reason") else "")
            if checking and meta.get("reason"):
                if kind:
                    origin, told = self._note_origin(), text
                    sync.hold("notice", context, lambda: self._publish_balance_note(origin, told, duration=6000))
                text = f"{profile_name}：試算表已重新讀取，正在核對場內餘額與今日盈虧。"
            self._publish_balance_note(self._note_origin(), text, duration=6000)
        pending = getattr(self, "_after_close_notify_at", None)
        card = self._close_followup_card() or self._closed_result_card()
        expected = decimal_value(card.get("expected_recovery_balance")) if card else None
        actual_balance, actual_pnl = self._cash_reference_values()
        recovery_ready = (expected is None or
                          (actual_balance == expected and actual_pnl ==
                           decimal_value(card.get("expected_recovery_pnl"))))
        # 等待餘額更新 also ends when the balance was updated some other way
        # (the check pressed, typed 更新, the sheet itself): no expected
        # values were set, so the verified sheet read back is the result.
        # An automatic recovery (expected set) still needs both to match.
        before_close = decimal_value(card.get("balance_before_retry")) if card else None
        moved = (expected is None and actual_balance is not None and before_close is not None
                 and abs(actual_balance - before_close) >= Decimal("0.01"))
        if (verified and not meta.get("failed") and card and card.get("balance_recovery_pending")
                and ((expected is not None and recovery_ready) or moved)):
            self._after_close_notify_at = None
            self._send_after_close_summary()
        elif pending is not None and verified:
            self._after_close_notify_at = None
            pending_context = getattr(self, "_after_close_notify_context", context)
            if (time.monotonic() - pending < 120 and pending_context == context
                    and not meta.get("failed")
                    and recovery_ready
                    and (kind or self.account_ruler.state is not None or not meta.get("reason")
                         # the balance that was written stands in the sheet
                         or actual_balance is not None
                         and actual_balance == getattr(self, "_after_close_notify_value", None))):
                self._send_after_close_summary()
        elif (verified and not meta.get("failed") and getattr(self, "_after_close_manual_armed", False)
              and time.monotonic() < getattr(self, "_after_close_manual_until", 0)):
            # 場內 on another device: the user typed its balance and pressed 更新.
            self._after_close_manual_until = 0
            self._after_close_manual_armed = False
            self._send_after_close_summary()
        elif kind and not switching:
            def tell_day_end():
                if self._new_account_question_due():
                    # Worked out from the other account's 初始餘額: asked first.
                    self._new_account_pending["tell"] = (kind, tell_day_end)
                    return
                shown = self.__dict__.setdefault("_daily_end_shown", set())
                key = (profile_name, self._trading_day_now(), kind, self._internal_account())
                if key not in shown:          # every sheet read checks: tell once
                    shown.add(key)
                    self._after_close_notice(*self._daily_end_copy(profile_name, kind))
            if checking:
                sync.hold("notice", context, tell_day_end)
            else:
                tell_day_end()
        manager = getattr(self, "_sheet_balance_sync_manager", None)
        if verified and not meta.get("failed") and self._trade_settings_busy:
            manager = self._sheet_balance_sync()
            manager.begin_sheet(context)
        if verified and manager is not None:
            manager.sheet_read(context, failed=bool(meta.get("failed")))

    def _confirm_ruler_field(self, key: str, *, repaint: bool = True) -> None:
        """Accept an individual balance/P&L draft only on Enter.

        An invalid partial entry keeps the last valid graph. The existing
        update handler remains responsible for validation and sheet writes.
        """
        if key not in self._ruler_confirmed_parameters:
            return
        raw = self.parameter_inputs[key].text().strip()
        if raw:
            try:
                if key == "internal_balance" and raw.startswith("~"):
                    balance, _ = self._resolve_internal_balance_delta_input(raw)
                    valid = balance.is_finite() and balance >= 0
                elif key == "daily_pnl":
                    valid = self._resolve_daily_pnl_input(raw).is_finite()
                else:
                    balance = decimal_value(raw)
                    valid = balance is not None and balance >= 0
            except (InvalidOperation, ValueError, AutomationError):
                valid = False
            if not valid:
                return
        self._ruler_confirmed_parameters[key] = raw
        if repaint:
            self._refresh_ruler()

    def _confirm_ruler_inputs(self) -> None:
        """The normal 更新 button also commits both cash-field drafts."""
        for key in ("internal_balance", "daily_pnl"):
            self._confirm_ruler_field(key, repaint=False)
        self._refresh_ruler()

    def _refresh_ruler(self) -> None:
        """Read ONLY Enter-confirmed overrides; never trigger sheet IO."""
        if not hasattr(self, "account_ruler"):
            return
        self._refresh_balance_warning()
        item = self.instruction
        display = self._display_trade_values if self._balance_warning_active() else None
        if item is None and display is None:
            self.account_ruler.set_state(None, "等待試算表交易資料")
            self.ruler_win_label.setText("再止盈幾單結束　—")
            self.ruler_loss_label.setText("再止損幾單結束　—")
            return
        try:
            balance, pnl = self._cash_reference_values()
            new_balance = self._ruler_confirmed_parameters["internal_balance"]
            new_pnl = self._ruler_confirmed_parameters["daily_pnl"]
            if new_balance.startswith("~"):
                balance, pnl = self._resolve_internal_balance_delta_input(new_balance)
            elif new_balance:
                balance = decimal_value(new_balance)
            if new_pnl:
                pnl = self._resolve_daily_pnl_input(new_pnl)
            if self.ruler_sheet_values is None:
                state, reason = None, self.ruler_sheet_status or "等待試算表兩個分頁的數值"
            else:
                state, reason = calculate_ruler_from_sheet(
                    self.ruler_sheet_values,
                    balance=balance,
                    daily_pnl=pnl,
                )
        except (ValueError, InvalidOperation, AutomationError):
            state, reason = None, "交易參數正在編輯，請輸入有效數字"
        self.account_ruler.counter_side = self._close_counter_side()
        self.account_ruler.set_state(state, reason)
        if state is None:
            self.ruler_win_label.setText("再止盈幾單結束　—")
            self.ruler_loss_label.setText("再止損幾單結束　—")
        else:
            self.ruler_win_label.setText(
                self.account_ruler._segment_text(state.win_hint, win=True, side=self.account_ruler.counter_side)
            )
            self.ruler_loss_label.setText(
                self.account_ruler._segment_text(state.loss_hint, win=False, side=self.account_ruler.counter_side)
            )
            self.ruler_win_label.setToolTip(
                f"以一般一單 TP 約 +{money(state.tp_cash)} 計算；"
                + ("場外反向視為止損；" if self.account_ruler.counter_side == "external" else "")
                + f"實際累加碰到有效獲利目標需 {state.win_crossing} 單。"
                "近似值只供判斷，未計手續費／滑點。"
            )
            self.ruler_loss_label.setToolTip(
                f"以一般一單 SL 約 -{money(state.sl_cash)} 計算（試算表一般一單，不是快到上限時縮小的這一單）；"
                + ("場外反向視為止盈；" if self.account_ruler.counter_side == "external" else "")
                + f"實際累加觸及有效虧損線需 {state.loss_crossing} 單。"
                "近似值不是可安全交易次數，未計手續費／滑點。"
            )

    def _edit_ruler_settings(self) -> None:
        """Show read-only source references; no extra manual configuration."""
        detail = (
            "帳號進度自動讀取目前方案連結的 Google 試算表：\n\n"
            "運算區：B2 初始餘額、F7 最大虧損餘額線、F6 每日最大虧損額、"
            "B9 帳號目標餘額、C20 今日獲利目標額。\n"
            "主要計算區：E2 場內單筆止損金額、F2 場內單筆止盈金額。\n"
            "場內餘額、今日盈虧仍採原本已讀取的試算表欄位。\n\n"
            "F7 與 B9 都是絕對餘額；F6 與 C20 是當日起始餘額的"
            "損失／獲利金額。按「重新讀取」可更新數值。"
        )
        QMessageBox.information(self, "帳號進度・資料來源", detail)

    def _show_sheet_note(self, value: str) -> None:
        self.sheet_note_indicator.set_note(value)

    def _format_expected_sl_placeholder(
        self, item: TradeInstruction
    ) -> str | None:
        points = item.expected_sl_points
        percent = item.expected_sl_percent
        if points is None and percent is None:
            return None
        return str(points if points is not None else percent)

    def _expected_sl_warning_values(self) -> tuple[Decimal, Decimal] | None:
        values = self._current_expected_sl_warning_values()
        context = self._trade_settings_context()
        pending = getattr(self, "_expected_sl_warning_latch", None)
        if values is not None:
            if pending is None or pending[0] != context:
                self._parameter_write_last_signature = None
            self._expected_sl_warning_latch = (context, values)
            return values
        return pending[1] if pending is not None and pending[0] == context else None

    def _current_expected_sl_warning_values(self, item: TradeInstruction | None = None) -> tuple[Decimal, Decimal] | None:
        """Return original and adjusted SL distances when the latter is
        tighter (手數可能增加), or farther than the suggestion range (原始 SL
        再 −2.5 點; often the sheet changed and 預期止損 did not)."""
        item = item if item is not None else self.instruction
        if item is None or item.original_sl_points is None:
            return None
        original, adjusted = item.original_sl_points, item.expected_sl_points
        if adjusted is None or abs(original) == 0:
            return None
        if abs(adjusted) < abs(original) or TradingHelperApp._expected_sl_too_far(
                original, adjusted, getattr(item, "point_multiplier", None)):
            return original, adjusted
        return None

    @staticmethod
    def _expected_sl_too_far(original, adjusted, scale=None) -> bool:
        """預期止損比原始 SL 遠超過 2.5 點 (an index: × 點數倍數), the same
        range the 「!」 suggests a new value from."""
        try:
            original, adjusted = Decimal(str(original)), Decimal(str(adjusted))
            return abs(adjusted) - abs(original) > rule_numbers(scale)[2]
        except (InvalidOperation, ValueError):
            return False

    @staticmethod
    def _expected_sl_title(original, adjusted) -> str:
        try:
            far = abs(Decimal(str(adjusted))) > abs(Decimal(str(original)))
        except (InvalidOperation, ValueError):
            far = False
        return "確認預期止損" if far else "確認止損與保證金"

    def _refresh_expected_sl_warning(self, *_args: object) -> None:
        values = self._expected_sl_warning_values()
        self.expected_sl_warning_badge.setVisible(values is not None)
        if values is not None:
            self.expected_sl_warning_badge.setToolTip(
                "預期止損比原始 SL 遠超過範圍，可能是試算表改過；按一下可重新隨機。"
                if TradingHelperApp._expected_sl_title(*values) == "確認預期止損" else
                "預期止損距離比原始 SL 短，手數可能增加；請留意保證金限額。")
            self._position_parameter_warnings()

    def _position_parameter_warnings(self) -> None:
        for container, badge in (
            (self.expected_sl_warning_container, self.expected_sl_warning_badge),
            (self.balance_warning_container, self.balance_warning_badge),
            (getattr(self, "pnl_warning_container", None), getattr(self, "pnl_warning_badge", None)),
        ):
            if container is not None:
                # Corner of the text box itself (the balance field also
                # holds a read button to its right).
                entry = container.findChild(QLineEdit)
                right = entry.geometry().right() + 1 if entry is not None else container.width()
                badge.move(max(0, right - 14), 1)
                badge.raise_()
        intro = getattr(self, "balance_intro_badge", None)
        if intro is not None:
            intro.move(max(0, self.balance_warning_container.width() - 14), 1)
            intro.setVisible(not self._shared_setting("balance_intro_seen", False)
                             and not self.balance_warning_badge.isVisible())
            intro.raise_()

    def _offer_balance_intro(self) -> None:
        self._refresh_balance_read_state()
        if (QApplication.platformName() != "offscreen" and self.isActiveWindow()
                and QApplication.activeModalWidget() is None
                and not self._shared_setting("balance_intro_seen", False)):
            self._show_balance_intro()

    def _refresh_balance_read_state(self):
        if getattr(self, "_balance_button_state", "idle") == "idle":
            self._set_balance_button_state("idle")
        self._position_parameter_warnings()

    def _show_balance_intro(self, origin: str = "main") -> None:
        from .balance_help import TITLE, INTRO
        host = self._toast_host(origin)
        old = getattr(self, "_balance_intro_popup", None)
        if old is not None:
            old.hide()
            old.deleteLater()
        popup = QFrame(host)
        popup.setObjectName("balanceIntroPopup")
        popup.setStyleSheet("QFrame#balanceIntroPopup {background:#15131b;"
                           "border:1px solid #443b52;border-radius:8px;}"
                           "QLabel {background:transparent;border:0;color:#ece8f4;}")
        layout = QVBoxLayout(popup)
        layout.setContentsMargins(14, 12, 14, 12)
        label = QLabel(f'<b>{TITLE}</b><br><br><a href="balance_pnl" '
                       f'style="color:#ece8f4;text-decoration:none">{INTRO}<br><br>'
                       '<span style="color:#af9aff">點此閱讀 HELP 完整說明 →</span></a>')
        label.setWordWrap(True)
        label.setFixedWidth(min(285, max(180, host.width() - 40)))
        label.linkActivated.connect(lambda _: (popup.hide(), self.open_help("balance_pnl")))
        layout.addWidget(label)
        popup.adjustSize()
        badge = getattr(host, "balance_intro_badge", self.balance_intro_badge)
        point = badge.mapTo(host, QPoint(0, badge.height() + 8))
        popup.move(max(0, min(point.x(), host.width() - popup.width() - 8)),
                   max(0, min(point.y(), host.height() - popup.height() - 8)))
        popup.show()
        popup.raise_()
        self._balance_intro_popup = popup

    def _mark_balance_intro_read(self) -> None:
        self._set_shared_setting("balance_intro_seen", True)
        self._position_parameter_warnings()
        panel = getattr(self, "side_panel", None)
        if panel is not None:
            panel.sync_from_main()

    def _balance_warning_active(self) -> bool:
        context = getattr(self, "_balance_warning_context", None)
        return (context is not None and context == self._trade_settings_context()
                or bool(TradingHelperApp._balance_range_warning_detail(self)))

    def _balance_range_warning_detail(self) -> str:
        sheet_warning = getattr(self, "_sheet_validation_warning", None)
        if sheet_warning is not None and sheet_warning[0] == self._trade_settings_context():
            return sheet_warning[1]
        current = TradingHelperApp._balance_range_warning(self)
        pending = getattr(self, "_balance_range_warning_latch", None)
        return current or (pending[1] if pending is not None
                          and pending[0] == self._trade_settings_context() else "")

    def _balance_range_warning(self) -> str:
        """Check confirmed sheet values; incomplete input drafts never add a warning."""
        source = getattr(self, "ruler_sheet_values", None) or {}
        limits = source.get("運算區", {})
        floor, goal = decimal_value(limits.get("F7")), decimal_value(limits.get("B9"))
        if floor is None or goal is None or floor < 0 or goal <= floor:
            return ""
        item = getattr(self, "instruction", None)
        preview = getattr(self, "_display_trade_values", None) or {}
        balance = item.internal_balance if item is not None else decimal_value(preview.get("internal_balance"))
        if balance is None or not balance.is_finite():
            return ""
        if floor <= balance <= goal:
            return ""
        other_size = account_size_note(limits.get("B2"), balance)
        if other_size:
            return other_size
        if balance > goal:
            return f"場內餘額高於帳號獲利目標 {money(goal)}。"
        return f"場內餘額低於最大虧損線 {money(floor)}。"

    @staticmethod
    def _balance_fix_text(detail: str) -> str:
        """The reason and what to do about it: the balance is to be changed,
        except when it is right and the sheet is set to another size."""
        if is_size_note(detail):
            return detail.rstrip("。") + "。"
        return detail + "請確認並修改場內餘額，更新成功後再操作。"

    def _refresh_balance_warning(self, *_args: object) -> None:
        reason = self._balance_range_warning()
        if reason:
            context = self._trade_settings_context()
            pending = self._balance_range_warning_latch
            if pending is None or pending[0] != context:
                self._parameter_write_last_signature = None
            self._balance_range_warning_latch = (context, reason)
        active = self._balance_warning_active()
        detail = self._balance_range_warning_detail()
        # A sheet note about 每日獲利/虧損 puts the "!" on that field instead.
        on_pnl = active and self._pnl_warning(detail)
        self.balance_warning_badge.setVisible(active and not on_pnl)
        self.balance_warning_badge.setToolTip(TradingHelperApp._balance_fix_text(detail))
        pnl_badge = getattr(self, "pnl_warning_badge", None)
        if pnl_badge is not None:
            pnl_badge.setVisible(bool(on_pnl))
            pnl_badge.setToolTip("每日獲利/虧損數值可能有誤，請確認平台實際數值後修改並更新。")
        if active:
            self._position_parameter_warnings()

    @staticmethod
    def _pnl_warning(detail: str) -> bool:
        # 「已達到獲利目標」 means today's profit already reached the day's
        # target (the 每日獲利/虧損 cell), so the "!" belongs on that field.
        text = str(detail or "")
        return "每日獲利/虧損" in text or bool(TradingHelperApp._daily_end_kind(text))

    @classmethod
    def _trade_value_message(cls, reason: str) -> tuple[str, str]:
        """(title, text) shared by the automatic pop-up and the "!" click."""
        reason = str(reason or "").strip().rstrip("。")
        kind = cls._daily_end_kind(reason)
        if kind:
            return cls._daily_end_copy("", kind)
        if is_size_note(reason):
            return "請確認試算表的場內倉位", reason + "。"
        if cls._pnl_warning(reason):
            return ("請確認每日獲利/虧損",
                    reason + "。\n請確認平台實際數值後修改並更新，再操作。")
        if reason.startswith("更新結果尚未確認"):
            # nothing to adjust: the last 更新 did not get through
            return "請重新讀取試算表", "上次更新沒有確認成功。\n請按「重新讀取」，確認數值後再操作。"
        return "請調整交易數值", reason + "。\n數值已保留，請調整並更新後再操作。"

    def _show_balance_warning(self) -> None:
        sheet_warning = self._sheet_validation_warning
        if sheet_warning is not None and sheet_warning[0] == self._trade_settings_context():
            QMessageBox.warning(self, *self._trade_value_message(sheet_warning[1]))
            return
        detail = self._balance_range_warning_detail()
        QMessageBox.warning(self, "請確認試算表的場內倉位" if is_size_note(detail) else "請修改場內餘額",
                            TradingHelperApp._balance_fix_text(detail))

    def _clear_verified_input_warnings(self, item: TradeInstruction) -> None:
        """Only a successful sheet read, matching the current draft, releases a latch."""
        context = self._trade_settings_context()
        raw = without_commas(self.parameter_inputs["internal_balance"].text()).strip().removeprefix("~")
        limits = (self.ruler_sheet_values or {}).get("運算區", {})
        floor, goal = decimal_value(limits.get("F7")), decimal_value(limits.get("B9"))
        pending = self._balance_range_warning_latch
        if (pending is not None and pending[0] == context and item.internal_balance is not None
                and floor is not None and goal is not None and 0 <= floor < goal
                and floor <= item.internal_balance <= goal
                and (not raw or decimal_value(raw) == item.internal_balance)):
            self._balance_range_warning_latch = None
        pending = self._expected_sl_warning_latch
        if pending is None or pending[0] != context:
            return
        raw = without_commas(self.parameter_inputs["expected_sl_combined"].text()).strip()
        try:
            draft = self._parse_expected_sl_combined(raw)[0] if raw else item.expected_sl_points
        except (AutomationError, InvalidOperation, ValueError):
            return
        if draft == item.expected_sl_points and (
                item.original_sl_points is None or item.expected_sl_points is None
                or abs(item.expected_sl_points) >= abs(item.original_sl_points)):
            self._expected_sl_warning_latch = None

    def _show_sheet_validation(self, payload: tuple) -> None:
        context, reason = payload
        if context != self._trade_settings_context():
            return
        self._sheet_validation_warning = (context, reason) if reason else None
        if reason:
            if str(reason).startswith('更新結果尚未確認'):
                from .balance_audit import fail
                fail(self)
            self._fill_waiting_for_sheet = None
            self._fill_confirmed_text.clear()
            self._parameter_write_last_signature = None
        self._refresh_balance_warning()

    def _show_trade_values_preview(self, payload: tuple) -> None:
        context, values, *reason = payload
        if context != self._trade_settings_context() or not self._balance_warning_active():
            return
        if reason and reason[0]:
            self._show_sheet_validation((context, reason[0]))
        self._display_trade_values = dict(values)

        def number(field: str) -> str:
            value = decimal_value(values.get(field))
            return "" if value is None else str(value)

        for label, field in (
            ("internal_lot", "internal_lot"), ("internal_sl", "internal_sl_points"),
            ("internal_tp", "internal_tp_points"), ("external_lot", "external_lot"),
            ("external_sl", "external_sl_points"), ("external_tp", "external_tp_points"),
            ("original_sl_points", "original_sl_points"),
        ):
            self.data_labels[label].setText(number(field) or "—")
        self.data_labels["symbol"].setText(str(values.get("symbol", "")) or "—")
        direction = values.get("direction")
        if direction in ("BUY", "SELL"):
            for key in ("sheet_direction", "internal_direction"):
                self.data_labels[key].setText(direction_text(direction))
            self.data_labels["external_direction"].setText(direction_text("SELL" if direction == "BUY" else "BUY"))
            self.internal_direction_input.blockSignals(True)
            self.internal_direction_input.setCurrentIndex(0 if direction == "BUY" else 1)
            self.internal_direction_input.blockSignals(False)
        else:
            for key in ("sheet_direction", "internal_direction", "external_direction"):
                self.data_labels[key].setText("—")
        for field in ("internal_balance", "daily_pnl", "internal_entry_price"):
            self.parameter_inputs[field].setPlaceholderText(number(field))
        self.parameter_inputs["expected_sl_combined"].setPlaceholderText(
            number("expected_sl_points") or number("expected_sl_percent"))
        self._ruler_confirmed_parameters = {"internal_balance": "", "daily_pnl": ""}
        self._refresh_ruler()

    def _clear_balance_warning(self, context: tuple) -> None:
        if context == self._trade_settings_context():
            self._balance_warning_context = None
            self._refresh_balance_warning()

    def _set_balance_warning(self, context: tuple) -> None:
        if context != self._trade_settings_context():
            return
        self._balance_warning_context = context
        self._expected_sl_warning_latch = None
        self._display_trade_values = None
        self.instruction = None
        self._fill_waiting_for_sheet = None
        self.manual_entry_price = None
        self._primary_entry_price_pending = None
        self._fill_confirmed_text.clear()
        self._parameter_write_last_signature = None
        for key in ("internal_lot", "internal_sl", "internal_tp", "external_lot",
                    "external_sl", "external_tp", "original_sl_points"):
            self.data_labels[key].setText("—")
        self.expected_sl_warning_badge.hide()
        self.balance_warning_badge.show()
        self.pnl_warning_badge.hide()
        self._position_parameter_warnings()
        self.ruler_sheet_values = None
        self.ruler_sheet_status = "請確認並修改場內餘額。"
        self._refresh_ruler()

    @staticmethod
    def _expected_sl_message(original, adjusted, proposed, scale=None) -> str:
        """Same short text for the 「!」 and for 填入兩邊."""
        if TradingHelperApp._expected_sl_title(original, adjusted) == "確認預期止損":
            gap = abs(abs(Decimal(str(adjusted))) - abs(Decimal(str(original))))
            text = (f"原始 SL：{original}；預期 SL：{adjusted}。\n"
                    f"預期比原始遠了 {gap} 點，超過 {rule_numbers(scale)[2]} 點的範圍；"
                    "可能是試算表改過，預期止損還沒跟著改。")
            if proposed is not None:
                bounds = widened_sl_range(Decimal(str(original)), scale=scale)
                text += (f"\n\n建議重新隨機，改為 {proposed} 點"
                         + (f"（{bounds[1]}～{bounds[0]} 之間）" if bounds else "") + "。")
            return text
        text = (f"原始 SL：{original}；預期 SL：{adjusted}。\n"
                "手數可能增加。請先確認保證金比例相關規則。\n"
                "程式無法確認即時保證金限額；請在平台核對手數、可用保證金及考試商規則。")
        if proposed is not None:
            text += f"\n\n建議改為 {proposed} 點。"
        return text

    def _show_expected_sl_warning(self) -> None:
        values = self._expected_sl_warning_values()
        if values is None:
            self.expected_sl_warning_badge.hide()
            return
        original, adjusted = values
        scale = getattr(getattr(self, "instruction", None), "point_multiplier", None)
        proposed = (choose_widened_sl(original, scale=scale)
                    if widened_sl_range(original, scale=scale) else None)
        detail = self._expected_sl_message(original, adjusted, proposed, scale=scale)
        title = TradingHelperApp._expected_sl_title(original, adjusted)
        if proposed is None:
            QMessageBox.warning(self, title, detail)
            return
        answer = QMessageBox.question(
            self, title, detail,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            yes_text=f"改為 {proposed} 並更新", no_text="維持原值",
        )
        if answer != QMessageBox.Yes:
            return
        entry = self.parameter_inputs["expected_sl_combined"]
        self._fill_confirmed_text.pop("expected_sl_combined", None)
        entry.setText(format(proposed, "f"))
        self.log(f"預期止損提醒：改為 {proposed} 點並更新（原始 {original}）。")
        button = getattr(self, "parameter_update_button", None)
        if button is not None and button.isEnabled():
            button.click()
        else:
            self.log("目前不能更新；已填入建議值，請稍後按「更新」。")

    def _confirm_fill_text_inputs(self) -> None:
        """An Enter confirms all visible parameter fields for fill previews.

        The existing Enter handler independently writes inputs to Sheets.
        """
        if self.instruction is None:
            return
        try:
            self._instruction_with_parameter_overrides(self.instruction)
        except (AutomationError, InvalidOperation, ValidationError, ValueError):
            return
        for key, entry in self.parameter_inputs.items():
            self._fill_confirmed_text[key] = entry.text().strip()

    def _unconfirmed_fill_fields(self) -> list[str]:
        return [
            key for key, entry in self.parameter_inputs.items()
            if entry.text().strip()
            and self._fill_confirmed_text.get(key, "") != entry.text().strip()
        ]

    def _no_platform_reason(self, roles, action: str) -> str:
        """Why this computer cannot do it on these sides, in the side's own
        words: set to 其他裝置 or 無 on purpose is not 「not chosen yet」."""
        lines = []
        for role in roles:
            label = "場內" if role == "internal" else "場外"
            chosen = (self.internal_platform if role == "internal" else self.external_platform).currentText()
            lines.append(
                f"{label}選的是「其他裝置」，這台電腦不會{action}{label}；請在那台裝置上操作。" if chosen == SIDE_OTHER
                else f"{label}選的是「無」，沒有{label}可以{action}。" if chosen == SIDE_NONE
                else f"請先選擇{label}的交易平台。")
        return "\n".join(lines)

    def _unbound_window_reason(self, roles, platforms=None) -> str:
        """A side whose platform was never bound: nothing to look for at all
        (a new 方案; found only after the press, as 「Window title pattern is
        empty.」, 2026-12-25), or still only the name every cTrader carries -
        the first 方案 of a new installation then worked on whichever cTrader
        was open, with no account to compare (2026-12-26). The same rule as
        the red dot on 「綁定…視窗」."""
        lines = []
        for role in roles:
            platform = (platforms or {}).get(role) or (
                self.internal_platform if role == "internal" else self.external_platform).currentText()
            if platform not in PLATFORMS:
                continue
            saved = self.store.data.get("platforms", {}).get(platform)
            titles = saved.get("window_title") if isinstance(saved, dict) else None
            # (a file edited by hand may hold no table here)
            title = titles.get(role, "") if isinstance(titles, dict) else ""
            if (not str(title or "").strip()
                    or not TradingHelperApp._window_role_is_bound(self, platform, role)):
                label = "場內" if role == "internal" else "場外"
                lines.append(f"{label} {platform} 還沒綁定視窗。"
                             f"請到「編輯」按「綁定{label}視窗」，再點一下要用的 {platform}。")
        return "\n".join(lines)

    def _calibration_missing_before_fill(self, roles, platforms, item) -> list[str]:
        """Everything this press needs that is not calibrated: for filling and,
        with 自動進場 on, for entering - said before a form is touched. (The
        entering part was only found after both forms were filled and shown
        as 「進場結果待確認」 with the program's own key names, 2026-12-25.)"""
        missing = self._fill_calibration_missing(roles, platforms, item)
        both = tuple(roles) == ("internal", "external")
        if not self.auto_entry_on_fill_both.isChecked() or not (
                both or platforms.get("single_mode") in ("other", "none")):
            return missing
        from .demo_broker_port import auto_entry_points_needed, calibration_point_usable
        sync_control = getattr(self, "auto_sync_sl_tp_after_entry", None)
        sync = both and (sync_control is None or sync_control.isChecked())
        for role in roles:
            platform = platforms[role]
            config = self.store.data["platforms"].get(platform)
            if not config or platform not in REQUIRED_POINTS:
                continue                         # already said: 未設定平台
            role_label = "場內" if role == "internal" else "場外"
            direction = item.internal_direction if role == "internal" else item.external_direction
            # The same rule as the check before Send: 場內 on MT5 is modified
            # after entry; 場外 is when 同步 is on. One side alone: neither.
            needs_modify = both and (("MT5" in platform.upper()) if role == "internal" else sync)
            labels = dict(CALIBRATION_TARGETS.get(platform, []))
            points = config.get("points", {})
            for key in auto_entry_points_needed(platform, direction, needs_modify):
                said = f"{role_label} {platform}：{labels.get(key, key)}"
                if said not in missing and not calibration_point_usable(points.get(key)):
                    missing.append(said + "（自動進場要用）")
        return missing

    def _fill_calibration_missing(
        self, roles: tuple[str, ...],
        platforms: dict[str, str],
        item: TradeInstruction,
    ) -> list[str]:
        """Missing targets for the EXISTING fill phase, never submit."""
        missing = []
        for role in roles:
            platform = platforms[role]
            role_label = "場內" if role == "internal" else "場外"
            config = self.store.data["platforms"].get(platform)
            if not config or platform not in REQUIRED_POINTS:
                missing.append(f"{role_label} {platform}：未設定平台")
                continue
            points = config.get("points", {})
            required = list(REQUIRED_POINTS[platform])
            if platform in ("cTrader", "GooeyTrade"):
                # UIA post-fill verification checks BOTH directions to
                # establish a unique selection, even before order entry.
                required.extend(("buy_button", "sell_button"))
            if platform in ("MT5", "BYBIT MT5", "原版MT5"):
                required.append("new_order_button")
                quote_keys = ("bid_price_left", "ask_price_right")
                has_quote_pair = all(
                    isinstance(points.get(key), dict) and points[key]
                    for key in quote_keys
                )
                has_partial_quote_pair = any(
                    isinstance(points.get(key), dict) and points[key]
                    for key in quote_keys
                )
                test_symbol = effective_test_symbol(item.symbol).strip().upper()
                test_price_pair = test_symbol in {"BTCUSD", "ETHUSD"}
                if test_price_pair or has_partial_quote_pair or item.estimated_price is None:
                    required.extend(quote_keys)
                # The MT5 order dialog can also be opened manually, so its
                # launcher is not required by the CURRENT fill routine.
            labels = dict(CALIBRATION_TARGETS.get(platform, []))
            for key in dict.fromkeys(required):
                if not isinstance(points.get(key), dict) or not points[key]:
                    missing.append(f"{role_label} {platform}：{labels.get(key, key)}")
        return missing





    def _fill_after_sl(self, side: bool, roles: tuple[str, ...], **kw) -> None:
        """填入 going on by itself once the next SL is prepared: one pressed
        in 側邊快捷 is still a side-panel fill (the main window stays away)."""
        if not side:
            self._launch_fill(roles, **kw)
            return
        self._side_fill_active = True
        try:
            self._launch_fill(roles, **kw)
        finally:
            if not self._active_tasks and not self._fill_waiting_for_sheet:
                self._side_fill_active = False

    def _launch_fill(self, roles: tuple[str, ...], *, sl_retried: bool = False) -> None:
        """Perform UI preflight before starting any broker-window clicks."""
        if not self._entry_sl_ready():
            side = getattr(self, "_side_fill_active", False) is True
            if not sl_retried and self._prepare_sl_then(
                    lambda: self._fill_after_sl(side, roles, sl_retried=True),
                    lambda: self._fill_after_sl(side, roles)):
                self._flash_with_phone("正在準備下一筆 SL，好了會自動繼續填入。", 4000, floating=True)
                return
            QMessageBox.information(self, "下一筆 SL 尚未準備完成", self._next_sl_block_text())
            return
        if (getattr(self, "_balance_read_running", False)
                or getattr(self, "_balance_reentry_pending", None)
                or getattr(self, "_close_balance_retry_pending", False)
                or self._close_background_pending()):
            QMessageBox.information(self, "正在讀取餘額", "請等餘額讀取與盈虧計算完成後再填入。")
            return
        if self._balance_warning_active():
            self._show_balance_warning()
            return
        if getattr(getattr(self, "_sheet_balance_sync_manager", None), "busy", False):
            QMessageBox.information(self, "正在同步資料", "請等試算表、餘額與每日盈虧同步完成後再填入。")
            return
        if self._fill_task_lock.locked():
            self.log("填寫操作仍在執行，已拒絕重複點擊。")
            return
        if self._parameter_write_active or self._fill_waiting_for_sheet:
            QMessageBox.information(
                self, "正在更新數值",
                "試算表更新完成後，再按一次「填入」。"
            )
            return
        if self.instruction is None:
            QMessageBox.warning(self, "填入前檢查", "請先讀取 Google 試算表（按「重新讀取」）。")
            return
        if self._random_tpsl_unconfirmed():
            self._ask_random_tpsl_range()
            return
        self._refresh_random_tpsl()        # a close since the draw: this trade's own draw
        platforms = {
            "internal": self.internal_platform.currentText(),
            "external": self.external_platform.currentText(),
        }
        # 「填入兩邊」 - from the main window, the side panel or the phone, and
        # also when one side is 其他裝置／無 - asks the same questions below.
        fill_both_press = roles == ("internal", "external")
        if roles == ("internal", "external"):
            # 其他裝置 / 無 on one side: this computer works only the real side.
            real = [role for role in roles if platforms[role] in PLATFORMS]
            if not real:
                QMessageBox.warning(self, "請選擇平台", "至少要有一邊是 cTrader 或 MT5。")
                return
            if len(real) == 1:
                other = "external" if real[0] == "internal" else "internal"
                if platforms[other] not in (SIDE_OTHER, SIDE_NONE):
                    QMessageBox.warning(self, "請選擇平台", "請先選擇場內及場外交易平台。")
                    return
                roles = (real[0],)
                platforms["single_mode"] = "other" if platforms[other] == SIDE_OTHER else "none"
        if len(roles) == 1 and platforms[roles[0]] not in PLATFORMS:
            # 「填入場外」 with 場外 on 其他裝置／無: it said 「還沒校準：場外 無：
            # 未設定平台…請到欄位校準」 (2026-12-25).
            QMessageBox.warning(self, "請選擇平台", self._no_platform_reason(roles, "填入"))
            return
        unbound = self._unbound_window_reason(roles, platforms)
        if unbound:
            QMessageBox.warning(self, "請先綁定視窗", unbound)
            return
        if len(roles) == 2:
            same = self._same_account_both_sides()
            if same:
                # Both orders would go to one account (2026-12-25).
                QMessageBox.warning(
                    self, "填入前檢查",
                    f"場內和場外綁到同一個帳號（{same}），不能填入兩邊。\n"
                    "請到「編輯」把其中一邊重新綁定到另一個帳號。"
                )
                return
            if self._ctrader_sides_not_told_apart():
                QMessageBox.warning(
                    self, "填入前檢查",
                    "場內和場外都是 cTrader，但有一邊還沒讀到帳號，分不出哪個視窗是哪一邊，不能填入兩邊。\n"
                    "請到「編輯」按「校準 cTrader」設定「帳號數字位置」，再把場內、場外各重新綁定一次。"
                )
                return
        dirty = self._unconfirmed_fill_fields()
        if dirty:
            labels = {
                "daily_pnl": "每日獲利／虧損", "internal_balance": "場內餘額",
                "expected_sl_combined": "預期止損點／%數",
                "internal_entry_price": "場內進場點位",
            }
            names = "、".join(labels.get(key, key) for key in dirty)
            answer = QMessageBox.question(
                self, "數值尚未寫回",
                f"要先把「{names}」寫回試算表並核對，再繼續嗎？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                yes_text="寫回並繼續", no_text="取消",
            )
            if answer != QMessageBox.Yes:
                return

        try:
            candidate = (
                self._instruction_with_parameter_overrides(self.instruction)
                if dirty else self._require_instruction()
            )
        except (AutomationError, InvalidOperation, ValidationError, ValueError) as exc:
            QMessageBox.warning(self, "填入前檢查", str(exc))
            return

        random_adjustment = False
        candidate, random_adjustment = self._maybe_adjust_repeated_expected_sl(
            candidate, roles=roles, dirty=dirty,
        )
        if candidate is None:
            self.log("已取消，沒有填入。")
            return
        if random_adjustment:
            entry = self.parameter_inputs["expected_sl_combined"]
            self._fill_confirmed_text.pop("expected_sl_combined", None)
            entry.setText(format(candidate.expected_sl_points, "f"))
            dirty = list(dict.fromkeys((*dirty, "expected_sl_combined")))
            try:
                candidate = self._instruction_with_parameter_overrides(
                    self.instruction
                )
            except (AutomationError, InvalidOperation, ValidationError, ValueError) as exc:
                QMessageBox.warning(self, "止損點數錯誤", str(exc))
                return

        if fill_both_press:
            warning_values = self._current_expected_sl_warning_values(candidate) or self._expected_sl_warning_values()
            if warning_values is not None:
                original, adjusted = warning_values
                action = (
                    "進場" if self.auto_entry_on_fill_both.isChecked()
                    else "填入"
                )
                # Same choice as the 「!」: take the suggested SL (written back
                # to the sheet before filling) or keep the original.
                scale = getattr(candidate if candidate is not None
                                else getattr(self, "instruction", None), "point_multiplier", None)
                proposed = (choose_widened_sl(original, scale=scale)
                            if widened_sl_range(original, scale=scale) else None)
                box = QMessageBox(self)
                box.setWindowTitle(self._expected_sl_title(original, adjusted))
                box.setIcon(QMessageBox.Question)
                box.setText(self._expected_sl_message(original, adjusted, proposed, scale=scale))
                replace = (box.addButton(f"改為 {proposed} 並{action}", QMessageBox.AcceptRole)
                           if proposed is not None else None)
                keep = box.addButton(("維持原值並" if proposed is not None else "繼續") + action,
                                     QMessageBox.ActionRole)
                cancel = box.addButton("取消", QMessageBox.RejectRole)
                box.setDefaultButton(replace or cancel)
                box.exec()
                clicked = box.clickedButton()
                if clicked is None or clicked is cancel:
                    return
                if clicked is replace:
                    entry = self.parameter_inputs["expected_sl_combined"]
                    self._fill_confirmed_text.pop("expected_sl_combined", None)
                    entry.setText(format(proposed, "f"))
                    self.log(f"預期止損：改為 {proposed} 點，寫回試算表後{action}（原始 {original}）。")
                    dirty = list(dict.fromkeys((*dirty, "expected_sl_combined")))
                    try:
                        candidate = self._instruction_with_parameter_overrides(self.instruction)
                    except (AutomationError, InvalidOperation, ValidationError, ValueError) as exc:
                        QMessageBox.warning(self, "止損點數錯誤", str(exc))
                        return

        if dirty:
            # Check calibration before writing the approved value to Sheets.
            missing = self._calibration_missing_before_fill(roles, platforms, candidate)
            if missing:
                QMessageBox.warning(
                    self, "請先校準必要按鈕",
                    "還沒校準：\n" + "\n".join(missing)
                    + "\n請到「編輯 → 欄位校準」完成後再試。"
                )
                return
            self._fill_waiting_for_sheet = {
                "roles": roles, "platforms": platforms,
                "expected": candidate, "fields": tuple(dirty),
                "sheet_ready": False,
            }
            self._confirm_fill_text_inputs()
            self.update_all_trade_parameters()
            # When the writer reports "nothing changed", use the
            # already-loaded authoritative model for the comparison; never
            # leave the deferred fill stuck waiting for a non-existent write.
            if not self._parameter_write_active:
                if self._fill_waiting_for_sheet is not None:
                    self._fill_waiting_for_sheet["sheet_ready"] = True
                QTimer.singleShot(0, self, self._resume_fill_after_sheet_update)
            return
        missing = self._calibration_missing_before_fill(roles, platforms, candidate)
        if missing:
            QMessageBox.warning(
                self, "請先校準必要按鈕",
                "還沒校準：\n" + "\n".join(missing)
                + "\n請到「編輯 → 欄位校準」完成後再試。"
            )
            return
        self._start_fill_worker(roles, platforms)

    def _resume_fill_after_sheet_update(self) -> None:
        if self.emergency.event.is_set():
            waiting, self._fill_waiting_for_sheet = self._fill_waiting_for_sheet, None
            if waiting and "balance_reentry" in waiting:
                self._say_reentry_stopped()     # (it ended without a word)
            return
        pending = self._fill_waiting_for_sheet
        if not pending or self._parameter_write_active:
            return
        # Signal order is not guaranteed relative to worker completion.
        # Never execute without an actual read-back of the new Sheet state.
        if not pending["sheet_ready"]:
            return
        expected = pending["expected"]
        item = self.instruction
        fields = pending["fields"]
        if item is None or any(
            getattr(item, field if field != "expected_sl_combined"
                    else "expected_sl_points")
            != getattr(expected, field if field != "expected_sl_combined"
                       else "expected_sl_points")
            for field in fields
        ):
            self._fill_waiting_for_sheet = None
            QMessageBox.warning(
                self, "已取消自動填寫",
                "寫回試算表後，讀回值與輸入值不一致。"
                "請確認公式更新後，再按一次「填入」。"
            )
            return
        self._fill_waiting_for_sheet = None
        if "balance_reentry" in pending:
            self._resume_balance_reentry(pending["balance_reentry"])
        else:
            self._start_fill_worker(pending["roles"], pending["platforms"])

    def _resume_margin_wait(self, token, context, roles, platforms, started) -> None:
        if self.__dict__.get("_margin_wait_token") is not token:
            return
        if self.emergency.event.is_set() or context != self._trade_settings_context():
            self._margin_wait_token = None
            self.__dict__.pop("_random_lines_wait", None)
            self.log("已取消這次填入：等待期間方案或設定變了。")
            return
        if started is None:
            self._margin_wait_token = None      # a fresh start, not a price wait
        self._start_fill_worker(roles, platforms, _wait_started=started)

    def _margin_check_for_fill(self, roles: tuple[str, ...], *, price=None, price_source=""):
        """保證金用量（只看場內）。None = 這次不檢查。
        price: 已讀到的價格（cTrader 當日最高價）；None ＝ 用 MT5 即時價。"""
        from .test_mode import active_test_symbol_override
        from .random_targets import contract_size
        from .products import index_product
        from .margin_check import _number
        item = self.instruction
        if "internal" not in roles or item is None or active_test_symbol_override():
            return None
        symbol = str(item.symbol)
        index = index_product(symbol)
        if contract_size(symbol) is None and index is None:
            return None        # 黃金、指數以外的商品不檢查（跟改之前一樣）
        label = index.code if index is not None else "黃金"
        ruler = getattr(self, "ruler_sheet_values", None) or {}
        calc = ruler.get("運算區", {})
        # 運算區 B31 與 主要計算區 E8／C6 是同一次讀到的；LAB 要填的手數跟它不同
        # ＝試算表剛變過（槓桿級距可能也變了）→ 先擋下，重新讀取後再按。
        main = ruler.get("主要計算區", {})
        sheet_lot, lot = _number(main.get("E8")), item.internal.lot
        # Lots made for the platform's own contract: compare the sheet's own.
        lot_from_sheet = getattr(item, "internal_sheet_lot", None) or lot
        if (str(calc.get("A31", "")).strip().startswith("目前槓桿") and sheet_lot is not None
                and Decimal(str(lot_from_sheet)) != sheet_lot):
            from .margin_check import MarginCheck
            return MarginCheck("changed", reason=format(sheet_lot.normalize(), "f"),
                               label=label, lot=Decimal(str(lot_from_sheet)))
        balance = _number(main.get("C6"))
        if balance is None:
            balance = item.internal_balance
        # 每點每手金額：試算表 運算區 B43；舊表沒有就用內建（黃金 100、指數 1）。
        per_point = _number(calc.get("B43"))
        if per_point is None or per_point <= 0:
            per_point = contract_size(symbol)
        if index is not None and index.currency != "USD":
            # GER40／JPN225：只用核對過的換匯值；沒有＝這筆填單本來就會被擋。
            from .products import usd_per_point
            per_point = usd_per_point(item, "internal")
            if per_point is None:
                return None
        platform_usd = getattr(item, "internal_platform_usd", None)
        if platform_usd:
            # 平台每點金額跟試算表不同（手數已換算）：用平台自己的。
            per_point = platform_usd
        # 按下去的當下讀 MT5 即時價（只讀）；不用表上的 D6。
        if price is None:
            check = check_margin(calc, label=label, per_point=per_point, lot=lot,
                                 price=self._margin_live_quote().price(symbol), balance=balance)
        else:
            check = check_margin(calc, label=label, per_point=per_point, lot=lot,
                                 price=price, balance=balance, price_source=price_source)
        # noprice / changed are logged once the short wait is over.
        if check.state == "skip":
            self.log(f"保證金檢查略過：{check.reason}。")
        elif check.state in ("ok", "near"):
            source = (f"用 {check.price_source} {check.price}；"
                      if check.price_source == DAY_HIGH_PRICE else "")
            self.log(f"保證金用量 {percent_text(check.usage)}（{source}提醒線 {percent_text(check.line)}、"
                     f"上限 {percent_text(check.limit)}）。")
        return check

    def _show_margin_notice(self, title: str, text: str, info: str):
        """Stays until 知道了 (computer and phone); never a 快訊."""
        self._push_trade_message(title, f"{text}\n{info}")
        box = QMessageBox(None)
        box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(title)
        box.setProperty("phoneDialog", True)
        box.setText(text)
        box.setInformativeText(info)
        box.addButton("知道了", QMessageBox.AcceptRole).setProperty("phoneDismiss", True)
        notices = self.__dict__.setdefault("_after_close_notices", [])
        notices.append(box)
        box.finished.connect(lambda _r, b=box: notices.remove(b) if b in notices else None)
        box.setWindowModality(Qt.NonModal)
        box.show()
        return box

    def _margin_live_quote(self) -> LiveQuote:
        quote = self.__dict__.get("_margin_quote")
        if quote is None:
            factory = None if QApplication.platformName() == "offscreen" else mt5_quote_factory
            quote = self._margin_quote = LiveQuote(factory)
        return quote

    def _watch_margin_quote(self, item) -> None:
        """Keep the MT5 quote of this product warm, so the click needs no wait."""
        from .random_targets import contract_size
        from .products import index_product
        from .test_mode import active_test_symbol_override
        if (item is None or active_test_symbol_override()
                or (contract_size(str(item.symbol)) is None and index_product(str(item.symbol)) is None)):
            return
        try:
            self._margin_live_quote().watch(str(item.symbol))
        except Exception as exc:   # display aid only: never stops loading
            self.log(f"即時價格讀取沒有啟動：{str(exc)[:120]}")

    def _show_margin_reminder(self, check) -> None:
        message = after_entry_message(check)
        if message is not None:
            self._show_margin_notice(*message)

    def _with_margin_reminder(self, task, check):
        """After the fill / entry finished without an error, remind once
        (過提醒線, or this one was not checked because no live price)."""
        if after_entry_message(check) is None:
            return task

        def run():
            result = task()
            self.signals.margin_reminder.emit(check)
            return result
        return run

    MARGIN_WAIT_SECONDS = 2.0
    DAY_HIGH_WAIT_SECONDS = 8.0   # cTrader UIA read ≈ 3 s, plus finding the window

    def _margin_day_high_reader(self):
        """Read-only cTrader day High reader; None offscreen (tests inject one)."""
        if "_margin_day_high_read" in self.__dict__:
            return self._margin_day_high_read
        return None if QApplication.platformName() == "offscreen" else read_ctrader_day_high

    def _margin_day_high(self, key, platform: str):
        """場內 cTrader 當日最高價 for this click, read once in the background:
        {"pending": True} while reading, then {"price": Decimal | None,
        "note": str}. None when it cannot be used (not cTrader / offscreen)."""
        reader = self._margin_day_high_reader()
        if reader is None or platform not in ("cTrader", "GooeyTrade") or self.instruction is None:
            return None
        state = self.__dict__.get("_margin_day_high_state")
        if state is not None and state.get("key") == key:
            return state
        state = self._margin_day_high_state = {"key": key, "pending": True}
        symbol = str(self.instruction.symbol)
        self.log("MT5 讀不到即時價，改讀場內 cTrader 當日最高價（只讀，約 3 秒）。")

        def work():
            try:
                main = _bound_broker_main(self, platform, "internal", display_only=True)
                price, note = reader(main.handle, symbol)
            except Exception as exc:   # not open / unreadable: not checked
                price, note = None, str(exc)[:120]
            state.update(price=price, note=note, pending=False)
        threading.Thread(target=work, daemon=True, name="margin-day-high").start()
        return state

    RANDOM_LINES_WAIT_SECONDS = 8.0

    def _random_lines_ready(self, roles, platforms) -> bool:
        """隨機 TP/SL: never fill before 最大虧損 / 帳號獲利目標 of this sheet
        read are known - the last trade would be drawn just short of the line.
        Still being read: wait and go on by itself; not readable: ask."""
        state = self._random_limit_state()
        started = self.__dict__.pop("_random_lines_wait", None)
        if not state:
            return True
        now = time.monotonic()
        started = now if started is None else started
        if state == "reading" and now - started < self.RANDOM_LINES_WAIT_SECONDS:
            token = self._margin_wait_token = object()
            context = self._trade_settings_context()

            def again() -> None:
                if self.__dict__.get("_margin_wait_token") is token:
                    self._random_lines_wait = started
                self._resume_margin_wait(token, context, roles, platforms, None)

            QTimer.singleShot(150, self, again)
            return False
        self.log("最大虧損／帳號目標沒有讀到，這次沒有填入。")
        box = QMessageBox(self)
        box.setWindowTitle("隨機 TP/SL 點數")
        box.setIcon(QMessageBox.Warning)
        box.setText("最大虧損／帳號目標沒有讀到，這次先不填入。")
        box.setInformativeText("不知道是不是最後一單，隨機可能會差一點打不到線。重新讀取後再按一次填入；"
                               "一直讀不到就先關掉隨機 TP/SL。")
        again = box.addButton("重新讀取", QMessageBox.AcceptRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is again:
            self.read_sheet()
        return False

    def _start_fill_worker(self, roles: tuple[str, ...],
                           platforms: dict[str, str], *, _wait_started=None) -> None:
        if _wait_started is None:
            if self.__dict__.get("_margin_wait_token") is not None:
                return          # this click is already waiting for the price
        if _wait_started is None and not self._random_lines_ready(roles, platforms):
            return
        margin = self._margin_check_for_fill(roles)
        if margin is not None and margin.state in ("noprice", "changed"):
            # 準備好才開始：MT5 即時價剛連上（約 1 秒）、或 槓桿／手數 那次讀取
            # 還沒回來 → 最多等 2 秒，到齊就自動開始，不用再按一次。
            now = time.monotonic()
            started = now if _wait_started is None else _wait_started
            waiting = margin.state == "changed" or self._margin_live_quote().warming()
            limit = self.MARGIN_WAIT_SECONDS
            reading = (self.__dict__.get("_margin_day_high_state") or {}).get("key") == started
            if margin.state == "noprice" and (not waiting or reading):
                # MT5 讀不到：改用場內 cTrader 當日最高價（偏保守），超過上限照樣擋。
                high = self._margin_day_high(started, platforms.get("internal", ""))
                if high is not None and high.get("pending"):
                    waiting, limit = True, self.DAY_HIGH_WAIT_SECONDS
                elif high is not None and high.get("price") is not None:
                    waiting = False
                    margin = self._margin_check_for_fill(
                        roles, price=high["price"], price_source=DAY_HIGH_PRICE)
                elif high is not None:
                    waiting = False
                    self.log(f"cTrader 當日最高價也讀不到：{high.get('note') or '原因不明'}。")
            if waiting and now - started < limit:
                token = object()
                self._margin_wait_token = token
                context = self._trade_settings_context()
                if _wait_started is None:
                    self.log("等即時價格／試算表讀完，準備好就開始。")
                QTimer.singleShot(150, self, lambda: self._resume_margin_wait(
                    token, context, roles, platforms, started))
                return
        self._margin_wait_token = None
        if margin is not None and margin.state == "changed":
            self.log(f"保證金檢查：試算表手數 {margin.reason} 跟 LAB 要填的 "
                     f"{margin.lot} 不同，先擋下。")
        elif margin is not None and margin.state == "noprice":
            reason = self._margin_live_quote().error()
            self.log(f"保證金沒有檢查：讀不到 {margin.label} 即時價格"
                     + (f"（{reason}）" if reason else "") + "，進場後會提醒。")
        blocked = block_message(margin) if margin is not None else None
        if blocked is not None:
            # 超過上限／槓桿留空：不能填入、不能進場。
            self._show_margin_notice(*blocked)
            return
        auto_entry = self.auto_entry_on_fill_both.isChecked()
        self._fill_sees_held = auto_entry and self._status_says_held()
        fast_pair = bool(auto_entry)
        # Starting the next trade counts as a hand update for the card.
        self._after_close_user_action()
        fill_request = (roles, platforms)
        plain_start = self._start

        def _start(name, task, **options):
            # A platform whose money per point per lot differs from the sheet's
            # stops the fill before anything is sent (ContractConverted); tag
            # it with this click so the same fill runs once more by itself.
            def run():
                try:
                    return task()
                except ContractConverted as exc:
                    exc.fill_request = fill_request
                    raise
            plain_start(name, run, **options)
        sync_control = getattr(self, "auto_sync_sl_tp_after_entry", None)
        auto_sync = bool(
            auto_entry
            and (sync_control is None or sync_control.isChecked())
        )
        auto_draw = bool(
            TRADINGVIEW_ENABLED
            and getattr(self, "auto_draw_tv_after_entry", None)
            and self.auto_draw_tv_after_entry.isChecked()
        )
        draw_internal = bool(
            getattr(self, "tv_draw_internal", None)
            and self.tv_draw_internal.isChecked()
        )
        # Read Qt options on GUI thread, not inside the worker.
        if roles == ("internal", "external"):
            _start(
                "填入兩邊",
                self._with_margin_reminder(lambda: self._fill_both_task(
                    platforms["internal"], platforms["external"], auto_entry,
                    **(
                        dict(
                            sync_sl_tp=auto_sync, draw_tv=auto_draw,
                            draw_internal=draw_internal, fast_pair=fast_pair,
                        ) if auto_sync or auto_draw or draw_internal or fast_pair else {}
                    ),
                ), margin),
                restore_after=False,
            )
        else:
            role = roles[0]
            # The other side is 其他裝置 and auto entry is on: check, fill this
            # side, count down at the top of the screen, enter at zero.
            countdown = platforms.get("single_mode") == "other" and auto_entry
            # 無 on the other side: no one to wait for, enter right after filling.
            enter_now = platforms.get("single_mode") == "none" and auto_entry
            if countdown or enter_now:
                request = dict(role=role, platform=platforms[role],
                               seconds=self.entry_countdown_seconds() if countdown else 0,
                               phone=self._phone_started_fill(),
                               other_device=bool(countdown))
                _start("倒數進場（場內）" if role == "internal" else "倒數進場（場外）",
                       self._with_margin_reminder(lambda: self._single_entry_task(request), margin),
                       restore_after=True)
                return

            def task() -> None:
                item = self._require_instruction()
                recheck_products(self)
                self.automation.fill(platforms[role], role, item)
                fill_progress.notify("form_" + role)
            _start("填入場內" if role == "internal" else "填入場外",
                   self._with_margin_reminder(task, margin), restore_after=False)

    def _after_contract_converted(self, data: dict) -> None:
        """GUI thread: a platform's money per point per lot differed from the
        sheet's (remembered by the fill, nothing sent). Remake the lots and
        start the same fill once more by itself; a second time in a row, or
        another kind of operation, stops with the reason instead."""
        same = (self.profiles.active_name == data.get("profile_name")
                and str(self.store.data["sheet"].get("spreadsheet_url", "")).strip()
                == str(data.get("sheet_url", "")).strip())
        if same:
            self._refresh_random_tpsl()          # applies the remembered contract
        request = data.get("request")
        role = data.get("role", "")
        # One automatic start again per side of the same click (both sides
        # may differ); the relaunch passes the same platforms dict on.
        previous = self.__dict__.get("_contract_retry")
        done = (set(previous[1]) if previous is not None and request is not None
                and previous[0] is request[1] else set())
        self._contract_retry = None
        message = str(data.get("message", ""))
        side = getattr(self.instruction, role, None) if role else None
        ready = (side is not None and data.get("lot") is not None
                 and side.lot == data.get("lot"))       # lots now made for it
        if same and request is not None and role not in done and ready:
            self._contract_retry = (request[1], done | {role})
            self._flash_with_phone(message + "自動重新填入。", 6000, floating=True)
            side = side_started(self)
            QTimer.singleShot(0, self, lambda: run_as_side(
                self, side, lambda: self._start_fill_worker(*request)))
            return
        self.signals.error.emit(
            message + "沒有送單；請確認後再操作一次。")

    def _with_platform_contracts(self, item):
        """The lots each side's platform needs when its money per point per
        lot - checked on that platform before, for this 方案 and bound account -
        differs from the sheet's. Money at SL / TP stays the sheet's."""
        if item is None:
            return item
        from .products import learned_contract, with_platform_contracts
        data = self.store.data
        contracts = {}
        for role, attr in (("internal", "internal_platform"),
                           ("external", "external_platform")):
            combo = getattr(self, attr, None)
            platform = combo.currentText() if combo is not None else ""
            if platform not in PLATFORMS:
                continue                       # 其他裝置／無: not on this computer
            account = str(data.get("platforms", {}).get(platform, {})
                          .get("account_number", {}).get(role, "") or "")
            value = learned_contract(ctrader_learned(
                data, self.profiles.active_name, "contract", platform, role,
                str(item.symbol)), account)
            if value is not None:
                contracts[role] = value
        return with_platform_contracts(item, contracts) if contracts else item


    def fill_role(self, role: str) -> None:
        self._side_fill_active = False
        self._launch_fill((role,))

    def _close_both_sides_plan(self, *, rest_scope: bool = False, config=None, close_roles=None):
        """[(role, side label, platform, points)] and the reasons it cannot run.
        config: another 方案's saved settings (default: the open 方案)."""
        from .close_both import missing_calibration
        plan, problems = [], []
        data = config if config is not None else self.store.data
        # 休市平倉 closes all positions on BOTH sides, like 「兩邊平倉」.
        for role, label, attr in (("internal", "場內", "internal_platform"),
                                  ("external", "場外", "external_platform")):
            if close_roles is not None and role not in close_roles:
                continue
            platform = (getattr(self, attr).currentText() if config is None
                        else str(data.get("ui", {}).get(attr, "")))
            if platform in (SIDE_OTHER, SIDE_NONE):
                continue  # nothing on this computer to close on that side
            points = data["platforms"].get(platform, {}).get("points", {})
            problem = missing_calibration(platform, points)
            if problem:
                problems.append(f"{label}：{problem}")
            plan.append((role, label, platform, points))
        return plan, problems

    def close_both_sides(self, *, confirmed: bool = False) -> None:
        """「兩邊平倉」: close all positions on both accounts after one
        confirmation (rest-close passes confirmed=True after its countdown)."""
        if not self.can_update():
            QMessageBox.warning(self, "兩邊平倉", "目前正在執行其他操作，請等它完成後再平倉。")
            return
        if not confirmed:
            from .close_selection import begin_selection
            begin_selection(self)
            return
        self._close_account_aliases = {}
        plan, problems = self._close_both_sides_plan(rest_scope=confirmed)
        if problems or not plan:
            QMessageBox.warning(self, "兩邊平倉", ("\n".join(problems) or "沒有要平倉的一邊。")
                                + "\n這次沒有平倉。")
            return
        # The other side is 其他裝置: count down like 倒數進場 and close this
        # side at zero (with 無 there is no one to wait for: close at once).
        others = [label for label, attr in (("場內", "internal_platform"),
                                            ("場外", "external_platform"))
                  if getattr(self, attr).currentText() == SIDE_OTHER]
        seconds = self.entry_countdown_seconds() if (others and not confirmed) else 0
        # Pressed in 側邊快捷: like 側邊「填入兩邊」 the main window is not
        # brought back afterwards, and every notice appears beside the panel.
        self._close_both_from_side = getattr(self, "_side_action_active", False) is True
        self._side_fill_active = self._close_both_from_side
        self.log("兩邊平倉：開始。" + (f"（倒數 {seconds} 秒）" if seconds else ""))
        phone = self._phone_started_action("close_both")
        self._close_both_at = time.monotonic()   # its own close is handled after the result
        self._start("兩邊平倉", lambda: self._run_close_both(plan, countdown=seconds, phone=phone))

    def _shared_setting(self, key, fallback=None):
        shared = getattr(getattr(self, "profiles", None), "data", {}).get("shared", {})
        return shared.get(key, fallback) if isinstance(shared, dict) else fallback

    def _set_shared_setting(self, key, value) -> None:
        profiles = getattr(self, "profiles", None)
        if profiles is None:
            return
        profiles.data.setdefault("shared", {})[key] = value
        profiles.save()

    def _rest_close_schemes(self):
        """[(name, config)] of every 方案 with 休市平倉 on - the active one
        uses its live data, the others their saved data."""
        profiles = getattr(self, "profiles", None)
        active = getattr(profiles, "active_name", "")
        names = profiles.names() if profiles is not None else [active]
        result = []
        for name in names:
            try:
                config = self.store.data if name == active else profiles.load_profile(name)
            except Exception:
                continue
            if config.get("ui", {}).get("rest_close_enabled") is True:
                result.append((name, config))
        return result

    def rest_close_schedule(self, now=None):
        """[(time, name, minutes)] of the next run of each 方案, soonest first."""
        now = now or datetime.now(timezone.utc)
        rows = []
        for name, config in self._rest_close_schemes():
            when = next_rest_close_time(config, now)
            if when is not None:
                rows.append((when, name, rest_close_minutes(config)))
        return sorted(rows, key=lambda row: (row[0], row[1]))

    def _special_day_items(self, now):
        """[(key, Announcement)] for holidays that matter now: an early close
        within a day, a whole day without gold trading, a bank holiday (every
        one of a day together, so they are told once)."""
        from .calendar_events import Announcement, format_event_time, holiday_events
        from .rest_reminders import normal_rest_start
        rows = []
        for item in holiday_events(now):
            if item.title.startswith("黃金提早休市"):
                if not now < item.when <= now + timedelta(hours=24):
                    continue
                normal = normal_rest_start(item.when)
                text = f"{item.title}，平常 {format_event_time(normal)}"
                title = f"提早休市 · {format_event_time(item.when)} · {text}"
                rows.append(("early", Announcement(item.when, "休市提醒",
                             title + self._early_rest_runs(item.when, now),
                             item.details, True, "before"), title))
            elif item.when - timedelta(hours=18) <= now <= item.when + timedelta(hours=12):
                rows.append(("closed", Announcement(item.when, "休市提醒",
                             f"整天休市 · {format_event_time(item.when)} · {item.title}",
                             item.details, True, "before"), ""))
        taipei = timezone(timedelta(hours=8))
        banks = [event for event in getattr(getattr(self, "_event_calendar", None), "events", []) or []
                 if event.source == "銀行假日" and event.when >= now - timedelta(hours=12)]
        days = {event.when.astimezone(taipei).date() for event in banks if event.when <= now + timedelta(hours=24)}
        for event in banks:
            if event.when.astimezone(taipei).date() in days:
                rows.append(("bank", Announcement(event.when, "銀行假日",
                             f"流動性低 · {format_event_time(event.when)} · {event.currency} {event.title}",
                             event.details, True, "before"), ""))
        # The key never holds the 休市平倉 time: each change of it told the
        # same holiday again (2026-12-24).
        return [(kind + "@" + a.when.isoformat() + "@" + (title or a.title), kind, a) for kind, a, title in rows]

    def _early_rest_runs(self, rest, now) -> str:
        """「；休市平倉改在 2:07 AM 執行」: the run before THIS early rest (the next
        run of all can still be today's usual one), for every 方案 with it on."""
        from .calendar_events import format_event_time
        runs = {}
        for name, config in self._rest_close_schemes():
            for start, note in _rest_points(config, now):
                due = start - timedelta(minutes=rest_close_minutes(config))
                if (note[2] if note else start) == rest and due > now:
                    runs.setdefault(due, []).append(name)
        if not runs:
            return ""
        if len(runs) == 1:
            return f"；休市平倉改在 {format_event_time(next(iter(runs)))} 執行"
        return "；休市平倉改在 " + "、".join(
            f"{'、'.join(names)} {format_event_time(due)}" for due, names in sorted(runs.items())) + " 執行"

    SPECIAL_DAY_KEEP_SECONDS = 4 * 86400

    def _special_day_store(self):
        """Where told holidays are kept (none in offscreen tests)."""
        if QApplication.platformName() == "offscreen":
            return None
        return APP_DIR / "special-day-notified.json"

    def _special_day_told(self) -> dict:
        path = self._special_day_store()
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8")) if path else {}
        except Exception:
            data = {}
        cutoff = time.time() - self.SPECIAL_DAY_KEEP_SECONDS
        return {str(k): float(t) for k, t in (data.items() if isinstance(data, dict) else ())
                if isinstance(t, (int, float)) and t >= cutoff}

    def _load_special_day_notified(self) -> set[str]:
        return set(self._special_day_told())

    def _save_special_day_notified(self, keys) -> None:
        path = self._special_day_store()
        if not path:
            return
        told = self._special_day_told()
        told.update({key: time.time() for key in keys})
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(json.dumps(told, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def _check_special_days(self, now=None) -> None:
        if now is None and QApplication.platformName() == "offscreen":
            return      # tests give the time: on a real holiday each window would leave its box open
        now = now or datetime.now(timezone.utc)
        fresh = [(key, kind, item) for key, kind, item in self._special_day_items(now)
                 if not any(told.startswith(key) for told in self._special_day_notified)]
        if not fresh:
            return
        for key, _kind, _item in fresh:
            self._special_day_notified.add(key)
        self._save_special_day_notified([key for key, _kind, _item in fresh])
        taipei, banks = timezone(timedelta(hours=8)), {}
        for key, kind, item in fresh:
            self.log("假日提醒：" + item.title)
            what, clock, text = item.title.split(" · ", 2)
            if kind == "bank":
                banks.setdefault(item.when.astimezone(taipei).date(), []).append(text)
                continue
            self._push_trade_message(f"{what} · {clock}" if kind == "early" else what, text)
            self._show_rest_settings_dot(True)
        for day, names in sorted(banks.items()):        # one notice for all of a day
            self._push_trade_message(f"流動性低 · {day.month}/{day.day}", "、".join(names))
        # Same template, red dot and 「查看消息」 as 重大消息提醒.
        self._queue_news_alerts([item for _key, _kind, item in fresh])

    # ---- 隨機 TP/SL 點數 -------------------------------------------------
    def _random_tpsl_config(self, create: bool = False) -> dict:
        """This 方案's 隨機 settings; only written ones are kept in the config."""
        ui = self.store.data.setdefault("ui", {})
        cfg = ui.get(random_targets.KEY)
        if not isinstance(cfg, dict):
            cfg = {}
            if create:
                ui[random_targets.KEY] = cfg
        return cfg

    def _random_tpsl_on(self) -> bool:
        box = getattr(self, "random_tpsl_checkbox", None)
        return box is not None and box.isChecked()

    def _random_tpsl_unconfirmed(self) -> bool:
        return self._random_tpsl_on() and random_targets.ranges(self._random_tpsl_config()) is None

    def _last_close_at(self):
        card = self.__dict__.get("_close_followups", {}).get(self.profiles.active_name)
        try:
            return float(card.get("observed_at")) if isinstance(card, dict) else None
        except (TypeError, ValueError):
            return None

    def _random_preview(self, raw):
        """Worker thread, read only: the saved draw on freshly read sheet
        values. A new draw (and saving it) stays on the GUI thread."""
        try:
            cfg = random_targets.config(self.store.data.get("ui", {}))
            draw = cfg.get("draw")
            if (cfg.get("enabled") is not True or random_targets.ranges(cfg) is None
                    or random_targets.needs_new_draw(draw, raw, self._last_close_at())):
                return raw
            return random_targets.apply(raw, draw, self._random_keep(raw))
        except Exception:
            return raw

    def _remember_random_limit_lines(self, values, profile_name, sheet_url, item=None) -> None:
        """最大虧損 / 帳號獲利目標 of this 方案's sheet (they rarely change), so
        a later read knows them before its own ruler cells come back. A new
        read here: the drawn TP/SL again (最後一單 keeps the side at the line).
        `item`: the trade values of the same read (see _random_limit_state)."""
        ok = random_targets.limit_lines_read(values)
        if item is not None:
            self._random_limit_read = (item, ok)
        if not ok:
            return
        floor, goal = random_targets.limit_lines(values)
        self._random_limit_lines = ((profile_name, sheet_url), floor, goal)
        if self._random_tpsl_on() and profile_name == self.profiles.active_name:
            # Kept with the 方案: after a restart the numbers of an open trade
            # must be the same before (or without) the next read.
            cfg = self._random_tpsl_config(create=True)
            lines = random_targets.lines_to_keep(sheet_url, floor, goal)
            if cfg.get("lines") != lines:
                cfg["lines"] = lines
                self.save_config()
            self._refresh_random_tpsl()

    def _random_limit_state(self) -> str:
        """Are 最大虧損 / 帳號獲利目標 known for the values about to be traded?
        "" yes (or 隨機 is not used), "reading", or "failed"."""
        raw = getattr(self, "sheet_instruction", None)
        if raw is None or not self._random_tpsl_on() or self._random_tpsl_unconfirmed():
            return ""
        read = self.__dict__.get("_random_limit_read")
        if read is None or read[0] != raw:
            return "reading"
        return "" if read[1] else "failed"

    def _random_keep(self, raw) -> frozenset:
        """最後一單: the side whose sheet TP/SL reaches 最大虧損 or 帳號獲利目標
        keeps the sheet's value; the other side is still drawn."""
        lines = self.__dict__.get("_random_limit_lines")
        try:
            url = self.store.data["sheet"].get("spreadsheet_url", "")
            here = (self.profiles.active_name, url)
            if lines and lines[0] == here:
                return random_targets.limit_sides(raw, lines[1], lines[2])
            kept = random_targets.kept_lines(
                random_targets.config(self.store.data.get("ui", {})), url)
        except Exception:
            return frozenset()
        return random_targets.limit_sides(raw, *kept)

    def _log_random_keep(self, raw, keep) -> None:
        mark = (tuple(random_targets.basis(raw)), keep)
        if not keep or self.__dict__.get("_random_keep_logged") == mark:
            return
        self._random_keep_logged = mark
        parts = []
        if "sl" in keep:
            parts.append(f"止損打到會到最大虧損，止損用試算表的 {raw.internal.sl_points}")
        if "tp" in keep:
            parts.append(f"止盈打到會到帳號獲利目標，止盈用試算表的 {raw.internal.tp_points}")
        self.log("隨機 TP/SL 點數（最後一單）：" + "；".join(parts) + "，這邊不隨機。")

    def _randomize_instruction(self, raw):
        """GUI thread: what trading uses - the drawn TP/SL when 隨機 is on and
        the range is confirmed, else the sheet's own values; lots made for
        each platform's own contract when it differs (see
        _with_platform_contracts)."""
        return self._with_platform_contracts(self._randomize_sheet_values(raw))

    def _randomize_sheet_values(self, raw):
        """The drawn TP/SL on the sheet's values. A new draw only
        after a close, a change of the sheet's TP/SL points or turning it on."""
        if raw is None or not self._random_tpsl_on():
            return raw
        cfg = self._random_tpsl_config(create=True)
        found = random_targets.ranges(cfg)
        if found is None:
            return raw
        draw = cfg.get("draw")
        keep = self._random_keep(raw)
        if random_targets.needs_new_draw(draw, raw, self._last_close_at()):
            draw = cfg["draw"] = random_targets.new_draw(raw, found)
            lines = self.__dict__.get("_random_limit_lines")
            if lines and lines[0][0] == self.profiles.active_name:
                cfg["lines"] = random_targets.lines_to_keep(lines[0][1], *lines[1:])
            self.save_config()
            used = random_targets.apply(raw, draw, keep)
            self.log(f"隨機 TP/SL 點數：場內止盈 {raw.internal.tp_points} → {used.internal.tp_points}，"
                     f"止損 {raw.internal.sl_points} → {used.internal.sl_points}（試算表不改）。")
            self._log_random_keep(raw, keep)
            return used
        self._log_random_keep(raw, keep)
        return random_targets.apply(raw, draw, keep)

    def _refresh_random_tpsl(self) -> None:
        """Re-apply to the current sheet values (toggle, range saved, close)."""
        raw = getattr(self, "sheet_instruction", None)
        current = self.instruction
        if raw is not None and current is not None and (
                current is raw or current is getattr(self, "_random_used", None)):
            self.instruction = self._randomize_instruction(raw)
            self._random_used = self.instruction
            self._show_trade_targets(raw, self.instruction)
        self._refresh_random_tpsl_dot()

    def _refresh_random_tpsl_dot(self) -> None:
        if self._random_tpsl_unconfirmed():
            self._show_rest_settings_dot(True)

    def _toggle_random_tpsl(self, checked: bool) -> None:
        cfg = self._random_tpsl_config(create=True)
        cfg["enabled"] = bool(checked)
        cfg.pop("draw", None)           # turned on again: a new draw
        self.save_config()
        self._refresh_random_tpsl()
        if checked and random_targets.ranges(cfg) is None:
            self._flash_with_phone("這個方案還沒確認隨機範圍：請到休市平倉旁的齒輪設定。", 3500)

    def _ask_random_tpsl_range(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("隨機 TP/SL 點數")
        box.setIcon(QMessageBox.Question)
        box.setText(f"方案「{self.profiles.active_name}」還沒確認隨機範圍，這次先不填入。")
        box.setInformativeText("按「修改」打開設定，確認止盈、止損的範圍後再按一次填入。")
        edit = box.addButton("修改", QMessageBox.AcceptRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is edit:
            self.open_rest_close_settings()

    @staticmethod
    def _points_with_money(points, lot, symbol, size=None) -> str:
        money = random_targets.money(points, lot, symbol, size)
        return f"{points}" + (f'<span style="color:#99929f;font-size:11px;">（{money}）</span>' if money else "")

    def _show_trade_targets(self, raw, used) -> None:
        """止盈／止損 in 交易資訊: points (and money for gold). A drawn value
        takes two lines: the one used, and below it the sheet's struck through."""
        from .products import is_foreign_index, sheet_usd_per_point
        for side in ("internal", "external"):
            before, after = getattr(raw, side), getattr(used, side)
            # Money from the SHEET's lots and its own money per point: the same
            # as the platform's when LAB converted the lots for its contract.
            size = None if is_foreign_index(raw.symbol) else sheet_usd_per_point(raw, side)
            for key, attr in (("tp", "tp_points"), ("sl", "sl_points")):
                old, new = getattr(before, attr), getattr(after, attr)
                old_text = self._points_with_money(old, before.lot, raw.symbol, size)
                if new == old:
                    text = old_text
                else:
                    old_money = random_targets.money(old, before.lot, raw.symbol, size)
                    text = (f'<div align="right">{self._points_with_money(new, before.lot, raw.symbol, size)}</div>'
                            f'<div align="right" style="color:#7d7788;font-size:11px;"><s>原 {old}'
                            + (f"（{old_money}）" if old_money else "") + '</s></div>')
                self.data_labels[f"{side}_{key}"].setText(text)

    def _show_rest_settings_dot(self, show: bool) -> None:
        button = getattr(self, "rest_close_settings_button", None)
        if button is None:
            return
        dot = getattr(self, "rest_settings_dot", None)
        if dot is None:
            dot = self.rest_settings_dot = QLabel(button)
            dot.setObjectName("restSettingsDot")
            dot.setFixedSize(6, 6)
            dot.setStyleSheet("background:#ff516b; border:0; border-radius:3px;")
            dot.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        dot.move(max(0, button.width() - 6), 0)
        dot.setVisible(show)
        dot.raise_()

    def _check_rest_close(self, now=None) -> None:
        """休市平倉: for EVERY 方案 that has it on (not only the active one),
        at (rest start − its minutes) start a 10 s countdown. The rest start
        is the one the 齒輪 shows (the sheet note 「關單時間」 may be earlier)."""
        if self._rest_close_countdown is not None:
            return
        self._keep_close_notes_fresh()
        now = now or datetime.now(timezone.utc)
        self._rest_close_look_ahead(now)
        due_now = []
        soon = self._rest_close_retry.soon(now)
        for name, config in self._rest_close_schemes():
            lead = timedelta(minutes=rest_close_minutes(config))
            for start in rest_starts_for(config, now):
                due = start - lead
                soon = soon or due - timedelta(seconds=40) <= now < due
                # The run time is part of the key: after 「取消這次」 a time
                # moved later by the user is a new run and still happens.
                key = name + "@" + start.isoformat() + "@" + due.isoformat()
                # Only inside a short window: a helper started later never
                # flattens late, and each run time runs once per 方案.
                if due <= now < due + timedelta(seconds=90) and key not in self._rest_close_done:
                    self._rest_close_done.add(key)
                    self._rest_close_retry.begin(name, start, now, key)
                    self._rest_close_half_told = ""
                    due_now.append(name)
        inventory = getattr(self, "_close_inventory", None)
        if soon and not due_now and inventory is not None and not inventory.running:
            # Read who holds a position just before: at the run time the
            # answer is already known (no countdown when nothing is open).
            if time.monotonic() - inventory.last_read > 20:
                inventory.tick(force=True)
        if due_now:
            due_now = self._rest_close_holding(due_now)
        if due_now:
            self._start_rest_close_countdown(schemes=due_now)
            return
        again = self._rest_close_again(now)
        if again:
            self._start_rest_close_countdown(schemes=again, again=True)

    def _rest_close_again(self, now) -> list:
        """方案 whose 休市平倉 did not get everything closed and that are tried
        again now (every minute until shortly before the rest)."""
        retry = self._rest_close_retry
        if not retry.rows:
            return []
        configs = dict(self._rest_close_schemes())
        for name, row in list(retry.rows.items()):
            config = configs.get(name)
            if config is not None:          # the sheet's 關單時間 was changed meanwhile
                starts = [at for at in rest_starts_for(config, now)
                          if at > now and abs(at - row["start"]) < timedelta(hours=12)]
                if starts:
                    retry.move(name, min(starts, key=lambda at: abs(at - row["start"])))
            if config is None or row["start"] - timedelta(minutes=rest_close_minutes(config)) > now:
                retry.drop([name])          # switched off, or moved later: a new run
        if not self.can_update():
            return []
        over = retry.over(now)
        if over:
            states = self._rest_close_states(over)
            waiting = [name for name in over if states[name] == "unsure" and not retry.rows[name]["held"]
                       and now < retry.rows[name]["start"] - timedelta(seconds=45)]
            if waiting:                 # not read lately: known at the next look
                self._rest_close_read_now()
                over = [name for name in over if name not in waiting]
            left = [name for name in over if states[name] in ("held", "unread")
                    or (states[name] != "empty" and (retry.rows[name]["held"] or states[name] == "unsure"))]
            retry.drop(over)
            if left:
                self._rest_close_notice("快休市了，還沒確認平掉",
                                        "、".join(left) + " 的持倉還沒確認平掉，快休市了，不會再試。\n"
                                        "請現在到平台看一下，還在就自己平倉。")
        due = retry.due(now)
        if not due:
            return []
        states, empty, ready = self._rest_close_states(due), [], []
        for name in due:
            state, row = states[name], retry.rows[name]
            if state == "empty":
                # A list can be empty for a moment while it refreshes: gone
                # only when the look a minute later says so too.
                if row["empty"] or not row["held"]:
                    empty.append(name)
                else:
                    retry.postpone(name, now, empty=True)
            elif state == "not_open":
                retry.postpone(name, now)       # looked, nothing to do yet: quietly
            elif state == "unsure" and (row["empty"] or not row["held"]):
                self._rest_close_read_now()     # read too long ago: at the next look (15 s)
            else:
                ready.append(name)
        if empty:
            retry.drop(empty)
            told_open = []
            for name in empty:
                rows = [self.close_history.left_row(name, role) for role in ("internal", "external")]
                for row in {row["id"]: row for row in rows if row}.values():
                    card = self._card_of_row(name, row)
                    self._left_side_ends(card, row, tuple(row["left_open"]))
                    self._record_close_card(card)
                    told_open.append(name)
            if told_open:           # the phone was told 「還有一邊沒平掉」
                self._push_trade_message("休市平倉：都平掉了", "、".join(told_open) + " 已經沒有持倉，不用再試了。", ttl=3600)
            self._flash_with_phone("休市平倉：" + "、".join(empty) + " 已經沒有持倉，不用再試了。",
                                   5000, logged=True, floating=True)
            self.log("休市平倉：" + "、".join(empty) + " 已經沒有持倉，不用再試了。")
        for name in ready:
            retry.postpone(name, now, held=True)
        # Not calibrated was said already and only the user can change it. With
        # others to close it still goes along: one that shares an account with
        # them must hold them back (close_groups).
        return ready if any(not self._rest_close_blockers(configs[name]) for name in ready) else []

    def _rest_close_read_now(self) -> None:
        inventory = getattr(self, "_close_inventory", None)
        if inventory is not None and not inventory.running:
            inventory.tick(force=True)

    def _rest_close_blockers(self, config) -> list:
        """Missing calibration that really keeps a side from closing (cTrader's
        「全部平倉」 is found without it)."""
        from .close_both import missing_calibration
        return [f"{label}：{missing_calibration(platform, points)}" for _role, label, platform, points
                in self._close_both_sides_plan(rest_scope=True, config=config)[0]
                if platform != "cTrader" and missing_calibration(platform, points)]

    def _rest_close_notice(self, title, body) -> None:
        """A box that stays, on the phone too, and a push that still arrives
        when the phone was without a connection for a while."""
        self._push_trade_message(title, body, ttl=3600)
        self._show_close_result_box(dict(title=title, body=body, rest=True, side=False,
                                         profiles=[], updates={}, ids=set()), body)

    def _rest_close_look_ahead(self, now) -> None:
        """Ten minutes before 休市平倉: what would keep it from closing and only
        the user can change is said while there is still time. Only looks."""
        for name, config in self._rest_close_schemes():
            lead = timedelta(minutes=rest_close_minutes(config))
            for start in rest_starts_for(config, now):
                due = start - lead
                key = "look@" + name + "@" + due.isoformat()
                if not due - LOOK_AHEAD <= now < due - timedelta(seconds=45) or key in self._rest_close_done:
                    continue
                try:
                    trouble = self._rest_close_trouble(name, config)
                except Exception as exc:
                    self.log(f"休市平倉前的檢查沒有完成：{exc}")
                    trouble = []
                if trouble is None:
                    continue                    # not read yet: at the next look
                # Three looks in a row: one read that failed is nothing.
                self._rest_close_looks[key] = self._rest_close_looks.get(key, 0) + 1 if trouble else 0
                if self._rest_close_looks[key] < 3:
                    continue
                self._rest_close_done.add(key)          # said once
                clock = due.astimezone(timezone(timedelta(hours=8)))
                self._rest_close_notice(
                    "休市平倉可能會平不掉",
                    f"{name} · {clock:%H:%M} 要休市平倉，但是現在：\n" + "\n".join(trouble)
                    + "\n請先處理好，不然到時候兩邊都不會平。")

    def _rest_close_trouble(self, name, config):
        """What is in the way of closing this 方案 now; [] nothing (or no
        position), None: its positions were not read lately."""
        inventory = getattr(self, "_close_inventory", None)
        if inventory is None:
            return []
        snap = inventory.cache.snapshot([(name, self._profile_config(name))], self._trading_day_now())
        if not snap["ready"]:
            return None
        history = getattr(self, "close_history", None)
        if not snap["rows"] and not (snap["unknown"] and history is not None and history.open_entry(name)):
            return []
        trouble = self._rest_close_blockers(config)
        closed = snap.get("not_open", {}).get(name, ())
        trouble += [f"{side}：" + ("平台沒有開" if side in closed else "讀不到持倉")
                    for side in snap.get("unread_sides", {}).get(name, ())]
        if not self.windows._interactive_desktop():
            trouble.append("電腦是鎖定畫面，LAB 沒辦法按平台")
        return trouble

    def _rest_close_outcome(self, text, now=None):
        """After a 休市平倉 run: (what happens next, the same as last time)."""
        from .close_both import close_result_status
        now = now or datetime.now(timezone.utc)
        retry, groups = self._rest_close_retry, {}
        for line in text.splitlines():
            side = re.match(r"(.+?)｜(場內|場外)[ ：]", line)     # 「…｜場內：已緊急停止」 names no platform
            if side:
                groups.setdefault(side.group(1), []).append(line)
        closed = any(close_result_status(line) == "closed" for line in text.splitlines())
        # Once something was pressed the user cannot stop it any more: a stop
        # then is not the user's, and what is left is tried again.
        stopped = "已緊急停止" in text and not closed and not re.search("已按|按了", text)
        trying, last, same, ended = [], [], not closed, []
        for name, lines in groups.items():
            row = retry.rows.get(name)
            if row is None:
                continue
            if all(close_result_status(line) != "review" for line in lines):
                retry.drop([name])
            elif stopped:
                ended.append(name)
                retry.drop([name], cancelled=True)
            elif retry.time_left(name, now):
                trying.append(name)
                same = same and row["text"] == "\n".join(lines)
                retry.postpone(name, now, held=True, text="\n".join(lines))
            else:
                retry.drop([name])
                last.append(name)
        if stopped:
            return "已停止，" + "、".join(ended) + " 這次休市不會再自動平倉。", False
        notes = []
        if trying:
            until = max(retry.until(name) for name in trying).astimezone(timezone(timedelta(hours=8)))
            notes.append(f"一分鐘後自動再試，試到 {until:%H:%M}；不想再試，倒數時按「不要再試」。")
        if last:
            notes.append(("、".join(last) + "：" if trying else "")
                         + "快休市了，不會再試；請現在到平台自己平倉。")
        return "\n".join(notes), bool(trying) and not last and same

    def _rest_close_holding(self, names):
        """The due 方案 minus those just read as holding nothing on both
        sides. Not read lately / not sure -> kept (the countdown runs)."""
        states = self._rest_close_states(names)
        keep = [name for name in names if states[name] in ("held", "unsure", "unread")]
        empty, not_open = ([name for name in names if states[name] == word] for word in ("empty", "not_open"))
        retry, now = self._rest_close_retry, datetime.now(timezone.utc)
        retry.drop(empty)
        for name in not_open:
            retry.postpone(name, now, held=False)
        texts = []
        if empty:
            texts.append("休市平倉：" + "、".join(empty) + " 沒有持倉，這次不用平倉。")
        if not_open:
            texts.append("休市平倉：" + "、".join(not_open)
                         + " 的平台沒開，沒辦法確認持倉，這次沒處理；休市前平台打開了會再看一次。")
        for text in texts:
            self.log(text)
        if not_open or (texts and not keep):
            try:
                self._flash_with_phone("\n".join(texts), 5000, logged=True, floating=True)
            except Exception:
                pass
        return keep

    def _rest_close_states(self, names) -> dict:
        """方案 -> "held", "unsure" (not read lately), "unread" (its platform
        is open, the positions cannot be read), "empty", "not_open"."""
        states = dict.fromkeys(names, "unsure")
        inventory = getattr(self, "_close_inventory", None)
        if inventory is None:
            return states
        try:
            day = self._trading_day_now()
        except Exception:
            return states
        for name in names:
            try:
                snap = inventory.cache.snapshot([(name, self._profile_config(name))], day)
            except Exception:
                continue
            if not snap["ready"]:
                continue
            if snap["rows"]:
                states[name] = "held"
            elif not snap["unknown"]:
                states[name] = "empty"
            elif (snap.get("unread_sides", {}).get(name)
                  and set(snap["unread_sides"][name]) <= set(snap.get("not_open", {}).get(name, ()))):
                # Every unread side's platform is not open: nothing there can
                # be closed now (the close would only report 「未找到綁定視窗」).
                states[name] = "not_open"
            else:
                states[name] = "unread"
        return states

    def _start_rest_close_countdown(self, seconds: int = 10, schemes=None, again: bool = False) -> None:
        schemes = list(schemes or [getattr(getattr(self, "profiles", None), "active_name", "")])
        box = QMessageBox(None)
        box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        box.setWindowTitle("休市平倉")
        box.setProperty("phoneDialog", True)
        box.setIcon(QMessageBox.Warning)
        box.setInformativeText("方案：" + "、".join(schemes)
                               + "\n將依序平掉各方案場內、場外兩邊的全部持倉。不想平倉請按取消。")
        words = ("不要再試", "休市平倉再試一次，") if again else ("取消這次", "休市平倉 ")
        cancel = box.addButton(words[0], QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        remaining = [seconds]

        def tick() -> None:
            box.setText(f"{words[1]}{remaining[0]} 秒後執行")
            cancel.setText(f"{words[0]}（{remaining[0]}）")
            if remaining[0] <= 0:
                timer.stop()
                box._clicked_button = None
                box.done(1)
                return
            remaining[0] -= 1

        timer = QTimer(box)
        timer.setInterval(1000)
        timer.timeout.connect(tick)
        tick()
        timer.start()
        self._rest_close_countdown = box
        try:
            box.exec()
        finally:
            timer.stop()
            self._rest_close_countdown = None
        if box.clickedButton() is cancel or remaining[0] > 0:
            self._rest_close_retry.drop(schemes, cancelled=True)
            self.log("休市平倉：使用者按了不要再試。" if again else "休市平倉：使用者取消了這一次。")
            return
        self.log("休市平倉：倒數結束，開始平倉。")
        self.run_rest_close(schemes)

    def run_rest_close(self, schemes) -> None:
        """Close each listed 方案 in turn, each with its own bindings,
        calibration and scope - whichever 方案 is open right now."""
        if not self.can_update():
            now, retry = datetime.now(timezone.utc), self._rest_close_retry
            again = [name for name in schemes if name in retry.rows and retry.time_left(name, now)]
            for name in again:
                retry.postpone(name, now)
            text = "目前正在執行其他操作，這次休市平倉沒有執行"
            if again:       # nothing to press: it goes on by itself
                self.log(f"休市平倉：{text}，一分鐘後再試。")
                self._flash_with_phone(f"{text}，一分鐘後自動再試。", 6000, logged=True, floating=True)
            else:
                QMessageBox.warning(self, "休市平倉", text + "。")
            return
        from types import SimpleNamespace
        # Never reuse the 共用帳戶 table of an earlier 選方案平倉.
        self._close_account_aliases = {}
        active = getattr(getattr(self, "profiles", None), "active_name", "")
        configs = dict(self._rest_close_schemes())
        plan, problems = [], []
        for name in schemes:
            config = configs.get(name)
            if config is None:
                continue
            context = None if name == active else SimpleNamespace(
                store=SimpleNamespace(data=config), windows=self.windows,
                profiles=SimpleNamespace(active_name=name))
            part, issues = self._close_both_sides_plan(rest_scope=True, config=config)
            problems += [f"{name}｜{issue}" for issue in issues]
            plan += [(role, f"{name}｜{label}", platform, points, context)
                     for role, label, platform, points in part]
        if problems:
            self.log("休市平倉：" + "；".join(problems))
        if not plan:
            QMessageBox.warning(self, "休市平倉", ("\n".join(problems) or "沒有要平倉的帳戶。") + "\n這次沒有平倉。")
            return
        self._start("兩邊平倉", lambda: self._run_close_both(plan, rest=True))

    def read_internal_balance(self, origin: str = "main") -> None:
        """Read the 場內 account's actual Balance; fill the draft after confirm.
        origin: "main", "side" (question shown beside the side panel) or
        "phone" (the phone asked; filled directly, shown on the phone)."""
        if getattr(self, "_balance_read_running", False):
            return
        self._balance_read_origin = origin
        platform = self.internal_platform.currentText()
        if platform not in ("cTrader", "MT5"):
            self._cancel_balance_reentry()
            self._balance_read_error = True
            QMessageBox.warning(
                self, "讀取場內餘額",
                f"場內平台「{platform}」還不支援自動讀取餘額。" if platform.strip()
                else "還沒選場內的交易平台。請先選 cTrader 或 MT5，再讀取餘額。")   # (it said 場內平台「」)
            return
        context = self._balance_context()
        close_card = self._close_followup_card()
        close_config = copy.deepcopy(self.store.data)
        self._balance_read_running = True
        from .balance_audit import begin
        begin(self)
        self._balance_read_message = ""
        self._balance_read_error = False
        self._set_balance_button_state("loading")
        self.log(f"讀取場內 {platform} 餘額中……")
        def task() -> None:
            try:
                value = self._read_internal_balance_value(platform)
                result = {"platform": platform, "value": str(value), "context": context}
                if close_card is not None and not close_card.get("internal_closed_confirmed_at"):
                    from .close_followup import read_internal_closure
                    result.update(close_card=close_card, close_check=read_internal_closure(
                        close_config, platform, self.windows, self.automation.emergency))
                self.signals.internal_balance_read.emit(result)
            except Exception as exc:
                self.signals.internal_balance_read.emit({"platform": platform, "error": str(exc), "context": context})

        threading.Thread(target=task, daemon=True).start()

    def _read_internal_balance_value(self, platform: str):
        """Read-only: the bound 場內 window's Balance (cTrader picture / MT5
        API). Runs on a worker thread; never focuses or clicks anything."""
        from .balance_reader import read_ctrader_balance, read_mt5_balance
        main = _bound_broker_main(self, platform, "internal", display_only=True)
        if platform == "cTrader":
            return read_ctrader_balance(main)
        from .mt5_native_readonly import terminal_path_for_window
        account = DemoUiBrokerPort(self.automation, self.log).inspect_account(platform, "internal")
        return read_mt5_balance(account, terminal_path=terminal_path_for_window(main))

    def _set_balance_button_state(self, state: str) -> None:
        """Read button: spinning while reading; a check after the value was
        filled, which stays (pressing it runs 「更新」) until the digits are
        edited; a red mark for a moment on failure; else the download icon."""
        self._balance_button_state = state
        buttons = self._balance_read_buttons()
        if not buttons:
            return
        timer = getattr(self, "_balance_spin_timer", None)
        if timer is None:
            timer = self._balance_spin_timer = QTimer(self)
            timer.setInterval(20)  # 50 fps, 5° steps, one turn every ~1.4 s
            timer.timeout.connect(self._spin_balance_button)
        timer.stop()
        if state == "loading":
            self._balance_spin_angle = 0
            for button in buttons:
                button.setEnabled(False)
            timer.start()
            self._spin_balance_button()
            return
        if state == "ready":
            icon = themed_icon("check", "#7fd6a4", 14)
            tip = "按一下更新寫回試算表"
        elif state == "error":
            icon = themed_icon("x-mark", "#f08c9a", 14)
            tip = "讀取場內餘額"
            QTimer.singleShot(1400, self, lambda: self._set_balance_button_state("idle")
                              if getattr(self, "_balance_button_state", "") == "error" else None)
        else:
            recorded = self._day_start_record() is not None
            icon = themed_icon("flag-start" if recorded else "download", "#9a90b0", 14)
            tip = "重新讀取餘額並計算今日盈虧" if recorded else "讀取場內餘額"
        for button in buttons:
            button.setEnabled(True)
            button.setIcon(icon)
            button.setToolTip(tip)

    def balance_button_clicked(self, origin: str = "main") -> None:
        if self._close_followup_live():
            # (the phone was refused meanwhile; on the computer it read, and
            # that took the 「~」 the update after the close relied on)
            self._publish_balance_note(origin, self.CLOSE_FOLLOWUP_NOTE, duration=4000)
            return
        if getattr(self, "_balance_button_state", "idle") == "ready":
            # The check means "value filled": pressing it is 「更新」 (as Enter).
            self._set_balance_button_state("idle")
            if getattr(self, "_day_start_button_state", "idle") == "ready":
                self._set_day_start_button_state("idle")   # 更新 writes both
            self.parameter_inputs["internal_balance"].returnPressed.emit()
            return
        self._pnl_from_start_pending = self._day_start_record() is not None
        if self._pnl_from_start_pending:
            self._end_manual_cash()          # the flag: back to 「目前 − 初始」
        self.read_internal_balance(origin)

    def _balance_text_edited(self, text: str) -> None:
        """Only a change to the number itself drops the check; adding or
        removing 「~」「−」 keeps it."""
        if getattr(self, "_balance_button_state", "idle") != "ready":
            return
        if self._split_balance_prefix(text)[2] != getattr(self, "_balance_ready_body", None):
            self._set_balance_button_state("idle")

    def _balance_read_buttons(self) -> list:
        buttons = [getattr(self, "read_balance_button", None)]
        panel = getattr(self, "side_panel", None)
        buttons.append(getattr(panel, "read_balance_button", None) if panel is not None else None)
        return [button for button in buttons if button is not None]

    def _spin_balance_button(self) -> None:
        # Small even steps from frames drawn once, so each tick is cheap and
        # the turn looks continuous instead of jumping 30 degrees at a time.
        frames = getattr(self, "_balance_spin_frames", None)
        if frames is None:
            frames = []
            base = themed_icon("refresh", "#c9b8ff", 14).pixmap(28, 28)
            for step in range(72):
                frame = QPixmap(28, 28)  # fixed canvas: turns in place, never jitters
                frame.fill(Qt.transparent)
                painter = QPainter(frame)
                painter.setRenderHint(QPainter.SmoothPixmapTransform)
                painter.setRenderHint(QPainter.Antialiasing)
                painter.translate(14, 14)
                painter.rotate(-step * 5)  # the way the refresh arrows point
                painter.drawPixmap(-base.width() // 2, -base.height() // 2, base)
                painter.end()
                frames.append(QIcon(frame))
            self._balance_spin_frames = frames
        self._balance_spin_angle = (getattr(self, "_balance_spin_angle", 0) + 1) % len(frames)
        for button in self._balance_read_buttons():
            button.setIcon(frames[self._balance_spin_angle])

    @staticmethod
    def _split_balance_prefix(text: str) -> tuple[bool, bool, str]:
        body = str(text or "").strip()
        tilde = body.startswith("~")
        body = body.lstrip("~").strip()
        minus = body.startswith("-")
        return tilde, minus, body.lstrip("-").strip()

    def _toggle_balance_prefix(self, symbol: str) -> None:
        """「~」「−」 always end up in front, as 「~-number」, whatever the order."""
        entry = self.parameter_inputs["internal_balance"]
        tilde, minus, body = self._split_balance_prefix(entry.text())
        if symbol == "~":
            tilde = not tilde
        else:
            minus = not minus
        entry.setText(("~" if tilde else "") + ("-" if minus else "") + body)
        if self.isVisible() and not self.isMinimized() and self.isActiveWindow():
            entry.setFocus()

    def _sync_balance_prefix_buttons(self, text: str) -> None:
        tilde, minus, _body = self._split_balance_prefix(text)
        for symbol, state in (("~", tilde), ("-", minus)):
            button = self.balance_prefix_buttons.get(symbol)
            if button is not None and button.isChecked() != state:
                button.setChecked(state)

    def _apply_internal_balance_read(self, result: dict) -> None:
        self._balance_read_running = False
        self._set_balance_button_state("error" if result.get("error") else "idle")
        origin = getattr(self, "_balance_read_origin", "main")
        self._balance_read_origin = "main"
        if origin == "sync":
            manager = self._sheet_balance_sync_manager
            if not manager.busy:
                self._pnl_from_start_pending = False
                return  # a manual update / close event cancelled this old read
            if not manager.accept_balance():
                from .balance_audit import fail
                fail(self, result.get('context'))
                self._pnl_from_start_pending = False
                manager.finish("資料已變更，未套用較早讀到的餘額。請重新讀取。")
                return
            if result.get("error"):
                from .balance_audit import fail
                fail(self, result.get('context'))
                self._pnl_from_start_pending = False
                manager.finish("試算表已讀取，但場內餘額讀取失敗；本次未自動寫回。")
                return
        if ("context" in result and result["context"] !=
                self._balance_context()):
            from .balance_audit import fail
            fail(self, result['context'])
            self._pnl_from_start_pending = False
            if origin == "auto":
                if self._close_followup_left():
                    return               # the 方案 that closed goes on in the background
                self._close_followup_owner = None
            self._balance_read_error = True
            self._balance_read_message = "方案或交易日已改變，未套用先前讀到的餘額，請重新讀取。"
            self._publish_balance_note(origin, self._balance_read_message)
            self._cancel_balance_reentry()
            return
        if result.get("close_card") is not None:
            self._apply_closed_internal_check(result["close_card"], result.get("close_check", {}))
        if origin == "side":
            self._side_action_active = True
            try:
                self._apply_internal_balance_read_now(result, origin)
            finally:
                self._side_action_active = False
            return
        self._apply_internal_balance_read_now(result, origin)

    def _apply_internal_balance_read_now(self, result: dict, origin: str) -> None:
        from . import balance_audit
        if result.get("error"):
            balance_audit.fail(self)
        platform = result.get("platform", "")
        pnl_pending = getattr(self, "_pnl_from_start_pending", False)
        self._pnl_from_start_pending = False
        if origin == "auto":
            # After TP/SL: no pop-ups; write the two values, notify after re-read.
            if result.get("error"):
                self._close_followup_owner = None
                card = self._close_followup_card()
                if card is not None:
                    card.update(balance_recovery_pending=True, balance_status="error")
                    self._refresh_after_close_card()
                self._after_close_notice("目前持倉已結束", "自動讀取餘額失敗，請手動讀取並更新。", result=card)
                return
            value = Decimal(result["value"]).quantize(Decimal("0.01"))
            before = getattr(self, "_balance_before_close", None)
            if before is not None and abs(Decimal(str(before)) - value) < Decimal("0.01"):
                left = getattr(self, "_same_balance_retries", 0)
                if left > 0:
                    # The platform may not show the new balance yet: read again.
                    self._same_balance_retries = left - 1
                    # Until that read starts nothing is 「running」, yet the
                    # balance is not known: 填入 waits (see _launch_fill).
                    self._close_balance_retry_pending = True
                    run = getattr(self, "_close_followup_run", 0)
                    QTimer.singleShot(self.SAME_BALANCE_GAP_MS, self,
                                      lambda: self._retry_close_balance_read(run))
                    return
                self._close_followup_owner = None
                self.parameter_inputs["internal_balance"].clear()
                balance_audit.fail(self)
                self._set_balance_button_state("idle")
                self._after_close_same_balance(self.profiles.active_name, value)
                return
            self._close_followup_owner = None
            sheet = self._sheet_internal_balance()
            card = self._close_followup_card()
            if (sheet is not None and abs(sheet - value) < Decimal("0.01") and card is not None
                    and card.get("balance_verified") and not card.get("balance_recovery_pending")):
                # This close's balance stands in the sheet, read back and
                # told: the read after 止盈 found it while 兩邊平倉 asked for
                # its own. (Written a second time and told a second time.)
                entry = self.parameter_inputs["internal_balance"]
                if entry.text().strip() == "~":
                    entry.clear()
                self._set_balance_button_state("idle")
                self.log("這次平倉的場內餘額已經寫回並讀回確認，沒有重複更新。")
                return
            balance_audit.sample(self, value, None, True)
            self._after_close_notify_at = time.monotonic()
            self._after_close_notify_context = self._trade_settings_context()
            self._after_close_notify_value = value
            self._set_balance_button_state("idle")
            self._write_close_cash(value)
            return
        if result.get("error"):
            self.log(f"讀取場內餘額失敗：{result['error']}")
            self._balance_read_error = True
            why = plain_task_error(result["error"]).rstrip("。")
            self._balance_read_message = f"讀取場內餘額失敗：{why}。本次未更新餘額與每日盈虧。"
            self._cancel_balance_reentry()
            QMessageBox.warning(self, "讀取場內餘額", self._balance_read_message)
            return
        value = Decimal(result["value"]).quantize(Decimal("0.01"))
        before_start, account_changed = self._day_start_record(), False
        if origin in ("main", "side", "phone", "sync"):
            account_changed = self._use_known_day_start()
            stood = self._sheet_internal_balance()
            self._maybe_record_day_start(value, fill_pnl=False, notify=False)
            if self._sheet_internal_balance() != stood:
                # A close was written while its question was open: the balance
                # read before is old and must not be written over it.
                text = "回答時場內餘額有變動，這次讀到的舊餘額沒有套用，請重新讀取。"
                self._balance_read_message = text
                if origin == "sync":
                    self._sheet_balance_sync_manager.finish(text)
                    return
                self._cancel_balance_reentry()
                self.log(text)
                self._publish_balance_note(origin, text, duration=5000)
                return
            if self._day_start_of_other():
                self._ask_new_account_later(value)      # written as before until answered
        record = self._day_start_record()
        tilde, minus, _body = self._split_balance_prefix(self.parameter_inputs["internal_balance"].text())
        calculate = record is not None and (pnl_pending or account_changed
                                            or (before_start is None and not (tilde or minus)))
        sheet = self._sheet_internal_balance()
        same_balance = sheet is not None and abs(sheet - value) < Decimal("0.01")
        pnl = (value - record[0]).quantize(Decimal("0.01")) if calculate else None
        known_pnl = self._cash_reference_values()[1]
        same_pnl = pnl is None or (known_pnl is not None
                                   and pnl == Decimal(str(known_pnl)).quantize(Decimal("0.01")))
        # An explicit read replaces only these two drafts. The flag uses the
        # fixed daily baseline, not the separate manual '~balance' formula.
        if calculate or same_balance:
            self.parameter_inputs["internal_balance"].clear()
        if calculate:
            self.parameter_inputs["daily_pnl"].clear()
        if not same_balance:
            if calculate:
                self.parameter_inputs["internal_balance"].setText(str(value))
                self._balance_ready_body = str(value)
            else:
                self._fill_internal_balance(value)
        if pnl is not None and not same_pnl:
            self.parameter_inputs["daily_pnl"].setText(str(pnl))
            self._pnl_ready_text = str(pnl)
        changed = not same_balance or not same_pnl
        balance_audit.sample(self, value, pnl if pnl is not None else known_pnl,
                             changed, baseline=record is not None)
        self._set_day_start_button_state("ready" if pnl is not None and not same_pnl else "idle")
        self._set_balance_button_state("ready" if changed else "idle")
        if not changed:
            self._set_balance_button_state("idle")
            text = ("已重新讀取並計算，餘額與每日盈虧皆無變動，不需更新。"
                    if calculate else self.BALANCE_SAME_NOTE)
        elif calculate:
            if same_balance:
                text = f"已重新計算每日盈虧 {pnl:+,.2f}，場內餘額無變動。按打勾寫回試算表。"
            elif same_pnl:
                text = f"已讀取場內餘額 {value:,.2f}，每日盈虧無變動。按打勾寫回試算表。"
            else:
                text = (f"已讀取餘額 {value:,.2f}，算出今日盈虧 {pnl:+,.2f}。"
                        "按打勾寫回試算表。")
        else:
            text = f"已讀取場內餘額 {value:,.2f}。按打勾寫回試算表。"
        if before_start is None and record is not None:
            text = (f"今天初始餘額已設為 {record[0]:,.2f}。"
                    "之後按此按鈕即可重讀餘額、計算今日盈虧。"
                    + ("本次結果請按打勾寫回試算表。" if changed else "目前數值不需更新。"))
        fields = {}
        if not same_balance:
            fields["internal_balance"] = value
        if pnl is not None and not same_pnl:
            fields["daily_pnl"] = pnl
        self._balance_write_note_pending = (dict(context=self._balance_context(), origin=origin, fields=fields,
                                                 balance=value, pnl=pnl) if fields else None)
        card = self._close_followup_card() or self._closed_result_card()
        if card is not None and card.get("balance_recovery_pending"):
            before = decimal_value(card.get("balance_before_retry"))
            if before is None:
                before = self._sheet_internal_balance()
            if before is not None and abs(before - value) >= Decimal("0.01"):
                self._balance_read_message = "已讀到更新後的場內餘額，正在自動寫回並讀回確認。"
                if getattr(self, "_balance_reentry_pending", None):
                    # 「重新讀取後繼續進場」 does not go on from here: never
                    # leave it waiting (every 填入 would say 正在讀取餘額).
                    self._cancel_balance_reentry()
                    self._balance_read_message += "完成後請再按一次「填入兩邊」。"
                self._publish_balance_note(origin, self._balance_read_message)
                card["expected_recovery_balance"] = str(value)
                expected_pnl = pnl if pnl is not None else (known_pnl or Decimal("0")) + (value - (sheet if sheet is not None else before))
                card["expected_recovery_pnl"] = str(expected_pnl)
                self._after_close_notify_at = time.monotonic()
                self._after_close_notify_context = self._trade_settings_context()
                self._after_close_notify_value = value
                if origin == "sync":
                    manager = self._sheet_balance_sync_manager
                    manager.balance_ready(value, expected_pnl, changed)
                    if not changed and self._cash_reference_values() == (value, expected_pnl):
                        self._send_after_close_summary()
                    return
                # Written back automatically: no 「按打勾寫回」 check left.
                self._set_day_start_button_state("idle")
                self._set_balance_button_state("idle")
                # Its own two values (what the card then waits to read back),
                # not whatever else stands in the boxes.
                cash = {"internal_balance": value}
                if expected_pnl != known_pnl:
                    cash["daily_pnl"] = expected_pnl
                self._update_cash_by_itself(cash)
                return
        if origin == "sync":
            self._sheet_balance_sync_manager.balance_ready(value, pnl, changed)
            return
        self._balance_read_message = text
        if same_balance or calculate:
            # The bottom line stayed at 「讀取場內…餘額中……」 after the read
            # was over. (A new balance that was only filled in has its own
            # line from _fill_internal_balance.)
            self.log(text.replace("\n", " "))
        self._publish_balance_note(origin, text, duration=2500 if text == self.BALANCE_SAME_NOTE else 3500)
        self._continue_balance_reentry()

    # ---- 今天的初始餘額 → 每日獲利/虧損 ---------------------------------------
    def _trading_day_now(self) -> str:
        """Same day change as the log divider: after 休市 (06:00 / 07:00)."""
        settings = self.store.data.get("ui", {}).get("trading_day_separator", {}) or {}
        day, _season, _hour = trading_day_key(
            datetime.now().astimezone(),
            summer_reset_hour=int(settings.get("summer_reset_hour", 6)),
            winter_reset_hour=int(settings.get("winter_reset_hour", 7)),
        )
        return day

    def _refresh_balance_audit(self):
        from .balance_audit import payload, display
        from .waiting_text import set_waiting_label
        text, color = display(payload(self))
        set_waiting_label(self.balance_audit_label, text)
        self.balance_audit_label.setStyleSheet(f"color:{color};font-size:10px;")
        self._refresh_position_status()

    def _refresh_position_status(self) -> None:
        """Every second, and at once on a 方案 switch."""
        label = getattr(self, "position_status_label", None)
        if label is None:
            return
        from . import position_status
        try:
            self.position_status_value = value = position_status.status(self)
            text = position_status.main_html(value)
        except Exception:
            self.position_status_value, text = None, ""   # display only: never in the way
        if label.text() != text:
            label.setText(text)
        bar = getattr(self, "live_pnl_bar", None)
        if bar is not None and hasattr(bar, "set_held"):
            bar.set_held(value["held"] if self.position_status_value else False)
        panel = getattr(self, "side_panel", None)
        if panel is not None and hasattr(panel, "show_position_status"):
            panel.show_position_status()

    def _refresh_operation_controls(self):
        from .operation_state import refresh
        if getattr(self, "_pending_direction", None) is not None:
            self._apply_pending_direction()
        restoring = bool(self.__dict__.get('_operation_enabled'))
        if not refresh(self) and restoring:
            self._refresh_trade_settings_enabled()
            self._refresh_auto_option_dependencies()

    def _day_start_record(self):
        """(初始餘額, 記錄時間) of today's trading day, or None."""
        record = self.store.data.get("ui", {}).get("day_start_balance")
        if not isinstance(record, dict) or record.get("day") != self._trading_day_now():
            return None
        try:
            return Decimal(str(record["value"])), str(record.get("at", ""))
        except (KeyError, InvalidOperation, ValueError):
            return None

    def _internal_account(self, config=None) -> str:
        """The account 場內 is bound to, 「cTrader 1234567」 ("" = not known)."""
        try:
            if config is None:
                config, platform = self.store.data, self.internal_platform.currentText()
            else:
                platform = str((config.get("ui") or {}).get("internal_platform", "") or "")
            saved = (config.get("platforms") or {}).get(platform) or {}
            number = str((saved.get("account_number") or {}).get("internal", "") or "").strip()
            if not number and "MT5" in platform.upper():
                match = re.match(r"\s*(\d+)", str((saved.get("window_title") or {}).get("internal", "") or ""))
                number = match.group(1) if match else ""
            return f"{platform} {number}" if number else ""
        except Exception:
            return ""

    # ---- 同一個方案換了帳號 (2026-12-30): today's 初始餘額 is the account's
    # before. LAB never decides by itself that a new account starts at its
    # balance of now - it may have lost today already, and 每日最大虧損 would
    # let the next trade through. The balance is written and checked as
    # always; then it asks, once per change of account.
    def _day_start_of_other(self) -> bool:
        """Today's 初始餘額 was recorded for another account than the one 場內
        is bound to now. (A record without an account and the 「測試」 方案
        count as before.)"""
        if is_test_profile(self.profiles.active_name):
            return False
        record = self.store.data.get("ui", {}).get("day_start_balance")
        if self._day_start_record() is None or not isinstance(record.get("account"), str) or not record["account"]:
            return False
        return self._internal_account() not in ("", record["account"])

    def _known_day_start(self, account: str):
        """The 初始餘額 already recorded today for this account - before this
        方案 changed to another one, or in another 方案. None = none, or not
        the same everywhere."""
        records, active = [], self.profiles.active_name
        for name in self.profiles.names():
            if name != active and is_test_profile(name):
                continue
            try:
                ui = (self.store.data if name == active else self.profiles.load_profile(name)).get("ui") or {}
            except Exception:
                continue
            others = ui.get("day_start_others")
            records += [ui.get("day_start_balance"), *(others if isinstance(others, list) else ())]
        today = self._trading_day_now()
        found = {decimal_value(one.get("value")) for one in records
                 if isinstance(one, dict) and one.get("day") == today and one.get("account") == account}
        return found.pop() if len(found) == 1 else None

    def _use_known_day_start(self) -> bool:
        """場內餘額 was read for another account than today's 初始餘額 is of:
        use the one it has already. False = it stays as it is, and is asked
        about once this read is over (see _offer_new_account_start)."""
        if not self._day_start_of_other():
            return False
        known = self._known_day_start(self._internal_account())
        if known is None:
            return False
        self._record_day_start(self.profiles.active_name, known)
        self._flash_with_phone(f"場內換了帳號，今天初始餘額改用這個帳號今天記過的 {known:,.2f}", 4000)
        return True

    def _new_account_key(self):
        return self.profiles.active_name, self._internal_account(), self._trading_day_now()

    def _new_account_question_due(self) -> bool:
        pending = getattr(self, "_new_account_pending", None)
        return pending is not None and pending["key"] == self._new_account_key() and self._day_start_of_other()

    def _ask_new_account_later(self, value) -> None:
        """Ask when nothing is running any more: a question in the middle of
        the read kept 平倉 and 休市平倉 waiting for its answer."""
        key = self._new_account_key()
        if key in self.__dict__.setdefault("_new_account_asked", set()):
            return
        waiting = getattr(self, "_new_account_pending", None) is not None
        self._new_account_pending = {"key": key, "value": value, "until": time.monotonic() + 180}
        if not waiting:
            QTimer.singleShot(300, self, self._offer_new_account_start)

    def _cash_busy(self) -> bool:
        """Something is being read, written, entered or closed right now."""
        manager = getattr(self, "_sheet_balance_sync_manager", None)
        return bool(not self.can_update() or self._trade_settings_busy or self._close_followup_live()
                    or self._fill_task_lock.locked() or (manager is not None and manager.busy)
                    or any(getattr(self, name, None) for name in (
                        "_sheet_read_pending", "_balance_read_running", "_balance_reentry_pending",
                        "_margin_wait_token")))

    def _offer_new_account_start(self) -> None:
        pending = getattr(self, "_new_account_pending", None)
        if pending is None:
            return
        due, late = self._new_account_question_due(), time.monotonic() > pending["until"]
        if not due or late:
            self._new_account_pending = None
            if due:
                self._tell_day_end_left(pending)
            return
        value, cash = pending["value"], self._cash_reference_values()
        shown = cash[0]
        # (LAB leaves the balance in its box when a sheet at its goal is
        # read: the number that stands on the sheet waits for nothing)
        draft = any(text and (there is None or decimal_value(text) != there) for text, there in (
            (self.parameter_inputs[key].text().strip(), there)
            for key, there in zip(("internal_balance", "daily_pnl"), cash)))
        if draft:       # a read by hand: its check is to be pressed first
            pending["until"] = time.monotonic() + 180
        if (draft or self._cash_busy() or QApplication.activeModalWidget() is not None
                or shown is None or abs(Decimal(str(shown)) - value) >= Decimal("0.01")):
            QTimer.singleShot(300, self, self._offer_new_account_start)
            return
        self._new_account_pending = None
        self._new_account_asked.add(pending["key"])
        if self._ask_new_account_day_start(value, self._day_start_record()[0]):
            self._set_new_account_start(pending["key"], value)
            return
        text = ("今日盈虧目前還是用前一個帳號的初始餘額算的。\n"
                "請到設定把「今天初始餘額」改成這個帳號今天開始時的餘額，再重新讀取。")
        self.log(text.replace("\n", ""))
        self._flash_with_phone(text, 6000)
        if pending["key"] == self._new_account_key():
            self._tell_day_end_left(pending)

    def _tell_day_end_left(self, pending) -> None:
        """今日達標／虧滿 waited for the answer: told now if it still stands."""
        kind, tell = pending.get("tell", ("", None))
        if kind and self._daily_end_kind(self._balance_range_warning_detail()) == kind:
            tell()

    def _set_new_account_start(self, key, value) -> None:
        """「還沒」: value was its 初始餘額 of today. A close while the question
        was open counts from it (never written over with the old balance)."""
        if key != self._new_account_key() or not self._day_start_of_other():
            self._new_account_asked.discard(key)         # another 方案 or account now: ask again there
            return
        if self._cash_busy():
            QTimer.singleShot(300, self, lambda: self._set_new_account_start(key, value))
            return
        self._record_day_start(self.profiles.active_name, value)
        balance, pnl = self._cash_reference_values()
        today = None if balance is None else (Decimal(str(balance)) - value).quantize(Decimal("0.01"))
        if today is not None and pnl != today:
            self._update_cash_by_itself({"daily_pnl": today})

    def _ask_new_account_day_start(self, value, before) -> bool:
        """True = nothing closed on this account today: it starts at value."""
        box = QMessageBox(self)
        box.setWindowTitle("今天的初始餘額")
        box.setProperty("phoneDialog", True)
        box.setIcon(QMessageBox.Question)
        box.setText(f"場內換成另一個帳號了，目前場內餘額：{value:,.2f}\n"
                    f"今天的初始餘額 {before:,.2f} 是前一個帳號的。\n"
                    "這個帳號今天平倉過了嗎？")
        traded = box.addButton("平倉過了，我自己設定初始餘額", QMessageBox.RejectRole)
        fresh = box.addButton(f"還沒，以 {value:,.2f} 為起點，今日盈虧 0.00", QMessageBox.AcceptRole)
        box.setDefaultButton(traded)
        box.exec()
        return box.clickedButton() is fresh

    def _day_start_tooltip(self) -> str:
        if getattr(self, "_day_start_button_state", "idle") == "ready":
            return "按一下更新寫回試算表"
        record = self._day_start_record()
        if record is None:
            return "今天還沒有初始餘額：休市後第一次讀取場內餘額時會問你"
        if self._day_start_of_other():
            return ("今天的初始餘額還是前一個帳號的：請到設定改成這個帳號的"
                    if self._new_account_key() in getattr(self, "_new_account_asked", ())
                    else "場內換了帳號，今天的初始餘額還是前一個帳號的：按一下讀取，會問你")
        value, at = record
        return (f"今天初始餘額 {value:,.2f}（{at} 記錄）\n"
                "按一下：目前餘額 − 初始餘額，填入每日獲利/虧損")

    def _maybe_record_day_start(self, value, how: str = "讀到", last=None,
                                *, fill_pnl: bool = True, notify: bool = True) -> None:
        """First 場內餘額 of the trading day (read / typed / opening platforms).
        - 每日獲利/虧損 already changed today → 初始餘額 = 餘額 − 每日獲利/虧損;
        - same as the sheet's last 場內餘額 (nothing happened since 休市)
          → it is today's 初始餘額, recorded with a 快訊;
        - different (e.g. a position closed after 休市) → ask which one.
        Recording fills 每日獲利/虧損 (0 or the difference) with a check;
        pressing the check writes it like 「更新」."""
        if self._day_start_record() is not None:
            return
        value = Decimal(str(value)).quantize(Decimal("0.01"))
        self._day_start_asked_balance = value
        if self._day_marked("pnl_changed_day"):
            pnl = self._current_daily_pnl()
            self._record_day_start(self.profiles.active_name, value - pnl)
            if notify:
                self._flash_with_phone(f"已記今天初始餘額 {value - pnl:,.2f}"
                                       f"（場內餘額 {value:,.2f} − 每日獲利/虧損 {pnl:+,.2f}）", 4000)
            return
        if last is None:
            last = self._sheet_internal_balance()
        last = None if last is None else Decimal(str(last)).quantize(Decimal("0.01"))
        if last is None or abs(last - value) < Decimal("0.01"):
            self._record_day_start(self.profiles.active_name, value)
            if notify:
                self._flash_with_phone(f"已記今天初始餘額 {value:,.2f}，每日獲利/虧損歸零（按打勾寫回）", 4000)
        else:
            chosen = self._ask_overnight_day_start(how, value, last)
            if chosen is None:
                return                          # closed without choosing: ask next time
            self._record_day_start(self.profiles.active_name, chosen)
        if fill_pnl:
            self._fill_pnl_from_day_start(value)

    def _ask_overnight_day_start(self, how, value, last):
        """The first 場內餘額 after 休市 differs from the sheet's last one:
        which is today's 初始餘額? None = closed without choosing."""
        diff = value - last
        box = QMessageBox(self)
        box.setWindowTitle("今天的初始餘額")
        box.setProperty("phoneDialog", True)
        box.setIcon(QMessageBox.Question)
        box.setText(f"休市後第一次{how}場內餘額：{value:,.2f}\n"
                    f"試算表上次的場內餘額：{last:,.2f}（差 {diff:+,.2f}）\n"
                    "請選擇今天計算盈虧的起點。\n"
                    "選擇不同起點，會影響今日盈虧。")
        use_last = box.addButton(f"以 {last:,.2f} 為起點，今日盈虧 {diff:+,.2f}", QMessageBox.AcceptRole)
        use_value = box.addButton(f"以 {value:,.2f} 為起點，今日盈虧 0.00", QMessageBox.RejectRole)
        box.setDefaultButton(use_last)
        box.exec()
        clicked = box.clickedButton()
        if clicked is use_last:
            return last
        if clicked is use_value:
            return value
        return None

    def _day_marked(self, key: str, config=None) -> bool:
        ui = (self.store.data if config is None else config).get("ui", {}) or {}
        return ui.get(key) == self._trading_day_now()

    def _mark_day(self, key: str, name: str | None = None) -> None:
        """Remember 「today」 for this 方案 (kept across restarts)."""
        name = name or self.profiles.active_name
        day = self._trading_day_now()
        if name == self.profiles.active_name:
            ui = self.store.data.setdefault("ui", {})
            if ui.get(key) == day:
                return
            ui[key] = day
            self.store.save()
            self.profiles.save_profile(name, self.store.data)
        else:
            config = self.profiles.load_profile(name)
            if config.setdefault("ui", {}).get(key) == day:
                return
            config["ui"][key] = day
            self.profiles.update_other_profile(name, config)

    MANUAL_CASH_KEY = "manual_cash_day"
    MANUAL_CASH_NOTE = "今天的場內餘額／每日獲利虧損是你手動輸入的，所以沒有自動更新；要改回照算的，按場內餘額旁的旗子。"

    def _manual_cash_today(self, name: str | None = None, config=None) -> bool:
        """手動模式: today the user typed 場內餘額 / 每日獲利虧損 and pressed
        更新. Until the flag is pressed (or the trading day changes) nothing
        automatic re-calculates or writes those two values."""
        try:
            if config is None and name and name != self.profiles.active_name:
                config = self.profiles.load_profile(name)
            return self._day_marked(self.MANUAL_CASH_KEY, config)
        except Exception:
            return False

    def _end_manual_cash(self) -> None:
        """The flag was pressed: back to 「目前餘額 − 初始餘額」."""
        ui = self.store.data.setdefault("ui", {})
        if ui.get(self.MANUAL_CASH_KEY):
            ui[self.MANUAL_CASH_KEY] = ""
            self.store.save()
            self.profiles.save_profile(self.profiles.active_name, self.store.data)
            self.log("已按旗子：今天改回照算的餘額與每日盈虧，自動更新恢復。")

    def _current_daily_pnl(self) -> Decimal:
        value = getattr(getattr(self, "instruction", None), "daily_pnl", None)
        try:
            return Decimal(str(value if value is not None else 0)).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            return Decimal("0.00")

    def _after_parameters_written(self, payload) -> None:
        """After 交易參數 were written and read back:
        - 每日獲利/虧損 written → remember it changed today;
        - no 初始餘額 yet and typed by hand: 餘額 + 每日獲利/虧損 together →
          初始餘額 = 餘額 − 每日獲利/虧損; 餘額 only → same rule as a read
          (compared with the sheet's 場內餘額 before this update)."""
        values = payload.get("values", {}) or {}
        from .balance_audit import verify
        verify(self)
        if payload.get("by_hand") and "expected_sl_points" in values:
            self.__dict__.get("_next_sl_sync_failures", {}).pop(self.profiles.active_name, None)
            card = self._close_followup_card()
            if card is not None:
                card["next_sl_status"] = "unchanged"
                self._record_close_card(card)
        pending = getattr(self, "_balance_write_note_pending", None)
        if pending is not None:
            if pending["context"] != self._balance_context():
                self._balance_write_note_pending = None
            elif all(decimal_value(values.get(key)) == value for key, value in pending["fields"].items()):
                self._balance_write_note_pending = None
                text = f"試算表已更新並讀回確認：餘額 {pending['balance']:,.2f}"
                if pending["pnl"] is not None:
                    text += f"，今日盈虧 {pending['pnl']:+,.2f}"
                self._publish_balance_note(pending["origin"], text + "。")
        if "daily_pnl" in values:
            self._mark_day("pnl_changed_day")
        if (payload.get("by_hand") and not payload.get("from_flag")
                and ("internal_balance" in values or "daily_pnl" in values)):
            self._mark_day(self.MANUAL_CASH_KEY)
            self._publish_balance_note(
                self._note_origin(),
                "已改用你輸入的數值：今天不再用初始餘額重算每日盈虧"
                "（平倉後仍會加上那一筆的盈虧）；"
                "要改回照算的，按場內餘額旁的旗子。", duration=5500)
        if not payload.get("by_hand") or self._day_start_record() is not None:
            return
        balance = decimal_value(values.get("internal_balance"))
        if balance is None:
            return
        balance = balance.quantize(Decimal("0.01"))
        if "daily_pnl" in values:
            pnl = decimal_value(values.get("daily_pnl"))
            if pnl is None:
                return
            start = balance - pnl.quantize(Decimal("0.01"))
            self._record_day_start(self.profiles.active_name, start)
            self._flash_with_phone(f"已記今天初始餘額 {start:,.2f}"
                                   f"（場內餘額 {balance:,.2f} − 每日獲利/虧損 {pnl:+,.2f}）", 4000)
            return
        if balance == getattr(self, "_day_start_asked_balance", None):
            return                      # just handled when it was read
        last = decimal_value((payload.get("previous") or {}).get("internal_balance"))
        self._maybe_record_day_start(balance, "輸入", last)

    def _record_day_start(self, name: str, value) -> None:
        record = {"day": self._trading_day_now(), "value": str(value),
                  "at": datetime.now().strftime("%m/%d %H:%M")}

        def keep(ui, account):
            # The accounts before keep theirs of today (bound back: used again).
            record["account"] = account
            others = ui.get("day_start_others")
            others = [one for one in (*(others if isinstance(others, list) else ()), ui.get("day_start_balance"))
                      if isinstance(one, dict) and one.get("day") == record["day"]
                      and isinstance(one.get("account"), str) and one["account"] not in ("", account)]
            ui["day_start_balance"] = record
            ui["day_start_others"] = list({one["account"]: one for one in others}.values())[-10:]

        if name == self.profiles.active_name:
            keep(self.store.data.setdefault("ui", {}), self._internal_account())
            self.store.save()
            self.profiles.save_profile(name, self.store.data)
        else:
            config = self.profiles.load_profile(name)
            keep(config.setdefault("ui", {}), self._internal_account(config))
            self.profiles.update_other_profile(name, config)
        if name == self.profiles.active_name:
            self._set_balance_button_state(getattr(self, "_balance_button_state", "idle"))
        self.log(f"已記錄方案「{name}」今天的初始餘額 {value}")

    def fill_pnl_from_day_start(self, origin: str = "main") -> None:
        """旗子→: read the 場內餘額 again, then 每日獲利/虧損 = 目前 − 初始.
        After filling it shows a check; pressing the check is 「更新」.
        origin "main" / "side" / "phone" (phone: problems are raised so the
        phone shows them)."""
        self._pnl_flag_origin = origin
        def tell(text):
            if origin == "phone":
                raise ValueError(text)
            self._publish_balance_note(origin, text, duration=3000)   # the phone sees it too
        if self._close_followup_live():
            tell(self.CLOSE_FOLLOWUP_NOTE)
            return
        if getattr(self, "_day_start_button_state", "idle") == "ready":
            self._set_day_start_button_state("idle")
            if getattr(self, "_balance_button_state", "idle") == "ready":
                self._set_balance_button_state("idle")   # 更新 writes both
            self._press_pnl_update()
            return
        if self._day_start_record() is None:
            tell("今天還沒有初始餘額，先按場內餘額的讀取鍵")
            return
        self._end_manual_cash()              # the flag: back to 「目前 − 初始」
        if self.internal_platform.currentText() in ("cTrader", "MT5"):
            self._pnl_from_start_pending = True
            self.read_internal_balance(origin)
            return
        # Platform cannot be read: use the number in the 場內餘額 box.
        _tilde, minus, body = self._split_balance_prefix(
            self.parameter_inputs["internal_balance"].text())
        try:
            current = Decimal(without_commas(body))
        except (InvalidOperation, ValueError):
            tell("請先填入場內餘額")
            return
        self._fill_pnl_from_day_start(-current if minus else current)

    def _fill_pnl_from_day_start(self, current) -> None:
        record = self._day_start_record()
        if record is None:
            return
        start, _at = record
        diff = (Decimal(str(current)) - start).quantize(Decimal("0.01"))
        entry = self.parameter_inputs["daily_pnl"]
        entry.setText(str(diff))
        if self.isVisible() and not self.isMinimized():
            entry.setFocus()
        self._pnl_ready_text = str(diff)
        self._set_day_start_button_state("ready")
        origin = getattr(self, "_pnl_flag_origin", "main")
        # Shown where the flag was pressed (side panel or main window), and
        # always on the phone too.
        self._publish_balance_note(
            origin, f"今日盈虧 {diff:+,.2f}＝目前餘額 {Decimal(str(current)):,.2f}－初始餘額 {start:,.2f}。按打勾寫回試算表。",
            duration=3500)
        self.log(f"每日獲利/虧損 = 目前餘額 {current} − 初始餘額 {start} = {diff}；"
                 "按打勾即可更新寫回試算表。")

    def _press_pnl_update(self) -> None:
        """Same as Enter in 每日獲利/虧損 (「更新」)."""
        self.parameter_inputs["daily_pnl"].returnPressed.emit()

    def _set_day_start_button_state(self, state: str) -> None:
        self._day_start_button_state = state
        if state == "ready":
            self._set_balance_button_state("ready")
        panel = getattr(self, "side_panel", None)
        # Main window and 側邊快捷 show the same flag / check.
        for button in (getattr(self, "day_start_button", None),
                       getattr(panel, "day_start_button", None) if panel is not None else None):
            if button is None:
                continue
            button.hide()  # its action now lives on the balance read/check button
            if state == "ready":
                button.setIcon(themed_icon("check", "#7fd6a4", 14))
            else:
                button.setIcon(themed_icon("flag-start", "#9a90b0", 14))
            button.setToolTip(self._day_start_tooltip())

    def _pnl_text_edited(self, text: str) -> None:
        if (getattr(self, "_day_start_button_state", "idle") == "ready"
                and str(text).strip() != getattr(self, "_pnl_ready_text", None)):
            self._set_day_start_button_state("idle")

    BALANCE_SAME_NOTE = "場內餘額跟試算表一樣，沒有更新"

    def _sheet_internal_balance(self):
        """The 場內餘額 last read from this 方案's sheet (None if unknown)."""
        item = getattr(self, "instruction", None)
        value = getattr(item, "internal_balance", None) if item is not None else None
        if value is None:
            state = getattr(getattr(self, "account_ruler", None), "state", None)
            value = getattr(state, "balance", None)
        try:
            return None if value is None else Decimal(str(value)).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            return None

    def _note_origin(self) -> str:
        """Where a 快訊 caused by the user's last action goes: the side panel
        when it was used last (e.g. 方案 switched there), else the main window."""
        return "side" if getattr(self, "_side_last_origin", False) is True else "main"

    def _show_sheet_busy(self, text: str) -> None:
        """Google 試算表 does not answer and is tried on for a few seconds: said
        at once (record, 快訊, phone), so the wait is not taken for a hang."""
        self._append_log(text)
        self._flash_with_phone(text, 5000, logged=True, floating=True)

    def _flash_with_phone(self, text: str, duration: int, *, phone_ms: int | None = None,
                          **options) -> None:
        """A computer 快訊 the phone shows too: every notice on the computer
        reaches the phone (使用者 2026-12-08). 已複製 stays on its own device."""
        flash_toast(self, text, duration, **options)
        self._publish_balance_note("phone", text, duration=phone_ms or duration)

    def _toast_host(self, origin: str):
        """快訊 where the user pressed: the side panel when it was pressed there."""
        panel = getattr(self, "side_panel", None)
        return panel if origin == "side" and panel is not None and panel.isVisible() else self

    def _show_balance_same_note(self, origin: str, value) -> None:
        self.log(f"讀到的場內餘額 {value} 跟試算表一樣，沒有填入、沒有更新。")
        self._publish_balance_note(origin, self.BALANCE_SAME_NOTE, duration=2500)

    def _publish_balance_note(self, origin: str, text: str, *, duration: int = 3500, notice=None) -> None:
        # The phone shows the same note (same look) from the next snapshot.
        note = getattr(self, "balance_same_note", None) or {"id": 0}
        self.balance_same_note = {"id": int(note.get("id", 0)) + 1, "text": text,
                                  "duration": duration}
        if notice:
            self.balance_same_note["notice"] = notice
        if origin == "phone":
            return
        panel = getattr(self, "side_panel", None)
        host = panel if origin == "side" and panel is not None and panel.isVisible() else self
        flash_toast(host, text, duration)

    def _fill_internal_balance(self, value) -> None:
        """Keep any 「~」「−」 the user already chose in front of the number."""
        entry = self.parameter_inputs["internal_balance"]
        tilde, minus, _old = self._split_balance_prefix(entry.text())
        entry.setText(("~" if tilde else "") + ("-" if minus else "") + str(value))
        if self.isVisible() and not self.isMinimized():
            entry.setFocus()
        self.log(f"已填入場內餘額 {value}；按打勾即可更新寫回試算表。")
        self._balance_ready_body = str(value)
        self._set_balance_button_state("ready")

    def close_both_from_side_panel(self) -> None:
        # Its confirmations appear beside the side panel (side_origin_panel).
        current = getattr(self, '_close_selection_dialog', None)
        if current is not None and current.isVisible():
            current.reject()
            return
        self._side_last_origin = True
        self._side_action_active = True
        try:
            self.close_both_sides()
        finally:
            self._side_action_active = False

    def _emit_single_platform_empty(self, label, role, platform) -> None:
        """Worker: the bound account has no position at all, so a 單邊
        position tracked there has closed. The GUI thread ends it (after the
        close operation, as for any read that finishes during it)."""
        name = label.rsplit("｜", 1)[0] if "｜" in label else self.profiles.active_name
        target = dict(getattr(getattr(self, "single_live", None), "targets", {})).get(name)
        if target and target.get("role") == role and target.get("platform") == platform:
            self.signals.single_live_check.emit({"profile": name, "ticket": target["ticket"],
                                                 "positions": [], "role": role, "platform": platform})

    def _close_countdown(self, plan, seconds: float, phone: bool):
        """其他裝置 on the other side: checks first (window bound, something
        to close), count down like 倒數進場, return before_click for zero."""
        from .close_both import NOTHING_TO_CLOSE, ctrader_position_text, verify_ctrader_account
        role, label, platform = plan[0][:3]
        context = plan[0][4] if len(plan[0]) > 4 else None
        main = _bound_broker_main(context or self, platform, role)
        if platform == "cTrader":
            verify_ctrader_account(self.windows, main, (context or self).store.data, role)
            caption = ctrader_position_text(main)
            if caption and NOTHING_TO_CLOSE.search(caption):
                self._emit_single_platform_empty(label, role, platform)
                raise AutomationError(f"{label} cTrader 沒有持倉，沒有倒數，也沒有平倉。")
        else:
            from types import SimpleNamespace
            automation = (SimpleNamespace(config=context.store.data, windows=self.windows, emergency=self.emergency)
                          if context is not None else self.automation)
            port = DemoUiBrokerPort(automation, self.log)
            if not port.snapshot_positions(platform, role, allow_pending_orders=True):
                self._emit_single_platform_empty(label, role, platform)
                raise AutomationError(f"{label} {platform} 沒有持倉，沒有倒數，也沒有平倉。")
        hint = self.signals.operation_hint_text.emit
        stop = self.emergency.event
        if phone:
            server = getattr(getattr(self, "remote_controller", None), "server", None)
            waited = time.monotonic() + 60
            while not getattr(server, "pip_active", False):
                hint("等手機開好子母畫面再開始倒數｜按 ESC 或右鍵取消")
                if stop.wait(0.1):
                    self.emergency.guard()
                if time.monotonic() > waited:
                    raise AutomationError("手機子母畫面 60 秒內沒有開好，已取消，沒有平倉。")
        deadline = time.monotonic() + seconds
        self.entry_countdown_label = "倒數平倉"
        self.entry_countdown_phone = phone
        self.entry_countdown_deadline = deadline

        def show(remaining: float) -> None:
            hint(f"倒數平倉｜{remaining:.1f} 秒後按{label}平倉；按 ESC 或右鍵取消")

        while deadline - time.monotonic() > self.ENTRY_CLICK_LEAD:
            show(deadline - time.monotonic())
            if stop.wait(0.1):
                self.emergency.guard()

        def before_click() -> None:
            # Window focused, confirm / menu ready: click at zero.
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                show(remaining)
                if stop.wait(min(0.1, remaining)):
                    self.emergency.guard()
        return before_click

    @timed_operation("兩邊平倉")
    def _run_close_both(self, plan, countdown: float = 0, phone: bool = False,
                        rest: bool = False) -> None:
        results = []
        # For the result notice: one side only (無 / 其他裝置) and phone push.
        self._close_both_sides_shown = len(plan)
        self._close_half_pushed, self._close_press_at = set(), time.monotonic()
        self._close_both_phone = phone
        self._close_both_rest = rest
        scopes = {(entry[1].rsplit("｜", 1)[0] if "｜" in entry[1] else self.profiles.active_name,
                   entry[0], entry[2]) for entry in plan}
        self._close_both_target_tickets = {
            (name, str(target["ticket"]))
            for name, target in dict(getattr(getattr(self, "single_live", None), "targets", {})).items()
            if (name, target.get("role"), target.get("platform")) in scopes}
        self._close_both_target_roles = {
            (name, str(target["ticket"])): target.get("role")
            for name, target in dict(getattr(getattr(self, "single_live", None), "targets", {})).items()
            if (name, str(target["ticket"])) in self._close_both_target_tickets}
        for ticket,target in dict(getattr(getattr(self,"_live_pnl_monitor",None),"_targets",{})).items():
            name=target.get("profile");role=target.get("mt5_role","external")
            if (name,role,"MT5") in scopes:
                key=(name,str(ticket));self._close_both_target_tickets.add(key)
                self._close_both_target_roles[key]=role
        try:
            try:
                before_click = (self._close_countdown(plan, countdown, phone)
                                if countdown and plan else None)
            except EmergencyStopped as stopped:
                stopped._nothing_closed = True     # in the countdown: no close key yet
                raise
            self._run_close_both_sides(plan, results, before_click)
        finally:
            from .close_both import close_result_status
            if not any(close_result_status(line) == "closed" for line in results):
                self._close_both_at = -1e9
                self._close_both_result_profiles = []
                self._close_both_closed_tickets = set()
            self.entry_countdown_deadline = None
            self.entry_countdown_phone = False
            self.entry_countdown_label = "倒數進場"

    def _run_close_both_sides(self, plan, results, before_click=None) -> None:
        """Each 方案 both sides or neither (使用者 2026-12-22; close_together)."""
        from .close_both import close_groups, close_sides, close_together
        from .mouse_guard import PhysicalMouseGuard
        aliases = getattr(self, "_close_account_aliases", {})

        def account(entry):
            data = (entry[4] if len(entry) > 4 and entry[4] is not None else self).store.data
            bound = data.get("platforms", {}).get(entry[2], {})
            number = bound.get("account_number", {}).get(entry[0], "")
            if not number:      # MT5: only its window title has the number
                title = re.search(r"\d{5,}", str(bound.get("window_title", {}).get(entry[0], "")))
                number = title.group() if title else ""
            return (entry[2], str(number)) if number else None

        def half(entry, text, waiting) -> None:
            from .close_both import _side_state, short_reason
            side = f"{entry[1]} {entry[2]}"
            line = (f"{side} 按了平倉但讀不到有沒有平掉，另一邊先等它的結果；請看一下平台。"
                    if waiting and _side_state(text) == "pressed" else
                    f"{side} 按了平倉但還沒平掉，另一邊先不平，等它平掉才接著平；請看一下平台。" if waiting else
                    f"{side} 還沒平（{short_reason(text)}），正在再試，請看一下平台。")
            self.log(f"兩邊平倉：{line}")
            self.signals.operation_hint_text.emit(
                f"{side} 還沒平，" + ("先等它平掉" if waiting else "正在再試") + "｜完成前不能停止")
            self.signals.close_half.emit(line)
        done = {}                               # label -> result text
        sides = close_sides(plan, account, aliases)
        for group in close_groups(plan, account, aliases):
            try:
                self.emergency.guard()
                close_together(
                    group, done, check=lambda entry: self._close_one_side(entry, check=True),
                    press=lambda entry, prepared: self._close_one_side(
                        entry, prepared=prepared, before_click=before_click),
                    mouse=lambda: PhysicalMouseGuard(self.emergency), half=half,
                    look=lambda entry: self._close_one_side(entry, look=True), sides=sides)
            except EmergencyStopped as stopped:
                from .close_both import close_result_status
                if (before_click is None and not getattr(self, "_close_both_rest", False)
                        and getattr(self.emergency, "committed", False) is not True
                        and not any(close_result_status(f"{label} {text}") == "closed"
                                    for label, text in done.items())):
                    # His own stop before any close key (every close key is
                    # committed first, and a stop after that is not taken):
                    # nothing was closed. It was told as 「結果待確認（請核對
                    # 平台）」 with a push, while the phone said 「已停止，沒有
                    # 平倉。」 (2026-12-26). Not with a countdown (cTrader's
                    # first key is pressed before it is committed there), and
                    # 休市平倉 keeps its result: it says that it will not come
                    # back by itself.
                    stopped._nothing_closed = True
                    raise
                results += [f"{entry[1]} {done[entry[1]]}" if entry[1] in done
                            else f"{entry[1]}：已緊急停止，沒有繼續。" for entry in plan]
                self.signals.close_both_result.emit("\n".join(results))
                raise
            except Exception as exc:
                for entry in group:
                    done.setdefault(entry[1], f"{entry[2]}：沒有完成——{exc}")
        for entry in plan:
            label, text = entry[1], done[entry[1]]
            results.append(f"{label} {text}")
            self.log(f"兩邊平倉：{label} {text}")
            for alias in aliases.get(label, []):
                results.append(f"{alias} {text}（共用帳戶，同一執行結果）")
        self.signals.close_both_result.emit("\n".join(results))

    def _close_one_side(self, entry, *, check=False, look=False, prepared=False, before_click=None, only=""):
        """check: can this side be closed right now ('' / 「無持倉」 / raises)?
        look: "closed" / "open" / "unknown", only read (nothing is brought up).
        Else close it: (result text, its 「平乾淨了嗎」 check or None).
        prepared: that check was passed a moment ago.
        only: the ticket of the one position that may be there (「平掉場內／
        場外」); anything else there and nothing is closed."""
        import pyautogui
        from .close_both import (close_ctrader, close_mt5, look_ctrader, look_mt5, missing_calibration,
                                 ready_ctrader, ready_mt5, verify_ctrader_account)
        role, label, platform, points = entry[:4]
        context = entry[4] if len(entry) > 4 else None

        def told(name, side=f"{label} {platform}") -> None:
            running = getattr(self.emergency, "committed", False) is True
            if name:
                text = (f"{side} 的平倉按鈕被「{name}」擋住，等它讓開"
                        + ("" if running else "｜按 ESC 或右鍵停止"))
                self.log(f"{'平倉' if only else '兩邊平倉'}：{text}")
            else:
                text = "正在平倉｜完成前不能停止" if running else self.OPERATION_HINT
            self.signals.operation_hint_text.emit(text)
        self.emergency.guard()
        clear = self.windows.close_click_guard(told)
        if check and platform != "cTrader" and missing_calibration(platform, points):
            raise AutomationError(missing_calibration(platform, points))
        main = _bound_broker_main(context or self, platform, role, display_only=True)
        data = (context or self).store.data
        pending = []
        if platform == "cTrader":
            verify_account = lambda window: verify_ctrader_account(self.windows, window, data, role)
            if check:
                return ready_ctrader(self.windows, main, verify_account, clear)
            if look:
                return look_ctrader(main, verify_account)
            from .demo_broker_port import recent_ctrader_has_position
            expected = (data.get("platforms", {}).get("cTrader", {})
                        .get("account_number", {}).get(role, ""))
            text = close_ctrader(self.windows, main, points, self.windows.list_windows,
                                 process_id_for_window, self.emergency,
                                 lambda x, y: pyautogui.click(x, y),
                                 before_click=before_click, verify_account=verify_account,
                                 confirm_later=pending, clear=clear, only_one=bool(only),
                                 focus_first=prepared or recent_ctrader_has_position(
                                     getattr(main, "handle", None), expected))
        else:
            # Both precheck and readback belong to this plan's
            # account, including a plan that is not on screen.
            from types import SimpleNamespace
            automation = SimpleNamespace(config=data, windows=self.windows, emergency=self.emergency)
            port = DemoUiBrokerPort(automation, self.log)
            seen = []

            def reader():
                positions = port.snapshot_positions(platform, role, _window=main, allow_pending_orders=True)
                if only and not seen and positions and [str(item.ticket) for item in positions] != [only]:
                    from .close_both import NOT_THAT_ONE
                    raise AutomationError(NOT_THAT_ONE.format(platform))
                seen.append(True)       # the first read is the one before the press
                return positions
            if check:
                return ready_mt5(self.windows, main, points, reader, clear)
            if look:
                return look_mt5(reader)
            text = close_mt5(
                self.windows, main, points, process_id_for_window,
                self.emergency, lambda x, y: pyautogui.click(x, y), pyautogui.press,
                read_positions=reader, before_click=before_click, confirm_later=pending,
                clear=clear, tab_ready=prepared, only_one=bool(only))
        return text, (pending[0] if pending else None)

    def _show_close_half(self, text: str) -> None:
        """One side closed, the other not yet: known at once, not at the end."""
        # 休市平倉 comes back every minute: the same words are pushed once.
        # The other side is closed and this one is not: the result of the same
        # press says nothing new then and is not pushed again (one notice,
        # 使用者 2026-12-28). Its end is told later only where LAB can know it:
        # MT5 reports that very position, 休市平倉 looks again every minute.
        alone = " 還沒平（" in text
        if not (getattr(self, "_close_both_rest", False) and text == getattr(self, "_rest_close_half_told", "")):
            self._push_trade_message(
                "還有一邊沒平掉", text + (self._half_told_later(text) if alone else ""), ttl=3600)
        if alone:
            self.__dict__.setdefault("_close_half_pushed", set()).add(text.split(" 還沒平（", 1)[0])
        if getattr(self, "_close_both_rest", False):
            self._rest_close_half_told = text
        self._flash_with_phone(text, 8000, logged=True, floating=True)

    def _half_push_says_it(self, text, title) -> bool:
        """This press already pushed 「還有一邊沒平掉」 for every side that is
        still not closed, and it was about one 方案 only."""
        from .close_both import close_result_status
        told, lines = self.__dict__.pop("_close_half_pushed", set()), [x for x in text.splitlines() if x.strip()]
        left = [line for line in lines if close_result_status(line) == "review"]
        return bool(left and title.endswith(("只平到一邊", "還有一邊沒確認平掉"))
                    and len({line.rsplit("｜", 1)[0] if "｜" in line else "" for line in lines}) == 1
                    and all(any(line.startswith(side) for side in told) for line in left))

    def _show_close_both_result(self, text: str) -> None:
        from .close_both import format_close_results, close_result_status, close_result_title
        single = getattr(self, "_close_both_sides_shown", 2) == 1
        rest = getattr(self, "_close_both_rest", False)
        self._close_both_rest, self._close_press_at = False, None
        title = close_result_title(
            text, "休市前平倉結果" if rest else "平倉結果" if single else "兩邊平倉結果")
        note, same = self._rest_close_outcome(text) if rest else ("", False)
        waits = False
        if same:
            # The box and the push of the last try say exactly this already.
            self._close_both_phone = self._close_both_from_side = False
            self.log(f"{title}：又試了一次，結果一樣。{note}")
            self._flash_with_phone(f"{title}：又試了一次，還是一樣。\n{note}", 6000, logged=True, floating=True)
            return
        closed_profiles = list(dict.fromkeys(
            line.rsplit("｜", 1)[0] if "｜" in line else self.profiles.active_name
            for line in text.splitlines() if close_result_status(line) == "closed"))
        settled = set()
        if closed_profiles:
            # Set ownership BEFORE opening the result dialog: its nested event
            # loop can deliver a background position check immediately.
            self._close_both_at = time.monotonic()
            self._close_both_result_profiles = closed_profiles
            self._close_both_balance_profiles = closed_profiles
            captured = getattr(self, "_close_both_target_tickets", None)
            roles = getattr(self, "_close_both_target_roles", None)
            closed_sides = {
                (line.rsplit("｜", 1)[0] if "｜" in line else self.profiles.active_name,
                 "internal" if line.rsplit("｜", 1)[-1].startswith("場內") else "external")
                for line in text.splitlines() if close_result_status(line) == "closed"}
            self._close_both_closed_tickets = (None if captured is None else
                {key for key in captured if key[0] in closed_profiles
                 and (roles is None or (key[0], roles.get(key)) in closed_sides)})
            # Before the cards below are reset: a 方案 whose 場內 was
            # closed by an earlier PRESS that left the other side open, its
            # balance written and read back, while this press closed what
            # that one left (_after_close_same_balance). Only that: a record
            # of a close that was complete (or came from TP／SL) may be the
            # trade before, and then the same balance is not the right one.
            for name in closed_profiles:
                earlier_card = self._close_followup_card(name)
                before = tuple((earlier_card or {}).get("manual_closed_sides") or ())
                if ((name, "internal") not in closed_sides and earlier_card is not None
                        and earlier_card.get("manual_operation") and "internal" in before
                        and not any((name, role) in closed_sides for role in before)
                        and earlier_card.get("balance_verified")
                        and not earlier_card.get("balance_recovery_pending")
                        and self._close_card_of_this_trade(name, earlier_card)):
                    settled.add(name)
                elif earlier_card is None and (name, "internal") not in closed_sides:     # LAB restarted in between
                    row = self.close_history.left_row(name, "external")
                    if row and row.get("balance") and "internal" not in row["left_open"]:
                        settled.add(name)
        self._register_manual_closes(text, rest)
        self._note_sides_left_open(text)
        # The note is kept ON the record this press made or took over, and for
        # this balance check only. Kept apart it stayed when the check ended
        # another way (written again, an error, busy), and the NEXT trade's
        # close was told as 「餘額先前已更新」 without the 30-minute watch.
        for name in closed_profiles:
            noted = self.__dict__.get("_close_followups", {}).get(name)
            if noted is not None:
                noted.pop("internal_settled_before", None)
                if name in settled:
                    noted["internal_settled_before"] = time.monotonic()
        from .close_both import compact_close_results
        full = format_close_results(text, self.profiles.active_name)
        body = compact_close_results(text, self.profiles.active_name)
        told_half = self._half_push_says_it(text, title)
        if note:
            body += "\n\n" + note
        if told_half and "不會再" not in note:
            self.log(f"{title}：{full}（手機已經通知過還有一邊沒平）".replace("\n", "；"))
        elif note:
            self._push_trade_message(title, body.replace("\n\n", "\n"), ttl=3600)
        elif waits := self._close_push_can_wait(text, closed_profiles):
            self.log(f"{title}：{full}".replace("\n", "；"))
        else:
            self._push_trade_message(title, full)
        self._close_both_phone = False
        from_side = getattr(self, "_close_both_from_side", False) is True
        self._close_both_from_side = False
        cards = self.__dict__.get('_close_followups', {})
        batch = dict(title=title, body=body, rest=rest, side=from_side,
                     review=any(close_result_status(line) == "review"
                                for line in text.splitlines() if line.strip()),
                     profiles=closed_profiles, updates={},
                     ids={cards[n]['close_id'] for n in closed_profiles
                          if n in cards and cards[n].get('close_id')})
        earlier = self.__dict__.get('_close_result_batch') or {}
        if rest and earlier.get('rest') and not earlier.get('profiles') and earlier.get('box'):
            earlier['box'].done(0)          # this result takes its place
        # 「只平到一邊…仍有持倉」 stayed on top after the rest was closed:
        # every side it asked to check is reported closed by this result.
        sides = {status: {(line.rsplit("｜", 1)[0] if "｜" in line else self.profiles.active_name,
                           "internal" if line.rsplit("｜", 1)[-1].startswith("場內") else "external")
                          for line in text.splitlines()
                          if line.rsplit("｜", 1)[-1].startswith(("場內", "場外"))
                          and close_result_status(line) == status}
                 for status in ("closed", "review")}
        batch['still_open'] = sides["review"]
        asked = earlier.get('still_open')
        if (asked and asked <= sides["closed"] and earlier.get('box') is not None
                and shiboken6.isValid(earlier['box'])):
            earlier['box'].done(0)
        self._send_close_push()             # an earlier 平倉 still waiting
        self._close_result_batch = batch
        if waits:
            batch.update(waiting=True, told={})
            QTimer.singleShot(self.CLOSE_PUSH_WAIT_MS, self, lambda: self._send_close_push(batch))
        if closed_profiles:
            body += "\n\n餘額與每日盈虧更新中…"
            self._close_both_balance_tries = 20
            QTimer.singleShot(0, self, self._balance_after_close_both)
        from .close_both import close_result_status as _status
        review = any(_status(line) == "review" for line in text.splitlines() if line.strip())
        if rest or review:
            # 休市平倉, or anything to check (still a position, no window…):
            # a box that stays until confirmed, and the phone is told too.
            self._show_close_result_box(batch, body)
        else:
            self._publish_balance_note('phone', title+'\n'+body, duration=6000)
            self._show_close_result_toast(batch, title+'\n'+body)

    def _balance_after_close_both(self) -> None:
        if not self.can_update():
            self._close_both_balance_tries = getattr(self, "_close_both_balance_tries", 0) - 1
            if self._close_both_balance_tries > 0:      # the close task is ending
                QTimer.singleShot(500, self, self._balance_after_close_both)
            else:
                profiles = getattr(self, "_close_both_balance_profiles", None) or [self.profiles.active_name]
                self._close_both_balance_profiles = None
                self._after_close_notice("平倉後餘額尚未更新",
                    "程式仍在忙，本次沒有自動讀取並更新餘額。\n"
                    + "請切換至「" + "、".join(profiles) + "」手動讀取並更新。")
            return
        profiles = getattr(self, "_close_both_balance_profiles", None) or [self.profiles.active_name]
        self._close_both_balance_profiles = None
        for name in profiles:
            if name == self.profiles.active_name:
                self._after_close_outcome = None
                self._after_close_update("一鍵平倉完成")
            else:
                self._after_close_background(name, None)

    def fill_both(self) -> None:
        self._side_fill_active = False
        self._launch_fill(("internal", "external"))

    # ----- 其他裝置: countdown entry on the one real side -----
    ENTRY_COUNTDOWN_DEFAULT = 15

    def entry_countdown_seconds(self) -> int:
        try:
            value = int(self.store.data.get("ui", {}).get(
                "entry_countdown_seconds", self.ENTRY_COUNTDOWN_DEFAULT))
        except (TypeError, ValueError):
            value = self.ENTRY_COUNTDOWN_DEFAULT
        return max(1, min(60, value))

    def _phone_started_fill(self) -> bool:
        remote = getattr(self, "remote_controller", None)
        active = getattr(remote, "active", None)
        return bool(isinstance(active, dict) and active.get("action") == "fill_both")

    # Seconds before zero the final fresh form / button checks start, so the
    # one click itself lands at zero (the checks take ~0.3-1 s).
    ENTRY_CLICK_LEAD = 2.0

    def _other_side_mt5_terminal(self, role: str) -> str:
        """The MT5 bound to this 方案's other side (read-only window lookup),
        so the 比價 compares with that broker; "" = any open MT5, as before."""
        other = "external" if role == "internal" else "internal"
        try:
            from .mt5_native_readonly import terminal_path_for_window
            main = _bound_broker_main(self, "MT5", other, display_only=True)
            return str(terminal_path_for_window(main))
        except Exception:
            return ""

    def _single_entry_task(self, request: dict) -> None:
        """Worker: checks (repeat / existing position / account) BEFORE the
        form is touched, fill, countdown in the top hint (like calibration;
        ESC, right-click or the phone's stop cancel), click at zero."""
        if not self._entry_sl_ready():
            raise AutomationError("下一筆預期 SL 尚未準備完成，請先讀取並確認交易數值。")
        role, platform = request["role"], request["platform"]
        side = "場內" if role == "internal" else "場外"
        item = self._require_instruction()
        journal = AutoEntryJournal(APP_DIR / "demo_auto_entry_journal.json")
        port = DemoUiBrokerPort(self.automation, self.log)
        # Read when this task is stopped (_start): its count of presses.
        self._single_entry_port = port
        flow = AutoEntryWorkflow(
            port, journal, self.emergency.guard, self.log,
            timing_store=getattr(self, "phase_timing_store", None),
        )
        profile = self.profiles.active_name
        sheet_url = str(self.store.data["sheet"].get("spreadsheet_url", "")).strip()
        # 「測試」 re-uses the same values on purpose: no repeat stop there.
        prepared = flow.prepare_single(item, role, platform, profile, sheet_url,
                                       allow_repeat=is_test_profile(profile))
        # Display only: MT5's gold quote at the click, to see how far it is
        # from this platform's fill (read-only, in its own process).
        # Both use this 方案's own MT5 of the other side (the 場外 broker),
        # not whichever MT5 happens to be open first.
        from .price_gap import PriceGapSampler
        mt5_terminal = self._other_side_mt5_terminal(role) if "MT5" not in platform.upper() else ""
        sampler = (PriceGapSampler(item.symbol, terminal=mt5_terminal)
                   if "MT5" not in platform.upper() else None)
        clicked = {}
        self.automation.fill(platform, role, item)
        fill_progress.notify("form_" + role)
        # Right away (not only near zero): read the filled form back AND find
        # the real send button (calibration, Place order / red-blue key), so
        # any problem is reported at 填入, before the countdown - never at zero.
        values = item.internal if role == "internal" else item.external
        direction = item.internal_direction if role == "internal" else item.external_direction
        port.submit_once(platform, role, direction, values.lot, None, dry_run=True)
        seconds = float(request.get("seconds") or 0)
        hint = self.signals.operation_hint_text.emit
        stop = self.emergency.event
        before_click = None
        if seconds > 0:
            phone = bool(request.get("phone"))
            server = getattr(getattr(self, "remote_controller", None), "server", None)
            if phone:
                # Started from the phone: start counting only once its PiP
                # (opened by the 填入兩邊 tap) is up, so it is not rushed.
                waited = time.monotonic() + 60
                while not getattr(server, "pip_active", False):
                    hint("等手機開好子母畫面再開始倒數｜按 ESC 或右鍵取消")
                    if stop.wait(0.1):
                        self.emergency.guard()
                    if time.monotonic() > waited:
                        raise AutomationError("手機子母畫面 60 秒內沒有開好，已取消，未送單。")
            deadline = time.monotonic() + seconds
            self.entry_countdown_phone = phone
            self.entry_countdown_deadline = deadline

            def show(remaining: float) -> None:
                hint(f"倒數進場｜{remaining:.1f} 秒後按{side}進場；按 ESC 或右鍵取消")

            try:
                while deadline - time.monotonic() > self.ENTRY_CLICK_LEAD:
                    show(deadline - time.monotonic())
                    if stop.wait(0.1):
                        self.emergency.guard()

                def before_click() -> None:
                    # Fresh checks are done: wait out the last moment, click at zero.
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            clicked["t"] = time.time()
                            return
                        show(remaining)
                        if stop.wait(min(0.1, remaining)):
                            self.emergency.guard()

                pos = flow.run_single(item, role, platform, profile, sheet_url,
                                      prepared=prepared, before_click=before_click)
            finally:
                self.entry_countdown_deadline = None
                self.entry_countdown_phone = False
        else:
            extra = ({"before_click": lambda: clicked.__setitem__("t", time.time())}
                     if sampler is not None else {})
            pos = flow.run_single(item, role, platform, profile, sheet_url, prepared=prepared, **extra)
        gap = None
        if sampler is not None:
            from .price_gap import gap_result
            direction = item.internal_direction if role == "internal" else item.external_direction
            when = clicked.get("t", time.time())
            gap = gap_result(direction, pos.entry_price, sampler.nearest(when),
                             sampler.around(when))
            sampler.stop()
        # An index: the two brokers' price gap at this fill (gold: None).
        from .products import index_quote_offset
        offset = index_quote_offset(item.symbol, gap["gap"] if gap else None, pos.entry_price)
        if offset is not None and (role == "internal" or mt5_terminal):
            # Kept as 場外 - 場內. Entering 場外, the MT5 is 場內's: the other
            # way round, and only when it is this 方案's own 場內.
            self.automation.__dict__.setdefault("index_offsets", {})[str(item.symbol).upper()] = (
                offset if role == "internal" else -offset, time.time(), profile)
        result = dict(role=role, platform=platform,
                      _repeat_expected_sl=dict(profile=profile,sheet_url=sheet_url,context=self._expected_sl_repeat_signature(profile,sheet_url,item),
                                               points=str(item.expected_sl_points)) if item.expected_sl_points is not None else None,
                      entry=item.format_price(pos.entry_price),
                      entry_value=pos.entry_price, phone=request.get("phone", False),
                      internal_direction=item.internal_direction,
                      other_device=request.get("other_device", True), ticket=str(pos.ticket or ""))
        if role == "internal":
            from .automation import internal_record
            result["internal_targets"] = internal_record(item, pos)
            # The 場外 prices to type on the other device: in that broker's
            # own prices (an index is quoted differently there) when the gap
            # was measured on this 方案's own 場外 MT5 and it is a real
            # account (a demo bound only to read prices, e.g. IC for
            # Lark_50k_真金, is not the broker the other device trades on).
            real_external = bool(mt5_terminal and gap
                                 and "demo" not in str(gap.get("server", "")).lower())
            base = (pos.entry_price + offset if offset is not None and real_external
                    else pos.entry_price)
            sl, tp = item.estimated_prices(
                item.external_direction, item.external, base)
            result.update(sl=item.format_price(sl), tp=item.format_price(tp))
        if "MT5" not in platform.upper():
            # 目前持倉 for this one side: priced from MT5 (read-only), lines
            # pushed out by the sheet's 止盈少打 / 止損多打.
            from .single_live import display_contract, make_target, sheet_extras
            side_values = item.internal if role == "internal" else item.external
            direction = item.internal_direction if role == "internal" else item.external_direction
            sl_price, tp_price = item.estimated_prices(direction, side_values, pos.entry_price)
            contract = display_contract(item.symbol, item, role)
            if contract is not None:
                result["single_target"] = make_target(
                    profile=profile, role=role, platform=platform, ticket=pos.ticket,
                    direction=direction, entry=pos.entry_price, sl_price=sl_price, tp_price=tp_price,
                    lot=side_values.lot, contract=contract,
                    sl_points=side_values.sl_points,
                    tp_points=side_values.tp_points, extras=sheet_extras(item),
                    offset=offset)
                result["single_target"]["mt5_terminal"] = mt5_terminal
            result["symbol"] = item.symbol
        if sampler is not None:
            from .price_gap import gap_line, record
            result["price_gap"] = gap_line(gap)
            if offset is not None:
                result["price_gap"] += "\n指數兩家報價本來就不同：目前持倉與到價提醒已扣掉這個差"
                if role == "internal":
                    result["price_gap"] += (
                        "；場外止盈／止損已換成這個 MT5 的價格" if real_external else
                        "；比價的 MT5 是模擬帳戶，場外止盈／止損仍照場內成交價算")
            self.log(f"{side}{platform} 成交 {pos.entry_price}；{result['price_gap']}")
            try:
                multiplier = getattr(item, "point_multiplier", None)
                record(APP_DIR / "price_gap_log.jsonl", {
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"), "platform": platform,
                    # 方案 / 商品 / 點數倍數: an index gap ÷ 倍數 = gold points.
                    "profile": profile, "product": str(item.symbol),
                    "multiplier": str(multiplier) if multiplier else "",
                    "direction": direction, "fill": pos.entry_price,
                    **({k: gap[k] for k in ("side", "quote", "gap", "symbol", "server",
                                            "low", "high", "samples")} if gap else {}),
                    "error": sampler.error})
            except OSError as exc:
                self.log(f"比價紀錄沒存到：{exc}")
        self.signals.single_entry_done.emit(result)

    def _copy_rows_dialog(self, title: str, message: str, rows):
        """Same look as 查看止盈/損: tap a value to copy it, a short note below."""
        dialog = ThemedDialog(self)
        dialog.setWindowTitle(title)
        dialog.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        dialog.setProperty("phoneDialog", True)
        layout = QGridLayout(dialog)
        layout.setHorizontalSpacing(14)
        layout.setVerticalSpacing(10)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.addWidget(QLabel(message), 0, 0, 1, 2)

        def copy(text: str) -> None:
            QApplication.clipboard().setText(text)
            flash_toast(dialog, f"已複製 {text}")

        for row, (label, value) in enumerate(rows, start=1):
            cell = QPushButton(value)
            cell.setProperty("phoneCopyText", str(value))
            cell.setProperty("phoneCopyLabel", label)
            cell.setObjectName("slTpCopyValue")
            cell.setCursor(Qt.PointingHandCursor)
            cell.setToolTip("點一下複製")
            cell.setMinimumWidth(160)
            cell.clicked.connect(lambda checked=False, text=value: copy(text))
            layout.addWidget(QLabel(label), row, 0)
            layout.addWidget(cell, row, 1)
        close_button = QPushButton("關閉")
        close_button.setProperty("phoneDismiss", True)
        close_button.clicked.connect(dialog.accept)
        layout.addWidget(close_button, len(rows) + 1, 1)
        layout.setRowMinimumHeight(len(rows) + 2, 30)
        return dialog

    def _show_single_entry_done(self, result: dict) -> None:
        self._remember_successful_expected_sl(dict(result, success=True))
        target = result.get("single_target")
        profile = (target or {}).get("profile") or self.profiles.active_name
        role = result.get("role")
        if role in ("internal", "external"):
            direction = ("BUY" if (target or {}).get("long") else "SELL") if target else None
            other = "其他裝置" if result.get("other_device", True) else "—"
            sheet = self._sheet_internal_balance() if profile == self.profiles.active_name else None
            self._record_trade_entry(dict(
                profile=profile,
                internal_dir=direction if role == "internal" else other,
                external_dir=direction if role == "external" else other,
                internal_targets=result.get("internal_targets"),
                side_ticket={role: result["ticket"]} if result.get("ticket") else {},
                balance_before=money(sheet) if sheet is not None else ""))
        single = getattr(self, "single_live", None)
        if target and single is not None:
            self.__dict__.setdefault("_close_followups", {}).pop(target.get("profile"), None)
            single.add(target, result.get("symbol", ""))
            self._on_live_raw(getattr(self, "_live_raw_mt5", None))   # a new position: shown first
        self._show_single_entry_done_notice(result)

    def _show_single_entry_done_notice(self, result: dict) -> None:
        """Entry finished on the real side. Started from the phone: also a
        phone notification; from the computer: this dialog. With 無 on the
        other side there is nothing to set up elsewhere: the same 開倉結果
        notice as a two-side entry, for the one side only."""
        if not result.get("other_device", True):
            side = "場內" if result["role"] == "internal" else "場外"
            protection = "場內止盈止損" if result["role"] == "internal" else "場外 SL／TP"
            title = f"{side}開倉已確認"
            message = "\n".join([
                f"{side}（{result.get('platform', '')}）：已確認進場",
                f"{side}成交價：{result['entry']}",
                f"{protection}：已核對",
            ] + ([result["price_gap"]] if result.get("price_gap") else []))
            if result.get("phone"):
                # Same look as the two-side entry push (使用者 2026-12-18 v2).
                from .entry_status_report import DIRECTION_WORDS
                direction = str(result.get("internal_direction", "")).upper()
                if result["role"] != "internal":
                    direction = {"BUY": "SELL", "SELL": "BUY"}.get(direction, "")
                word = DIRECTION_WORDS.get(direction, "")
                checked = "止盈止損已核對" if result["role"] == "internal" else "SL／TP 已核對"
                self._push_trade_message(
                    f"{side}進場完成",
                    " · ".join([" ".join(p for p in (side, word, str(result["entry"])) if p), checked]))
            else:
                self.log(f"{title}：{message}".replace("\n", "；"))
            self._show_auto_entry_result({"title": title, "message": message, "success": True,
                                          "single_confirmed_role": None, "fit": True})
            return
        if result["role"] == "internal":
            self._last_other_device_entry = result.get("entry_value")
            self._last_other_device_source = (
                f"電腦從 {result.get('platform', '')} 讀到的成交價（{time.strftime('%H:%M')}）")
            if result.get("phone"):
                self._push_trade_message(
                    "場內已進場",
                    f"場內已進場 {result['entry']}。場外請在別的裝置設定："
                    f"止損價 {result['sl']}，止盈價 {result['tp']}")
            dialog = self._copy_rows_dialog(
                "場內已進場",
                f"場內已進場 {result['entry']}\n"
                "場外請在別的裝置設定（點一下複製；關掉後在「查看止盈/損」還找得到）：",
                [("止損價", result["sl"]), ("止盈價", result["tp"])],
            )
        else:
            self._last_single_external = (result.get("entry_value"),
                                          result.get("internal_direction", ""))
            if result.get("phone"):
                self._push_trade_message(
                    "場外已進場",
                    f"場外已進場 {result['entry']}。請輸入場內進場價，讓電腦調整場外止損／止盈。")
            self._open_entry_price_prompt(
                "場外已進場", f"場外已進場 {result['entry']}。\n輸入你在別的裝置的場內進場價：",
                phone=result.get("phone", False))
            return
        dialog.setStyleSheet(DIALOG_THEME)
        dialog.install_chrome()
        self._single_entry_dialog = dialog
        dialog.open()

    def _phone_started_action(self, action: str) -> bool:
        remote = getattr(self, "remote_controller", None)
        active = getattr(remote, "active", None)
        return bool(isinstance(active, dict) and active.get("action") == action)

    def _open_entry_price_prompt(self, title: str, message: str, *, phone: bool = False) -> None:
        """Ask for the 場內 entry price typed on another device, then adjust
        the 場外 SL/TP from it (then 「場外已調整」)."""
        dialog = ThemedDialog(self)
        dialog.setWindowTitle(title)
        dialog.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        dialog.setProperty("phoneDialog", True)
        layout = QGridLayout(dialog)
        layout.addWidget(QLabel(message), 0, 0, 1, 2)
        result = dict(phone=phone)
        price = QLineEdit()
        price.setPlaceholderText("例：3511.98")
        price.setProperty("phoneInput", True)  # can be typed on the phone too
        apply_button = QPushButton("依此調整場外")
        layout.addWidget(price, 1, 0)
        layout.addWidget(apply_button, 1, 1)

        def apply() -> None:
            try:
                value = Decimal(without_commas(price.text()).strip())
                if not value.is_finite():
                    raise InvalidOperation
            except InvalidOperation:
                QMessageBox.warning(dialog, "場內進場價", "請輸入有效數字。")
                return
            if value <= 0:
                QMessageBox.warning(dialog, "場內進場價", "進場價必須大於 0。")
                return
            self._other_device_sync = dict(entry=value, phone=result.get("phone", False),
                                           profile=self.profiles.active_name)
            dialog.accept()
            self.sync_external_sl_tp_with_entry_price(value)

        apply_button.clicked.connect(apply)
        dialog.setStyleSheet(DIALOG_THEME)
        dialog.install_chrome()
        self._single_entry_dialog = dialog
        dialog.open()

    def _note_entry_spread(self, profile, line) -> None:
        """其他裝置進場: the 點差 is known once 場外 is synced; it joins
        that 方案's 持倉中 row in 交易紀錄."""
        history = getattr(self, "close_history", None)
        text = line.split("：", 1)[-1].split("，", 1)[0]
        entry = history.open_entry(profile) if history is not None and profile else None
        if not entry:
            return
        try:
            history.upsert(dict(close_id=entry, entry_spread=text))
            view = getattr(self, "close_history_view", None)
            if view is not None and view.isVisible():
                view.refresh()
        except (ValueError, OSError) as exc:
            self.log(f"交易紀錄沒有寫入點差：{exc}")

    def _other_device_sync_finished(self, outcome) -> None:
        pending = getattr(self, "_other_device_sync", None)
        if (not pending or not isinstance(outcome, dict)
                or outcome.get("name") != "同步到場外"):
            return
        self._other_device_sync = None
        done, self._manual_sync_done = getattr(self, "_manual_sync_done", None) or {}, None
        if outcome.get("status") != "completed":
            return
        if done.get("mismatch"):        # nothing was changed; its own box is open
            if pending.get("phone"):
                self._push_trade_message("場外手數不符，沒有同步", "請回 LAB 核對")
            return
        if done.get("read_back") is False:
            body = f"依場內進場價 {pending['entry']} 送出的止損／止盈，還沒從持倉讀到。"
            if pending.get("phone"):
                self._push_trade_message(self.SYNC_SENT_ONLY, body)
            QMessageBox.warning(self, "請核對場外持倉", self.SYNC_SENT_ONLY + "。\n" + body)
            return
        body = f"場外止損／止盈已依場內進場價 {pending['entry']} 調整好。"
        if done.get("gap_unknown"):
            body += "\n" + self.GAP_UNKNOWN
        external = getattr(self, "_last_single_external", None)
        if external and external[0] is not None:
            from .entry_status_report import entry_spread_line
            spread = entry_spread_line({"leg_fills": {
                "internal": {"price": pending["entry"], "direction": external[1]},
                "external": {"price": external[0]},
            }})
            if spread:
                body += "\n" + spread
                self._note_entry_spread(pending.get("profile"), spread)
        if pending.get("phone"):
            self._push_trade_message("場外已調整", body)
        QMessageBox.information(self, "場外已調整", body)

    def _preflight_duplicate_entry(
        self, internal_platform: str, external_platform: str,
        item: TradeInstruction, *, sync_sl_tp: bool, draw_tv: bool,
        draw_internal: bool, fast_pair: bool, approved_refresh=None,
    ):
        """Check exact journal repeats before touching either order form."""
        self.emergency.guard()
        journal=AutoEntryJournal(APP_DIR / "demo_auto_entry_journal.json")
        port=DemoUiBrokerPort(self.automation,self.log,
                              draw_internal=draw_internal)
        flow=AutoEntryWorkflow(
            port,journal,self.emergency.guard,self.log,
            timing_store=getattr(self,"phase_timing_store",None),
        )
        profile_name=self.profiles.active_name
        sheet_url=str(
            self.store.data["sheet"].get("spreadsheet_url","")
        ).strip()
        try:
            accounts = flow.preflight_duplicate_entry(
                item, internal_platform, external_platform, profile_name, sheet_url,
                **({"approved_refresh": approved_refresh} if approved_refresh is not None else {}))
            if approved_refresh is not None:
                return accounts, approved_refresh if flow.last_key == approved_refresh[0] else None
            return accounts
        except DuplicateEntryDecisionRequired as exc:
            exc.request={
                "item":item,"profile_name":profile_name,"sheet_url":sheet_url,
                "internal_platform":internal_platform,
                "external_platform":external_platform,
                "sync_sl_tp":sync_sl_tp,"draw_tv":draw_tv,
                "draw_internal":draw_internal,"fast_pair":fast_pair,
                "fields_filled":False,
            }
            raise

    def _status_says_held(self) -> bool:
        """LAB's own 持倉狀態 of this 方案 is 持倉中 (what is already known)."""
        from . import position_status
        history = getattr(self, "close_history", None)
        try:
            return position_status.holding(self, self.profiles.active_name,
                                           history.rows() if history is not None else []) is True
        except Exception:
            return False

    def _refuse_fill_while_held(self, internal_platform: str, external_platform: str) -> None:
        """Worker, read-only: a position in either account stops this fill
        before a form is touched. A side that cannot be read decides nothing:
        the checks right before the order are the same as ever."""
        port, held = DemoUiBrokerPort(self.automation, self.log), []
        for role, platform in (("external", external_platform), ("internal", internal_platform)):
            self.emergency.guard()
            try:
                to_front = getattr(port, "ctrader_to_front", None)
                if callable(to_front):
                    to_front(platform, role)
                if port.snapshot_positions(platform, role):
                    held.append(role)
            except EmergencyStopped:
                raise
            except AutomationError as exc:
                self.log(f"填入前看持倉：{'場內' if role == 'internal' else '場外'} {platform} 讀不到（{exc}）。")
        if not held:
            return
        from .entry_status_report import already_held_report
        report = already_held_report(internal_platform, external_platform, held)
        self.signals.auto_entry_result.emit(report)
        refused = AutomationError(str(report["title"]) + "。" + str(report["message"]).replace("\n", ""))
        refused._auto_entry_result_emitted = True
        raise refused

    @timed_operation("填入兩邊與自動進場")
    def _fill_both_task(
        self, internal_platform: str, external_platform: str,
        auto_entry_requested: bool = False,
        *, sync_sl_tp: bool = False, draw_tv: bool = False,
        draw_internal: bool = False, fast_pair: bool = True,
        test_scenario: str = "",
        test_delay: bool = False,
        authorized_reentry_id: str = "",
        duplicate_confirmation: tuple[str,str,str,str] | None = None,
        manual_reconciliation_confirmed: bool = False,
        refreshed_confirmation=None,
    ) -> None:
        """Fill both sides first; start guarded entry only after readback."""
        if not self._entry_sl_ready():
            raise AutomationError("下一筆 SL 尚未準備完成，未填寫或送單。")
        item = self._require_instruction()
        if not auto_entry_requested:
            recheck_products(self)
        if (auto_entry_requested and not test_scenario and not authorized_reentry_id
                and duplicate_confirmation is None
                and refreshed_confirmation is None
                and is_test_profile(getattr(getattr(self, "profiles", None), "active_name", ""))):
            # 「測試」 方案 re-uses the same values on purpose: no 「已有上次
            # 進場紀錄」 stop - each attempt gets its own journal key. The
            # account / existing-position checks still run.
            authorized_reentry_id = f"test-{time.time_ns()}"
        duplicate_preflight=getattr(self,"_preflight_duplicate_entry",None)
        # 持倉中 on the screen: both accounts are looked at now, not only
        # after the questions and both forms.
        look=(auto_entry_requested and not test_scenario
              and duplicate_confirmation is None and refreshed_confirmation is None
              and getattr(self,"_fill_sees_held",False) is True)
        self._fill_sees_held=False
        prechecked_accounts=None
        if refreshed_confirmation is not None:
            prechecked_accounts, duplicate_confirmation = duplicate_preflight(
                internal_platform, external_platform, item,
                sync_sl_tp=sync_sl_tp, draw_tv=draw_tv, draw_internal=draw_internal,
                fast_pair=fast_pair, approved_refresh=refreshed_confirmation)
        elif (auto_entry_requested and not test_scenario
            and duplicate_confirmation is None and not authorized_reentry_id
            and callable(duplicate_preflight)):
            try:
                prechecked_accounts=duplicate_preflight(
                    internal_platform,external_platform,item,
                    sync_sl_tp=sync_sl_tp,draw_tv=draw_tv,
                    draw_internal=draw_internal,fast_pair=fast_pair,
                )
            except DuplicateEntryDecisionRequired as exc:
                # (an attempt whose end is unknown keeps its own question)
                if look and exc.retryable:
                    self._refuse_fill_while_held(internal_platform,external_platform)
                raise
        if look:
            self._refuse_fill_while_held(internal_platform,external_platform)
        fill_started=time.perf_counter()
        self._refill_offer=False
        try:
            timed_call(
                "填入場內",self.automation.fill,internal_platform,"internal",item,
                platform=internal_platform,role="internal",
            )
            fill_progress.notify("form_internal")
            after_internal=time.perf_counter()
            timed_call(
                "填入場外",self.automation.fill,external_platform,"external",item,
                platform=external_platform,role="external",
            )
        except EmergencyStopped:
            raise
        except Exception:
            # Only the forms were being filled - nothing was sent yet, so
            # the error box may offer 「再填入兩邊一次」.
            self._refill_offer=True
            raise
        fill_progress.notify("form_external")
        after_external=time.perf_counter()
        emit_log=getattr(self,"log",None)
        if callable(emit_log):
            emit_log(
                "填入兩邊診斷：場內 "
                f"{(after_internal-fill_started)*1000:.0f}ms，"
                "場外 "
                f"{(after_external-after_internal)*1000:.0f}ms。"
                "若勾選自動進場，接著執行交易前核對。"
            )
        if test_scenario:
            self._auto_entry_after_fill_both_pending(
                internal_platform,external_platform,item,
                sync_sl_tp=True,draw_tv=draw_tv,
                draw_internal=draw_internal,fast_pair=fast_pair,
                test_scenario=test_scenario,
                test_delay=test_delay,
            )
            return
        if auto_entry_requested:
            prechecked_options=(
                {"prechecked_accounts":prechecked_accounts}
                if prechecked_accounts is not None else {}
            )
            confirmation_options={}
            if duplicate_confirmation is not None:
                confirmation_options["duplicate_confirmation"]=duplicate_confirmation
            if manual_reconciliation_confirmed:
                confirmation_options["manual_reconciliation_confirmed"]=True
            if sync_sl_tp or draw_tv or draw_internal or fast_pair:
                options={
                    "sync_sl_tp":sync_sl_tp,"draw_tv":draw_tv,
                    "draw_internal":draw_internal,"fast_pair":fast_pair,
                }
                if authorized_reentry_id:
                    options["authorized_reentry_id"]=authorized_reentry_id
                options.update(confirmation_options)
                self._auto_entry_after_fill_both_pending(
                    internal_platform,external_platform,item,**options,
                    **prechecked_options,
                )
            else:
                if authorized_reentry_id:
                    self._auto_entry_after_fill_both_pending(
                        internal_platform,external_platform,item,
                        **confirmation_options,
                        authorized_reentry_id=authorized_reentry_id,
                        **prechecked_options,
                    )
                else:
                    self._auto_entry_after_fill_both_pending(
                        internal_platform,external_platform,item,
                        **confirmation_options,
                        **prechecked_options,
                    )

    def _auto_entry_after_fill_both_pending(
        self, internal_platform: str, external_platform: str,
        item: TradeInstruction, *, sync_sl_tp: bool = False,
        draw_tv: bool = False, draw_internal: bool = False,
        duplicate_confirmation: tuple[str,str,str,str] | None = None,
        manual_reconciliation_confirmed: bool = False,
        fast_pair: bool = True,
        test_scenario: str = "",
        test_delay: bool = False,
        authorized_reentry_id: str = "",
        prechecked_accounts=None,
    ) -> None:
        """State machine is implemented; unverified broker UI fails closed.

        Native broker account identity, unique ticket readback and verified
        modification controls are required before *any* order click.
        """
        self.emergency.guard()
        journal=AutoEntryJournal(APP_DIR / "demo_auto_entry_journal.json")
        port=DemoUiBrokerPort(self.automation,self.log,
                              draw_internal=draw_internal)
        flow=AutoEntryWorkflow(
            port,journal,self.emergency.guard,self.log,
            timing_store=getattr(self,"phase_timing_store",None),
        )
        profile_name=self.profiles.active_name
        sheet_url=str(self.store.data["sheet"].get("spreadsheet_url","")).strip()
        def emit_receipt(*, success: bool, reason: str = "") -> bool:
            signal = getattr(
                getattr(self, "signals", None), "auto_entry_result", None
            )
            if signal is None:
                return False
            # A past journal entry is only historical evidence; this popup
            # never claims that a position is still open right now.
            key = getattr(flow, "last_key", None)
            entry = (
                journal.entry(key)
                if key and getattr(flow, "journal_current_attempt", False)
                else None
            )
            # No send key was clicked in this attempt when it stopped before
            # its checks were done (nothing of it is in the journal yet), or
            # after them with no send recorded (AutoEntryWorkflow.sent_nothing).
            # It is said as 「沒有進場」 only while nothing may be open: not
            # when an account was read with a position in it, and not over
            # an earlier attempt whose end is unknown - those keep
            # 「請核對兩邊目前持倉」.
            nothing_sent = bool(not success and not test_scenario
                                and not getattr(flow, "account_had_positions", False)
                                and not getattr(flow, "earlier_attempt_unsettled", False)
                                and (not getattr(flow, "journal_current_attempt", False)
                                     or getattr(flow, "sent_nothing", False)))
            report = build_entry_status_report(
                entry, success=success, sync_requested=sync_sl_tp,
                tv_requested=draw_tv, reason=reason,
                internal_platform=internal_platform,
                external_platform=external_platform,
                nothing_sent=nothing_sent,
            )
            if (not success and not test_scenario and "這次沒有送出新的訂單" in reason
                    and getattr(flow, "account_had_positions", False)
                    and not getattr(flow, "earlier_attempt_unsettled", False)):
                from .entry_status_report import already_held_report
                signal.emit(already_held_report(internal_platform, external_platform))
                return True
            if (test_scenario == "reentry:external" and test_delay
                    and flow._test_delay_expired_role == "external"):
                report["title"] = "場外補進逾時，請選擇下一步"
                report["message"] = (
                    f"場內（{internal_platform}）：先前已確認進場\n"
                    f"場外（{external_platform}）：本次測試刻意未送單\n"
                    "測試延遲超過 15 秒，已停止自動補進。\n"
                    "請選擇平掉場內或補進場外；操作前會重新核對持倉。"
                )
            # Platforms this fill switched to the right product: one more line.
            switched = dict(getattr(self.automation, "switched_products", None) or {})
            if isinstance(getattr(self.automation, "switched_products", None), dict):
                self.automation.switched_products.clear()
            from .automation import switched_products_line
            switched_line = switched_products_line(
                switched, {"internal": internal_platform, "external": external_platform})
            if success and switched_line:
                report["message"] = (str(report.get("message") or "").rstrip("\n")
                                     + "\n" + switched_line)
            # Sent only when the entry was started on the phone (remote_ui).
            from .entry_status_report import entry_push
            report["push"] = entry_push(entry, report, sync_requested=sync_sl_tp,
                                        price=item.format_price)
            if not test_scenario:
                from .entry_status_report import entry_spread
                legs = (entry or {}).get("confirmed_legs")
                legs = legs if isinstance(legs, dict) else {}
                filled = [role for role in ("internal", "external") if legs.get(role)]
                if success or filled:
                    # One side only: a row too, so 持倉中 has its time.
                    report["_trade_entry"] = _trade_entry(
                        profile_name, item, entry_spread(entry), _entry_internal_targets(item, entry),
                        tickets=legs, half=not success and len(filled) == 1,
                        at=getattr(flow, "first_sent_at", None))
            if (
                success and not test_scenario
                and item.expected_sl_points is not None
            ):
                report["_repeat_expected_sl"] = {
                    "profile": profile_name, "sheet_url": sheet_url,
                    "context": self._expected_sl_repeat_signature(
                        profile_name, sheet_url, item
                    ),
                    "points": str(item.expected_sl_points),
                }
            role=report.get("single_confirmed_role")
            confirmed=(
                entry.get("confirmed_legs",{})
                if isinstance(entry,dict) else {}
            )
            if (role in ("internal","external")
                    and isinstance(confirmed,dict)
                    and confirmed.get(role)
                    and isinstance(getattr(flow,"last_account_ids",None),dict)
                    and flow.last_account_ids.get("internal")
                    and flow.last_account_ids.get("external")):
                report["incident_action_request"]={
                    "item":item,
                    "profile_name":profile_name,
                    "sheet_url":sheet_url,
                    "internal_platform":internal_platform,
                    "external_platform":external_platform,
                    "confirmed_role":role,
                    "confirmed_ticket":str(confirmed[role]),
                    "account_ids":dict(flow.last_account_ids),
                    "symbol":flow._effective_test_symbol(item.symbol),
                    "draw_tv":bool(draw_tv),
                    "draw_internal":bool(draw_internal),
                }
            signal.emit(report)
            return True
        extra=(
            {
                "duplicate_confirmation":duplicate_confirmation,
                "manual_reconciliation_confirmed":manual_reconciliation_confirmed,
            }
            if duplicate_confirmation is not None else {}
        )
        try:
            if test_scenario:
                result=flow.run_test_scenario(
                    item,internal_platform,external_platform,
                    profile_name,sheet_url,scenario=test_scenario,
                    test_run_id=str(time.time_ns()),draw_tv=draw_tv,
                    draw_internal=draw_internal,
                    test_delay=test_delay,
                    fast_pair=fast_pair,
                )
                scenario=result["scenario"]
                initial=result.get("initial_positions")
                positions=result.get("positions",())
                def ticket_pair(pair):
                    if isinstance(pair,dict):
                        return (
                            f"場內 {pair['internal'].ticket}／"
                            f"場外 {pair['external'].ticket}"
                        )
                    if isinstance(pair,(tuple,list)) and len(pair)==2:
                        return (
                            f"場內 {pair[0].ticket}／場外 {pair[1].ticket}"
                        )
                    return ""
                initial_text=ticket_pair(initial)
                final_text=ticket_pair(positions)
                if result["outcome"]=="weekend_pair_confirmed":
                    title="假日雙邊測試完成"
                    symbol=scenario.split(":",1)[1]
                    message=(
                        f"{symbol} 兩邊進場已核對：{final_text}\n"
                        "場內保護與場外 SL／TP 已完成；測試商品設定已還原。"
                    )
                    followup=False
                elif result["outcome"]=="reentry_confirmed":
                    title="單邊漏送測試完成"
                    message=(
                        f"已測試{'場內' if scenario.endswith(':internal') else '場外'}漏送並補進一次。\n"
                        f"兩邊進場已核對：{final_text}\n"
                        "場內保護與場外 SL／TP 已完成。"
                    )
                    if draw_tv:
                        message+="\nTradingView 後續步驟已依設定執行。"
                    followup=False
                elif result["outcome"]=="both_closed_waiting_user":
                    title="兩邊已平倉，要重新進場嗎？"
                    message=(
                        f"兩邊進場已核對：{initial_text}；之後兩邊皆已確認平倉。\n"
                        "可選擇重新進場；請先確認考試商規則。"
                    )
                    followup=True
                elif result["outcome"]=="external_closed_after_timeout":
                    title="場內補進逾時，場外已平倉"
                    message="超過 15 秒仍未補進場內；已核對並平掉場外。\n兩邊目前皆無持倉，沒有再送單。"
                    followup=False
                else:
                    title="場外快平並補進測試完成"
                    message=(
                        "場外快平後已於 15 秒內補進並重新同步 SL／TP。\n"
                        f"兩邊進場已核對：{final_text}"
                    )
                    followup=False
                signal=getattr(
                    getattr(self,"signals",None),"auto_entry_result",None
                )
                if signal is not None:
                    report={
                        "title":title,"message":message,"success":True,
                        "single_confirmed_role":None,
                        "internal_platform":internal_platform,
                        "external_platform":external_platform,
                        "test_followup":followup,
                        "reentry_request":({
                            "item":item,
                            "symbol":flow._effective_test_symbol(item.symbol),
                            "profile_name":profile_name,
                            "sheet_url":sheet_url,
                            "internal_platform":internal_platform,
                            "external_platform":external_platform,
                            "draw_tv":draw_tv,
                            "draw_internal":draw_internal,
                        } if result["outcome"]=="both_closed_waiting_user" else None),
                    }
                    if (
                        item.expected_sl_points is not None
                    ):
                        report["_repeat_expected_sl"]={
                            "profile": profile_name, "sheet_url": sheet_url,
                            "context":self._expected_sl_repeat_signature(
                                profile_name,sheet_url,item
                            ),
                            "points":str(item.expected_sl_points),
                        }
                    signal.emit(report)
                self.log(f"完整測試完成：{title}。")
                return
            result=flow.run(
                item,internal_platform,external_platform,
                profile_name,sheet_url,
                sync_sl_tp=sync_sl_tp,draw_tv=draw_tv,
                draw_internal=draw_internal,fast_pair=fast_pair,
                authorized_reentry_id=authorized_reentry_id,
                prechecked_accounts=prechecked_accounts,**extra,
            )
        except DuplicateEntryDecisionRequired as exc:
            exc.request={
                "item":item, "profile_name":profile_name,
                "sheet_url":sheet_url,
                "internal_platform":internal_platform,
                "external_platform":external_platform,
                "sync_sl_tp":sync_sl_tp,
                "draw_tv":draw_tv,
                "draw_internal":draw_internal,
                "fast_pair":fast_pair,
                "fields_filled":True,
            }
            raise
        except Exception as exc:
            initial=getattr(exc,"test_initial_positions",None)
            if test_scenario and isinstance(initial,dict):
                closed=getattr(exc,"test_closed_roles",())
                closed_text=(
                    "、".join("場內" if r=="internal" else "場外"
                             for r in closed) or "無"
                )
                report={
                    "title":"測試中斷，請核對持倉",
                    "message":(
                        "自動操作已停止，不會重送或自行平倉。\n"
                        f"測試單號：場內 {initial['internal'].ticket}；"
                        f"場外 {initial['external'].ticket}\n"
                        f"已確認平倉：{closed_text}\n"
                        "請核對兩邊目前持倉。\n"
                        + "原因：" + summarize_interruption_reason(str(exc))
                    ),
                    "success":False,"single_confirmed_role":None,
                    "internal_platform":internal_platform,
                    "external_platform":external_platform,
                }
                if (getattr(exc,"test_recovery_timeout",False)
                        and tuple(closed)==("external",)):
                    report.update({
                        "title":"場外補進逾時，請選擇下一步",
                        "message":"場外已平倉，超過 15 秒未補進。\n可選擇平掉場內，或補進場外；執行前會重新核對持倉。",
                        "single_confirmed_role":"internal",
                        "incident_action_request":{
                            "item":item,"profile_name":profile_name,"sheet_url":sheet_url,
                            "internal_platform":internal_platform,
                            "external_platform":external_platform,
                            "confirmed_role":"internal",
                            "confirmed_ticket":initial["internal"].ticket,
                            "account_ids":{role:pos.account_id for role,pos in initial.items()},
                            "symbol":flow._effective_test_symbol(item.symbol),
                            "draw_tv":draw_tv,"draw_internal":draw_internal,
                        },
                    })
                signal=getattr(
                    getattr(self,"signals",None),"auto_entry_result",None
                )
                if signal is not None:
                    signal.emit(report)
                    setattr(exc,"_auto_entry_result_emitted",True)
            elif emit_receipt(success=False, reason=plain_task_error(exc)):
                setattr(exc, "_auto_entry_result_emitted", True)
            raise
        emit_receipt(success=True)
        self.log(
            f"雙邊成交並核對成功："
            f"{result[0].ticket} / {result[1].ticket}"
        )

    def draw_tradingview(self) -> None:
        internal_platform = self.internal_platform.currentText()
        draw_internal = self.tv_draw_internal.isChecked()

        def task() -> None:
            item = self._require_instruction()
            self.automation.draw_tradingview(
                item,
                internal_platform=internal_platform,
                entry_price_override=self.manual_entry_price,
                draw_internal=draw_internal,
            )

        self._start("繪製 TradingView", task, restore_after=False)

    def draw_tradingview_with_entry_price(self, entry_price: Decimal) -> None:
        internal_platform = self.internal_platform.currentText()
        draw_internal = self.tv_draw_internal.isChecked()

        def task() -> None:
            item = self._require_instruction()
            self.automation.draw_tradingview(
                item,
                internal_platform=internal_platform,
                entry_price_override=entry_price,
                draw_internal=draw_internal,
            )

        self._start("繪製 TradingView", task, restore_after=False)

    @timed_operation("手動同步場外 SL/TP")
    def _execute_manual_external_sl_tp(
        self, item: TradeInstruction, internal_platform: str,
        external_platform: str,
        entry_price_override: Decimal | None,
        *, sync_sl_tp: bool = True, entered_internal: dict | None = None,
    ) -> None:
        """Run the complete manual sync in the worker's timing report.
        entered_internal: None when 場內 is not on this computer."""
        options, told = {}, []

        def left(text: str) -> None:
            told.append(text)
            self.signals.internal_targets_left.emit(text)
        if entered_internal is not None:
            profile = self.profiles.active_name
            options = dict(
                entered_internal=entered_internal,
                remember_internal=lambda targets: self.signals.internal_targets_set.emit(
                    (profile, targets)),
                internal_left=left)
        try:
            result = self.automation.sync_external_sl_tp(
                item,
                internal_platform=internal_platform,
                external_platform=external_platform,
                entry_price_override=entry_price_override,
                **options,
            )
        except Exception:
            _take_gap_unknown(self)          # not the next result's
            raise
        last = getattr(self.automation, "last_sync", None)
        self._manual_sync_done = dict(
            last if isinstance(last, dict) else {}, mismatch=bool(result), left=told[-1] if told else "")
        if _take_gap_unknown(self):
            self._manual_sync_done["gap_unknown"] = True
        if result:
            self.signals.external_price_result.emit(result)

    # Sent, but the position itself does not show the new values (yet).
    SYNC_SENT_ONLY = "場外 SL／TP 已送出，還沒讀到新數值，請核對持倉"
    # An index is quoted differently at each broker and LAB has no measured gap.
    GAP_UNKNOWN = "兩家報價差沒有紀錄，請看一下場外的止損止盈位置"

    def _manual_sync_finished(self, outcome) -> None:
        """同步場外 SL／TP pressed by hand said nothing when it went well
        (使用者 2026-12-24). Now a 快訊 on the computer and the phone; pressed on
        the phone, remote_ui pushes manual_sync_message too."""
        if not isinstance(outcome, dict) or outcome.get("name") not in ("同步場外止盈止損", "同步到場外"):
            return
        if outcome["name"] == "同步到場外" and getattr(self, "_other_device_sync", None):
            return              # _other_device_sync_finished tells that one
        done, self._manual_sync_done = getattr(self, "_manual_sync_done", None), None
        self.manual_sync_message = None
        if outcome.get("status") != "completed" or not done:
            return              # an error has its own box
        if done["mismatch"]:    # its own box, with the prices to type in
            self.manual_sync_message = ("場外手數不符，沒有同步", "請回 LAB 核對")
            return
        title = ("場內／外" if done.get("internal") else "場外") + " SL／TP 已同步"
        prices = f"場外止損 {done['sl']} · 止盈 {done['tp']}" if done.get("sl") and done.get("tp") else ""
        gap = self.GAP_UNKNOWN if done.get("gap_unknown") else ""
        prices = "\n".join(part for part in (prices, gap) if part)
        self.manual_sync_message = (
            title, "\n".join(part for part in (done["left"], gap) if part) if done["left"] else prices)
        if done.get("read_back") is False:
            self.manual_sync_message = (self.SYNC_SENT_ONLY, prices)
            self._flash_with_phone(f"{self.SYNC_SENT_ONLY}\n{prices}", 8000, floating=True)
            return
        if done["left"] and not gap:
            return              # 「這次只改了場外…」 is on the screen already
        self._flash_with_phone("\n".join(part for part in (title, prices) if part),
                               GAP_UNKNOWN_TOAST_MS if gap else ENTRY_DONE_TOAST_MS, floating=True)

    def sync_external_sl_tp(self) -> None:
        internal_platform = self.internal_platform.currentText()
        external_platform = self.external_platform.currentText()
        if internal_platform == SIDE_OTHER and external_platform in PLATFORMS:
            # The computer cannot read a price on another device: ask for it.
            self._open_entry_price_prompt(
                "同步 SL/TP", "場內是其他裝置。輸入你在別的裝置的場內進場價：",
                phone=self._phone_started_action("sync"))
            return

        if self._sync_refused():
            return
        entered = self._entered_internal_targets() if internal_platform in PLATFORMS else None
        self._manual_sync_done = self.manual_sync_message = None

        def task() -> None:
            item = self._require_instruction()
            self._execute_manual_external_sl_tp(
                item, internal_platform, external_platform,
                self.manual_entry_price, entered_internal=entered,
            )

        self._start("同步場外止盈止損", task, restore_after=False)

    def _sync_refused(self) -> bool:
        """Nothing to sync yet: said before the main window is put away (it
        used to hide, come back and only then say so, 2026-12-25). The task
        still checks for itself when it runs."""
        if self._balance_warning_active() or getattr(self, "_trade_settings_busy", False):
            return False                  # _start says these two in its own way
        message = ("正在讀取試算表，請等待本次讀取完成後再操作。"
                   if getattr(self, "_sheet_read_pending", False)
                   else "請先讀取 Google 試算表（按「重新讀取」）。" if self.instruction is None else "")
        if message:
            QMessageBox.warning(self, "同步前檢查", message)
        return bool(message)

    def sync_external_sl_tp_with_entry_price(self, entry_price: Decimal) -> None:
        internal_platform = self.internal_platform.currentText()
        external_platform = self.external_platform.currentText()
        if self._sync_refused():
            return
        entered = self._entered_internal_targets() if internal_platform in PLATFORMS else None
        self._manual_sync_done = self.manual_sync_message = None

        def task() -> None:
            item = self._require_instruction()
            self._execute_manual_external_sl_tp(
                item, internal_platform, external_platform, entry_price,
                entered_internal=entered,
            )

        self._start("同步到場外", task, restore_after=False)

    def update_manual_entry_price(self) -> None:
        raw = without_commas(self.entry_price_input.text()).strip()
        if not raw:
            self.manual_entry_price = None
            self.entry_price_value.clear()
            self.log("已清除手動場內進場價，後續改回自動辨識。")
            return
        try:
            value = Decimal(raw)
            if not value.is_finite():
                raise InvalidOperation
        except InvalidOperation:
            QMessageBox.warning(self, "場內進場價", "請輸入有效數字。")
            return
        if value <= 0:
            QMessageBox.warning(self, "場內進場價", "進場價必須大於 0。")
            return
        self.manual_entry_price = value
        self.entry_price_input.setText(format(value, "f"))
        self.entry_price_value.setText(format(value, "f"))
        self.log(f"已更新手動場內實際進場價：{value}")
        self._write_internal_entry_price(value)
        self.draw_tradingview()

    def update_trade_direction(self) -> None:
        direction = str(self.internal_direction_input.currentData())
        from .operation_state import busy, only_reading
        if busy(self) and only_reading(self):
            # 切方案／重新讀取中：先記住，讀完再寫（表上已是這個方向就不寫）。
            self._pending_direction = (self._trade_settings_context(), direction)
            self.log(f"已先選{'買入' if direction == 'BUY' else '賣出'}，試算表讀完後寫回並讀回確認。")
            return
        self._pending_direction = None
        value = "多" if direction == "BUY" else "空"
        self._write_trade_parameter_values({"direction": value}, "場內多空")

    def _apply_pending_direction(self) -> bool:
        """Write the 方向 picked while the sheet was being read, once that
        read is done: nothing when the sheet already has it, else the normal
        verified write (C4 + read back). True when a write was started."""
        pending = getattr(self, "_pending_direction", None)
        if pending is None:
            return False
        context, direction = pending
        if context != self._trade_settings_context():
            self._pending_direction = None   # another 方案 now: never carried over
            return False
        phase = getattr(getattr(self, "_sheet_balance_sync_manager", None), "phase", None)
        if (self._active_tasks or self._parameter_write_active or self._parameter_write_pending
                or self._trade_settings_busy or self._update_in_progress
                or self._fill_waiting_for_sheet or self._next_sl_busy()
                or phase not in (None, "ready")):
            return False
        self._pending_direction = None
        if self.instruction is not None and direction == self.instruction.sheet_direction:
            self.log("剛才選的場內方向與試算表相同，不需寫回。")
            return False
        with QSignalBlocker(self.internal_direction_input):
            self.internal_direction_input.setCurrentIndex(0 if direction == "BUY" else 1)
        # During a sync the 餘額 check still follows this write (phase "ready").
        self._write_trade_parameter_values({"direction": "多" if direction == "BUY" else "空"}, "場內多空",
                                           **({"recheck": context} if phase == "ready" else {}))
        return True

    def update_trade_parameter(self, key: str | None = None) -> None:
        self.update_all_trade_parameters()

    def update_all_trade_parameters(self) -> None:
        if self._next_sl_busy():
            QMessageBox.information(self, "正在準備下一筆 SL", "準備完成後即可手動更新，本次尚未寫入。")
            return
        if (not getattr(self, "_auto_parameter_update", False) and self._close_followup_live()
                and self._fill_waiting_for_sheet is None     # (a fill is held back by its own check)
                and (self.parameter_inputs["daily_pnl"].text().strip()
                     or self.parameter_inputs["internal_balance"].text().strip() not in ("", "~"))):
            # The balance after the close is about to be written with the
            # trade's result added to 每日盈虧: a balance typed and written
            # just before it left that result out (2026-12-26).
            self._publish_balance_note(self._note_origin(), self.CLOSE_FOLLOWUP_NOTE, duration=4000)
            return
        # A deliberate custom update owns these values, even if an earlier
        # automatic platform read is still returning in the background.
        manager = getattr(self, "_sheet_balance_sync_manager", None)
        if manager is not None and manager.busy and not getattr(self, "_auto_parameter_update", False):
            manager.drop_held()      # this update reads back and tells its own
            manager.finish()
        values: dict[str, object] = {}
        labels: list[str] = []
        current_direction = str(self.internal_direction_input.currentData())
        if self.instruction is not None and current_direction != self.instruction.sheet_direction:
            values["direction"] = "多" if current_direction == "BUY" else "空"
            labels.append("場內多空")
        for key, entry in self.parameter_inputs.items():
            raw = without_commas(halfwidth_number_text(entry.text())).strip()
            if not raw or (key == "internal_balance" and raw == "~"):
                # (a lone 「~」 is what LAB shows while it reads the balance
                # after a close: 更新 said 「場內餘額 必須是數字」)
                continue
            try:
                if key == "expected_sl_combined":
                    points, _ = self._parse_expected_sl_combined(raw)
                    values["expected_sl_points"] = "" if points is None else format(points, "f")
                    labels.append("預期止損點/%數")
                    continue
                if key == "daily_pnl":
                    value = _checked_number(key, self._resolve_daily_pnl_input(raw))
                    values[key] = format(value, "f")
                    labels.append("每日獲利/虧損")
                    continue
                if key == "internal_balance" and raw.startswith("~"):
                    value, daily_pnl = self._resolve_internal_balance_delta_input(raw)
                    _checked_number("internal_balance", value)
                    _checked_number("daily_pnl", daily_pnl)
                    values["internal_balance"] = format(value, "f")
                    values["daily_pnl"] = format(daily_pnl, "f")
                    labels.append("場內餘額")
                    continue
                value = _checked_number(key, Decimal(raw))
            except InvalidOperation:
                label = {
                    "daily_pnl": "每日獲利/虧損",
                    "internal_balance": "場內餘額",
                    "internal_entry_price": "場內進場點位",
                }.get(key, key)
                QMessageBox.warning(self, "交易參數", f"{label} 必須是數字。" + _comma_hint(raw))
                return
            except AutomationError as exc:
                QMessageBox.warning(self, "交易參數", str(exc))
                return
            if key == "internal_entry_price" and value <= 0:
                QMessageBox.warning(self, "交易參數", "場內進場點位必須大於 0。")
                return
            values[key] = format(value, "f")
            labels.append(
                {
                    "daily_pnl": "每日獲利/虧損",
                    "internal_balance": "場內餘額",
                    "internal_entry_price": "場內進場點位",
                }.get(key, key)
            )
        if not values:
            self.log("沒有交易參數需要寫回。")
            return
        if "internal_entry_price" in values:
            # Unlike the retired edit-page field, this does NOT trigger TV.
            self._primary_entry_price_pending = Decimal(
                str(values["internal_entry_price"])
            )
            if (self.instruction is not None
                    and self.instruction.internal_entry_price
                    == self._primary_entry_price_pending):
                self.manual_entry_price = self._primary_entry_price_pending
                self._primary_entry_price_pending = None
        signature = self._parameter_write_signature(values)
        if self._parameter_write_active:
            if signature in {
                self._parameter_write_active_signature,
                self._parameter_write_pending_signature,
            }:
                # The very update that is being written: nothing to say.
                # (One Enter asked twice, and 「沒有新的修改，略過更新」 stood
                # in the record before 「已寫回」, 2026-12-25.)
                return
            self._parameter_write_pending = True
            self._parameter_write_pending_signature = signature
            # Remember whether the queued update is the automatic one (after a
            # TP/SL close): it must not count as a hand update when it runs.
            self._parameter_pending_auto = getattr(self, "_auto_parameter_update", False)
            self.log("交易參數正在更新中，已排入下一次更新。")
            return
        # An automatic update (after a close) is always written: its
        # 快訊 waits for the result, and a skipped one left it at 「更新中…」.
        if (self._same_as_last_write(signature)
                and not getattr(self, "_auto_parameter_update", False)):
            self.signals.parameter_inputs_reset.emit(list(values))
            self._notify_no_parameter_changes()
            return
        self._write_trade_parameter_values(values, "、".join(labels))

    def _retry_parameter_write(self) -> None:
        """Run the queued update with the same automatic / by-hand origin."""
        auto = getattr(self, "_parameter_pending_auto", False)
        self._parameter_pending_auto = False
        self._auto_parameter_update = auto
        try:
            self.update_all_trade_parameters()
        finally:
            self._auto_parameter_update = False

    def _parameter_write_signature(
        self, values: dict[str, object]
    ) -> tuple[tuple[str, str], ...]:
        return tuple(sorted((field, str(value)) for field, value in values.items()))

    def _same_as_last_write(self, signature) -> bool:
        """The numbers of the last finished update, typed again for the same
        sheet as last read. After another 方案 or a re-read the sheet may
        hold something else (50000 written to one account, then typed for
        the next one, was dropped without a word): then they are written."""
        return (signature == self._parameter_write_last_signature
                and getattr(self, "_parameter_write_last_context", None) == self._trade_settings_context())

    def _notify_no_parameter_changes(self) -> None:
        # The line under the trade page shows it. (A status bar was made
        # here on first use: the window grew 20 px for an unreadable line.)
        self.log("交易參數沒有新的修改，略過更新。")

    def _cash_values_from_flag(self, values) -> bool:
        """True when the 場內餘額 / 每日獲利虧損 being written are the ones the
        flag (or a balance read) filled in - not typed by the user."""
        cash = {key: values[key] for key in ("internal_balance", "daily_pnl") if key in values}
        if not cash:
            return False
        ready = {"internal_balance": getattr(self, "_balance_ready_body", None),
                 "daily_pnl": getattr(self, "_pnl_ready_text", None)}
        for key, value in cash.items():
            filled = decimal_value(ready[key]) if ready[key] is not None else None
            if filled is None or decimal_value(value) != filled:
                return False
        return True

    def _write_trade_parameter_values(
        self,
        values: dict[str, object],
        label: str,
        *,
        busy: bool = True,
        reset_inputs: bool = True,
        recheck=None,
    ) -> None:
        if getattr(self, "_trade_settings_busy", False):
            QMessageBox.information(self, "正在更新設定", "設定更新完成後，請再調整數值。")
            return
        self._nothing_written = False
        source_row = self.instruction.source_row if self.instruction else None
        values = self._dedupe_same_sheet_targets(values)
        signature = self._parameter_write_signature(values)
        written_for = self._trade_settings_context()     # which 方案's sheet, as last read
        by_hand = not getattr(self, "_auto_parameter_update", False)
        from_flag = self._cash_values_from_flag(values)

        def task() -> None:
            previous_values = self.reader.read_field_values(
                self.store.data["sheet"],
                list(values),
                source_row=source_row,
            )
            field_targets = self.reader.write_field_values(
                self.store.data["sheet"],
                values,
                source_row=source_row,
            )
            targets = [field_targets[field] for field in values]
            self.log(f"已寫回{label}到試算表：{', '.join(targets)}。")
            readback = self.reader.read_field_values(self.store.data["sheet"], list(values), source_row=source_row)
            for field, expected in values.items():
                actual = str(readback.get(field_targets[field], "")).strip()
                if actual != str(expected).strip() and not (
                        decimal_value(actual) is not None and decimal_value(actual) == decimal_value(expected)):
                    raise ValidationError("更新結果尚未確認，請重新讀取；本次未自動還原數值。")
            if by_hand and any(
                    not _same_sheet_value(previous_values.get(field_targets[field], ""), expected)
                    for field, expected in values.items()):
                self.signals.parameters_changed.emit()  # 「訂單已結束」 card rule
            # The full read below checks A20 / E12 itself: read them here
            # only when that read is skipped (another write follows).
            warning_values = {} if not self._parameter_write_pending else self.reader.read_a1_values(
                self.store.data["sheet"],
                ["A20", "E12"],
            )
            warnings = {
                cell: str(value).strip()
                for cell, value in warning_values.items()
                if str(value).strip()
            }
            if warnings:
                self.signals.sheet_validation.emit((self._trade_settings_context(), "；".join(warnings.values())))
                self.log("表格有警示；已保留讀回確認的新值，停止後續交易操作。")
            if "daily_pnl" in values:
                target = field_targets.get("daily_pnl", "")
                old_value = previous_values.get(target, "")
                self._record_daily_pnl_history(old_value, values["daily_pnl"])
            if not self._parameter_write_pending:
                try:
                    self._read_sheet_task(retries=0, **({"recheck": recheck} if recheck else {}))
                except ValidationError as exc:
                    if reset_inputs and hasattr(exc, "display_values"):
                        self.signals.parameter_inputs_reset.emit(list(values))
                    raise
            if reset_inputs and not self._parameter_write_pending:
                self.signals.parameter_inputs_reset.emit(list(values))
            if busy:
                self._parameter_write_last_context = written_for
                self._parameter_write_last_signature = signature
            self.signals.parameters_written.emit({
                "values": dict(values), "by_hand": by_hand, "from_flag": from_flag,
                "previous": {field: previous_values.get(field_targets[field], "")
                             for field in values}})

        if busy:
            self._parameter_write_active = True
            self._parameter_write_pending = False
            self._parameter_write_active_signature = signature
            self._parameter_write_pending_signature = None
            self.signals.parameter_write_busy.emit(True)

        def wrapped_task() -> None:
            self._nothing_written = False
            try:
                task()
            except Exception as exc:
                # (without a link to a sheet nothing was sent to one)
                self._nothing_written = isinstance(exc, NothingWritten)
                if not by_hand and not hasattr(exc, "display_values"):
                    self.signals.close_cash_refused.emit()
                if (not hasattr(exc, "display_values") and not self._nothing_written
                        and not str(exc).startswith(MISSING_SPREADSHEET_URL_MESSAGE)):
                    self.signals.sheet_validation.emit((self._trade_settings_context(),
                        "更新結果尚未確認，請重新讀取試算表。"))
                raise
            finally:
                if busy:
                    should_retry = self._parameter_write_pending
                    self._parameter_write_active = False
                    self._parameter_write_pending = False
                    self._parameter_write_active_signature = None
                    self._parameter_write_pending_signature = None
                    self.signals.parameter_write_busy.emit(False)
                    if should_retry:
                        self.signals.parameter_write_retry.emit()

        # As one step of 「重新讀取後繼續進場」 it leaves a stop standing (the
        # step after it looks): started the usual way it wiped one pressed
        # in that instant, and the entry went on.
        self._start(f"寫回{label}", wrapped_task, hide_during=False,
                    stop_counts="balance_reentry" in (self._fill_waiting_for_sheet or {}))

    def _dedupe_same_sheet_targets(
        self, values: dict[str, object]
    ) -> dict[str, object]:
        result: dict[str, object] = {}
        seen: dict[str, str] = {}
        columns = self.store.data.get("sheet", {}).get("columns", {})
        for field, value in values.items():
            reference = str(columns.get(field, "")).strip().upper()
            key = reference or field
            if key in seen:
                self.log(
                    f"{FIELD_LABELS.get(field, field)} 和 "
                    f"{FIELD_LABELS.get(seen[key], seen[key])} 共用 {reference}，"
                    "只寫入一次。"
                )
                continue
            seen[key] = field
            result[field] = value
        return result

    def _record_daily_pnl_history(self, old_value: object, new_value: object) -> None:
        history = self.store.data.setdefault("ui", {}).setdefault(
            "daily_pnl_history", []
        )
        if not isinstance(history, list):
            history = []
            self.store.data["ui"]["daily_pnl_history"] = history
        record = {
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "old": str(old_value),
            "new": str(new_value),
        }
        history.insert(0, record)
        del history[80:]
        self.store.save()
        self.profiles.save_profile(self.profiles.active_name, self.store.data)
        self.log(
            f"已記錄每日獲利/虧損：{record['old'] or '空白'} -> {record['new']}"
        )

    def show_daily_pnl_history(self) -> None:
        history = self.store.data.get("ui", {}).get("daily_pnl_history", [])
        dialog = ThemedDialog(self)
        dialog.setWindowTitle("每日獲利/虧損紀錄")
        dialog.resize(520, 360)
        layout = QVBoxLayout(dialog)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setStyleSheet("font-family: Consolas; font-size: 12px;")
        if isinstance(history, list) and history:
            lines = []
            for item in history:
                if not isinstance(item, dict):
                    continue
                lines.append(
                    f"{item.get('time', '')}    "
                    f"{item.get('old', '') or '空白'} -> {item.get('new', '')}"
                )
            text.setPlainText("\n".join(lines))
        else:
            text.setPlainText("目前沒有紀錄。")
        layout.addWidget(text)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("關閉")
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.setStyleSheet(DIALOG_THEME)
        dialog.install_chrome()
        dialog.exec()

    def _clear_parameter_inputs(self, fields: object) -> None:
        field_list = fields if isinstance(fields, list) else []
        for key in field_list:
            self._fill_confirmed_text.pop(key, None)
        cash_was_cleared = False
        for field in field_list:
            if field == "direction":
                continue
            if field in self.parameter_inputs:
                self.parameter_inputs[field].clear()
            if field in self._ruler_confirmed_parameters:
                self._ruler_confirmed_parameters[field] = ""
                cash_was_cleared = True
        if {"expected_sl_points", "expected_sl_percent"} & set(field_list):
            self.parameter_inputs["expected_sl_combined"].clear()
        if cash_was_cleared:
            self._refresh_ruler()

    def show_internal_external_sl_tp(self) -> None:
        try:
            item = self._require_instruction()
            raw_entry = without_commas(self.parameter_inputs["internal_entry_price"].text()).strip()
            computer_entry = getattr(self, "_last_other_device_entry", None)
            if raw_entry:
                entry_price = _checked_number("internal_entry_price", Decimal(raw_entry))
                self._queue_internal_entry_price_write(entry_price)
                source = "主畫面／試算表"
            elif computer_entry is not None:
                entry_price = computer_entry
                source = getattr(self, "_last_other_device_source", "") or "電腦讀到的成交價"
            else:
                entry_price = item.internal_entry_price
                source = "主畫面／試算表"
            if entry_price is None:
                QMessageBox.warning(
                    self,
                    "查看場內外止盈止損",
                    "請先輸入或讀取場內進場點位。",
                )
                return
            internal_sl, internal_tp = item.estimated_prices(
                item.internal_direction,
                item.internal,
                entry_price,
            )
            external_sl, external_tp = item.estimated_prices(
                item.external_direction,
                item.external,
                entry_price,
            )
        except (AutomationError, ValidationError, InvalidOperation) as exc:
            QMessageBox.warning(self, "查看場內外止盈止損", str(exc))
            return

        dialog = ThemedDialog(self)
        dialog.setWindowTitle("場內外止盈止損")
        dialog.setProperty("phoneDialog", True)
        dialog.setProperty("phonePriceGrid", True)
        dialog.setProperty("phonePriceSummary", f"場內進場價：{item.format_price(entry_price)}\n{source}")
        dialog.setProperty("noticeText", f"場內進場價：{item.format_price(entry_price)}\n" + source + "\n"
            + f"場內止盈：{item.format_price(internal_tp)}　場內止損：{item.format_price(internal_sl)}\n"
            + f"場外止盈：{item.format_price(external_tp)}　場外止損：{item.format_price(external_sl)}")
        dialog.resize(520, 0)
        layout = QGridLayout(dialog)
        layout.setHorizontalSpacing(14)
        layout.setVerticalSpacing(10)
        layout.setContentsMargins(18, 18, 18, 18)
        # 場內進場價 and where it came from: one quiet line.
        entry_row = QFrame(dialog)
        entry_row.setObjectName("slTpEntryBox")
        entry_row.setStyleSheet(
            "QFrame#slTpEntryBox { border: 0; border-bottom: 1px solid #2c2c35; }"
            " QFrame#slTpEntryBox QLabel { background: transparent; border: 0; }")
        entry_layout = QHBoxLayout(entry_row)
        entry_layout.setContentsMargins(2, 0, 2, 8)
        entry_caption = QLabel("場內進場價")
        entry_caption.setStyleSheet("color: #9a93ab;")
        entry_layout.addWidget(entry_caption)
        entry_value = QLabel(item.format_price(entry_price))
        entry_value.setObjectName("slTpEntryValue")
        entry_value.setStyleSheet("font-size: 14px; font-weight: 600; color: #e8e6ef;")
        entry_layout.addWidget(entry_value)
        entry_layout.addStretch(1)
        source_label = QLabel(source)
        source_label.setObjectName("slTpEntrySource")
        source_label.setStyleSheet("color: #9a93ab; font-size: 11px;")
        entry_layout.addWidget(source_label)
        layout.addWidget(entry_row, 0, 0, 1, 3)
        layout.addWidget(QLabel("場內"), 1, 1, alignment=Qt.AlignCenter)
        layout.addWidget(QLabel("場外"), 1, 2, alignment=Qt.AlignCenter)

        def copy(text: str) -> None:
            QApplication.clipboard().setText(text)
            flash_toast(dialog, f"已複製 {text}")

        rows = [
            ("止盈", internal_tp, external_tp),
            ("止損", internal_sl, external_sl),
        ]
        for row, (label, internal_value, external_value) in enumerate(rows, start=2):
            layout.addWidget(QLabel(label), row, 0)
            for column, value in ((1, internal_value), (2, external_value)):
                text = item.format_price(value)
                cell = QPushButton(text)
                cell.setProperty("phoneCopyText", text)
                cell.setProperty("phoneCopyLabel", label)
                cell.setProperty("phoneCopyRole", "internal" if column == 1 else "external")
                cell.setObjectName("slTpCopyValue")
                cell.setCursor(Qt.PointingHandCursor)
                cell.setToolTip("點一下複製")
                cell.setMinimumWidth(140)
                cell.clicked.connect(lambda checked=False, value=text: copy(value))
                layout.addWidget(cell, row, column)
        sync_button = QPushButton("同步到場外")
        sync_button.setObjectName("slTpSyncButton")
        sync_button.setMinimumHeight(40)
        sync_button.setStyleSheet(
            "QPushButton#slTpSyncButton { background: #4a2f96; border: 1px solid #8a6fe0;"
            " border-radius: 8px; color: #ffffff; font-size: 14px; font-weight: 600; }"
            " QPushButton#slTpSyncButton:hover { background: #5a3aae; }")
        sync_button.clicked.connect(
            lambda checked=False, value=entry_price: (
                dialog.accept(),
                self.sync_external_sl_tp_with_entry_price(value),
            )
        )
        bottom = len(rows) + 2
        if TRADINGVIEW_ENABLED:
            draw_button = QPushButton("繪製 TradingView 部位")
            draw_button.clicked.connect(
                lambda checked=False, value=entry_price: (
                    dialog.accept(),
                    self.draw_tradingview_with_entry_price(value),
                )
            )
            layout.addWidget(draw_button, bottom, 0, 1, 3)
            bottom += 1
        layout.addWidget(sync_button, bottom, 0, 1, 3)
        bottom += 1
        close_button = QPushButton("關閉")
        close_button.setProperty("phoneDismiss", True)
        close_button.clicked.connect(dialog.accept)
        layout.addWidget(close_button, bottom, 0, 1, 3)
        # room under the button for the floating 「已複製」
        layout.setRowMinimumHeight(bottom + 1, 30)
        dialog.setStyleSheet(DIALOG_THEME)
        dialog.install_chrome()
        self._sl_tp_view_dialog = dialog
        dialog.exec()

    def _queue_internal_entry_price_write(self, entry_price: Decimal) -> None:
        value = format(entry_price, "f")
        signature = self._parameter_write_signature({"internal_entry_price": value})
        self.manual_entry_price = entry_price
        self.entry_price_value.setText(value)
        self.parameter_inputs["internal_entry_price"].setText(value)
        if self._parameter_write_active:
            if signature in {
                self._parameter_write_active_signature,
                self._parameter_write_pending_signature,
            }:
                return
            self._parameter_write_pending = True
            self._parameter_write_pending_signature = signature
            self.log("場內進場點位正在等待目前更新完成後寫回。")
            return
        if self._same_as_last_write(signature):
            self.parameter_inputs["internal_entry_price"].clear()
            return
        self._write_trade_parameter_values(
            {"internal_entry_price": value},
            "場內進場點位",
        )

    def _copyable_value_widget(self, value: str) -> QWidget:
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        value_input = QLineEdit(value)
        value_input.setReadOnly(True)
        value_input.setMinimumWidth(120)
        copy_button = QPushButton("複製")
        copy_button.setProperty("phoneCopyText", str(value))
        copy_button.setFixedWidth(58)
        copy_button.clicked.connect(
            lambda checked=False, text=value: QApplication.clipboard().setText(text)
        )
        layout.addWidget(value_input)
        layout.addWidget(copy_button)
        return widget

    def _write_internal_entry_price(self, value: Decimal) -> None:
        if self.instruction is None:
            return
        try:
            target = self.reader.write_value(
                self.store.data["sheet"],
                "internal_entry_price",
                format(value, "f"),
                source_row=self.instruction.source_row,
            )
        except ValidationError as exc:
            self.log(f"未寫回試算表：{exc}")
            return
        self.log(f"已寫回場內實際進場價到試算表 {target}。")

    def _require_instruction(self) -> TradeInstruction:
        if getattr(self, "_sheet_read_pending", False):
            raise AutomationError("正在讀取試算表，請等待本次讀取完成後再操作。")
        if self._balance_warning_active():
            detail = self._balance_range_warning_detail()
            raise AutomationError(TradingHelperApp._balance_fix_text(detail if is_size_note(detail) else ""))
        if getattr(self, "_trade_settings_busy", False):
            raise AutomationError("設定更新完成後，請再操作。")
        if self.instruction is None:
            raise AutomationError("請先讀取 Google 試算表，再執行這項操作。")
        return self._instruction_with_parameter_overrides(self.instruction)

    def _instruction_with_parameter_overrides(
        self, instruction: TradeInstruction
    ) -> TradeInstruction:
        values: dict[str, Decimal | None] = {}
        labels = {
            "daily_pnl": "每日獲利/虧損",
            "internal_balance": "場內餘額",
            "expected_sl_combined": "預期止損點/%數",
            "internal_entry_price": "場內進場點位",
        }
        for key, entry in self.parameter_inputs.items():
            raw = without_commas(halfwidth_number_text(entry.text())).strip()
            if not raw:
                continue
            if key == "expected_sl_combined":
                points, _ = self._parse_expected_sl_combined(raw)
                values["expected_sl_points"] = points
                continue
            try:
                if key == "daily_pnl":
                    values[key] = _checked_number(key, self._resolve_daily_pnl_input(raw))
                elif key == "internal_balance" and raw.startswith("~"):
                    balance, daily_pnl = self._resolve_internal_balance_delta_input(raw)
                    values["internal_balance"] = _checked_number("internal_balance", balance)
                    values["daily_pnl"] = _checked_number("daily_pnl", daily_pnl)
                else:
                    values[key] = _checked_number(key, Decimal(raw))
            except InvalidOperation:
                raise AutomationError(f"{labels[key]} 必須是數字。" + _comma_hint(raw)) from None
            if key == "internal_entry_price" and values[key] <= 0:
                raise AutomationError("場內進場點位必須大於 0。")
        expected_points = values.get(
            "expected_sl_points", instruction.expected_sl_points
        )
        return replace(
            instruction,
            sheet_direction=str(self.internal_direction_input.currentData()),
            daily_pnl=values.get("daily_pnl", instruction.daily_pnl),
            internal_balance=values.get("internal_balance", instruction.internal_balance),
            internal_entry_price=values.get(
                "internal_entry_price", instruction.internal_entry_price
            ),
            expected_sl_points=expected_points,
        )

    def _parse_expected_sl_combined(
        self, raw: str
    ) -> tuple[Decimal | None, Decimal | None]:
        separators = ["/", "／", "|", "｜"]
        parts = [raw]
        for separator in separators:
            if separator in raw:
                parts = [without_commas(part.strip()) for part in raw.split(separator, 1)]
                break
        try:
            points = Decimal(parts[0].replace("%", "").strip()) if parts[0].strip() else None
            percent = (
                Decimal(parts[1].replace("%", "").strip())
                if len(parts) > 1 and parts[1].strip()
                else None
            )
        except InvalidOperation:
            raise AutomationError("預期止損點/%數 必須是數字，例如 -6.81 / -1.2。" + _comma_hint(raw)) from None
        _checked_number("expected_sl_points", points)
        _checked_number("expected_sl_points", percent)
        return points, percent

    def _resolve_daily_pnl_input(self, raw: str) -> Decimal:
        text = without_commas(raw).strip()
        if text.startswith(("=+", "=-")):
            _, base = self._cash_reference_values()
            if base is None and self._balance_warning_active():
                raise AutomationError("無法確認每日盈虧原值，請直接輸入完整數值。")
            return _resolve_relative_decimal(text, base or Decimal("0"))
        return _resolve_relative_decimal(text, None)

    def _cash_reference_values(self) -> tuple[Decimal | None, Decimal | None]:
        if self.instruction is not None:
            return self.instruction.internal_balance, self.instruction.daily_pnl
        values = self._display_trade_values if self._balance_warning_active() else None
        if values is not None:
            return decimal_value(values.get("internal_balance")), decimal_value(values.get("daily_pnl"))
        return None, None

    def _resolve_internal_balance_delta_input(
        self, raw: str
    ) -> tuple[Decimal, Decimal]:
        old_balance, current_pnl = self._cash_reference_values()
        if (current_pnl is None and self.instruction is None and self._balance_warning_active()
                and not str((self._display_trade_values or {}).get("daily_pnl") or "").strip()):
            current_pnl = Decimal("0")      # an empty cell, as in a sheet whose values are accepted
        if self.instruction is None and (old_balance is None or current_pnl is None):
            raise AutomationError("請先讀取試算表。")
        text = without_commas(raw).strip()
        if not text.startswith("~"):
            value = Decimal(text)
            return value, current_pnl or Decimal("0")
        new_balance = Decimal(text[1:].strip())
        # (over an empty balance cell the whole balance was today's profit)
        return new_balance, (current_pnl or Decimal("0")) + (
            new_balance - old_balance if old_balance is not None else Decimal("0"))

    def open_rest_close_settings(self) -> None:
        """Preference only; does not schedule or execute any close."""
        self._show_rest_settings_dot(False)  # seen
        RestCloseSettingsDialog(self).exec()
        self._refresh_random_tpsl()          # range saved: re-apply; still unconfirmed: dot again

    def _confirm_rest_close_enable(self) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle("休市平倉")
        box.setText("勾選後，休市前會自動把場內、場外兩邊的全部持倉平倉。")
        box.setInformativeText(
            f"時間到會先倒數 10 秒，可以按取消；沒有取消就會平倉。"
            f"目前設定：休市前 {rest_close_minutes(self.store.data)} 分鐘（齒輪可改）。")
        keep = box.addButton("先不要", QMessageBox.RejectRole)
        enable = box.addButton("開啟休市平倉", QMessageBox.AcceptRole)
        box.setDefaultButton(keep)
        box.exec()
        return box.clickedButton() is enable  # ✕/Esc means no

    def _toggle_rest_close(self, checked: bool) -> None:
        """Saves the preference only; no close is scheduled or sent."""
        ui = self.store.data.setdefault("ui", {})
        old = ui.get("rest_close_enabled") is True
        if checked and not self._confirm_rest_close_enable():
            self.rest_close_checkbox.blockSignals(True)
            self.rest_close_checkbox.setChecked(old)
            self.rest_close_checkbox.blockSignals(False)
            return
        ui["rest_close_enabled"] = bool(checked)
        try:
            self.save_config()
        except OSError:
            ui["rest_close_enabled"] = old
            self.rest_close_checkbox.blockSignals(True)
            self.rest_close_checkbox.setChecked(old)
            self.rest_close_checkbox.blockSignals(False)
            QMessageBox.warning(self, "儲存失敗", "休市平倉設定未儲存，請重試。")

    def open_calibration(self, platform: str) -> None:
        was_minimized = self.isMinimized()
        was_maximized = self.isMaximized()
        restore_geometry = self.geometry()
        self._calibration_dialog_active = True
        self.hide()
        try:
            dialog = CalibrationDialog(self, platform)
            self._calibration_window = dialog     # closed if the 方案 is switched
            dialog.exec()
        finally:
            self._calibration_window = None
            self._calibration_dialog_active = False
            if was_minimized:
                self.showMinimized()
            elif was_maximized:
                self.showMaximized()
            else:
                self.showNormal()
                self.setGeometry(restore_geometry)
            self._refresh_calibration_badges()
            if not was_minimized:
                self.raise_()
                self.activateWindow()

    def bind_role_window(self, role: str) -> bool:
        """Single small nonmodal panel: current binding, rebind, final receipt."""
        platform = (
            self.internal_platform.currentText() if role == "internal"
            else self.external_platform.currentText()
        )
        role_text = "場內" if role == "internal" else "場外"
        if platform in (SIDE_OTHER, SIDE_NONE):
            QMessageBox.information(self, "不用綁定", f"{role_text}選的是「{platform}」，這台電腦不用綁定{role_text}視窗。")
            return False
        if platform not in PLATFORMS:
            QMessageBox.warning(self, "請選擇平台", f"請先選擇{role_text}交易平台。")
            return False
        current = str(
            self.store.data["platforms"].get(platform, {})
            .get("window_title", {}).get(role, "")
        )
        previous = getattr(self, "_window_binding_dialog", None)
        if previous is not None:
            previous.close()
        dialog = ThemedDialog(self)
        dialog.setObjectName("singleWindowBindingDialog")
        dialog.setWindowTitle(f"{role_text}視窗綁定｜{platform}")
        dialog.setMinimumWidth(450)
        layout = QVBoxLayout(dialog)
        current_label = QLabel(
            f"平台：{platform}｜{role_text}\n"
            f"目前綁定：{self._binding_text(platform, role, current)}", dialog
        )
        current_label.setObjectName("windowBindingCurrentLabel")
        current_label.setWordWrap(True)
        current_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(current_label)
        outcome = QLabel(
            "確認目前綁定後，可在此更改。"
            "按下更改後畫面會先收起來，請點一下要綁定的交易平台視窗；"
            "按 ESC 或右鍵取消。",dialog
        )
        outcome.setWordWrap(True)
        outcome.setTextInteractionFlags(Qt.TextSelectableByMouse)
        outcome.setObjectName("windowBindingResultLabel")
        layout.addWidget(outcome)
        buttons = QHBoxLayout()
        change = QPushButton("更改綁定" if current else "建立綁定",dialog)
        change.setObjectName("windowBindingChangeButton")
        close = QPushButton("關閉",dialog)
        close.setObjectName("windowBindingConfirmButton")
        close.clicked.connect(dialog.close)
        buttons.addStretch()
        buttons.addWidget(change)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        dialog.setProperty("boundRole",role)
        dialog.setProperty("boundPlatform",platform)
        dialog.setProperty("boundPattern",current)
        dialog.setStyleSheet(DIALOG_THEME)
        dialog.install_chrome()
        self._window_binding_dialog = dialog

        def begin() -> None:
            # On repeat capture, report the most recently saved binding
            # rather than the binding at first opening of this panel.
            before_pattern = str(dialog.property("boundPattern") or "")
            # The receipt is temporarily topmost *after* capture. Turn that
            # flag off for a subsequent capture so the dialog will not cover
            # the broker window under the cursor during the countdown.
            if dialog.windowFlags() & Qt.WindowStaysOnTopHint:
                dialog.setWindowFlag(Qt.WindowStaysOnTopHint, False)
                dialog.show()
            change.setEnabled(False)
            outcome.setText("等待點選：請點一下要綁定的交易平台視窗。擷取期間不會下單。")
            # Out of the way: main window (by the operation) and this panel
            # both hide, so the broker window can simply be clicked.
            dialog.hide()
            origin_profile = self.profiles.active_name
            def task() -> None:
                try:
                    self.log(f"準備綁定{role_text} {platform}：請點一下要綁定的視窗。")
                    target = self._wait_for_clicked_window(role_text, platform)
                    if self.profiles.active_name != origin_profile:
                        raise AutomationError("方案已切換，請重新開啟綁定。")
                    selected = (
                        self.internal_platform.currentText()
                        if role == "internal" else self.external_platform.currentText()
                    )
                    if selected != platform:
                        raise AutomationError("平台已變更，請重新開啟綁定。")
                    # Qt/dialog itself or an unrelated program is NOT an
                    # eligible target. Do not silently bind the wrong HWND.
                    target_pid = process_id_for_window(
                        getattr(target, "handle", 0)
                    )
                    # GUI HWND methods are not thread-safe. The worker
                    # can compare against our process ID without touching Qt.
                    own_pid = os.getpid()
                    if target_pid and own_pid and target_pid == own_pid:
                        raise AutomationError(
                            "最前景仍是對沖小幫手。請切換到目標交易平台後重新綁定。"
                        )
                    title = str(target.title)
                    other = platform_launch.not_the_desktop_program(platform, target_pid, title)
                    if other:
                        raise AutomationError(other + "原綁定不變。")
                    if platform == "cTrader" and not (
                        "ctrader" in title.lower()
                        or "gooeytrade" in title.lower()
                    ):
                        raise AutomationError(
                            "最前景視窗不像 cTrader，未修改綁定。"
                            "請先將 cTrader 切到最上層。"
                        )
                    # The operations only work on a platform's MAIN window
                    # (same rule): a notepad, the other platform or one of
                    # its small windows was saved as bound and failed later
                    # with words nobody understands (2026-12-25).
                    if not re.match(WindowController._broker_main_title(platform, title),
                                    title, re.IGNORECASE):
                        shown = title if len(title) <= 40 else title[:39] + "…"
                        raise AutomationError(
                            f"點到的不是 {platform} 的主視窗（「{shown}」），原綁定不變。"
                            + ("請點 MT5 的主視窗（標題開頭是帳號號碼；還沒登入要先登入）。" if platform == "MT5"
                               else "請點 cTrader 的主視窗，不是它的下單或修改小視窗；還沒登入要先登入。")
                        )
                    if platform_launch.opened_as_admin(target_pid):
                        raise AutomationError(platform_launch.as_admin_text(platform)
                                              + "原綁定不變，重新打開後再綁定一次。")
                    program = (platform_launch.program_name(target_pid)
                               if "MT5" in platform.upper() else "")
                    if program and not program.startswith("terminal"):
                        # 「2026 - 行事曆 - Google Chrome」 was bound as the MT5
                        # of account 2026: any title that starts with digits
                        # looks like an MT5 title (2026-12-25).
                        shown = title if len(title) <= 40 else title[:39] + "…"
                        raise AutomationError(
                            f"點到的不是 MT5，是別的程式（{program}：「{shown}」），原綁定不變。"
                            "請點 MT5 的主視窗（標題開頭是帳號號碼）。"
                        )
                    pattern = _window_title_pattern(platform,title)
                    # Capture optional account info before writing binding.
                    account_message = ""
                    point = self.store.data["platforms"].get(
                        platform, {}
                    ).get("points",{}).get("account_number")
                    account_number = None
                    if platform == "cTrader" and isinstance(self.windows, WindowController):
                        try:
                            account_number = self.windows.read_ctrader_account(target)
                        except AutomationError:
                            if point:
                                account_number = self.windows.read_account_number(target,point)
                    elif platform == "cTrader" and point:
                        account_number = self.windows.read_account_number(target,point)
                    if account_number is not None:
                        account_message = f"；帳號已核對：{account_number}"
                    elif platform == "cTrader":
                        previous_account = self.store.data["platforms"][platform].get(
                            "account_number", {}
                        ).get(role, "")
                        if previous_account:
                            raise AutomationError("無法確認新視窗帳號，原綁定已保留。")
                        account_message = ("；還沒讀到帳號號碼：cTrader 還沒登入的話，請登入後再綁定一次；"
                                           "已經登入就把 cTrader 放到最大，再綁定一次")
                    launch, launch_note = self._launch_for_binding(
                        platform, role, target_pid)
                    account_message += launch_note
                    self._save_bound_window(platform,role,pattern,launch=launch)
                    if account_number is not None:
                        self._save_bound_account(platform,role,account_number)
                    # Said, not refused: two sides bound the wrong way round
                    # are put right one side at a time, and in between both
                    # hold the same account. 填入兩邊 is what refuses it.
                    if self._same_account_both_sides():
                        other_text = "場外" if role == "internal" else "場內"
                        account_message += (
                            f"\n⚠ 這個帳號跟{other_text}綁的是同一個。場內和場外要是兩個不同的帳號，"
                            "請把其中一邊改綁；兩邊一樣時不能「填入兩邊」。"
                        )
                    elif self._ctrader_sides_not_told_apart():
                        account_message += (
                            "\n⚠ 場內和場外都是 cTrader，但有一邊還沒讀到帳號，分不出哪個視窗是哪一邊，"
                            "這樣不能「填入兩邊」。請先按「校準 cTrader」設定「帳號數字位置」，"
                            "再把場內、場外各綁定一次。"
                        )
                    self.signals.window_binding_result.emit({
                        "role":role,"platform":platform,
                        "ok":True,"old":before_pattern,
                        "new":pattern,"title":target.title,
                        "note":account_message,
                    })
                    self.log(
                        f"已更改{role_text} {platform} 視窗："
                        f"{readable_title_rule(before_pattern) or '未綁定'} → {readable_title_rule(pattern)}"
                    )
                except EmergencyStopped:
                    self.signals.window_binding_result.emit({
                        "role":role,"platform":platform,
                        "ok":False,"old":before_pattern,"message":"已取消，原綁定不變。",
                    })
                    self.log(f"{role_text} {platform} 綁定已取消，原綁定不變。")
                    return
                except Exception as exc:
                    self.signals.window_binding_result.emit({
                        "role":role,"platform":platform,
                        "ok":False,"old":before_pattern,"message":str(exc),
                    })
                    self.log(f"{role_text} {platform} 綁定未完成：{exc}")
            self._start(f"綁定{role_text}視窗",task,hide_during=True,restore_after=True)
        change.clicked.connect(begin)
        dialog.show()
        dialog.raise_()
        return True

    BIND_CLICK_TIMEOUT = 60

    def _wait_for_clicked_window(self, role_text: str, platform: str):
        """Worker: wait (read-only) for the user's left click on a window,
        then take that foreground window. ESC / right-click cancel; the
        click itself goes through to the broker as usual."""
        from .mouse_guard import PhysicalMouseGuard
        self.signals.operation_hint_text.emit(
            f"綁定{role_text}視窗｜請點一下要綁定的 {platform} 視窗｜按 ESC 或右鍵取消")
        own = os.getpid()
        deadline = time.monotonic() + self.BIND_CLICK_TIMEOUT
        with PhysicalMouseGuard(self.emergency, maximum_seconds=self.BIND_CLICK_TIMEOUT + 5,
                                suppress_physical_mouse=False):
            was_down = _left_button_down()
            while time.monotonic() < deadline:
                self.emergency.guard()
                down = _left_button_down()
                if was_down and not down:
                    time.sleep(0.2)          # let Windows bring that window forward
                    try:
                        target = self.windows.foreground_top_level_window()
                    except AutomationError:
                        target = None
                    if target is not None and process_id_for_window(target.handle) != own:
                        return target
                was_down = down
                time.sleep(0.03)
        raise AutomationError(f"{self.BIND_CLICK_TIMEOUT} 秒內沒有點選交易平台視窗，原綁定不變。")

    def _on_window_binding_result(self, result: dict) -> None:
        """UI-thread receipt in the SAME panel; no separate success popup."""
        dialog = getattr(self,"_window_binding_dialog",None)
        if dialog is None:
            return
        if (dialog.property("boundRole")!=result.get("role") or
            dialog.property("boundPlatform")!=result.get("platform")):
            return
        outcome = dialog.findChild(QLabel,"windowBindingResultLabel")
        button = dialog.findChild(QPushButton,"windowBindingChangeButton")
        if button is not None:
            button.setEnabled(True)
        # Both internal and external bindings share the same receipt UI.
        # Once a capture ends, the next action must be unambiguous:
        # either retry selection or accept the shown binding and dismiss it.
        confirm = dialog.findChild(QPushButton,"windowBindingConfirmButton")
        if button is not None:
            button.setText("重新綁定")
        if confirm is not None:
            confirm.setText("確認")
            confirm.setDefault(True)
        if result.get("ok"):
            dialog.setProperty("boundPattern",result["new"])
            platform=result["platform"]
            role=result["role"]
            current_label = dialog.findChild(QLabel,"windowBindingCurrentLabel")
            current_label.setText(
                f"平台：{platform}｜{'場內' if role=='internal' else '場外'}\n"
                f"目前綁定：{self._binding_text(platform, role, result['new'])}"
            )
            outcome.setText(
                f"✓ 已更改完成\n"
                f"原本：{readable_title_rule(result['old']) or '未綁定'}\n"
                f"現在：{self._binding_text(platform, role, result['new'])}\n"
                f"擷取視窗：{result['title']}{result.get('note','')}"
            )
        else:
            message = result.get("message", "未知錯誤")
            outcome.setText(message if message.startswith("已取消")
                            else f"未更改原本的綁定。原因：{message}")
        # Give the user an immediate visible receipt even when the broker
        # window has foreground focus. Raising a normal QDialog is not
        # sufficient on Windows: make only this finished receipt topmost,
        # without bringing cTrader/MT5 to the foreground or sending keys.
        dialog.setWindowTitle(
            "✓ 視窗綁定完成" if result.get("ok") else "視窗綁定未完成"
        )
        if not (dialog.windowFlags() & Qt.WindowStaysOnTopHint):
            dialog.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        QApplication.alert(dialog, 4000)
        if result.get("ok"):
            self._refresh_calibration_badges()

    def _sheet_source(self) -> tuple:
        """Where the trade values are read from: another value here means
        another sheet (or other cells of it)."""
        sheet = self.store.data.get("sheet", {})
        return (str(sheet.get("spreadsheet_url", "")).strip(), str(sheet.get("gid", "")),
                str(sheet.get("worksheet", "")), str(sheet.get("service_account_file", "")).strip(),
                tuple(sorted((str(key), str(value)) for key, value in dict(sheet.get("columns") or {}).items())))

    def open_settings(self) -> None:
        source = self._sheet_source()
        dialog = SettingsDialog(self)
        if dialog.exec() == QDialog.Accepted:
            self.automation.config = self.store.data
            self._refresh_calibration_badges()
            self.log("設定已儲存。")
            if self._sheet_source() != source:
                # The numbers on screen were read from the sheet that was set
                # before: 填入 would have used them (2026-12-25). Gone at once,
                # whether or not the new read can start now.
                self.instruction = None
                self._fill_waiting_for_sheet = None
                # ... and off the screen too: when the new sheet cannot be
                # read, the old sheet's lots and stops stayed there.
                self.sheet_instruction = None
                self._display_trade_values = None
                for entry in self.parameter_inputs.values():
                    entry.clear()
                    entry.setPlaceholderText("")
                for label in self.data_labels.values():
                    label.setText("-")
                self.log("試算表設定已變更，重新讀取試算表。")
                self.read_sheet()
            elif getattr(dialog, "read_after_save", False) is True:
                # The guide says so: the sheet may just have been shared.
                self.read_sheet()

    def _show_sheet_title(self, value) -> None:
        name, title = value
        button = getattr(self, "sheet_url_button", None)
        if button is not None and name == self.profiles.active_name and title:
            button.setToolTip(str(title))

    def open_sheet_url(self) -> None:
        url = str(self.store.data["sheet"].get("spreadsheet_url", "")).strip()
        if not url:
            QMessageBox.warning(self, "表格網址", "目前方案沒有設定試算表網址。請到「編輯 → 試算表設定」貼上網址並儲存。")
            return
        webbrowser.open(url)
        self.log("已開啟表格網址。")

    # ---- 開啟平台 ------------------------------------------------------------
    PLATFORM_LAUNCH_GAP = 1        # seconds between two programs
    PLATFORM_LOGIN_WAIT = 45       # seconds per 方案 to wait for the account (cTrader starts slowly)
    PLATFORM_CHECK_EVERY = 0.5     # seconds between two account checks
    PLATFORM_BALANCE_WAIT = 15     # at least this long to read 場內餘額 after login
    _platform_launch_lock = threading.Lock()

    def _launch_jobs(self, names):
        """([(方案, role, platform, launch, account)], [方案 場內/場外 without launch])."""
        jobs, missing = [], []
        active = self.profiles.active_name
        for name in names:
            try:
                if name == active:
                    config = self.store.data
                    kinds = {r: getattr(self, r + "_platform").currentText()
                             for r in ("internal", "external")}
                else:
                    config = self.profiles.load_profile(name)
                    ui = config.get("ui", {})
                    kinds = {r: ui.get(r + "_platform", "") for r in ("internal", "external")}
            except Exception:
                continue
            for role, platform in kinds.items():
                if platform not in PLATFORMS:
                    continue            # 無 / 其他裝置 / not chosen
                settings = config.get("platforms", {}).get(platform, {})
                launch = (settings.get("launch") or {}).get(role)
                side = "場內" if role == "internal" else "場外"
                if not launch:
                    missing.append(f"{name} {side}")
                    continue
                account = str((settings.get("account_number") or {}).get(role, "") or "")
                jobs.append((name, role, platform, dict(launch), account))
        return jobs, missing

    def _refresh_open_platforms_menu(self) -> None:
        _, missing = self._launch_jobs([self.profiles.active_name])
        self.open_current_platforms_action.setText(
            "開啟目前方案的平台" + ("（需重新綁定）" if missing else ""))

    def _show_platform_launch_progress(self, value) -> None:
        """「平台開啟中（1/5）.」→「..」→「...」 every 0.5 s while the opened
        platforms are still logging in; n = windows that showed their account."""
        timer = getattr(self, "_launch_progress_timer", None)
        if value is None:
            if timer is not None:
                timer.stop()
            self._launch_progress = None
            return
        self._launch_progress = dict(value, dots=getattr(self, "_launch_progress", None)
                                     and self._launch_progress.get("dots", 0) or 0)
        if timer is None:
            timer = self._launch_progress_timer = QTimer(self)
            timer.setInterval(500)
            timer.timeout.connect(self._tick_platform_launch_progress)
        if not timer.isActive():
            timer.start()
        self._tick_platform_launch_progress()

    def platform_launch_text(self, dots: int = 3) -> str:
        """「平台開啟中（1/5）...」 and what is known so far ("" = none is
        opening): the computer's 快訊 and the phone's (使用者 2026-12-28)."""
        value = getattr(self, "_launch_progress", None)
        if not value:
            return ""
        # Fixed width: the missing dots are blanks as wide as a dot, so the
        # centred line does not move left and right.
        return "；".join([f"平台開啟中（{value['done']}/{value['total']}）"
                          + "." * dots + "\u2008" * (3 - dots), *value["lines"]])

    def _tick_platform_launch_progress(self) -> None:
        value = getattr(self, "_launch_progress", None)
        if not value:
            return
        value["dots"] = value.get("dots", 0) % 3 + 1
        flash_toast(self, self.platform_launch_text(value["dots"]), 1500,
                    logged=True)                     # the final 快訊 is logged

    def _show_platform_launch_note(self, text: str) -> None:
        # On the phone as long as here: the last one lists every platform.
        self._flash_with_phone(text, 4000, logged=True, phone_ms=toast_ms(text, 4000))
        self.log(text.replace("\n", "、"))

    def open_platforms(self, every: bool) -> None:
        """Start the bound cTrader / MT5 programs that are not running yet.
        Only starts programs; never clicks, fills or trades."""
        names = list(self.profiles.names()) if every else [self.profiles.active_name]
        self._open_platform_names(names)

    def _open_platform_names(self, names, only=None) -> None:
        """only: {"方案 的 平台", ...} to open just those (None = all)."""
        if self._active_tasks:
            # A fill / close is using the platform windows: open afterwards.
            with self._update_lock:
                if self._active_tasks:
                    self._platform_after_task = list(dict.fromkeys(
                        list(getattr(self, "_platform_after_task", None) or []) + list(names)))
                    task = getattr(self, "_active_task_name", "") or "操作平台"
                    self._show_platform_launch_note(f"正在{task}，完成後將自動開啟平台")
                    return
        with self._platform_launch_lock:
            if getattr(self, "_launching_platforms", False):
                jobs, _missing = self._launch_jobs(names)
                busy = getattr(self, "_platform_keys_in_progress", set())
                if all(platform_launch.key(job[3]) in busy for job in jobs):
                    self._show_platform_launch_note("平台正在開啟中")
                    return
                # Other platforms: open them right after (a program that is
                # running by then is skipped, never opened twice).
                self._platform_launch_queue = list(
                    getattr(self, "_platform_launch_queue", [])) + list(names)
                self._show_platform_launch_note("平台正在開啟中，其他平台會接著開啟")
                return
        jobs, missing = self._launch_jobs(names)
        if only is not None:
            jobs = [job for job in jobs if f"{job[0]} 的 {job[2]}" in only]
        if not jobs:
            self._show_platform_launch_note(
                ("還沒記住要開哪個平台：" + "、".join(missing)
                 + "。請先自己打開平台、登入帳號，再到「編輯」綁定場內／場外") if missing
                else "沒有要開的平台")
            return
        self._launching_platforms = True
        # The window the user is in now: put it back in front if a new
        # platform window jumps over it (Windows lets new programs do that).
        front = platform_launch.foreground_window()
        threading.Thread(target=self._open_platforms_task, args=(jobs, missing, front),
                         daemon=True).start()

    def _open_platforms_task(self, jobs, missing, front=0) -> None:
        note = self.signals.platform_launch_note.emit
        behind = None
        try:
            running = platform_launch.running()
            unique, seen = [], set()
            for job in jobs:                      # one program opened once
                key = platform_launch.key(job[3])
                if key not in seen:
                    seen.add(key)
                    unique.append((key, job))
            busy = getattr(self, "_platform_keys_in_progress", set())
            todo = [(key, job) for key, job in unique if key not in running and key not in busy]
            # Every cTrader first (it loads slowly), then the MT5s.
            todo.sort(key=lambda item: "MT5" in item[1][2].upper())
            if not todo:
                text = ("平台正在開啟中" if any(key in busy for key, _ in unique)
                        else f"{len(unique)} 個平台都已開啟")
                note(text + (f"；需重新綁定：{'、'.join(missing)}" if missing else ""))
                return
            self._platform_keys_in_progress = busy | {key for key, _ in todo}
            self._keep_on_top_while_opening(True)
            # cTrader windows (start-up picture too) go behind everything
            # the moment they appear, until the account check is done.
            behind = (platform_launch.BehindWhileOpening().start()
                      if QApplication.platformName() != "offscreen" else None)
            opened, failed = [], []
            for index, (key, job) in enumerate(todo):
                if index:
                    time.sleep(self.PLATFORM_LAUNCH_GAP)
                name, role, platform, launch, _account = job
                try:
                    platform_launch.start(launch)
                    opened.append((key, job))
                except Exception:
                    failed.append(f"{name} 的 {platform}")
                    self._platform_keys_in_progress.discard(key)
            parts = []
            if opened:
                parts.append("正在開啟：" + self._by_profile((j[0], j[2]) for _, j in opened))
            if failed:
                parts.append("找不到程式，請重新綁定：" + "、".join(failed))
            if missing:
                parts.append("需重新綁定：" + "、".join(missing))
            note("；".join(parts))
            # Programs are started: the next 開啟平台 (or the queued one) may
            # run while the (read-only) account check below is still waiting.
            self._finish_platform_launch()
            if opened:
                before = {pid for pids in running.values() for pid in pids}
                self._check_opened_accounts(opened, note, front, before)
        except Exception as exc:
            note(f"開啟平台失敗：{exc}")
        finally:
            if behind is not None:
                behind.stop()
            self._keep_on_top_while_opening(False)
            self._finish_platform_launch()
            for key, _job in locals().get("todo", []) or []:
                getattr(self, "_platform_keys_in_progress", set()).discard(key)

    @staticmethod
    def _by_profile(pairs) -> str:
        """[(方案, 平台)] -> 「甲 cTrader、MT5；乙 MT5」: one 方案 per line in 快訊."""
        grouped = {}
        for name, platform in pairs:
            grouped.setdefault(name, [])
            if platform not in grouped[name]:
                grouped[name].append(platform)
        return "\n".join(f"{name} {'、'.join(items)}" for name, items in grouped.items())

    def _keep_on_top_while_opening(self, on: bool) -> None:
        """While platforms start and are checked, 對沖小幫手 stays above them
        (Win32 topmost: no window re-creation). Afterwards it goes back to
        the user's 「保持最上層」 choice."""
        if QApplication.platformName() == "offscreen":
            return
        try:
            import ctypes
            keep = on or bool(getattr(self, "always_on_top", None) and self.always_on_top.isChecked())
            ctypes.windll.user32.SetWindowPos(
                int(self.winId()), -1 if keep else -2, 0, 0, 0, 0,     # TOPMOST / NOTOPMOST
                0x0001 | 0x0002 | 0x0010)                             # NOSIZE|NOMOVE|NOACTIVATE
        except Exception:
            pass

    def _finish_platform_launch(self) -> None:
        with self._platform_launch_lock:
            if not getattr(self, "_launching_platforms", False):
                return
            self._launching_platforms = False
            queued = list(getattr(self, "_platform_launch_queue", []))
            self._platform_launch_queue = []
        if queued:
            self.signals.platform_launch_queued.emit(list(dict.fromkeys(queued)))

    def _opened_account(self, key, platform) -> str:
        """Account shown by a window of this program now ("" = not yet)."""
        pids = set(platform_launch.running().get(key, []))
        shown = getattr(self, "_opened_windows", None)
        if shown is None:
            shown = self._opened_windows = {}
        for window in self.windows.list_windows():
            if process_id_for_window(window.handle) not in pids:
                continue
            title = str(window.title or "")
            if "MT5" in platform.upper():
                match = re.match(r"\s*(\d+)\s*[-–]", title)
                if match:
                    shown[key] = window.handle
                    return match.group(1)
            elif re.match(CTRADER_MAIN_TITLE, title, re.IGNORECASE):
                try:
                    account = str(WindowController._inspect_ctrader_account(window) or "")
                except Exception:
                    continue
                if account:
                    shown[key] = window.handle
                return account
        return ""

    # Opened platforms go full screen: the user calibrates them full screen,
    # and a smaller window broke the order-window / tick-box checks.
    PLATFORM_FULL_SCREEN = True

    def _show_opened_full_screen(self, key, guard) -> None:
        """Opened platform: full screen, then the user's window back on top."""
        hwnd = (getattr(self, "_opened_windows", None) or {}).pop(key, 0)
        if not self.PLATFORM_FULL_SCREEN or not platform_launch.maximize(hwnd):
            return
        guard["done"].add(hwnd)
        if guard.get("front") and not guard.get("stopped"):
            platform_launch.bring_back(guard["front"], hwnd)

    def _profile_config(self, name: str) -> dict:
        if name == self.profiles.active_name:
            return copy.deepcopy(self.store.data)
        return self.profiles.load_profile(name)

    def _profile_sheet_cash(self, sheet: dict):
        """(列, 場內餘額, 每日獲利/虧損) of a 方案's sheet, for writing those
        two cells. A sheet verdict (已達到獲利目標 / 每日最大虧損, ...) makes
        the trade values invalid, but the two cells are still read: writing
        the new day's values is what clears it. Seen 2026-12-10: the 方案 that
        hit its target the day before was not updated after 開啟平台 and had
        to be read by hand. Background thread."""
        for attempt in range(3):
            try:
                item = self.reader.read(sheet)
                return item.source_row, item.internal_balance, item.daily_pnl
            except ValidationError as exc:
                if attempt < 2:
                    time.sleep(0.7)        # formulas may still be updating
                    continue
                shown = getattr(exc, "display_values", None)
                row = getattr(exc, "source_row", None)
                if shown is None or row is None:
                    raise
                return (row, decimal_value(shown.get("internal_balance", "")),
                        decimal_value(shown.get("daily_pnl", "")))

    def _write_profile_balance(self, name: str, value: Decimal):
        """Write 場內餘額 to that 方案's own sheet and read it back.
        Returns (written, 每日獲利/虧損, 場內餘額 before); written False =
        the sheet already shows it."""
        sheet = copy.deepcopy(self._profile_config(name)["sheet"])
        row, old, pnl = self._profile_sheet_cash(sheet)
        if old is not None and abs(Decimal(str(old)) - value) < Decimal("0.01"):
            return False, pnl, old
        values = {"internal_balance": format(value, "f")}
        targets = self.reader.write_field_values(sheet, values, source_row=row)
        readback = self.reader.read_field_values(sheet, list(values), source_row=row)
        actual = str(readback.get(targets["internal_balance"], "")).strip()
        if decimal_value(actual) != decimal_value(values["internal_balance"]):
            raise ValidationError(f"寫回後讀到「{actual}」，跟 {value} 不一樣")
        return True, pnl, old

    def _read_opened_balances(self, ready, deadline) -> None:
        """Opened 場內 platforms on the bound account: read each balance
        (read-only on the platform), write it to that 方案's sheet when it
        changed. Keeps trying until the wait is over."""
        deadline = max(deadline, time.monotonic() + self.PLATFORM_BALANCE_WAIT)
        todo, values = dict(ready), {}
        while todo:
            for name, platform in list(todo.items()):
                try:
                    config = self._profile_config(name)
                    value = self._read_profile_balance(name, config, platform)
                    values[name] = Decimal(str(value)).quantize(Decimal("0.01"))
                    del todo[name]
                except Exception:
                    pass
            if not todo or time.monotonic() >= deadline:
                break
            time.sleep(self.PLATFORM_CHECK_EVERY)
        results = []
        for name, value in values.items():
            item = {"profile": name, "value": str(value)}
            if TEST_PROFILE_NAME in name:
                item["kind"] = "test"           # 名字有「測試」: read only, never written
            elif name == self.profiles.active_name:
                item["kind"] = "active"         # main thread: the normal fill + 更新
            else:
                try:
                    written, pnl, old = self._write_profile_balance(name, value)
                    item["kind"] = "written" if written else "same"
                    if pnl is not None:
                        item["pnl"] = str(pnl)
                    if old is not None:
                        item["last"] = str(old)
                except Exception as exc:
                    item.update(kind="error", error=plain_sheet_error(exc)[:200])
            results.append(item)
        self.signals.platform_balances_read.emit({"results": results, "unread": list(todo)})

    @staticmethod
    def _platform_balance_lines(results, unread):
        lines = []
        for item in results:
            name, value = item["profile"], money(Decimal(item["value"]))
            kind = item.get("kind")
            if kind == "confirmed":
                lines.append(f"{name}：{value}（已更新並讀回確認）")
            elif kind == "written":
                lines.append(f"{name}：{value}（已更新到試算表）")
            elif kind == "same":
                lines.append(f"{name}：{value}（跟試算表一樣）")
            elif kind == "test":
                lines.append(f"{name}：{value}（測試方案，不寫回）")
            elif kind == "active":
                same = item.get("last") is not None and Decimal(item["last"]) == Decimal(item["value"])
                lines.append(f"{name}：{value}" + ("（跟試算表一樣）" if same else "（已讀取，更新結果待確認）"))
            else:
                lines.append(f"⚠ {name}：{value}（寫回失敗，請手動更新：{item.get('error', '')}）")
        lines += [f"{name}：讀不到，請自己按讀取" for name in unread]
        return lines

    def _platform_balances_done(self, payload) -> None:
        """All opened 方案 read: update the current one, record today's
        初始餘額 where it is clear, and show ONE notice with every value; it
        only asks when a balance differs from the sheet's last one."""
        results, unread = payload.get("results", []), payload.get("unread", [])
        active = self.profiles.active_name
        manager = getattr(self, "_sheet_balance_sync_manager", None)
        reuse = manager is not None and manager.busy and manager.context == self._trade_settings_context()
        for item in results:
            if item.get("kind") == "active" and item["profile"] == active:
                last = self._sheet_internal_balance()   # before this update
                if last is not None:
                    item["last"] = str(last)
                item["pnl"] = str(self._current_daily_pnl())
        lines = self._platform_balance_lines(results, unread)
        for item in results:
            if item.get("kind") == "active" and item["profile"] == active:
                if not reuse:
                    self._update_balance_after_open(Decimal(item["value"]))
        clear, differ = self._day_start_offers(results)
        chosen = {}
        if differ:
            pick = self._ask_overnight_batch(lines, differ)
            for name, value, last in differ:
                if pick == "last":
                    chosen[name] = (last, value)
                elif pick == "value":
                    chosen[name] = (value, value)
        if differ:
            self.log("開啟平台後讀到的場內餘額：" + "；".join(lines))
        for name, start, value in clear:
            chosen.setdefault(name, (start, value))
        batch = {"lines": lines, "results": copy.deepcopy(results), "unread": unread,
                 "errors": [r["profile"] for r in results if r.get("kind") == "error"],
                 "pending": set(), "profile": active,
                 "sheet": self.store.data["sheet"].get("spreadsheet_url", ""),
                 "recorded": list(chosen), "choice_pending": bool(differ and pick not in ("last", "value")),
                 "started": time.monotonic()}
        self._platform_preparation = batch
        for name, (start, value) in chosen.items():
            try:
                self._record_day_start(name, start)
                if name != active and value is not None:
                    batch["pending"].add(name)
                if not (reuse and name == active):
                    self._start_pnl_after_day_start(name, start, value)
            except Exception as exc:
                batch["pending"].discard(name)
                batch["errors"].append(name)
                self.log(f"方案「{name}」的初始餘額沒有記錄：{exc}")
        if reuse:
            sample = next((r for r in results if r.get("kind") == "active" and r["profile"] == active), None)
            if sample is not None:
                manager.use_platform_sample(sample["value"], batch["choice_pending"])
            elif active in unread:
                manager.finish("平台餘額尚未讀取完成，請先確認後再重新讀取。")
            # else: the current 方案's platform was open already, not part of
            # this opening - its own sync reads the balance itself.
        self._finish_platform_preparation(batch)

    def _platform_pnl_readback_done(self, payload) -> None:
        batch, name, success = payload
        if batch is not None:
            batch["pending"].discard(name)
            if not success:
                batch["errors"].append(name)

    def _finish_platform_preparation(self, batch) -> None:
        if getattr(self, "_platform_preparation", None) is not batch:
            return
        waiting = (batch["pending"] or self._active_tasks or self._parameter_write_active
                   or self._parameter_write_pending or self._trade_settings_busy
                   or getattr(self, "_sheet_read_pending", False)
                   or getattr(getattr(self, "_sheet_balance_sync_manager", None), "active", False))
        if waiting and time.monotonic() - batch["started"] < 120:
            QTimer.singleShot(250, self, lambda: self._finish_platform_preparation(batch))
            return
        same_profile = (batch["profile"] == self.profiles.active_name
                        and batch["sheet"] == self.store.data["sheet"].get("spreadsheet_url", ""))
        draft = same_profile and (getattr(self, "_balance_button_state", "") == "ready"
                                  or getattr(self, "_day_start_button_state", "") == "ready")
        results = copy.deepcopy(batch.get("results", []))
        for item in results:
            if item.get("kind") == "active" and same_profile and item["profile"] == self.profiles.active_name and not waiting:
                actual = self._sheet_internal_balance()
                if actual is not None and decimal_value(actual) == decimal_value(item["value"]):
                    item["kind"] = "confirmed"
        unconfirmed = any(item.get("kind") == "active" for item in results)
        incomplete = bool(waiting or unconfirmed or batch["unread"] or batch["errors"] or batch["choice_pending"])
        if incomplete:
            title, status = "啟動準備尚待確認", "平台開啟與餘額處理結果如下，未完成的項目請先處理。"
        elif draft:
            title, status = "平台與餘額讀取完成", "每日獲利／虧損已計算，請按餘額旁的打勾寫回後再開始使用。"
        elif not same_profile:
            title, status = "平台與餘額處理完成", "目前方案已切換；切回原方案時會重新讀取並確認交易狀態。"
        elif self._balance_warning_active() or self.instruction is None:
            title, status = "平台與餘額讀取完成", "交易資料尚需確認，目前不能進場；請查看畫面提示。"
        else:
            title, status = "啟動準備完成", "平台已開啟，場內餘額與每日獲利／虧損已確認，可以開始使用。"
        lines = self._platform_balance_lines(results, batch["unread"]) if results else list(batch["lines"])
        for name in dict.fromkeys(batch["errors"]):
            lines.append(f"⚠ {name}：更新未完成，請切換至該方案確認。")
        if waiting:
            lines.append("部分更新仍未確認完成，請核對後再操作。")
        text = "；".join([title, status, "開啟平台後讀到的場內餘額：", *lines])
        if batch["recorded"]:
            text += "；已記今天初始餘額：" + "、".join(batch["recorded"])
        self._show_platform_launch_note(text)
        self._platform_preparation = None

    def _ask_overnight_batch(self, lines, differ):
        """"last" / "value" / None (closed without choosing)."""
        diff_lines = [f"{name}：讀到 {value:,.2f}，試算表上次 {last:,.2f}（差 {value - last:+,.2f}）"
                      for name, value, last in differ]
        box = QMessageBox(self)
        box.setWindowTitle("今天的初始餘額")
        box.setIcon(QMessageBox.Question)
        box.setText("開啟平台後讀到的場內餘額：\n" + "\n".join(lines) + "\n\n"
                    "這些方案跟試算表上次的場內餘額不一樣，可能有隔夜單在休市後平倉：\n"
                    + "\n".join(diff_lines) + "\n\n今天的初始餘額要用哪個？")
        use_last = box.addButton("用試算表上次的餘額（差額算今天盈虧）", QMessageBox.AcceptRole)
        use_value = box.addButton("用讀到的餘額", QMessageBox.RejectRole)
        box.setDefaultButton(use_last)
        box.exec()
        clicked = box.clickedButton()
        return "last" if clicked is use_last else "value" if clicked is use_value else None

    def _day_start_offers(self, results):
        """For read 方案 (not 測試) without today's 初始餘額:
        clear  = [(方案, 初始餘額, 場內餘額)] recorded without asking
                 (同試算表上次的餘額, or 每日獲利/虧損 already changed today);
        differ = [(方案, 場內餘額, 試算表上次的餘額)] to ask about."""
        clear, differ = [], []
        for item in results:
            name = item["profile"]
            if item.get("kind") == "test":
                continue
            try:
                if self._day_start_record_of(name) is not None:
                    continue
                active = name == self.profiles.active_name
                config = None if active else self.profiles.load_profile(name)
                changed = self._day_marked("pnl_changed_day", config)
            except Exception:
                continue                        # 方案 cannot be loaded: do not ask
            value = Decimal(item["value"]).quantize(Decimal("0.01"))
            if changed:
                pnl = decimal_value(item.get("pnl"))
                if pnl is not None:             # cannot work it out: do not guess
                    clear.append((name, value - pnl.quantize(Decimal("0.01")), None))
                continue
            last = decimal_value(item.get("last"))
            if last is None or abs(last - value) < Decimal("0.01"):
                clear.append((name, value, value))
            else:
                differ.append((name, value, last.quantize(Decimal("0.01"))))
        return clear, differ

    def _start_pnl_after_day_start(self, name, start, value) -> None:
        """After recording 初始餘額: 每日獲利/虧損 = 場內餘額 − 初始餘額 (0 when
        they are the same). Current 方案: filled with a check (press it to
        write); another 方案: written to its own sheet in the background.
        value None = 每日獲利/虧損 already counts today: left as it is."""
        if value is None:
            return
        if name == self.profiles.active_name:
            self._fill_pnl_from_day_start(value)
            return
        pnl = format((Decimal(str(value)) - Decimal(str(start))).quantize(Decimal("0.01")), "f")
        threading.Thread(target=self._write_profile_pnl,
                         args=(name, pnl, getattr(self, "_platform_preparation", None)), daemon=True).start()

    def _write_profile_pnl(self, name, pnl, preparation=None) -> None:
        success = False
        try:
            sheet = copy.deepcopy(self.profiles.load_profile(name)["sheet"])
            row = self._profile_sheet_cash(sheet)[0]
            values = {"daily_pnl": pnl}
            targets = self.reader.write_field_values(sheet, values, source_row=row)
            readback = self.reader.read_field_values(sheet, list(values), source_row=row)
            actual = str(readback.get(targets["daily_pnl"], "")).strip()
            if decimal_value(actual) != decimal_value(pnl):
                raise ValidationError(f"寫回後讀到「{actual}」")
            self.log(f"方案「{name}」的每日獲利/虧損已寫回 {pnl} 並讀回確認。")
            success = True
        except Exception as exc:
            self.signals.platform_launch_note.emit(
                f"⚠ 方案「{name}」的每日獲利/虧損沒有寫回（{plain_sheet_error(exc)}），請切到它手動更新")
        finally:
            self.signals.platform_pnl_readback.emit((preparation, name, success))

    def _update_balance_after_open(self, value: Decimal) -> None:
        """Current 方案: same as reading by hand and pressing 更新."""
        if self._manual_cash_today():
            self.log("手動模式：開啟平台後讀到的場內餘額沒有自動寫回。")
            return
        sheet = self._sheet_internal_balance()
        if sheet is not None and abs(sheet - value) < Decimal("0.01"):
            return
        self.log(f"開啟平台後讀到場內餘額 {value}：自動寫回試算表。")
        self._update_cash_by_itself({"internal_balance": value})      # not a hand update

    def _day_start_record_of(self, name: str):
        if name == self.profiles.active_name:
            config = self.store.data
        else:
            config = self.profiles.load_profile(name)
        record = (config.get("ui", {}) or {}).get("day_start_balance")
        if isinstance(record, dict) and record.get("day") == self._trading_day_now():
            return record
        return None

    def _keep_user_front(self, guard, alive) -> None:
        """A just-opened platform window took the front: put the user's
        window back, once per platform window. Stops for good when the user
        has moved to another window themselves."""
        front = guard.get("front", 0)
        if not front or guard.get("stopped") or not alive:
            return
        now = platform_launch.foreground_window()
        if not now or now == front:
            return
        pid = process_id_for_window(now)
        if pid == os.getpid():
            return                           # 對沖小幫手's own window / 快訊
        new = {p for pids in alive.values() for p in pids} - guard["before"]
        if pid not in new:
            guard["stopped"] = True          # the user picked another window
            return
        if now in guard["done"]:
            return                           # the user clicked it themselves
        guard["done"].add(now)
        if not platform_launch.bring_back(front, now):
            self.log("平台視窗跳到前面，無法自動拉回原本的視窗")

    def _check_opened_accounts(self, opened, note, front=0, before=()) -> None:
        """Wait (read-only) for each opened program to show its account and
        compare it with the bound one. Never switches or clicks anything."""
        waiting = {key: job for key, job in opened}
        guard = {"front": front, "before": set(before), "done": set(), "stopped": False}
        # PLATFORM_LOGIN_WAIT for each 方案 being opened (more take longer).
        profiles = max(1, len({job[0] for job in waiting.values()}))
        deadline = time.monotonic() + self.PLATFORM_LOGIN_WAIT * profiles
        ready = {}                       # 方案 -> 場內 platform opened correctly
        all_right = True                 # every opened window shows its account
        total, logged_in, lines = len(waiting), 0, []
        progress = self.signals.platform_launch_progress.emit
        progress({"done": 0, "total": total, "lines": []})
        digits = lambda text: re.sub(r"\D", "", str(text))
        while waiting and time.monotonic() < deadline:
            time.sleep(self.PLATFORM_CHECK_EVERY)
            try:
                alive = platform_launch.running()
            except Exception:
                alive = None
            try:
                self._keep_user_front(guard, alive)
            except Exception:
                pass
            results = []                    # one 快訊 per round, not per line
            for key, job in list(waiting.items()):
                name, role, platform, launch, expected = job
                if alive is not None and key not in alive:
                    del waiting[key]        # closed before the check finished
                    all_right = False
                    results.append(f"{name} 的 {platform} 已關閉，略過核對帳號")
                    continue
                try:
                    shown = self._opened_account(key, platform)
                except Exception:
                    shown = ""
                if not shown:
                    continue
                del waiting[key]
                logged_in += 1
                try:
                    self._show_opened_full_screen(key, guard)
                except Exception:
                    pass
                if expected and digits(shown) != digits(expected):
                    all_right = False
                    results.append(f"⚠ {name} 的 {platform} 開的是帳號 {shown}，"
                                   f"綁定的是 {expected}，請手動切換後再交易")
                else:
                    # Same 方案 on one line: 「✓ 測試 的 cTrader（帳號 …）、MT5（帳號 …）已正確開啟」
                    results.append(("ok", name, f"{platform}（帳號 {shown}）"))
                    if role == "internal":
                        ready[name] = platform
            # 「平台開啟中（n/N）...」 keeps moving until every window is checked.
            lines += results
            progress({"done": logged_in, "total": total, "lines": self._opened_lines(lines)})
        progress(None)
        # The last 快訊: 「平台開啟完成（n/N）」 first, the details under it.
        if lines:
            note("；".join([f"平台開啟完成（{logged_in}/{total}）",
                            "請等待場內餘額與每日獲利／虧損讀取完成。"] + self._opened_lines(lines)))
        if waiting:
            note("還沒登入完成，請自行確認：" + self._by_profile(
                (name, platform) for name, role, platform, launch, expected in waiting.values()))
        if ready:
            self._read_opened_balances(ready, deadline)

    @staticmethod
    def _opened_lines(lines) -> list:
        """Opened correctly: one line per 方案 (its platforms joined); other
        lines (⚠ / closed) stay as they are, in order."""
        out, row_of = [], {}
        for line in lines:
            if isinstance(line, tuple):
                _kind, name, part = line
                if name in row_of:
                    out[row_of[name]][1].append(part)
                else:
                    row_of[name] = len(out)
                    out.append((name, [part]))
            else:
                out.append(line)
        return [f"✓ {item[0]} 的 {'、'.join(item[1])} 已正確開啟" if isinstance(item, tuple)
                else item for item in out]

    def open_help(self, section="") -> None:
        dialog = ThemedDialog(self)
        dialog.setWindowTitle("Help")
        dialog.resize(690, 490)
        layout = QVBoxLayout(dialog)
        text = QTextBrowser()
        text.setReadOnly(True)
        text.setOpenLinks(False)
        content = (
            """
            <style>
              body { font-size: 13px; line-height: 1.5; }
              h2 { margin: 12px 0 5px; }
              li { margin-bottom: 3px; }
              a { color: #af9aff; text-decoration: none; }
            </style>
            <h2>快速開始</h2>
            <ol>
              <li>選擇方案與場內／場外平台，先<a href="action:settings">設定試算表</a>。</li>
              <li>MT5／cTrader 是剛裝好的，先照<a href="#fresh_platform">這幾個設定</a>改一次。</li>
              <li><a href="action:bind_internal">綁定場內</a>、<a href="action:bind_external">綁定場外</a>視窗；將交易平台視窗最大化。
              校準建議用模擬帳戶：先綁定模擬帳戶、校準完，再換回原本的帳號重新綁定一次，位置會留著。</li>
              <li>從左到右依序<a href="action:calibrate_ctrader">校準 cTrader</a>、
              <a href="action:calibrate_mt5">校準 MT5</a> 或
              <a href="action:calibrate_tv">校準 TradingView</a>。
              MT5 第二階段請先自行開啟新訂單視窗。</li>
              <li>按「重新讀取」核對方向、手數及止盈止損，再按「填入場內／場外／兩邊」。</li>
            </ol>
            <h2><a name="fresh_platform"></a>剛裝好的平台，先改這幾個設定</h2>
            <p><b>MT5</b></p>
            <ol>
              <li>按 Ctrl+O，到「交易」分頁勾選<b>一鍵交易</b>（One Click Trading）並同意條款；
              沒開的話，「全部平倉」要用的選單不會出現。</li>
              <li>左邊沒有商品清單的話，按 <b>Ctrl+M</b> 叫出「市場報價」。找到要交易的商品
              （黃金通常叫 XAUUSD 或 GOLD，後面可能多幾個字母；找不到就在清單上按右鍵選「顯示全部」），
              用滑鼠把它<b>拖到中間的圖表區</b>放開，就會打開它的圖表。</li>
              <li>按 <b>Ctrl+T</b> 叫出下方工具箱，停在「交易」分頁；按 <b>F9</b> 會打開新訂單視窗。</li>
              <li>校準第二階段前先打開新訂單視窗，類型選<b>市場執行</b>。</li>
            </ol>
            <p><b>cTrader</b></p>
            <ol>
              <li>左下角 Settings → Application → General，Language 選 <b>English</b>；
              小幫手認的是英文欄名。</li>
              <li>同一個 Application 裡的 Assets，交易單位選 <b>Lots</b>。</li>
              <li>在 Positions 清單的任一個欄名上按右鍵，勾選 Symbol、Quantity、Direction、
              Entry price、SL、TP、Created。</li>
              <li>Quick Trade 裡的「Close all positions without warning」不要勾。</li>
            </ol>
            <p>校準時畫面上是哪個商品都可以，不一定要黃金；真的要填入時，才會核對商品對不對。</p>
            <p>兩個平台都先最大化再校準；之後改了螢幕縮放或換螢幕，要重新校準。
            打開平台時不要用「以系統管理員身分執行」，不然小幫手按不到它。</p>
            <h2 id="open_platforms">開啟平台：每個帳號一個 cTrader 捷徑</h2>
            <ol>
              <li>在 cTrader 的「設定」裡，把啟動模式改成<b>多個設定檔（Multiple profiles）</b>。</li>
              <li>按<b>建立新設定檔</b>，名字取得跟方案一樣好認（例如「Lark 考試」），
              勾選建立桌面捷徑，再按建立。</li>
              <li>用這個捷徑開 cTrader，登入這個方案要用的帳號。</li>
              <li>回到小幫手，<b>重新綁定</b>場內／場外視窗一次。綁定結果出現
              「啟動方式：…設定檔「Lark 考試」」就完成了。</li>
            </ol>
            <p><b>讓每個 cTrader 校準都準：先固定一個版面。</b>
            在其中一個 cTrader 把交易面板、圖表和顏色排好，存成<b>工作區（Workspace）</b>；
            其他設定檔開起來後都載入這個工作區。工作區存在 cTrader ID 底下，
            不同 cTrader ID 要各自排成一樣。視窗都用最大化、放在同一個螢幕，
            載入後先看一眼和原本那個一樣再校準。</p>
            <p>之後按右上角「開啟平台」，就會用這個設定檔開 cTrader，開好後會核對帳號；
            帳號不對會通知你，不會操作它。捷徑檔可以搬走或刪掉，不影響。</p>
            <p>MT5：每個 MT5 裝在自己的資料夾，綁定時會記住是哪一個，不用捷徑。
            想多開同一家 MT5 的不同帳號，可以請 AI 幫你建立。</p>
            <h2>建立方案與試算表權限</h2>
            <p>新方案會清空試算表網址與場內／場外視窗綁定；欄位校準保留，
            自動進場選項會關閉。看到紅點時，按該按鈕完成設定。</p>
            <p>第一次設定試算表：按<b>編輯 → 試算表設定 →「一步一步教我設定」</b>，
            每一步都有連結，照著做就好（共 7 步，免費，不用綁信用卡）。
            之後的新方案只要把試算表分享給同一個 email，再貼上網址。</p>
            <h2>校準前建立模擬帳戶</h2>
            <p>若還沒有方便測試的持倉，可前往
            <b>IC Markets 官方網站</b>申請模擬帳戶，分別選擇
            <b>cTrader</b> 與 <b>MetaTrader 5 (MT5)</b>，
            在對應桌面平台登入、回小幫手<b>綁定這個模擬帳戶</b>後，再逐階段校準。
            校準持倉列表不用有持倉；校準修改視窗時，請先自行開啟已有的
            <b>Demo 持倉</b>與它的修改視窗。
            不需要為了校準使用 Live 帳戶。校準掃描本身不會下單。</p>
            <p>校準頁標籤的 (6/7) 是已儲存位置數/總數，
            不是交易安全驗收。紅點可在「顯示設定」關閉。</p>
            <h2>填入與進場</h2>
            <p>未勾選「自動進場」時，填入只會寫入交易欄位；
            勾選後會在帳戶與表單核對通過時自動進場；若使用 Live 帳戶，會送出真實訂單。
            缺校準點會列出清單；數值未按 Enter 則會先詢問確認。
            按 ESC 可中止後續動作。</p>
            <h2>交易參數與工具</h2>
            <p>餘額及每日盈虧：輸入後按 Enter 或「更新」才更新進度尺。
            每日盈虧可用 <code>=+30</code> 或 <code>=-30</code> 調整。
            休市後第一次讀取場內餘額，會問要不要記成今天的初始餘額；之後按每日盈虧格子裡的
            旗子，會重新讀取餘額並填入「目前餘額 − 初始餘額」，再按 Enter 或「更新」寫回。
            「場內進場點位」是寫回表格的參數；
            成功寫回並讀回確認後可作為手動價格；不會自動繪製 TV。</p>
            <p>同步場外 SL／TP、繪製 TradingView 可以單獨執行；勾選「同步」後，
            兩邊進場核對完會自動同步場外 SL／TP。各平台視窗位置或縮放變動後請重新校準。</p>
            <p><a href="action:sheet_url">打開試算表</a></p>
            """
        )
        from .balance_help import HELP_HTML
        import re
        # Keep the existing Help window and typography; replace its old flag
        # location description and add a directly addressable chapter.
        content = re.sub(r"休市後第一次讀取場內餘額.*?再按 Enter 或「更新」寫回。",
                         "餘額與每日盈虧計算，請參閱「餘額與今日盈虧」。", content, flags=re.S)
        if not TRADINGVIEW_ENABLED:
            # Switched off: there is no 「校準 TradingView」 key to follow it to.
            content = re.sub(r'\s*或\s*<a href="action:calibrate_tv">校準 TradingView</a>', "", content)
            content = content.replace("可作為手動價格；不會自動繪製 TV。", "可作為手動價格。")
            content = content.replace("同步場外 SL／TP、繪製 TradingView 可以", "同步場外 SL／TP 可以")
        # A line of the text above that ends in Chinese is not a place for a
        # gap: 「校準 cTrader、 校準 MT5」, 「…好認， 勾選…」.
        content = re.sub(r"(?<=[\u3001\u3002\uff0c\uff1b\uff1a\u4e00-\u9fff])[ \t]*\n[ \t]*(?=[^\s<]|<a |<b>)", "", content)
        text.setHtml(content.replace("<h2>交易參數與工具</h2>",
                                    HELP_HTML + "<h2>交易參數與工具</h2>"))
        if section == "balance_pnl":
            self._mark_balance_intro_read()
            QTimer.singleShot(0, dialog, lambda: text.scrollToAnchor("balance_pnl"))
        text.anchorClicked.connect(
            lambda url: self._handle_help_link(dialog, text, url.toString())
        )
        layout.addWidget(text)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("關閉")
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.setStyleSheet(DIALOG_THEME)
        dialog.install_chrome()
        dialog.exec()

    def _handle_help_link(
        self, dialog: QDialog, browser: QTextBrowser, link: str
    ) -> None:
        if link.startswith("#"):
            browser.scrollToAnchor(link[1:])
            return
        if link.startswith(("https://", "http://")):
            webbrowser.open(link)
            return
        if not link.startswith("action:"):
            return
        action = link.removeprefix("action:")
        dialog.accept()
        QTimer.singleShot(0, self, lambda: self._run_help_action(action))

    def _run_help_action(self, action: str) -> None:
        reopen_delay: int | None = None
        if action == "settings":
            self.open_settings()
            reopen_delay = 150
        elif action == "bind_internal":
            started = self.bind_role_window("internal")
            reopen_delay = None if started else 150
        elif action == "bind_external":
            started = self.bind_role_window("external")
            reopen_delay = None if started else 150
        elif action == "calibrate_ctrader":
            self.open_calibration("cTrader")
            reopen_delay = 150
        elif action == "calibrate_mt5":
            self.open_calibration("MT5")
            reopen_delay = 150
        elif action == "calibrate_tv":
            self.open_calibration("TradingView")
            reopen_delay = 150
        elif action == "sheet_url":
            self.open_sheet_url()
            reopen_delay = 150
        if reopen_delay is not None:
            QTimer.singleShot(reopen_delay, self, self.open_help)

    def save_config(self) -> None:
        self.store.save()
        self.profiles.save_profile(self.profiles.active_name, self.store.data)

    def _same_account_both_sides(self) -> str:
        """The account when 場內 and 場外 are bound to the very same one
        ("" when they differ, or when it is not known)."""
        platform = self.internal_platform.currentText()
        if platform not in PLATFORMS or self.external_platform.currentText() != platform:
            return ""
        saved = self.store.data["platforms"].get(platform, {})
        if platform == "cTrader":
            accounts = saved.get("account_number") or {}
            one = str(accounts.get("internal", "")).strip()
            return one if one and one == str(accounts.get("external", "")).strip() else ""
        bound, titles = saved.get("window_bound") or {}, saved.get("window_title") or {}
        one = str(titles.get("internal", ""))
        if not (bound.get("internal") and bound.get("external") and one
                and one == str(titles.get("external", ""))):
            return ""
        number = re.match(r"\s*(\d+)", one)
        return number.group(1) if number else "MT5"

    def _ctrader_sides_not_told_apart(self) -> bool:
        """場內 and 場外 are both cTrader, both bound under the same window
        name, and an account number is missing: every cTrader carries that
        name, so with one cTrader open both sides are found - and filled - in
        that one window (2026-12-26: the same window bound twice while its
        account could not be read; nothing said, both forms filled there)."""
        if not (self.internal_platform.currentText() == "cTrader"
                == self.external_platform.currentText()):
            return False
        saved = self.store.data["platforms"].get("cTrader") or {}
        bound, titles = saved.get("window_bound") or {}, saved.get("window_title") or {}
        accounts = saved.get("account_number") or {}
        return bool(
            bound.get("internal") and bound.get("external")
            and str(titles.get("internal", "")) == str(titles.get("external", ""))
            and not (str(accounts.get("internal", "")).strip()
                     and str(accounts.get("external", "")).strip()))

    def _launch_for_binding(self, platform: str, role: str, pid: int):
        """Worker, read-only: how the bound window's program was started
        (for 開啟平台) plus the receipt lines about it."""
        try:
            launch = platform_launch.launch_info_for_pid(pid, platform)
        except Exception:
            launch = None
        if not launch:
            return None, ""
        note = "\n啟動方式：" + platform_launch.describe(launch)
        previous = (self.store.data["platforms"].get(platform, {})
                    .get("launch", {}).get(role) or {}).get("kind")
        if launch["kind"] == platform_launch.BROKER:
            note += "\n點數輸入：自動用「券商版 cTrader 方式」"
        elif launch["kind"] == platform_launch.OFFICIAL:
            if previous == platform_launch.BROKER:
                note += "\n點數輸入：改回原本方式"
            if not launch.get("profile"):
                note += ("\n⚠ 這個視窗不是用捷徑開的，之後「開啟平台」只會開預設的 cTrader。"
                         "\n　 想開指定帳號：先用該帳號的捷徑開 cTrader，再綁定一次。")
        return launch, note

    def _save_bound_window(self, platform: str, role: str, pattern: str, *,
                           launch=None) -> None:
        platform_config = self.store.data["platforms"][platform]
        platform_config["window_title"][role] = pattern
        platform_config.setdefault("window_bound", {})[role] = True
        if launch:
            platform_config.setdefault("launch", {})[role] = dict(launch)
        self.store.save()
        self.profiles.save_profile(self.profiles.active_name, self.store.data)
        persisted = self.profiles.load_profile(self.profiles.active_name)
        saved_pattern = persisted["platforms"][platform]["window_title"][role]
        if saved_pattern != pattern:
            raise RuntimeError("綁定沒有存進目前的方案，請再綁定一次；還是一樣就重新打開小幫手。")
        self.store.data = persisted
        self.store.save()
        self.automation.config = self.store.data

    def save_ui_state(self) -> None:
        self.store.data["ui"].update(
            {
                "internal_platform": self.internal_platform.currentText(),
                "external_platform": self.external_platform.currentText(),
                "tv_draw_internal": self.tv_draw_internal.isChecked(),
                "side_panel_enabled": (
                    self.side_panel_checkbox.isChecked()
                    if hasattr(self, "side_panel_checkbox") else True
                ),
                "show_calibration_badges": (
                    self.show_calibration_badges.isChecked()
                    if hasattr(self, "show_calibration_badges")
                    else bool(self.store.data["ui"].get(
                        "show_calibration_badges", True))
                ),
                "auto_entry_on_fill_both": self.auto_entry_on_fill_both.isChecked(),
                "auto_fast_pair": True,
                "auto_sync_sl_tp_after_entry": (
                    self.auto_sync_sl_tp_after_entry.isChecked()
                    if hasattr(self, "auto_sync_sl_tp_after_entry")
                    else bool(self.store.data["ui"].get(
                        "auto_sync_sl_tp_after_entry", True
                    ))
                ),
                "auto_draw_tv_after_entry": self.auto_draw_tv_after_entry.isChecked(),
            }
        )
        self.save_config()

    def _refresh_auto_option_dependencies(self) -> None:
        """Update the visual hierarchy without triggering workflow actions.

        Checkboxes are unselected with blocked Qt signals, not by calling
        the confirmation handlers recursively.
        """
        first = getattr(self, "auto_entry_on_fill_both", None)
        sync = getattr(self, "auto_sync_sl_tp_after_entry", None)
        third = getattr(self, "auto_draw_tv_after_entry", None)
        fast = getattr(self, "auto_fast_pair", None)
        if first is None or third is None:
            return
        first_checked = first.isChecked()
        if fast is not None:
            fast.setEnabled(False)
        if sync is not None:
            if not first_checked and sync.isChecked():
                was_blocked = sync.blockSignals(True)
                sync.setChecked(False)
                sync.blockSignals(was_blocked)
            sync.setEnabled(first_checked)
        sync_checked = bool(sync is not None and sync.isChecked())
        third.setToolTip(
            "雙邊進場核對成功及自動同步 SL/TP 後，再繪製 TradingView。"
            if first_checked and sync_checked else
            "請先勾選「自動進場」與「同步」。"
        )
        if (not first_checked or not sync_checked) and third.isChecked():
            was_blocked = third.blockSignals(True)
            third.setChecked(False)
            third.blockSignals(was_blocked)
        third.setEnabled(first_checked and sync_checked)

    def _keep_fast_pair_enabled(self, enabled: bool) -> None:
        """Ignore legacy speed-off state; entry itself still requires opt-in."""
        if not enabled:
            was=self.auto_fast_pair.blockSignals(True)
            self.auto_fast_pair.setChecked(True)
            self.auto_fast_pair.blockSignals(was)

    def _confirm_auto_entry_toggle(self, enabled: bool) -> None:
        """Explicit opt-in; switching off takes effect immediately."""
        if not enabled:
            TradingHelperApp._refresh_auto_option_dependencies(self)
            self.save_ui_state()
            self.log("已關閉「填入兩邊時自動進場」；維持原本只填欄位流程。")
            return
        accepted = QMessageBox.question(
            self,
            "啟用自動進場？",
            "按下「填入兩邊」後自動進場"
            + (
                "並同步場外 SL／TP。"
                if getattr(
                    self, "auto_sync_sl_tp_after_entry", None
                ) is None or self.auto_sync_sl_tp_after_entry.isChecked()
                else "；不會自動同步場外 SL／TP。"
            )
            + "Live 會建立真實倉位；結果不明時停止，不補單或平倉。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
            yes_text="啟用", no_text="取消",
        )
        if accepted != QMessageBox.Yes:
            self.auto_entry_on_fill_both.blockSignals(True)
            self.auto_entry_on_fill_both.setChecked(False)
            self.auto_entry_on_fill_both.blockSignals(False)
            TradingHelperApp._refresh_auto_option_dependencies(self)
            return
        TradingHelperApp._refresh_auto_option_dependencies(self)
        self.save_ui_state()
        self.log("已開啟自動進場；只有雙邊帳戶、持倉辨識與表單均核對通過才送單。")

    def _confirm_future_auto_option(
        self, checkbox: QCheckBox, enabled: bool, label: str
    ) -> None:
        """Store future opt-in only; never run broker/TV workflows."""
        if enabled:
            if (checkbox in (self.auto_sync_sl_tp_after_entry, self.auto_draw_tv_after_entry)
                    and not self.auto_entry_on_fill_both.isChecked()):
                checkbox.blockSignals(True)
                checkbox.setChecked(False)
                checkbox.blockSignals(False)
                TradingHelperApp._refresh_auto_option_dependencies(self)
                return
            if (checkbox is self.auto_draw_tv_after_entry
                    and not self.auto_sync_sl_tp_after_entry.isChecked()):
                checkbox.blockSignals(True)
                checkbox.setChecked(False)
                checkbox.blockSignals(False)
                TradingHelperApp._refresh_auto_option_dependencies(self)
                return
        if not enabled:
            TradingHelperApp._refresh_auto_option_dependencies(self)
            self.save_ui_state()
            return
        if checkbox is self.auto_sync_sl_tp_after_entry:
            title = "啟用自動同步？"
            message = (
                "雙邊進場核對後會同步場外 SL／TP。"
                "Live 會修改真實持倉的止盈止損。啟用？"
            )
        else:
            title = f"啟用「{label}」？"
            message = (
                "雙邊進場與 SL／TP 完成後會在 TradingView 繪圖。"
                "Live 自動進場會建立真實倉位。啟用？"
            )
        accepted = QMessageBox.question(
            self,
            title,
            message,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
            yes_text="啟用", no_text="取消",
        )
        if accepted != QMessageBox.Yes:
            checkbox.blockSignals(True)
            checkbox.setChecked(False)
            checkbox.blockSignals(False)
            TradingHelperApp._refresh_auto_option_dependencies(self)
            return
        TradingHelperApp._refresh_auto_option_dependencies(self)
        self.save_ui_state()
        self.log(f"已啟用自動化後續步驟：「{label}」；未通過安全核對會停止。")

    def _binding_text(self, platform: str, role: str, pattern: str) -> str:
        """「cTrader・帳號 1234567」: the bound account next to the rule."""
        if not pattern:
            return "尚未綁定"
        settings = self.store.data.get("platforms", {}).get(platform, {})
        account = str((settings.get("account_number") or {}).get(role, "") or "").strip()
        if not account and "MT5" in platform.upper():
            match = re.match(r"\s*(\d+)", str(pattern))
            account = match.group(1) if match else ""
        shown = readable_title_rule(pattern)
        return f"{shown}・帳號 {account}" if account else f"{shown}・還沒讀到帳號"

    def _save_bound_account(self, platform: str, role: str, account_number: str) -> None:
        platform_config = self.store.data["platforms"][platform]
        platform_config.setdefault("account_number", {})[role] = account_number
        self.store.save()
        self.profiles.save_profile(self.profiles.active_name, self.store.data)
    def switch_profile(self, name: str) -> None:
        if getattr(self, "_trade_settings_busy", False):
            return
        if self._profile_switching or not name:
            return
        previous = self.profiles.active_name
        if name == previous:
            return
        self._close_profile_setup_windows()
        switched = False
        try:
            self.save_ui_state()
            self.profiles.set_active(name)
            switched = True
            self.store.data = self.profiles.load_profile(name)
            self.store.save()
            self.automation.config = self.store.data
            self.automation.profile_name = name
            # A phone switch calls this directly; keep the desktop selector
            # showing the profile that is actually active.
            self._set_profile_combo(name)
            self._apply_profile_ui()
            self._set_day_start_button_state("idle")
            self._set_balance_button_state("idle")
            self._position_parameter_warnings()
            self._refresh_position_status()
            self.log(f"已切換方案：{name}")
            # 目前持倉 follows the 方案 you switch to (a drop-down choice is reset).
            self._live_prefer = None
            if not getattr(self, "_auto_profile_switch", False):
                # Switched by hand counts (the automatic switch back to the
                # 方案 that opened the trade does not).
                self._after_close_user_action()
            payload = getattr(self, "live_pnl_payload", None)
            if not (payload or {}).get("choices"):
                self.live_pnl_profile.show_payload(None, name)
            self._profile_sheet_notice = self._trade_settings_context()
            self.read_sheet()
            self._refresh_live_context()
            self._on_live_raw(None, rerun=True)
            QTimer.singleShot(1500, self, self._prefetch_ctrader_tabs)
        except Exception as exc:
            if switched:
                # Never leave the screen showing one profile while the data
                # belongs to another: put the previous profile back fully.
                try:
                    self.profiles.set_active(previous)
                    self.store.data = self.profiles.load_profile(previous)
                    self.store.save()
                    self.automation.config = self.store.data
                    self.automation.profile_name = previous
                    self._apply_profile_ui()
                except Exception:
                    crash_log.record("roll back failed profile switch")
            self._set_profile_combo(self.profiles.active_name)
            QMessageBox.critical(self, "方案", f"切換方案失敗，已保留「{self.profiles.active_name}」。\n{exc}")

    def _close_profile_setup_windows(self) -> None:
        """Windows that set up ONE 方案 (綁定視窗、校準) close when the 方案 on
        the screen changes - a switch, a new one, a deleted one - so it is
        never unclear which 方案 they belong to. (After 「建立方案」 the open
        綁定視窗 silently became the new 方案's, 2026-12-26.)"""
        binding = getattr(self, "_window_binding_dialog", None)
        if binding is not None:
            binding.close()
            self._window_binding_dialog = None
        calibration = getattr(self, "_calibration_window", None)
        if calibration is not None:
            # (normally modal, so this is only a guard when the change comes
            # from elsewhere)
            try:
                calibration.reject()
            except RuntimeError:
                pass
            self._calibration_window = None

    def _say_test_profile(self, name) -> None:
        """「測試」「測試1」… follow the test rules; nothing said so."""
        if is_test_profile(name):
            text = (f"「{name}」是測試用方案：可以重複進場，平倉後不更新餘額，也不寫回試算表。\n"
                    "正式交易請用別的名稱。")
            self.log(text.replace("\n", ""))
            self._flash_with_phone(text, 6000, logged=True)

    def create_profile(self) -> None:
        if getattr(self, "_trade_settings_busy", False):
            return
        name, accepted = themed_input_text(
            self, "建立方案", "方案名稱：", next_profile_name(self.profiles.names()),
            profile_name=True,
        )
        name = name.strip()
        if not accepted:
            return
        try:
            self._close_profile_setup_windows()
            self.save_ui_state()
            self.profiles.create(name, self.store.data)
            self.store.data = self.profiles.load_profile(name)
            self.store.save()
            self.automation.config = self.store.data
            self.automation.profile_name = name
            self._refresh_profile_combo(name)
            # Reflect the new scheme's disarmed automation without any broker I/O.
            self._apply_profile_ui()
            if not (getattr(self, "live_pnl_payload", None) or {}).get("choices"):
                self.live_pnl_profile.show_payload(None, name)     # as a switch does
            self.log(f"已建立方案：{name}（自動化預設關閉；cTrader 輸入方式為預設）")
            self._say_test_profile(name)
        except Exception as exc:
            QMessageBox.warning(self, "建立方案", str(exc))

    def save_current_profile(self) -> None:
        try:
            self.save_ui_state()
            self.log(f"已儲存方案：{self.profiles.active_name}")
        except Exception as exc:
            QMessageBox.warning(self, "儲存方案", str(exc))

    def _close_still_running(self, title: str, what: str) -> bool:
        """True (and said): the close of the 方案 on the screen is still being
        worked on - balance, sheet, next SL. All of that is kept by the
        方案's name. Renamed in those seconds, the next-SL job stayed under
        the old name for good: every key grey, 兩邊平倉 too, until a restart
        (2026-12-26)."""
        name = self.profiles.active_name
        if name in self.__dict__.get("_next_sl_jobs", {}):
            doing = "正在準備下一筆 SL"
        elif self._close_followup_mine() or self._close_background_pending(name):
            doing = "剛平倉，正在讀取餘額並寫回試算表"
        else:
            return False
        QMessageBox.information(
            self, title, f"方案「{name}」{doing}。\n請等它完成再{what}（通常幾秒，最多約兩分鐘）。")
        return True

    def rename_profile(self) -> None:
        if getattr(self, "_trade_settings_busy", False):
            return
        if self._close_still_running("重新命名方案", "改名"):
            return
        old_name = self.profiles.active_name
        name, accepted = themed_input_text(
            self, "重新命名方案", "新名稱：", text=old_name, profile_name=True
        )
        name = name.strip()
        if not accepted or name == old_name:
            return
        if self._close_still_running("重新命名方案", "改名"):     # (closed while the box was open)
            return
        try:
            self.profiles.rename(old_name, name)
            self._follow_profile_rename(old_name, name)
            self.store.data = self.profiles.load_profile(name)
            self.store.save()
            self.automation.config = self.store.data
            self.automation.profile_name = name
            self._refresh_profile_combo(name)
            if not (getattr(self, "live_pnl_payload", None) or {}).get("choices"):
                self.live_pnl_profile.show_payload(None, name)     # as a switch does
            self.log(
                f"方案已重新命名：{old_name} → {name}；"
                "cTrader SL/TP 輸入方式視為新方案，恢復預設。"
            )
            self._say_test_profile(name)
        except Exception as exc:
            QMessageBox.warning(self, "重新命名方案", str(exc))

    def _follow_profile_rename(self, old_name: str, name: str) -> None:
        """目前持倉 remembers positions by 方案 name: carry them over, and look
        the MT5 window up again now instead of after the 30 s wait."""
        monitor = getattr(self, "_live_pnl_monitor", None)
        if monitor is not None:
            monitor.rename_profile(old_name, name)
        resolved = getattr(self, "_live_resolved", None)
        if isinstance(resolved, dict):
            for key in [k for k in resolved if k and k[0] == old_name]:
                resolved[(name,) + tuple(key[1:])] = resolved.pop(key)
        if getattr(self, "_live_prefer", None) == old_name:
            self._live_prefer = name
        if getattr(self, "_close_followup_owner", None) == old_name:
            self._close_followup_owner = name
        self.__dict__.setdefault("_profile_renamed", {})[old_name] = name
        running = self.__dict__.setdefault("_close_bg_running", {})
        if old_name in running:
            running[name] = running.pop(old_name)
        if self.__dict__.get("_stale_after_background") == old_name:
            self._stale_after_background = name
        held = self.__dict__.get("_held_closes", {})
        if old_name in held:
            # Its phone notice still waits for the balance: one notice per
            # close after a rename as well (it went out on its own later).
            close_id, title, body = held.pop(old_name)
            waiting = held[name] = (close_id, title,
                                    name + body[len(old_name):] if body.startswith(old_name) else body)
            QTimer.singleShot(self.CLOSE_PUSH_WAIT_MS, self, lambda: self._send_held_close(name, waiting))
        cards = self._after_close_cards()
        card = cards.pop(old_name, None)
        if card is not None:
            card["profile"] = name
            cards[name] = card
        followups = self.__dict__.setdefault("_close_followups", {})
        followup = followups.pop(old_name, None)
        if followup is not None:
            followup["profile"] = name
            # The next explicit read establishes the renamed profile's binding.
            try:
                followup["followup_context"] = self._close_followup_context(name)
                followups[name] = followup
            except Exception:
                pass
        watch = self.__dict__.get("_close_balance_watches", {}).pop(old_name, None)
        if watch is not None and followups.get(name) is watch["card"]:
            # Its 場內 balance is still looked at every 10 s: under the new
            # name from here on (it ended without a word).
            self._watch_close_balance(name, watch["card"], watch["value"])
        counting = self.__dict__.setdefault("_closed_card_counting", {})
        if old_name in counting:
            counting[name] = counting.pop(old_name)
        models = self.__dict__.setdefault("_live_models", {})
        if old_name in models:
            models[name] = models.pop(old_name)
        single = getattr(self, "single_live", None)
        if single is not None:
            single.rename(old_name, name)
        previous = getattr(self, "_live_prev_choices", None)
        if previous:  # a renamed 方案 is not a new position
            self._live_prev_choices = [name if n == old_name else n for n in previous]
        self._live_configs_at = -1e9
        # 交易紀錄 is kept by 方案 name too: the open trade's row stayed under
        # the old name for good, its close made a second row with no entry,
        # and the status line said 「沒有平倉紀錄」 (2026-12-26).
        history = getattr(self, "close_history", None)
        if history is not None:
            try:
                history.rename_profile(old_name, name)
            except Exception as exc:
                self.log(f"交易紀錄沒有跟著改名（{exc}）；舊名稱的紀錄會留在原名稱下。")
            view = getattr(self, "close_history_view", None)
            if view is not None:
                view.refresh()

    def delete_profile(self) -> None:
        if getattr(self, "_trade_settings_busy", False):
            return
        if self._close_still_running("刪除方案", "刪除"):
            return
        name = self.profiles.active_name
        history = getattr(self, "close_history", None)
        try:
            from . import position_status
            held = position_status.holding(self, name, history.rows() if history is not None else []) is True
        except Exception:
            held = False
        answer = QMessageBox.question(
            self,
            "刪除方案",
            # It was the plain question also with a trade open: the position
            # was then out of LAB's reach, 休市平倉 included (2026-12-26).
            (f"方案「{name}」還有持倉。\n"
             "刪除後，LAB 不會再顯示、同步或平掉這筆持倉，休市平倉也不會處理它。\n"
             "建議先平倉再刪除。仍要刪除這個方案及其設定嗎？") if held
            else f"刪除方案「{name}」及其設定？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
            yes_text="仍要刪除" if held else "刪除", no_text="取消",
        )
        if answer != QMessageBox.Yes:
            return
        if self._close_still_running("刪除方案", "刪除"):          # (closed while the box was open)
            return
        try:
            self._close_profile_setup_windows()
            active = self.profiles.delete(name)
            if history is not None:
                try:
                    # (a new 方案 of the same name started as 「持倉中」)
                    history.end_unrecorded(name, "方案已刪除，平倉結果未記錄")
                    view = getattr(self, "close_history_view", None)
                    if view is not None:
                        view.refresh()
                except Exception:
                    pass
            self.__dict__.setdefault("_close_followups", {}).pop(name, None)
            card = self._after_close_cards().get(name)
            if card is not None:
                self._remove_after_close_card(card, "刪除方案")
            self.__dict__.get("_live_models", {}).pop(name, None)
            self.store.data = self.profiles.load_profile(active)
            self.store.save()
            self.automation.config = self.store.data
            self.automation.profile_name = active
            self._refresh_profile_combo(active)
            self._apply_profile_ui()
            self.log(f"已刪除方案：{name}")
            self.read_sheet()
        except Exception as exc:
            QMessageBox.warning(self, "刪除方案", str(exc))

    def _apply_profile_ui(self) -> None:
        self._after_close_notify_at = None
        self._profile_sheet_notice = None
        ui = self.store.data["ui"]
        self.internal_platform.blockSignals(True)
        self.external_platform.blockSignals(True)
        self.tv_draw_internal.blockSignals(True)
        badge_toggle=getattr(self,"show_calibration_badges",None)
        if badge_toggle is not None:
            badge_toggle.blockSignals(True)
        self.auto_entry_on_fill_both.blockSignals(True)
        self.auto_sync_sl_tp_after_entry.blockSignals(True)
        self.auto_draw_tv_after_entry.blockSignals(True)
        fast_control=getattr(self,"auto_fast_pair",None)
        if fast_control is not None:
            fast_control.blockSignals(True)
        self.internal_platform.setCurrentIndex(platform_index(self.internal_platform, ui["internal_platform"]))
        self.external_platform.setCurrentIndex(platform_index(self.external_platform, ui["external_platform"]))
        self.tv_draw_internal.setChecked(bool(ui.get("tv_draw_internal", False)))
        if badge_toggle is not None:
            badge_toggle.setChecked(
                bool(ui.get("show_calibration_badges", True))
            )
        self.auto_entry_on_fill_both.setChecked(
            bool(ui.get("auto_entry_on_fill_both",False))
        )
        self.auto_sync_sl_tp_after_entry.setChecked(
            bool(ui.get("auto_sync_sl_tp_after_entry", True))
        )
        self.auto_draw_tv_after_entry.setChecked(
            bool(ui.get("auto_draw_tv_after_entry",False))
        )
        if fast_control is not None:
            fast_control.setChecked(True)
        self.internal_platform.blockSignals(False)
        self.external_platform.blockSignals(False)
        self.tv_draw_internal.blockSignals(False)
        if badge_toggle is not None:
            badge_toggle.blockSignals(False)
        self.auto_entry_on_fill_both.blockSignals(False)
        self.auto_sync_sl_tp_after_entry.blockSignals(False)
        self.auto_draw_tv_after_entry.blockSignals(False)
        if fast_control is not None:
            fast_control.blockSignals(False)
        # These are saved per 方案 too: show the switched-to 方案's values.
        for name, key in (("rest_close_checkbox", "rest_close_enabled"),):
            box = getattr(self, name, None)
            if box is not None:
                box.blockSignals(True)
                box.setChecked(ui.get(key) is True)
                box.blockSignals(False)
        random_box = getattr(self, "random_tpsl_checkbox", None)
        if random_box is not None:
            random_box.blockSignals(True)
            random_box.setChecked(random_targets.config(ui).get("enabled") is True)
            random_box.blockSignals(False)
            TradingHelperApp._refresh_random_tpsl_dot(self)
        self.sheet_instruction = None
        self._random_used = None
        TradingHelperApp._refresh_auto_option_dependencies(self)
        # Dependencies are checked without emitting clicked/toggled events;
        # a restored preference never triggers broker I/O by itself.
        ui["auto_entry_on_fill_both"] = self.auto_entry_on_fill_both.isChecked()
        ui["auto_fast_pair"] = True
        ui["auto_sync_sl_tp_after_entry"] = (
            self.auto_sync_sl_tp_after_entry.isChecked()
        )
        ui["auto_draw_tv_after_entry"] = (
            self.auto_draw_tv_after_entry.isChecked()
        )
        self.instruction = None
        self._balance_warning_context = None
        self._balance_range_warning_latch = None
        self._expected_sl_warning_latch = None
        self._sheet_validation_warning = None
        self._display_trade_values = None
        self.balance_warning_badge.hide()
        if getattr(self, "pnl_warning_badge", None) is not None:
            self.pnl_warning_badge.hide()
        self._show_trade_sheet_settings((self._trade_settings_context(), None, "請先讀取試算表。"))
        self._fill_waiting_for_sheet = None
        self._fill_confirmed_text.clear()
        self.ruler_sheet_values = None
        self.ruler_sheet_status = "切換方案後，請等待試算表載入"
        self._ruler_confirmed_parameters = {
            "internal_balance": "", "daily_pnl": "",
        }
        self.manual_entry_price = None
        self._primary_entry_price_pending = None
        self.entry_price_input.clear()
        self.entry_price_value.clear()
        # Display only: resetting the box must never write 「多」 into the
        # new 方案's sheet (its own read shows the sheet's real direction).
        self._pending_direction = None
        with QSignalBlocker(self.internal_direction_input):
            self.internal_direction_input.setCurrentIndex(0)
        for entry in self.parameter_inputs.values():
            entry.clear()
            entry.setPlaceholderText("")
        for label in self.data_labels.values():
            label.setText("-")
        if hasattr(self, "_refresh_ruler"):
            self._refresh_ruler()
        if hasattr(self,"_refresh_calibration_badges"):
            self._refresh_calibration_badges()

        sidebar_toggle = getattr(self, "side_panel_checkbox", None)
        if sidebar_toggle is not None:
            sidebar_toggle.blockSignals(True)
            sidebar_toggle.setChecked(bool(ui.get("side_panel_enabled", True)))
            sidebar_toggle.blockSignals(False)
            if getattr(self, "side_panel", None) is not None:
                if sidebar_toggle.isChecked():
                    self.side_panel.start()
                else:
                    self.side_panel.suspend()

    def _refresh_profile_combo(self, selected: str) -> None:
        self._profile_switching = True
        self.profile_combo.set_names(self.profiles.names())
        self.profile_combo.setCurrentText(selected)
        self._profile_switching = False

    def _set_profile_combo(self, selected: str) -> None:
        self._profile_switching = True
        self.profile_combo.setCurrentText(selected)
        self._profile_switching = False

    def reorder_profiles(self, names: list[str]) -> None:
        if self._profile_switching:
            return
        self.profiles.reorder(names)
        self.log("已更新方案順序。")

    # ---- 關閉程式時一起關平台 / 開程式時問要不要開平台 -----------------------
    def close_by_user(self) -> None:
        """The window's own ✕: the user closes 對沖小幫手 on purpose, so the
        platforms are closed too. (A close sent from outside, e.g. a restart,
        leaves the platforms as they are.)"""
        self._user_closing = True
        try:
            self.close()
        finally:
            self._user_closing = False

    def nativeEvent(self, event_type, message):
        # Closed from the taskbar (「關閉視窗」) or Alt+F4: Windows sends
        # SC_CLOSE - the user closes on purpose, same question as the ✕.
        # (A restart posts WM_CLOSE directly and still skips the question.)
        if sys.platform == "win32" and event_type == b"windows_generic_MSG":
            try:
                import ctypes
                from ctypes import wintypes
                msg = ctypes.cast(int(message), ctypes.POINTER(wintypes.MSG)).contents
                if msg.message == 0x0112 and (int(msg.wParam) & 0xFFF0) == 0xF060:
                    QTimer.singleShot(0, self, self._close_from_taskbar)
                    return True, 0
            except (AttributeError, ValueError, TypeError, OverflowError):
                pass
        return super().nativeEvent(event_type, message)

    def _close_from_taskbar(self) -> None:
        """The main window comes to the front first (also when minimised or
        behind the platforms), then the same question as the ✕."""
        if self.isMinimized() or self.isHidden():
            self.showNormal()
        self.raise_()
        self.activateWindow()
        try:
            platform_launch.bring_back(int(self.winId()))
        except Exception:
            pass
        self.close_by_user()

    def toast_top(self) -> int:
        """快訊 start at the top of the 帳號進度 numbers (flash_toast)."""
        ruler = self.account_ruler
        return ruler.mapTo(self, QPoint(0, 0)).y() + 44

    def _positions_profiles(self) -> set:
        """方案 that still have a position the helper can see (MT5 read)."""
        monitor = getattr(self, "_live_pnl_monitor", None)
        opened = getattr(monitor, "_open", None) or {}
        return {name for tickets in list(opened.values()) for name in tickets.values()}

    def _platforms_to_close(self):
        """([pid, ...] of bound platforms to close, [方案 kept open],
        ["方案 的 平台", ...] that would close)."""
        jobs, _missing = self._launch_jobs(list(self.profiles.names()))
        busy = self._positions_profiles()
        keep = {platform_launch.key(job[3]) for job in jobs if job[0] in busy}
        running = platform_launch.running()
        pids, names = [], []
        for job in jobs:
            key = platform_launch.key(job[3])
            if key in keep or not running.get(key):
                continue
            names.append(f"{job[0]} 的 {job[2]}")
            for pid in running.get(key, []):
                if pid not in pids:
                    pids.append(pid)
        return pids, sorted(busy), names

    def _confirm_user_close(self):
        """None = cancel the close; else pids of platforms to close."""
        try:
            pids, busy, names = self._platforms_to_close()
        except Exception as exc:
            self.log(f"關閉時沒辦法確認平台（{exc}），平台都留著。")
            return []
        if not pids and not busy:
            return []                           # nothing open: just close
        box = QMessageBox(self)
        box.setWindowTitle("關閉對沖小幫手")
        box.setIcon(QMessageBox.Question)
        box.setText("是否連同未持倉的平台一起關閉？")
        both = box.addButton("一起關閉", QMessageBox.AcceptRole)
        only = box.addButton("只關閉本程式", QMessageBox.RejectRole)
        box.setDefaultButton(both)
        # Closed from the taskbar the window may be minimised or behind the
        # platforms: the question comes to the very front so it is seen.
        box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        QTimer.singleShot(0, box, lambda: (box.raise_(), box.activateWindow(),
                                      platform_launch.bring_back(int(box.winId()))
                                      if hasattr(platform_launch, "bring_back") else None))
        box.exec()
        clicked = box.clickedButton()
        if clicked is both:
            return pids
        if clicked is only:
            return []
        return None                             # 取消 / ✕: keep running

    def _check_platforms_at_start(self) -> None:
        """Start-up: if a bound platform is not running, ask once whether to
        open them all (read-only check in the background)."""
        def task():
            try:
                jobs, _missing = self._launch_jobs(list(self.profiles.names()))
                running = platform_launch.running()
                closed = sorted({f"{job[0]} 的 {job[2]}" for job in jobs
                                 if platform_launch.key(job[3]) not in running})
            except Exception:
                closed = []
            self.signals.platforms_missing_at_start.emit(closed)
        threading.Thread(target=task, daemon=True).start()

    def _ask_open_platforms_at_start(self, closed) -> None:
        """Start-up: tick which of the platforms that are not open yet to
        open (all ticked), or open them all."""
        self._startup_platform_check_pending = False
        # Only 測試 方案 are not open: no question. Another 方案 not open:
        # asked, with the 測試 ones listed too.
        if all(is_test_profile(label.partition(" 的 ")[0]) for label in closed):
            return
        box = QMessageBox(self)
        box.setWindowTitle("開啟平台")
        box.setProperty("phoneDialog", True)
        box.setIcon(QMessageBox.Question)
        box.setText("這些方案的平台還沒開，要開啟哪些？")
        rows = {}
        for label in closed:
            name, _, platform = label.partition(" 的 ")
            rows.setdefault(name, []).append(platform)
        ticks = []                       # (方案, QCheckBox): one line per 方案
        # Ticked as last time: a 方案 left unticked then starts unticked
        # (a 方案 never seen here starts ticked).
        unticked = set(self._shared_setting("start_open_unticked", []) or [])
        for name, platforms in rows.items():
            tick = QCheckBox(f"{name}（{'、'.join(platforms)}）".replace("&", "&&"), box)
            install_checkmark_only_indicator(tick)
            tick.setChecked(name not in unticked)
            box._auxiliary_layout.addWidget(tick)
            ticks.append((name, tick))
        # One open key: 「全部開啟」 while every 方案 is ticked, 「開啟勾選的方案」
        # once one is unticked (greyed out when none is left).
        go = box.addButton("全部開啟", QMessageBox.AcceptRole)
        box.addButton("先不要", QMessageBox.RejectRole)
        box.setDefaultButton(go)

        def follow_ticks(*_):
            picked = sum(tick.isChecked() for _name, tick in ticks)
            go.setText("全部開啟" if picked == len(ticks) else "開啟勾選的方案")
            go.setEnabled(picked > 0)
        for _name, tick in ticks:
            tick.toggled.connect(follow_ticks)
        follow_ticks()
        def show_prompt():
            box.raise_()
            box.activateWindow()
            if QApplication.platformName() != "offscreen":
                platform_launch.bring_back(int(box.winId()))
        QTimer.singleShot(0, box, show_prompt)
        # The current 方案's platforms already open: its sheet / balance sync
        # goes on behind this question (see SheetBalanceSync._modal_blocks).
        self._startup_open_box, self._startup_closed_profiles = box, set(rows)
        try:
            box.exec()
        finally:
            self._startup_open_box, self._startup_closed_profiles = None, set()
            if getattr(self, "_startup_sl_pending", False):
                self._startup_sl_pending = False
                self._prepare_sl_after_sync()
        if box.clickedButton() is not go:
            return                      # 「先不要」 / ✕: last choice kept
        names = [name for name, tick in ticks if tick.isChecked()]
        # Remember for next start (方案 not asked this time keep their mark).
        asked = {name for name, _tick in ticks}
        self._set_shared_setting("start_open_unticked", sorted(
            (unticked - asked) | {name for name, tick in ticks if not tick.isChecked()}))
        if len(names) == len(ticks):
            self.open_platforms(True)
        elif names:
            self._open_platform_names(names)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._update_in_progress and not self._allow_update_exit:
            event.ignore()
            return
        close_pids = []
        if getattr(self, "_user_closing", False):
            close_pids = self._confirm_user_close()
            if close_pids is None:
                event.ignore()
                return
        self._cancel_balance_reentry()
        if self._fill_waiting_for_sheet and "balance_reentry" in self._fill_waiting_for_sheet:
            self._fill_waiting_for_sheet = None
        QApplication.instance().removeEventFilter(self)
        inventory = getattr(self, '_close_inventory', None)
        if inventory is not None:
            inventory.stop()
        monitor = getattr(self, "_live_pnl_monitor", None)
        if monitor is not None:
            monitor.stop()
        quote = self.__dict__.get("_margin_quote")
        if quote is not None:
            quote.stop()
        self._mobile_resume_timer.stop()
        remote = getattr(self, "remote_controller", None)
        self._send_close_push()
        self._join_held_close(None)
        if remote is not None:
            remote.stop()
        self.save_ui_state()
        self._pending_news_alerts.clear()
        self._news_alert_timer.stop()
        if self._news_alert_dialog is not None:
            self._news_alert_dialog.close()
        panel = getattr(self, "side_panel", None)
        if panel is not None:
            panel.close()
        calendar = getattr(self, '_event_calendar', None)
        if calendar is not None:
            calendar.close()
        self.emergency.close()
        event.accept()
        if close_pids:
            # A separate small process closes them and answers cTrader's own
            # 「要關閉嗎？」 (the user already chose 一起關閉): this window
            # closes at once and never hangs waiting for the platforms.
            if not platform_launch.spawn_close_helper(close_pids):
                platform_launch.close_programs(close_pids)
        self.main_window_closed.emit()


def _calibration_error(exc) -> str:
    """plain_task_error() for the calibration window: 「編輯」 is behind it."""
    return plain_task_error(exc).replace("就到「編輯」重新綁定", "按「關閉」回到「編輯」頁重新綁定")


class CalibrationDialog(ThemedDialog):
    capture_finished = Signal(object)
    inspection_finished = Signal(object)
    hover_finished = Signal(object)
    inventory_finished = Signal(object)
    preview_progress = Signal(int)
    preview_guard_ready = Signal(object)
    preview_finished = Signal(object)
    mt5_bulk_found = Signal(object)

    def __init__(self, app: TradingHelperApp, platform: str):
        super().__init__(app)
        self.app = app
        self.platform = platform
        self.setProperty("calibrationPopup", True)
        self.setWindowTitle(f"校準 {platform}")
        self.resize(850, 550)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        layout = QVBoxLayout(self)
        # Let the custom titlebar use the full dialog width, like the main
        # window. Keep the previous inset for the calibration body itself.
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        content = QWidget(self)
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(9, 9, 9, 9)
        content_layout.setSpacing(6)
        layout.addWidget(content)
        self._calibration_content = content
        self._calibration_content_layout = content_layout
        descriptions = {
            "cTrader": "將交易平台最大化，再依序校準。",
            "MT5": "將交易平台最大化，再依序校準。",
            "TradingView": "按欄位右側「手動擷取」校準。",
        }
        content_layout.addWidget(QLabel(descriptions.get(platform, "選擇項目後校準；舊設定會保留到你主動變更。")))
        if platform != "TradingView":
            # Calibration clicks real platform controls (right-click menus,
            # the close-all button for its confirmation); a demo account makes
            # every step harmless.
            demo_note = QLabel(
                "⚠ 校準會實際點擊平台上的按鈕和選單，建議用模擬帳戶：先登入模擬帳戶、到「編輯」頁綁定它，再來校準。"
                "換回原本的帳號後重新綁定一次就好，位置不用重做。")
            demo_note.setObjectName("calibrationDemoAccountNote")
            demo_note.setWordWrap(True)
            demo_note.setStyleSheet("color:#f0b36a;")
            content_layout.addWidget(demo_note)
        self.radios: dict[str, QRadioButton] = {}
        self._calibration_radio_group = QButtonGroup(self)
        self._calibration_tabs = QTabWidget(self)
        self._calibration_tabs.setObjectName("calibrationTabs")
        # Long tab captions produce tiny arrow controls at the right edge.
        # Use short descriptive titles; instructions remain inside each page.
        self._calibration_tabs.tabBar().setUsesScrollButtons(False)
        self._stage_keys: list[tuple[str, ...]] = []
        self._stage_titles: list[str] = []
        self._stage_dots: list[QLabel] = []
        self._field_capture_buttons: dict[str, QPushButton] = {}
        self._field_capture_dots: dict[str, QLabel] = {}
        self._searched_keys: set[str] = set()       # looked for since this window opened
        self._capture_buttons: list[QPushButton] = []
        self._capture_running = False
        keys_all = tuple(key for key, _ in CALIBRATION_TARGETS[platform])
        bulk_keys = tuple(key for key in keys_all if is_bulk_close_key(key))
        if platform == "cTrader":
            after_keys = set(POSITION_GRID_KEYS+POSITION_EDIT_KEYS+bulk_keys)
            before = tuple(key for key in keys_all if key not in after_keys)
            grid = tuple(key for key in keys_all if key in POSITION_GRID_KEYS)
            modify = tuple(key for key in keys_all if key in POSITION_EDIT_KEYS)
            stages = (
                ("① 進場前", before),
                ("② 持倉列表", grid),
                ("③ 修改視窗", modify),
                ("④ 全關（選用）", bulk_keys),
            )
        elif platform in {"MT5", "BYBIT MT5", "原版MT5"}:
            # In MT5 the toolbar launcher is in the MAIN window, while
            # order fields are in a distinct popup. Mixing both in one
            # inventory makes one of them appear "not found" every time.
            launcher = ("new_order_button", "trade_tab")
            order_fields = (
                "lot_input", "bid_price_left", "ask_price_right",
                "sl_input", "tp_input",
                "order_submit_buy", "order_submit_sell",
            )
            grid = tuple(key for key in keys_all if key in POSITION_GRID_KEYS)
            modify = tuple(key for key in keys_all if key in POSITION_EDIT_KEYS)
            stages = (
                ("① 主視窗", launcher),
                ("② 新訂單", order_fields),
                ("③ 持倉列表", grid),
                ("④ 修改視窗", modify),
                ("⑤ 全關（選用）", bulk_keys),
            )
        else:
            stages = (("繪圖工具與價格欄位", keys_all),)
        for stage_index, (title, stage_keys) in enumerate(stages):
            page = QWidget(self._calibration_tabs)
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, 0, 0, 0)
            page_layout.setSpacing(0)
            page_layout.setAlignment(Qt.AlignTop)
            card = QFrame(page)
            card.setObjectName("calibrationStageCard")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(10, 8, 10, 6)
            card_layout.setSpacing(5)
            page_layout.addWidget(card, 0, Qt.AlignTop)
            selected_keys = set(stage_keys)
            for key, label in CALIBRATION_TARGETS[platform]:
                if key not in selected_keys:
                    continue
                shown_label = (
                    "已進場持倉的平倉按鈕"
                    if key == "position_close_button" else label
                )
                radio = QRadioButton(shown_label, page)
                if stage_index == 0 and key == stage_keys[0]:
                    radio.setChecked(True)
                self.radios[key] = radio
                radio.toggled.connect(
                    lambda _checked=False: self._refresh_clear_calibration_button()
                )
                self._calibration_radio_group.addButton(radio)
                if key == "position_close_button":
                    target_row = QWidget(page)
                    target_layout = QHBoxLayout(target_row)
                    target_layout.setContentsMargins(0, 1, 2, 1)
                    target_layout.setSpacing(8)
                    target_layout.addWidget(radio, 1)
                    capture = QPushButton("手動擷取欄位", target_row)
                    capture.setObjectName("capturePositionCloseButton")
                    capture.setToolTip(
                        "自動尋找不到時使用。倒數期間把游標停在持倉列最右側的平倉按鈕中央；"
                        "只記錄位置，不會點擊或平倉。"
                    )
                    capture.clicked.connect(
                        lambda checked=False, close_radio=radio:
                            (close_radio.setChecked(True), self.capture())
                    )
                    self._capture_buttons.append(capture)
                    badge_host = QWidget(target_row)
                    badge_grid = QGridLayout(badge_host)
                    badge_grid.setContentsMargins(0, 0, 0, 0)
                    badge_grid.setSpacing(0)
                    badge_grid.addWidget(capture, 0, 0)
                    missing_dot = QLabel(badge_host)
                    missing_dot.setObjectName("positionCloseCalibrationMissingDot")
                    missing_dot.setFixedSize(6, 6)
                    missing_dot.setStyleSheet(
                        "background-color:#fa5362;border-radius:3px;"
                    )
                    missing_dot.setAttribute(Qt.WA_TransparentForMouseEvents)
                    badge_grid.addWidget(
                        missing_dot, 0, 0, Qt.AlignRight | Qt.AlignTop
                    )
                    target_layout.addWidget(badge_host)
                    card_layout.addWidget(target_row)
                    self.position_close_capture_button = capture
                    self.position_close_missing_dot = missing_dot
                elif platform == "TradingView" or is_bulk_close_key(key):
                    target_row = QWidget(page)
                    target_layout = QHBoxLayout(target_row)
                    target_layout.setContentsMargins(0, 1, 2, 1)
                    target_layout.setSpacing(8)
                    target_layout.addWidget(radio, 1)
                    if is_bulk_close_key(key):
                        # Each bulk field is found on its own (an MT5 menu
                        # cannot show both at once); manual capture is
                        # offered if the automatic search fails.
                        capture = QPushButton("自動尋找", target_row)
                        capture.setObjectName(f"autoFindCalibration_{key}")
                        capture.setToolTip("自動在平台上找出這個欄位，確認後才儲存；不會點平倉")
                        capture.clicked.connect(
                            lambda checked=False, field_key=key, field_radio=radio:
                                (field_radio.setChecked(True), self.auto_find_bulk_field(field_key))
                        )
                    else:
                        capture = QPushButton("手動擷取", target_row)
                        capture.setObjectName(f"captureCalibration_{key}")
                        capture.setToolTip("將滑鼠停在此欄位上，倒數結束後儲存座標")
                        capture.clicked.connect(
                            lambda checked=False, field_key=key, field_radio=radio:
                                (field_radio.setChecked(True), self.capture())
                        )
                    self._capture_buttons.append(capture)
                    badge_host = QWidget(target_row)
                    badge_grid = QGridLayout(badge_host)
                    badge_grid.setContentsMargins(0, 0, 0, 0)
                    badge_grid.setSpacing(0)
                    badge_grid.addWidget(capture, 0, 0)
                    missing_dot = QLabel(badge_host)
                    missing_dot.setObjectName(f"calibrationMissingDot_{key}")
                    missing_dot.setFixedSize(6, 6)
                    missing_dot.setStyleSheet(
                        "background-color:#fa5362;border-radius:3px;"
                    )
                    missing_dot.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                    badge_grid.addWidget(
                        missing_dot, 0, 0, Qt.AlignRight | Qt.AlignTop
                    )
                    target_layout.addWidget(badge_host)
                    card_layout.addWidget(target_row)
                    self._field_capture_buttons[key] = capture
                    self._field_capture_dots[key] = missing_dot
                else:
                    card_layout.addWidget(self._field_row(page, key, radio))
            if platform in {"MT5", "BYBIT MT5", "原版MT5"} and stage_index == 0:
                card_layout.addWidget(_wrapped(
                    "把 MT5 放到最大。上面要有「新訂單」那排工具列，"
                    "下面要有「交易」那排分頁（沒有就按 Ctrl+T）。"))
            if platform in {"MT5", "BYBIT MT5", "原版MT5"} and stage_index == 1:
                card_layout.addWidget(_wrapped(
                    "先點一下 MT5，按 F9 打開「新訂單」（New Order）視窗，類型選「市場執行」（Market Execution）。"
                    "哪個商品都可以。這個校準視窗擋到就拖開。"
                ))
                card_layout.addWidget(_wrapped(
                    "預覽時，左右兩個大的報價數字要各有一個黃框。"
                ))
            if platform == "cTrader" and stage_index == 0:
                ctrader_hint = QLabel(
                    f"{CT_ENGLISH}。"
                    f"把 cTrader 放到最大，右邊的下單面板停在「Market」（{CT_OPEN_PANEL}）。"
                    "止盈／止損要勾起來、保持展開，避免下單按鈕移位。哪個商品都可以。"
                )
                ctrader_hint.setWordWrap(True)
                ctrader_hint.setObjectName("ctraderOrderPanelCalibrationHint")
                card_layout.addWidget(ctrader_hint)
            if set(stage_keys)==set(POSITION_GRID_KEYS):
                where = ("cTrader 下面停在「Positions」" if platform == "cTrader"
                         else "MT5 下面停在「交易」分頁（沒有就按 Ctrl+T）")
                card_layout.addWidget(_wrapped(
                    f"{where}。沒有持倉也可以找，最多一筆。"
                ))
                if "position_close_button" in stage_keys:
                    close_help = QLabel(
                        "找不到時，手動擷取持倉列最右側平倉按鈕，再以黃框核對；不會點擊或平倉。"
                    )
                    close_help.setWordWrap(True)
                    close_help.setObjectName("positionCloseCalibrationHelp")
                    close_help.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                    card_layout.addWidget(close_help)
            elif set(stage_keys)==set(POSITION_EDIT_KEYS):
                card_layout.addWidget(_wrapped(
                    "這一頁要先有一筆持倉："
                    f"在平台上雙擊它的{' TP' if platform == 'cTrader' else '止損（S/L）'}，"
                    "修改視窗打開後再按尋找。"
                    + ("裡面的 Stop loss、Take profit 1 都要勾起來。" if platform == "cTrader" else "")
                ))
            if stage_keys == bulk_keys and bulk_keys:
                # The close-all scope is a trading preference; it lives in the
                # main automation row's gear settings, not in calibration.
                hint = QLabel('先找「全部平倉」，再找 Yes。找 Yes 要用模擬帳戶、有一筆持倉：確認視窗程式會自己叫出來，'
                              '只記位置，不會按 Yes。'
                              if platform == 'cTrader' else
                              '要先做完 ③，MT5 的「一鍵交易」也要開著（Ctrl+O →「交易」分頁）。'
                              '每一欄按「自動尋找」：會在 SL 欄按右鍵並點開「批量操作」，不會點平倉。')
                hint.setObjectName('bulkCloseCalibrationHint')
                hint.setWordWrap(True)
                card_layout.addWidget(hint)
            # The bulk page searches per field (buttons on each row).
            if platform != "TradingView" and not (stage_keys == bulk_keys and bulk_keys):
                scan = QPushButton("自動尋找欄位", page)
                scan.setToolTip("只找目前開啟畫面的候選位置；不儲存、不填值、不操作交易平台")
                scan.clicked.connect(self.scan_all_calibration)
                card_layout.addWidget(scan)
            elif platform == "TradingView":
                card_layout.addWidget(QLabel(
                    "請逐一手動擷取欄位。"
                ))
            self._stage_keys.append(tuple(stage_keys))
            self._stage_titles.append(title)
            tab_idx = self._calibration_tabs.addTab(page, title)
            # Qt centres tab buttons vertically; a text-height host keeps the
            # dot at the caption's top-right like the other setup badges.
            dot_host = QWidget()
            dot_host.setObjectName("stageCalibrationDotHost")
            dot_host.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            dot_host.setFixedSize(
                6, self._calibration_tabs.tabBar().fontMetrics().height()
            )
            dot = QLabel(dot_host)
            dot.setObjectName("stageCalibrationIncompleteDot")
            dot.setFixedSize(6, 6)
            dot.setStyleSheet("background-color:#fa5362;border-radius:3px;")
            dot.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            dot.move(0, 0)
            self._calibration_tabs.tabBar().setTabButton(
                tab_idx, QTabBar.RightSide, dot_host
            )
            self._stage_dots.append(dot)
        self._refresh_stage_progress()
        self._calibration_tabs.currentChanged.connect(self._select_stage_radio)
        saved_points = self._saved_points()
        for idx, stage_keys in enumerate(self._stage_keys):
            # Open at the first page with something missing (④ missing opened ①).
            if stage_keys != bulk_keys and completion(saved_points, stage_keys)[0] < len(stage_keys):
                self._first_open_stage = idx
                break
        content_layout.addWidget(self._calibration_tabs)
        # Detailed calibration precautions live in Help and tooltips.
        # The top instruction is the only permanent explanatory sentence.
        self.result = QLabel("", self._calibration_tabs)
        self.result.setObjectName("calibrationStatus")
        self.result.setFixedHeight(max(16, self.result.sizeHint().height()))
        self.result.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.result.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.result.setStyleSheet("color: #176b35;")
        buttons = QHBoxLayout()
        view_position = ChevronCombo()
        view_position.setObjectName("calibratedPositionViewer")
        view_position.addItem("查看此欄位", "selected")
        view_position.addItem("顯示本階段全部欄位", "stage")
        view_position.setCurrentIndex(-1)
        view_position.setPlaceholderText("查看已校準位置")
        view_position.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        view_position.setMinimumWidth(188)
        view_position.currentIndexChanged.connect(
            self._calibrated_view_selection_changed
        )
        clear_calibration = ChevronCombo()
        clear_calibration.setObjectName("clearSelectedCalibration")
        clear_calibration.addItem("清除目前欄位", "selected")
        clear_calibration.addItem("清除此階段全部欄位", "stage_all")
        clear_calibration.setCurrentIndex(-1)
        clear_calibration.setPlaceholderText("清除欄位")
        clear_calibration.setMinimumWidth(176)
        clear_calibration.currentIndexChanged.connect(
            self._clear_calibration_selection_changed
        )
        close = QPushButton("關閉")
        close.clicked.connect(self.accept)
        self.manual_position_button = view_position
        self.calibrated_position_viewer = view_position
        self.clear_calibration_button = clear_calibration
        buttons.addWidget(view_position)
        buttons.addWidget(clear_calibration)
        buttons.addStretch()
        buttons.addWidget(close)
        content_layout.addLayout(buttons)
        self.capture_finished.connect(self._finish_capture)
        self.inspection_finished.connect(self._finish_inspection)
        self._inspection_running = False
        self._hover_running = False
        self._inventory_running = False
        self._candidate_preview_running = False
        self._calibration_abort = None
        self._inventory_overlays: list[QWidget] = []
        self._inventory_scan_context: dict[str, Any] | None = None
        self._inventory_save_preview: dict[str, Any] | None = None
        self._hover_outline = CandidateOutline()
        self.hover_finished.connect(self._finish_hover)
        self.inventory_finished.connect(self._finish_inventory)
        self.preview_progress.connect(self._update_calibration_preview_countdown)
        self.preview_guard_ready.connect(self._show_inventory_preview_outlines)
        self.preview_finished.connect(self._finish_saved_preview)
        self.mt5_bulk_found.connect(self._finish_mt5_bulk_find)
        self._transparency_watchdog = QTimer(self)
        self._transparency_watchdog.setInterval(1000)
        self._transparency_watchdog.timeout.connect(self._repair_stranded_transparency)
        self._transparency_watchdog.start()
        self.setStyleSheet(DIALOG_THEME)
        self.install_chrome(show_minimize=False, show_maximize=False)
        self._refresh_position_close_badge()
        self._refresh_field_capture_badges()
        self._refresh_clear_calibration_button()
        self._calibration_tabs.setCurrentIndex(getattr(self, "_first_open_stage", 0))
        self._calibration_escape = QShortcut(QKeySequence("Esc"), self)
        self._calibration_escape.setContext(Qt.ApplicationShortcut)
        self._calibration_escape.activated.connect(self.cancel_calibration_operation)
        self._calibration_tabs.currentChanged.connect(
            lambda _index: QTimer.singleShot(
                0, self, self._fit_calibration_dialog_to_current_stage
            )
        )
        QTimer.singleShot(0, self, self._fit_calibration_dialog_to_current_stage)

    def _saved_points(self) -> dict:
        data = getattr(getattr(self.app, "store", None), "data", {}) or {}
        return data.get("platforms", {}).get(self.platform, {}).get("points", {}) or {}

    def _label(self, key: str) -> str:
        """The field's name on this page, not its key (「lot_input」)."""
        return dict(CALIBRATION_TARGETS.get(self.platform, ())).get(key, key)

    def _field_row(self, page: QWidget, key: str, radio: QRadioButton) -> QWidget:
        """A field, a red dot while it is not saved, and for the ones that may
        be pointed at 「手動擷取」 once the search did not find it."""
        row = QWidget(page)
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 2, 0)
        line.setSpacing(8)
        line.addWidget(radio, 1)
        if self.platform in _MT5_NAMES and key in MANUAL_FIELD_HINTS:
            capture = QPushButton("手動擷取", row)
            capture.setObjectName(f"captureCalibration_{key}")
            capture.setToolTip("自動尋找找不到時使用：倒數期間把游標停在這個欄位上；只記位置，不會點擊")
            capture.clicked.connect(lambda: (radio.setChecked(True), self.capture()))
            capture.hide()
            self._capture_buttons.append(capture)
            self._field_capture_buttons[key] = capture
            line.addWidget(capture)
        dot = QLabel(row)
        dot.setObjectName(f"calibrationMissingDot_{key}")
        dot.setFixedSize(6, 6)
        dot.setStyleSheet("background-color:#fa5362;border-radius:3px;")
        dot.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._field_capture_dots[key] = dot
        line.addWidget(dot)
        return row

    def _fit_calibration_dialog_to_current_stage(self) -> None:
        index = self._calibration_tabs.currentIndex()
        page = self._calibration_tabs.widget(index) if index >= 0 else None
        if page is None:
            return
        page_layout = page.layout()
        if page_layout is not None:
            page_layout.activate()
        page_size = page_layout.sizeHint() if page_layout is not None else page.sizeHint()
        # Keep the outside calibration work area the same height while the
        # user switches stages.  The stage contents themselves stay unchanged;
        # shorter stages simply leave the dialog-colored background below.
        page_heights = []
        for page_index in range(self._calibration_tabs.count()):
            stage_page = self._calibration_tabs.widget(page_index)
            if stage_page is None:
                continue
            stage_layout = stage_page.layout()
            if stage_layout is not None:
                stage_layout.activate()
                page_heights.append(stage_layout.sizeHint().height())
            else:
                page_heights.append(stage_page.sizeHint().height())
        content_height = max(page_heights, default=page_size.height())
        screen = self.screen()
        area = screen.availableGeometry() if screen is not None else QRectF(0, 0, 1280, 800).toRect()
        outer = self.layout()
        footer_transfer = self.result.height() + max(
            0, self._calibration_content_layout.spacing()
        )
        tab_height = (
            content_height
            + self._calibration_tabs.tabBar().sizeHint().height()
            + 12
            + footer_transfer
        )
        self._calibration_tabs.setFixedHeight(tab_height)
        if outer is not None:
            outer.activate()
        wanted_height = outer.sizeHint().height() + 2 if outer is not None else tab_height + 150
        wanted_width = max(640, page_size.width() + 40)
        width = min(area.width() - 32, wanted_width)
        height = min(area.height() - 32, max(340, wanted_height))
        self.resize(max(560, width), max(340, height))
        self._position_calibration_status()

    def _position_calibration_status(self) -> None:
        tabs = getattr(self, "_calibration_tabs", None)
        status = getattr(self, "result", None)
        if tabs is None or status is None:
            return
        margins = 12
        status_height = status.height()
        status.setGeometry(
            margins,
            max(
                tabs.tabBar().height() + 4,
                tabs.height() - status_height - 6,
            ),
            max(0, tabs.width() - margins * 2),
            status_height,
        )
        status.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "result"):
            QTimer.singleShot(0, self, self._position_calibration_status)

    def _refresh_stage_progress(self) -> None:
        # Also support lightweight, read-only calibration previews whose
        # parent has not yet loaded a full ConfigStore (including unit tests).
        store=getattr(self.app, "store", None)
        data=getattr(store, "data", {}) or {}
        platforms=data.get("platforms", {}) if isinstance(data,dict) else {}
        points=platforms.get(self.platform, {}).get("points", {})
        ui=data.get("ui", {}) if isinstance(data,dict) else {}
        show_dots=bool(ui.get("show_calibration_badges", True))
        for idx, keys in enumerate(self._stage_keys):
            done,total=completion(points,keys)
            self._calibration_tabs.setTabText(
                idx, f"{self._stage_titles[idx]} ({done}/{total})"
            )
            self._stage_dots[idx].setVisible(
                show_dots and done < total
            )
        self._refresh_position_close_badge()
        self._refresh_field_capture_badges()
        self._refresh_clear_calibration_button()
        if hasattr(self.app, "_refresh_calibration_badges"):
            self.app._refresh_calibration_badges()

    def _select_stage_radio(self, index: int) -> None:
        """A field selected in another tab must not be captured by mistake."""
        if index < 0 or index >= len(self._stage_keys):
            return
        keys = self._stage_keys[index]
        if keys and not any(self.radios[key].isChecked() for key in keys):
            self.radios[keys[0]].setChecked(True)
        self.result.setText("")

    def _open_mt5_window(self, main, kind: str) -> bool:
        """Is MT5's 「新訂單」 (order) / 「修改持倉」 (position) window open? They
        look alike; only titles of the same program are read."""
        if self.platform not in _MT5_NAMES:
            return False
        from .windows import MT5_POSITION_WINDOW
        titled = MT5_POSITION_WINDOW if kind == "position" else re.compile(
            r"^(?:Order|訂單|订单)\s*[:：]", re.IGNORECASE)
        pid = process_id_for_window(main.handle)
        return any(win.handle != main.handle and titled.match(str(win.title or ""))
                   and process_id_for_window(win.handle) == pid
                   for win in self.app.windows.list_windows())

    def _refresh_position_close_badge(self) -> None:
        dot = getattr(self, "position_close_missing_dot", None)
        if dot is None:
            return
        data = getattr(getattr(self.app, "store", None), "data", {}) or {}
        profile = data.get("platforms", {}).get(self.platform, {})
        point = profile.get("points", {}).get("position_close_button")
        show_dots = bool(data.get("ui", {}).get("show_calibration_badges", True))
        saved = isinstance(point, dict) and bool(point)
        dot.setVisible(show_dots and not saved)
        # A saved field hides its capture button until it is cleared.
        button = getattr(self, "position_close_capture_button", None)
        if button is not None:
            button.setVisible(not saved)

    def _refresh_field_capture_badges(self) -> None:
        data = getattr(getattr(self.app, "store", None), "data", {}) or {}
        points = data.get("platforms", {}).get(self.platform, {}).get("points", {})
        show_dots = bool(data.get("ui", {}).get("show_calibration_badges", True))
        bulk_order = [key for key, _ in CALIBRATION_TARGETS.get(self.platform, ()) if is_bulk_close_key(key)]
        for key, dot in self._field_capture_dots.items():
            point = points.get(key)
            saved = isinstance(point, dict) and bool(point)
            dot.setVisible(show_dots and not saved)
            # A saved field hides its capture/search button until cleared.
            button = self._field_capture_buttons.get(key)
            if button is not None and self.platform in _MT5_NAMES and key in MANUAL_FIELD_HINTS:
                # Search first; by hand only for what it did not find.
                stage = next((keys for keys in self._stage_keys if key in keys), ())
                partly = any(points.get(other) for other in stage)
                shown = not saved and (partly or key in self._searched_keys)
                if button.isHidden() == shown:
                    button.setVisible(shown)
                    # Taller rows: the status line lay over 「自動尋找欄位」.
                    QTimer.singleShot(0, self, self._fit_calibration_dialog_to_current_stage)
            elif button is not None:
                button.setVisible(not saved)
                if key in bulk_order[1:]:
                    # The 2nd 全關 field is reached through the 1st (MT5 submenu
                    # under 批量操作; cTrader Yes behind the close-all button).
                    previous = points.get(bulk_order[bulk_order.index(key) - 1])
                    ready = isinstance(previous, dict) and bool(previous)
                    button.setEnabled(ready)
                    button.setToolTip("請先完成上一欄。" if not ready else
                                      "自動在平台上找出這個欄位，確認後才儲存；不會點平倉")

    def _refresh_clear_calibration_button(self) -> None:
        button = getattr(self, "clear_calibration_button", None)
        if button is None:
            return
        key = next(
            (key for key, radio in self.radios.items() if radio.isChecked()), None
        )
        data = getattr(getattr(self.app, "store", None), "data", {}) or {}
        points = data.get("platforms", {}).get(self.platform, {}).get("points", {})
        point = points.get(key) if key else None
        platform_aliases = (
            ("cTrader", "GooeyTrade")
            if self.platform in {"cTrader", "GooeyTrade"}
            else ("MT5", "BYBIT MT5", "原版MT5")
            if self.platform in {"MT5", "BYBIT MT5", "原版MT5"}
            else (self.platform,)
        )
        profile_store = getattr(self.app, "profiles", None)
        profiles = getattr(profile_store, "data", {}).get("profiles", {})
        stage_index = self._calibration_tabs.currentIndex()
        stage_keys = (
            self._stage_keys[stage_index]
            if 0 <= stage_index < len(self._stage_keys) else ()
        )
        has_any = any(
            any(
                key in profile.get("platforms", {}).get(alias, {}).get("points", {})
                for key in stage_keys
            )
            for profile in profiles.values()
            for alias in platform_aliases
        )
        if not profiles:
            has_any = any(key in points for key in stage_keys)
        model = button.model()
        selected_item = model.item(0) if hasattr(model, "item") else None
        all_item = model.item(1) if hasattr(model, "item") else None
        if selected_item is not None:
            selected_item.setEnabled(isinstance(point, dict) and bool(point))
        if all_item is not None:
            all_item.setEnabled(bool(has_any))
        button.setEnabled(bool(has_any))

    def _calibrated_view_selection_changed(self, index: int) -> None:
        if index < 0:
            return
        mode = self.calibrated_position_viewer.itemData(index)
        if mode is None:
            return
        QTimer.singleShot(0, self, self._reset_calibrated_viewer)
        self.show_position(show_all=mode == "stage")

    def _reset_calibrated_viewer(self) -> None:
        self.calibrated_position_viewer.setCurrentIndex(-1)

    def _clear_calibration_selection_changed(self, index: int) -> None:
        if index < 0:
            return
        mode = self.clear_calibration_button.itemData(index)
        if mode is None:
            return
        QTimer.singleShot(0, self, lambda: self.clear_calibration_button.setCurrentIndex(-1))
        if mode == "selected":
            self.clear_selected_calibration()
        elif mode == "stage_all":
            self._clear_all_calibrations()

    def _clear_all_calibrations(self) -> None:
        platform_label = "cTrader" if self.platform in {"cTrader", "GooeyTrade"} else self.platform
        stage_index = self._calibration_tabs.currentIndex()
        keys = (
            self._stage_keys[stage_index]
            if 0 <= stage_index < len(self._stage_keys) else ()
        )
        if not keys:
            return
        stage_label = self._stage_titles[stage_index]
        answer = QMessageBox.question(
            self,
            "清除此階段全部欄位？",
            f"清除 {platform_label}「{stage_label}」在所有方案中的校準？\n"
            "其他階段保留。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
            yes_text="清除", no_text="取消",
        )
        if answer != QMessageBox.Yes:
            return
        cleared = self.app.profiles.clear_calibration_stage(self.platform, keys)
        self.app.store.data = self.app.profiles.load_profile()
        self.app.store.save()
        self.app.automation.config = self.app.store.data
        self._refresh_stage_progress()
        self.result.setText(
            f"已清除 {platform_label}「{stage_label}」所有方案的校準位置"
            f"（{len(cleared)} 個欄位）。"
        )

    def clear_selected_calibration(self) -> None:
        key = next(
            (key for key, radio in self.radios.items() if radio.isChecked()), None
        )
        if not key:
            return
        label = dict(CALIBRATION_TARGETS[self.platform]).get(key, key)
        answer = QMessageBox.question(
            self,
            "清除此欄位校準？",
            f"清除「{label}」的校準位置？會同步到同平台所有方案。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
            yes_text="清除", no_text="取消",
        )
        if answer != QMessageBox.Yes:
            return
        self.app.profiles.clear_calibration_point(self.platform, key)
        self.app.store.data = self.app.profiles.load_profile()
        self.app.store.save()
        self.app.automation.config = self.app.store.data
        self._refresh_stage_progress()
        self.result.setText(f"已清除「{label}」校準位置；紅點已顯示。")

    def _begin_calibration_operation(self, hint: str) -> None:
        self._calibration_abort = _CalibrationAbort()
        if not self.isHidden():
            self._calibration_dialog_restore_geometry = self.geometry()
            self._calibration_dialog_restore_maximized = self.isMaximized()
            self._calibration_dialog_restore_opacity = self.windowOpacity()
        self._active_preview_hint = hint.split("｜", 1)[0].split("；", 1)[0]
        set_hint = getattr(self.app, "set_operation_hint_text", None)
        if callable(set_hint):
            set_hint(hint)
        else:
            operation_hint = getattr(self.app, "operation_hint", None)
            if operation_hint is not None:
                operation_hint.setText(hint)
        hide = getattr(self.app, "_hide_for_operation", None)
        if callable(hide):
            hide()
        else:
            hide_app = getattr(self.app, "hide", None)
            if callable(hide_app):
                hide_app()

    def _update_calibration_preview_countdown(self, seconds: int) -> None:
        if seconds <= 0:
            return
        abort = self._calibration_abort
        if abort is None:
            return
        hint = getattr(self.app, "set_operation_hint_text", None)
        prefix = getattr(self, "_active_preview_hint", "正在預覽校準位置")
        text = f"{prefix}｜{seconds} 秒後返回；按 ESC 或右鍵停止"
        if callable(hint):
            hint(text)
        else:
            label = getattr(self.app, "operation_hint", None)
            if label is not None:
                label.setText(text)
                label.adjustSize()

    def cancel_calibration_operation(self) -> None:
        abort = self._calibration_abort
        if abort is not None and not abort.event.is_set():
            abort.stop()
            set_waiting_label(self.result, "正在停止；不會儲存本次校準……")

    def _restore_calibration_operation(self) -> None:
        if self._calibration_abort is None:
            return
        self._calibration_abort = None
        # This dialog is modal: bring it back FIRST. If restoring the main
        # window or sidebar fails, the user must never be left with an
        # invisible window that blocks the whole helper.
        opacity = getattr(self, "_calibration_dialog_restore_opacity", 1.0)
        self.setWindowOpacity(opacity if opacity > 0.05 else 1.0)
        if getattr(self, "_calibration_dialog_restore_maximized", False):
            self.showMaximized()
        else:
            self.showNormal()
            geometry = getattr(self, "_calibration_dialog_restore_geometry", None)
            if geometry is not None:
                self.setGeometry(geometry)
        self._calibration_dialog_restore_geometry = None
        self._calibration_dialog_restore_maximized = False
        self._calibration_dialog_restore_opacity = 1.0
        try:
            restore = getattr(self.app, "_restore_after_operation", None)
            if callable(restore):
                restore()
            else:
                show_app = getattr(self.app, "showNormal", None)
                if callable(show_app):
                    show_app()
        except Exception:
            crash_log.record("restore main window/sidebar after calibration operation")
        self.raise_()
        self.activateWindow()

    def _calibration_operation_idle(self) -> bool:
        return not (
            self._calibration_abort is not None
            or getattr(self, "_candidate_preview_running", False)
            or getattr(self, "_capture_running", False)
            or getattr(self, "_inventory_running", False)
            or getattr(self, "_inspection_running", False)
            or getattr(self, "_hover_running", False)
        )

    def _repair_stranded_transparency(self) -> None:
        """Safety net: an idle modal dialog must never stay invisible."""
        if not self.isVisible() or not self._calibration_operation_idle():
            return
        if self.windowOpacity() >= 0.99:
            return
        try:
            raise RuntimeError(f"calibration dialog left at opacity {self.windowOpacity():.2f} while idle")
        except RuntimeError:
            crash_log.record("stranded transparent calibration dialog repaired")
        self.setWindowOpacity(1.0)
        hint = getattr(self.app, "operation_hint", None)
        if hint is not None and hasattr(hint, "hide"):
            hint.hide()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _display_window_for_saved_point(self, key: str, point: dict) -> WindowInfo:
        profile = self.app.store.data["platforms"][self.platform]
        role = self._display_role(key)
        binding = str(profile.get("window_title", {}).get(role, "")).strip()
        main_keys = set(POSITION_GRID_KEYS) | {
            "new_order_button", "trade_tab", "positions_entry_price",
        }
        if self.platform == "cTrader":
            main_keys.update(
                field for field, _label in CALIBRATION_TARGETS[self.platform]
                if field not in POSITION_EDIT_KEYS
            )
        pattern = str(
            (binding if key in main_keys else "")
            or point.get("calibration_window_title")
            or point.get("window_title")
            or binding
        ).strip()
        if not pattern:
            raise AutomationError("尚未設定此平台的視窗標題")
        if key in POSITION_EDIT_KEYS and isinstance(self.app.windows, WindowController):
            main = _bound_broker_main(self.app, self.platform, role, display_only=True)
            current = select_modify_dialog(main, self.app.windows.list_windows(), self.platform,
                                           process_id_for_window)
            if current is None:
                raise AutomationError('請先開啟此平台的持倉修改視窗，再查看已校準位置。')
            return current
        if (key in main_keys and self.platform in {"cTrader", "MT5", "BYBIT MT5", "原版MT5"}
                and isinstance(self.app.windows, WindowController)):
            return _bound_broker_main(self.app, self.platform, role, display_only=True)
        matches = self.app.windows.find_all(pattern)
        if (self.platform in {"cTrader", "MT5", "BYBIT MT5", "原版MT5"}
                and isinstance(self.app.windows, WindowController)):
            main = _bound_broker_main(self.app, self.platform, role, display_only=True)
            pid = process_id_for_window(main.handle)
            if not pid:
                raise AutomationError("無法確認已綁定的平台程序；沒有顯示框線。")
            matches = [win for win in matches if process_id_for_window(win.handle) == pid]
        if key in main_keys and self.platform in {"cTrader", "MT5", "BYBIT MT5", "原版MT5"}:
            main = select_broker_main_window(
                matches, self.app.windows.list_windows(),
                "cTrader" if self.platform == "cTrader" else "MT5",
                process_id_for_window, binding_pattern=binding or pattern,
            )
            if main is None:
                raise AutomationError("找不到唯一的平台主視窗；沒有顯示框線")
            return main
        if len(matches) > 1:
            width = int(point.get("window_width", 0))
            height = int(point.get("window_height", 0))
            matches = [
                window for window in matches
                if window.width == width and window.height == height
            ]
        if len(matches) != 1:
            raise AutomationError(
                f"「{key}」對應到 {len(matches)} 個視窗；請先確認平台視窗，沒有猜測位置。"
            )
        return matches[0]

    def _saved_point_rectangles(
        self, keys: tuple[str, ...],
    ) -> tuple[list, list[tuple[int, int]], list[str]]:
        profile = self.app.store.data["platforms"][self.platform]
        points = profile.get("points", {})
        rectangles: list[tuple[int, int, int, int]] = []
        markers: list[tuple[int, int]] = []
        unavailable: list[str] = []
        labels = dict(CALIBRATION_TARGETS[self.platform])
        self._preview_menu_open = False  # MT5 bulk menu: right-click once per preview
        for key in keys:
            point = points.get(key)
            if not isinstance(point, dict) or not point:
                unavailable.append(labels.get(key, key) + "（未校準）")
                continue
            try:
                if is_bulk_close_key(key):
                    main = _bound_broker_main(
                        self.app, self.platform, self._bulk_window_role(),
                        display_only=True,
                    )
                    if (self.platform != "cTrader"
                            and isinstance(self.app.windows, WindowController)):
                        # MT5 menus only exist while open: open the saved
                        # SL-cell menu (and rest on 批量操作 for its submenu)
                        # first. Only the 批量操作 submenu header is clicked;
                        # 所有持倉平倉 is never clicked.
                        rect = self._open_mt5_bulk_menu_for_preview(main, key, points)
                        rectangles.append(rect)
                        continue
                    if self.platform == "cTrader" and isinstance(self.app.windows, WindowController):
                        rectangles.append(self._ctrader_bulk_rect_for_preview(main, key, points))
                        continue
                    report = inspect_bulk_targets(main, self.platform, ((key, labels[key]),),
                                                  self.app.windows.list_windows(), process_id_for_window)
                    if report.warnings or key not in report.candidates:
                        raise AutomationError('請先展開對應的批量選單或平倉確認視窗。')
                    rectangles.append(report.candidates[key].rect)
                    continue
                window = self._display_window_for_saved_point(key, point)
                x, y = self.app.windows.screen_point_for_display(window, point)
                width = max(8, int(point.get("bounds_width", 32)))
                height = max(8, int(point.get("bounds_height", 32)))
                bounds_source = str(point.get("bounds_source", ""))
                if (
                    bounds_source == "point_only"
                    or (not bounds_source and width == 32 and height == 32)
                ):
                    markers.append((x, y))
                    continue
                old_width = int(point.get("window_width", 0))
                old_height = int(point.get("window_height", 0))
                if old_width > 0 and old_height > 0:
                    width = max(8, round(width * window.width / old_width))
                    height = max(8, round(height * window.height / old_height))
                rect = (
                    x - width // 2, y - height // 2,
                    x + (width + 1) // 2, y + (height + 1) // 2,
                )
                rectangles.append(rect)
            except Exception as exc:
                unavailable.append(labels.get(key, key) + f"（無法定位：{exc}）")
        return rectangles, markers, unavailable

    def _preview_saved_calibration(
        self, rectangles: list, markers: list[tuple[int, int]] | None = None,
    ) -> None:
        if self._candidate_preview_running or self._calibration_abort is not None:
            return
        self._candidate_preview_running = True
        self._candidate_preview_error = ""
        self._active_preview_hint = "正在顯示校準位置"
        self._begin_calibration_operation(
            "正在顯示校準位置｜按 ESC 或右鍵停止"
        )
        self.setWindowOpacity(0.0)
        try:
            for rect in rectangles:
                overlay = CandidateOutline()
                self._inventory_overlays.append(overlay)
                overlay.display(rect, 5400)
            for point in markers or ():
                marker = CandidatePointMarker()
                self._inventory_overlays.append(marker)
                marker.display(point, 5400)
        except Exception as exc:
            self._candidate_preview_error = str(exc)
            self.preview_finished.emit({"error": self._candidate_preview_error})
            return

        self._start_preview_countdown(5)

    def _finish_saved_preview(self, result: object) -> None:
        inventory_details = (
            result.get("inventory_details")
            if isinstance(result, dict) else None
        )
        if isinstance(inventory_details, QDialog):
            self._restore_inventory_preview(
                inventory_details, operation_result=result
            )
            return
        manual_preview = isinstance(result, dict) and result.get("manual")
        for overlay in self._inventory_overlays:
            overlay.hide()
            overlay.close()
        self._inventory_overlays.clear()
        self._dismiss_preview_confirmation()  # cancel a cTrader confirmation we opened
        self._hover_outline.hide()
        self._candidate_preview_running = False
        self._restore_calibration_operation()
        if manual_preview:
            self._finish_manual_capture_preview(result)
            return
        if isinstance(result, dict) and result.get("error"):
            self.result.setText(f"黃色框預覽失敗：{result['error']}")
        elif isinstance(result, dict) and result.get("cancelled"):
            self.result.setText("已停止顯示校準位置。")
        else:
            self.result.setText("校準位置顯示完成。")

    def _finish_manual_capture_preview(self, result: object) -> None:
        self._hover_outline.hide()
        self._restore_calibration_operation()
        if isinstance(result, dict) and result.get("error"):
            self.result.setText(f"校準已儲存，但黃色框預覽失敗：{result['error']}")
        elif isinstance(result, dict) and result.get("cancelled"):
            self.result.setText("黃色框預覽已停止；剛才的校準仍已儲存。")
        elif getattr(self, "_manual_capture_preview_source", "") == "手動擷取點":
            self.result.setText(
                "黃色小框標示擷取點；目前沒有取得按鈕外框，請確認游標停在按鈕中央。"
            )
        elif getattr(self, "_manual_capture_preview_source", "") == "只有座標":
            self.result.setText(
                "已顯示黃色校準點；它只代表座標，不代表完整欄位外框。"
            )
        else:
            self.result.setText("已取得黃色控制項外框；校準位置已儲存。")

    def _start_preview_countdown(
        self, seconds: int, *, manual: bool = False,
        inventory_details: QDialog | None = None,
        inventory_rectangles: tuple[tuple[int, int, int, int], ...] | None = None,
    ) -> None:
        abort = self._calibration_abort

        def result_payload(*, cancelled: bool = False, error: str = "") -> dict:
            payload = {"cancelled": cancelled, "manual": manual}
            if error:
                payload["error"] = error
            if inventory_details is not None:
                payload["inventory_details"] = inventory_details
            return payload

        def countdown() -> None:
            try:
                from .mouse_guard import PhysicalMouseGuard
                with PhysicalMouseGuard(abort, suppress_physical_mouse=False):
                    if inventory_rectangles is not None:
                        self.preview_guard_ready.emit({
                            "rectangles": inventory_rectangles,
                        })
                    for count in range(seconds, 0, -1):
                        if abort.event.is_set():
                            self.preview_finished.emit(result_payload(cancelled=True))
                            return
                        self.preview_progress.emit(count)
                        if abort.event.wait(1):
                            self.preview_finished.emit(result_payload(cancelled=True))
                            return
                    self.preview_finished.emit(result_payload())
            except Exception as exc:
                self.preview_finished.emit(result_payload(error=str(exc)))

        threading.Thread(target=countdown, daemon=True).start()

    def open_post_entry_wizard(self) -> None:
        """Open a separate read-only stage-two calibration session."""
        if self.platform != "cTrader":
            return
        PostEntryCalibrationDialog(self).exec()

    def scan_all_calibration(self) -> None:
        """User-initiated, read-only inventory of existing calibration targets."""
        if self._inventory_running or self._inspection_running or self._hover_running:
            return
        if self.platform not in {"cTrader", "MT5", "BYBIT MT5", "原版MT5"}:
            QMessageBox.information(self, "自動尋找欄位", "目前只支援 cTrader 與 MT5 系列。")
            return
        selected_key = next(key for key, radio in self.radios.items() if radio.isChecked())
        if is_bulk_close_key(selected_key) and self.platform != 'cTrader':
            # MT5 menus close as soon as a result dialog takes focus, so read
            # and convert both items while the menu is open (see below).
            self.auto_find_mt5_bulk()
            return
        scan_role = self._display_role("lot_input")
        # Which window to read; bulk fields may use the other side's binding.
        window_role = (self._bulk_window_role()
                       if is_bulk_close_key(selected_key) else scan_role)
        profile = self.app.store.data["platforms"][self.platform]
        pattern = profile.get("window_title", {}).get(window_role, "")
        try:
            if not str(pattern or "").strip():
                raise ValueError("還沒綁定這個平台的視窗，請先到「編輯」按「綁定場內視窗」或「綁定場外視窗」。")
            matched = _bound_broker_main(self.app, self.platform, window_role, display_only=True)
            # The configured title regex (e.g. "cTrader") may also match
            # "Modify order or position - cTrader". Scan must bind to the
            # unique *main terminal* first, then select modal by same PID.
            target = matched if isinstance(self.app.windows, WindowController) else select_broker_main_window(
                matched,self.app.windows.list_windows(),self.platform,
                process_id_for_window, binding_pattern=pattern,
            )
            if target is None:
                raise ValueError(
                    "找不到唯一的平台主視窗；不要把修改視窗當成 Positions 列表"
                )
            handle = int(target.handle)
            if not process_id_for_window(handle):
                raise ValueError("無法確認交易平台主視窗")
            if platform_launch.opened_as_admin(process_id_for_window(handle)):
                raise ValueError(platform_launch.as_admin_text(self.platform))
        except Exception as exc:
            QMessageBox.warning(self, "自動尋找欄位", _calibration_error(exc))
            return
        stage = set(self._stage_keys[self._calibration_tabs.currentIndex()])
        is_position_grid = stage == set(POSITION_GRID_KEYS)
        is_position_modify = stage == set(POSITION_EDIT_KEYS)
        is_bulk = is_bulk_close_key(selected_key)
        if is_bulk:
            stage = {selected_key}  # the 全關 page searches one field at a time
        if is_position_modify:
            opened=[]
            other=select_modify_dialog(
                target, self.app.windows.list_windows(), self.platform,
                process_id_for_window, count=opened,
            )
            if other is None and opened and opened[0] > 1:
                QMessageBox.warning(
                    self, "修改視窗開了好幾個",
                    f"請在 {self.platform} 只留一個修改視窗，其他的都關掉，再回來按「自動尋找欄位」。")
                return
            if other is None and self._open_mt5_window(target, "order"):
                QMessageBox.warning(
                    self, "現在開著的是新訂單視窗",
                    "這一頁要的是「修改持倉」的視窗，兩個長得很像。\n"
                    "請把新訂單的視窗關掉，用滑鼠雙擊下面那筆持倉的 SL，"
                    "跳出修改視窗後再回來按「自動尋找欄位」。")
                return
            if other is None:
                QMessageBox.warning(
                    self, "還沒打開修改視窗",
                    f"請先在 {self.platform} 下面的持倉清單，用滑鼠雙擊那筆持倉的 "
                    + ("TP" if self.platform=="cTrader" else "SL")
                    + "，跳出修改視窗後不要關，再回來按「自動尋找欄位」。"
                    + ("\n\n已經打開了還是這樣：" + (
                        "cTrader 要用英文介面（Settings → Application → General，Language 選 English）。"
                        if self.platform == "cTrader" else MT5_LANGUAGE + "。"))
                )
                return
            target=other
            handle=int(other.handle)
        if self.platform in {"MT5", "BYBIT MT5", "原版MT5"} and "lot_input" in stage:
            # The already-open ORDER DIALOG must belong to the same MT5
            # process. Don't scan the main chart window for order inputs.
            parent_pid = process_id_for_window(target.handle)
            order_dialogs = [
                win for win in self.app.windows.list_windows()
                if win.handle != target.handle
                and process_id_for_window(win.handle) == parent_pid
                and re.search(r"\border\b|新訂單|訂單|订单|下單",
                              win.title, re.I)
            ]
            if not order_dialogs and self._open_mt5_window(target, "position"):
                QMessageBox.warning(
                    self, "現在開著的是修改持倉視窗",
                    "這一頁要的是「新訂單」的視窗，兩個長得很像。\n"
                    "請把修改持倉的視窗關掉，按 F9 打開「新訂單」（類型選「市場執行」），"
                    "再回來按「自動尋找欄位」。")
                return
            if len(order_dialogs) != 1:
                QMessageBox.warning(
                    self, "還沒打開 MT5 的新訂單視窗" if not order_dialogs else "MT5 開了好幾個訂單視窗",
                    "請先在 MT5 按 F9 打開「新訂單」視窗，類型選「市場執行」，"
                    "不要關掉它，再回來按「自動尋找欄位」。\n\n已經打開了還是這樣：" + MT5_LANGUAGE + "。"
                    if not order_dialogs else
                    "請在 MT5 只留一個「新訂單」視窗，其他的都關掉，再回來按「自動尋找欄位」。"
                )
                return
            target = order_dialogs[0]
            handle = int(target.handle)
        self._inventory_running = True
        self._inventory_scan_context = {
            "platform": self.platform,
            "window": target,
            "pid": process_id_for_window(target.handle),
            "role": scan_role,
        }
        set_waiting_label(self.result, "正在唯讀掃描校準項目；候選不會自行儲存或操作交易視窗……")
        # Only inspect the tab the user opened; MT5 post-entry controls may
        # require its manual modification window. No invented detection.
        targets = tuple(
            (key, label) for key, label in CALIBRATION_TARGETS[self.platform]
            if key in stage
        )
        self._begin_calibration_operation(
            "正在自動尋找欄位；按 ESC 或右鍵取消"
        )
        self.setWindowOpacity(0.0)
        abort = self._calibration_abort

        def task() -> None:
            try:
                from .mouse_guard import PhysicalMouseGuard
                with PhysicalMouseGuard(abort, suppress_physical_mouse=False):
                    if abort.event.is_set():
                        self.inventory_finished.emit({"cancelled": True})
                        return
                    # Bring the scanned platform window forward first (it is
                    # restored if minimised); scanning reads only, no clicks.
                    WindowController(abort).focus(target)
                    if is_bulk:
                        if self.platform != 'cTrader':
                            open_mt5_context(WindowController(abort), target, profile.get('points', {}).get('position_order_row'))
                            for count in (5, 4, 3, 2, 1):
                                self.preview_progress.emit(count)
                                if abort.event.wait(1):
                                    self.inventory_finished.emit({'cancelled': True})
                                    return
                        report = inspect_bulk_targets(target, self.platform, targets,
                                                      self.app.windows.list_windows(), process_id_for_window)
                    elif is_position_grid:
                        report=scan_position_grid(handle,self.platform,targets)
                    elif is_position_modify:
                        report=scan_open_modify_dialog(handle,self.platform,targets)
                    else:
                        report=inspect_all_targets(handle,self.platform,targets)
                    if abort.event.is_set():
                        self.inventory_finished.emit({"cancelled": True})
                        return
            except Exception as exc:
                report = ScanReport(self.platform, targets, warnings=(f"掃描失敗：{exc}",))
            self.inventory_finished.emit(report)

        threading.Thread(target=task, daemon=True).start()

    def _finish_inventory(self, report: object) -> None:
        self._inventory_running = False
        self._restore_calibration_operation()
        if isinstance(report, dict) and report.get("cancelled"):
            self.result.setText("已取消尋找；沒有儲存或更改校準位置。")
            return
        if not isinstance(report, ScanReport):
            self.result.setText("尋找失敗；沒有更改校準位置。")
            return
        if (not report.candidates and report.targets
                and all(is_bulk_close_key(key) for key, _ in report.targets)):
            labels = "、".join(label for _, label in report.targets)
            detail = "；".join(report.warnings) or "；".join(report.reasons.values())
            self.result.setText("沒有找到這個欄位；沒有儲存。")
            self._offer_manual_capture(
                "自動尋找欄位", f"找不到「{labels}」。" + (f"\n{detail}" if detail else ""))
            return
        self.result.setText(
            f"找到 {len(report.candidates)}/{len(report.targets)} 個欄位，還沒儲存"
        )
        self._searched_keys.update(
            key for key, _label in report.targets if key not in report.candidates)
        self._refresh_field_capture_badges()
        by_hand = [label for key, label in report.targets if key not in report.candidates
                   and self.platform in _MT5_NAMES and key in MANUAL_FIELD_HINTS]
        details = ThemedDialog(self)
        details.setWindowTitle(f"{self.platform}｜校準結果：預覽後人工確認儲存")
        details.resize(760, 580)
        panel = QVBoxLayout(details)
        heading = QLabel(
            "按 ① 看黃框有沒有框在對的欄位（可以多按幾次），對了再按 ② 儲存；框錯就關掉，重新找一次。"
            if report.candidates else "這次沒有找到。照下面做完，關掉這個視窗，再按一次「自動尋找欄位」。"
        )
        heading.setWordWrap(True)
        panel.addWidget(heading)
        if by_hand:
            hint = QLabel("照下面做完還是找不到：關掉這個視窗，按那一欄右邊的「手動擷取」（"
                          + "、".join(by_hand) + "）。")
            hint.setObjectName("calibrationByHandHint")
            hint.setWordWrap(True)
            panel.addWidget(hint)
        output = QPlainTextEdit(details)
        output.setReadOnly(True)
        output.setPlainText(report.as_text())
        panel.addWidget(output)
        details.resize(780, 700)
        details.setProperty("fitHeight", 700)       # ①② stay on a low screen
        status = QLabel("還沒預覽；先按 ① 才能儲存。")
        status.setVisible(bool(report.candidates))
        panel.addWidget(status)
        preview_all_button = None
        if report.candidates:
            preview_all_button = QPushButton("① 一次預覽全部黃色框（1.5 秒）", details)
            preview_all_button.setToolTip("僅顯示外框，不點擊、不儲存交易平台任何資料")
            preview_all_button.clicked.connect(
                lambda: self.preview_all_inventory_candidates(details, report)
            )
            panel.addWidget(preview_all_button)
        commands = QHBoxLayout()
        save_button = QPushButton("② 全選並儲存", details)
        save_button.setEnabled(False)
        commands.addWidget(save_button)
        close_button = QPushButton("關閉結果（不儲存）", details)
        close_button.clicked.connect(details.accept)
        commands.addWidget(close_button)
        panel.addLayout(commands)
        state = {
            "dialog":details, "report":report,
            "selected_keys":tuple(
                key for key, _label in report.targets
                if key in report.candidates
            ),
            "save_button":save_button, "status":status,
            "context":dict(self._inventory_scan_context)
                if self._inventory_scan_context is not None else None,
            "previewed":False, "saved":False,
        }
        self._inventory_save_preview = state
        save_button.clicked.connect(lambda: self._save_inventory_selection(state))
        details.setStyleSheet(DIALOG_THEME)
        if isinstance(details, ThemedDialog):
            details.install_chrome()
        try:
            details.exec()
        finally:
            if self._inventory_save_preview is state:
                self._inventory_save_preview = None
            self._inventory_scan_context = None
            # Saving, closing or dismissing results keeps this calibration
            # page and its selected stage available for the next capture.

    def _update_inventory_save_button(self, state: dict[str, Any]) -> None:
        enabled = (
            self._inventory_save_preview is state
            and state["previewed"]
            and not state["saved"]
            and state["context"] is not None
            and not state["report"].warnings
            and bool(state["selected_keys"])
        )
        state["save_button"].setEnabled(enabled)

    def _save_inventory_selection(self, state: dict[str, Any]) -> None:
        """Save all scanned candidates after preview and an exact fresh recheck."""
        details = state["dialog"]
        if (
            self._inventory_save_preview is not state
            or not state["previewed"] or state["saved"]
            or state["context"] is None or state["report"].warnings
            or self._candidate_preview_running
        ):
            QMessageBox.warning(details, "無法儲存", "請先完成這次候選的黃色框預覽。")
            return
        selected = tuple(state["selected_keys"])
        if not selected:
            return
        state["save_button"].setEnabled(False)
        set_waiting_label(state["status"], "正在重新確認視窗及候選位置；尚未寫入設定……")
        try:
            ctx = state["context"]
            original = ctx["window"]
            if ctx["platform"] != self.platform:
                raise CalibrationConfirmationError("平台已切換，請重新掃描")
            # Use the SAME stage-specific scanner that produced the preview.
            # The generic scanner never emits post-entry position candidates,
            # so using it here falsely rejects every valid MT5/cTrader save.
            # Re-read every field of the stage (not only selected fields)
            # to reject stale, moved, duplicate or differently identified UI.
            stage = {key for key,_ in state["report"].targets}
            if all(is_bulk_close_key(key) for key in stage):
                fresh = inspect_bulk_targets(original, self.platform, state['report'].targets,
                                             self.app.windows.list_windows(), process_id_for_window)
            elif stage == set(POSITION_GRID_KEYS):
                fresh = scan_position_grid(
                    original.handle, self.platform, state["report"].targets
                )
            elif stage == set(POSITION_EDIT_KEYS):
                fresh = scan_open_modify_dialog(
                    original.handle, self.platform, state["report"].targets
                )
            else:
                fresh = inspect_all_targets(
                    original.handle, self.platform, state["report"].targets
                )
            if fresh.warnings:
                raise CalibrationConfirmationError(
                    "儲存前重新掃描有警示；請先確認平台與欄位沒有改動："
                    + "；".join(fresh.warnings)
                )
            for key in selected:
                prior = state["report"].candidates.get(key)
                latest = fresh.candidates.get(key)
                if latest is None or prior is None or latest.rect != prior.rect:
                    raise CalibrationConfirmationError(
                        f"「{self._label(key)}」的位置變了，請重新尋找並預覽"
                    )
            visible = self.app.windows.list_windows()
            if all(is_bulk_close_key(key) for key in stage):
                visible = bulk_platform_windows(original, visible, process_id_for_window)
            points = candidate_calibration_points(
                fresh, selected, visible,
                original, ctx["pid"], process_id_for_window,
            )
            save_confirmed_points(self.app, self.platform, points)
            self._refresh_stage_progress()
            state["saved"] = True
            state["status"].setText(
                f"已儲存本次掃描的 {len(points)} 個欄位。"
            )
            still = sum(1 for key in stage if not self._saved_points().get(key))
            self.result.setText(f"已儲存 {len(points)} 個位置" + (f"；還差 {still} 個，旁邊有紅點" if still else ""))
            self.app.log(
                f"已人工確認並儲存 {self.platform} {len(points)} 個校準項目："
                + "、".join(map(self._label, points))
            )
            # Finish only the nested result; keep the calibration page open.
            details.accept()
        except Exception as exc:
            state["status"].setText("未儲存；請檢查錯誤後重新掃描。")
            QMessageBox.warning(details, "校準未儲存", str(exc))
        finally:
            self._update_inventory_save_button(state)

    def preview_inventory_candidate(
        self, details: QDialog, report: ScanReport, key: str | None
    ) -> None:
        """Highlight one already-scanned candidate; no broker input or saving."""
        if (self._candidate_preview_running or self._hover_running
                or self._inspection_running or self._inventory_running):
            return
        candidate = report.candidates.get(key or "")
        if candidate is None:
            return
        self._candidate_preview_running = True
        self._candidate_preview_error = ""
        self._begin_calibration_operation(
            "正在預覽候選欄位｜按 ESC 或右鍵取消"
        )
        # Keep both modal event loops alive but make their windows transparent.
        # Minimizing frameless Qt windows can leave a tiny stale fragment on
        # screen; hiding a dialog also ends QDialog.exec() on some platforms.
        details.setWindowOpacity(0.0)
        self.setWindowOpacity(0.0)
        self._start_preview_countdown(
            2,
            inventory_details=details,
            inventory_rectangles=(candidate.rect,),
        )

    def _show_inventory_preview_outlines(self, payload: object) -> None:
        if not isinstance(payload, dict):
            return
        abort = self._calibration_abort
        if abort is not None and abort.event.is_set():
            return
        rectangles = tuple(payload.get("rectangles", ()))
        try:
            for rect in rectangles:
                overlay = CandidateOutline()
                self._inventory_overlays.append(overlay)
                overlay.display(rect, 1500)
        except Exception as exc:
            self._candidate_preview_error = str(exc)

    def preview_all_inventory_candidates(
        self, details: QDialog, report: ScanReport
    ) -> None:
        """Show every unverified candidate together for 1.5 seconds, read-only."""
        if (self._candidate_preview_running or self._hover_running
                or self._inventory_running or self._inspection_running):
            return
        rectangles = tuple(candidate.rect for candidate in report.candidates.values())
        if not rectangles:
            return
        self._candidate_preview_running = True
        self._candidate_preview_error = ""
        self._begin_calibration_operation(
            "正在預覽全部候選欄位｜按 ESC 或右鍵取消"
        )
        details.setWindowOpacity(0.0)
        self.setWindowOpacity(0.0)
        self._start_preview_countdown(
            2,
            inventory_details=details,
            inventory_rectangles=rectangles,
        )

    def _restore_inventory_preview(
        self, details: QDialog, *, operation_result: dict | None = None,
    ) -> None:
        self._hover_outline.hide()
        for overlay in self._inventory_overlays:
            overlay.hide()
            overlay.close()
        self._inventory_overlays.clear()
        self._candidate_preview_running = False
        self.setWindowOpacity(1.0)
        details.setWindowOpacity(1.0)
        if self._calibration_abort is not None:
            self._restore_calibration_operation()
        else:
            if getattr(self.app, "_calibration_dialog_active", False):
                self.app.hide()
            else:
                self.app.showNormal()
            self.showNormal()
        details.showNormal()
        details.raise_()
        details.activateWindow()
        state = self._inventory_save_preview
        cancelled = bool(
            isinstance(operation_result, dict)
            and operation_result.get("cancelled")
        )
        failed = bool(
            isinstance(operation_result, dict)
            and operation_result.get("error")
        )
        if state is not None and state["dialog"] is details and not state["saved"]:
            if (
                not cancelled and not failed and not self._candidate_preview_error
                and state["context"] is not None and not state["report"].warnings
            ):
                state["previewed"] = True
                state["status"].setText(
                    "黃色框預覽完成。可全選並儲存本次候選，或關閉而不儲存。"
                )
            elif cancelled:
                state["previewed"] = False
                state["status"].setText("已停止黃色框預覽；尚未儲存。")
            else:
                state["previewed"] = False
                state["status"].setText(
                    "這次不能儲存，原因看上面的「注意」。" if state["report"].warnings
                    else "黃框沒有顯示成功，請再按一次 ①。"
                )
            self._update_inventory_save_button(state)
        if self._candidate_preview_error:
            QMessageBox.warning(details, "框線預覽失敗", self._candidate_preview_error)
        self._candidate_preview_error = ""

    def inspect_hover(self) -> None:
        """Inspect the actual hovered element without editing, clicking or saving."""
        if self._hover_running or self._inspection_running or self._inventory_running:
            return
        profile = self.app.store.data["platforms"][self.platform]
        role = self._display_role("lot_input")
        pattern = profile.get("window_title", {}).get(role, "")
        try:
            target = _bound_broker_main(self.app, self.platform, role)
            target_pid = process_id_for_window(target.handle)
            if not target_pid:
                raise ValueError("無法確認目標視窗所屬程序")
        except Exception as exc:
            QMessageBox.warning(self, "游標檢查", _calibration_error(exc))
            return
        self._hover_running = True
        self.result.setText("倒數 4 秒；請把滑鼠移到交易平台的目標欄位內並停住。")
        # Keep the modal event loop alive while making this window transparent;
        # minimizing can leave a tiny stale frameless-window fragment behind.
        self.setWindowOpacity(0.0)
        self.app.hide()
        QTimer.singleShot(4000, self, lambda: self._sample_hover(target_pid))

    def _sample_hover(self, target_pid: int) -> None:
        def task() -> None:
            try:
                self.hover_finished.emit(hover_snapshot(target_pid))
            except Exception as exc:
                self.hover_finished.emit(f"UIA 游標檢查失敗：{exc}")
        threading.Thread(target=task, daemon=True).start()

    def _finish_hover(self, snapshot: object) -> None:
        if isinstance(snapshot, str):
            self._hover_summary = snapshot
        else:
            details = [
                f"位置：{snapshot.position}",
                f"控制項類型：{snapshot.control_type or '未知'}",
                f"名稱：{snapshot.name or '（空白）'}",
                f"AutomationId：{snapshot.automation_id or '（空白）'}",
                f"ClassName：{snapshot.class_name or '（空白）'}",
                f"上層類型：{' > '.join(snapshot.ancestor_types) or '（無）'}",
                snapshot.note,
            ]
            self._hover_summary = '\n'.join(details)
            if snapshot.is_candidate:
                try:
                    self._hover_outline.display(snapshot.rectangle, 5500)
                except Exception as exc:
                    self._hover_summary += f"\n外框無法顯示：{exc}"
        QTimer.singleShot(5700 if not isinstance(snapshot, str) and snapshot.is_candidate else 100,
                          self, self._restore_hover_ui)

    def _restore_hover_ui(self) -> None:
        self._hover_outline.hide()
        self._hover_running = False
        self.setWindowOpacity(1.0)
        if getattr(self.app, "_calibration_dialog_active", False):
            self.app.hide()
        else:
            self.app.showNormal()
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.result.setText("已完成游標檢查，候選位置仍未確認，也未儲存座標。")
        QMessageBox.information(self, "UIA 游標檢查（唯讀）", self._hover_summary)

    def inspect_fields(self) -> None:
        """Only discover candidate UIA fields; never interact with the platform."""
        if self._inspection_running or self._inventory_running:
            return
        role = self._display_role("lot_input")
        profile = self.app.store.data["platforms"][self.platform]
        pattern = profile.get("window_title", {}).get(role, "")
        try:
            target = _bound_broker_main(self.app, self.platform, role)
        except Exception as exc:
            QMessageBox.warning(self, "UIA 欄位檢測", f"找不到目標視窗：{exc}")
            return

        self._inspection_running = True
        set_waiting_label(self.result, "正在唯讀掃描 UIA 欄位……")

        def task() -> None:
            try:
                matched, warnings, scanned = inspect_uia_window(target.handle)
                result = {"matched": matched, "warnings": warnings, "scanned": scanned}
            except Exception as exc:
                result = {"matched": {}, "warnings": (f"掃描失敗：{exc}",), "scanned": 0}
            self.inspection_finished.emit(result)

        threading.Thread(target=task, daemon=True).start()

    def _finish_inspection(self, report: dict[str, Any]) -> None:
        self._inspection_running = False
        labels = {"lot_input": "手數", "sl_input": "止損", "tp_input": "止盈"}
        matched = report["matched"]
        lines = [
            "唯讀辨識結果（尚未儲存或套用校準）：",
            f"已檢查控制項：{report['scanned']}",
        ]
        for key, label in labels.items():
            suggestion = matched.get(key)
            if suggestion is None:
                lines.append(f"{label}：未確認")
            else:
                left, top, right, bottom = suggestion.rect
                lines.append(f"{label}：候選位置 ({(left+right)//2}, {(top+bottom)//2})，{suggestion.source}")
        lines.extend(report["warnings"])
        all_found = len(matched) == len(labels) and not report["warnings"]
        self.result.setText("三個輸入欄均找到候選位置" if all_found else "仍需檢查或使用備援校準")
        QMessageBox.information(self, "UIA 欄位檢測（不執行下單）", "\n".join(lines))

    def capture(self) -> None:
        if (
            self._capture_running
            or self._calibration_abort is not None
            or self._candidate_preview_running
            or self._inventory_running
        ):
            return
        key = next(key for key, radio in self.radios.items() if radio.isChecked())
        bulk_role = self._bulk_window_role() if is_bulk_close_key(key) else None
        try:
            focus_role = self._display_role(key)  # read Qt state on the GUI thread
        except AttributeError:
            focus_role = None  # no platform selector (e.g. a bare preview parent)
        guided_close_capture = key == "position_close_button" or bool(bulk_role)
        hint = BULK_CAPTURE_HINTS.get((self.platform == "cTrader", key.rsplit("_", 1)[-1])) if bulk_role else None
        by_hand = self.platform in _MT5_NAMES and key in MANUAL_FIELD_HINTS
        if by_hand:
            hint = MANUAL_FIELD_HINTS[key]
        hint = hint or (
            "正在擷取平倉按鈕；移到目標後等待倒數，按 ESC 或右鍵取消"
            if key == "position_close_button" else
            "正在擷取欄位；移到目標後等待倒數，按 ESC 或右鍵取消"
        )
        self._capture_running = True
        for button in self._capture_buttons:
            button.setEnabled(False)
        self._begin_calibration_operation(hint)
        self.setWindowOpacity(0.0)
        abort = self._calibration_abort

        def task() -> None:
            try:
                from .mouse_guard import PhysicalMouseGuard
                countdown = (5, 4, 3, 2, 1) if guided_close_capture or by_hand else (3, 2, 1)
                with PhysicalMouseGuard(abort, suppress_physical_mouse=False):
                    bulk_main = None
                    if (not bulk_role and focus_role
                            and self.platform in {"cTrader", "MT5", "BYBIT MT5", "原版MT5"}):
                        # Bring the bound platform forward so the field is
                        # visible; failing to find it must not block a capture.
                        try:
                            WindowController(abort).focus(_bound_broker_main(
                                self.app, self.platform, focus_role, display_only=True))
                        except EmergencyStopped:
                            raise
                        except Exception:
                            pass
                    if bulk_role:
                        bulk_main = _bound_broker_main(
                            self.app, self.platform, bulk_role, display_only=True,
                        )
                        # Bring the platform forward so the target is visible.
                        bulk_main = WindowController(abort).focus(bulk_main)
                        if self.platform != 'cTrader':
                            profile = self.app.store.data['platforms'][self.platform]
                            open_mt5_context(WindowController(abort), bulk_main, profile.get('points', {}).get('position_order_row'))
                            if key == 'bulk_close_all':
                                # Left-click 批量操作 (a submenu header only)
                                # so the submenu is already open; the user
                                # only moves right onto 所有持倉平倉.
                                import pyautogui
                                abort.guard()
                                hover_mt5_bulk_actions(
                                    bulk_main, process_id_for_window,
                                    lambda x, y: pyautogui.click(x, y),
                                )
                    for count in countdown:
                        self.preview_progress.emit(count)
                        if abort.event.wait(1):
                            self.capture_finished.emit({"cancelled": True})
                            return
                        self.app.log(f"正在校準 {self.platform}「{self._label(key)}」：{count}")
                    if abort.event.is_set():
                        self.capture_finished.emit({"cancelled": True})
                        return
                    if bulk_main is not None:
                        cursor_x, cursor_y = self.app.windows.cursor_position()
                        candidates = [win for win in bulk_platform_windows(bulk_main, self.app.windows.list_windows(), process_id_for_window)
                                      if win.left <= cursor_x < win.right and win.top <= cursor_y < win.bottom]
                        if not candidates:
                            raise AutomationError('游標不在指定場別的平台內，未儲存。')
                        active = min(candidates, key=lambda win: win.width*win.height)
                    else:
                        active = self.app.windows.window_at_cursor()
                        # Only on the platform's own windows: the pointer on a
                        # notepad or on this program was saved all the same,
                        # for every 方案 (2026-12-25).
                        problem = capture_over_wrong_program(self.app, self.platform, active)
                        if problem:
                            raise AutomationError(problem)
                    if bulk_main is not None and (not process_id_for_window(bulk_main.handle)
                            or process_id_for_window(active.handle) != process_id_for_window(bulk_main.handle)):
                        raise AutomationError('游標不在指定場別的平台程序內，沒有儲存。')
                    x, y = self.app.windows.cursor_position()
                    point = self.app.windows.relative_point(active, x, y)
                    point["window_title"] = re.escape(active.title)
                    point["calibration_window_title"] = re.escape(active.title)
                    preview_rect = None
                    preview_source = ""
                    snapshot = None
                    try:
                        snapshot = hover_snapshot(
                            process_id_for_window(active.handle)
                        )
                        detected_rect = snapshot.rectangle
                    except Exception:
                        detected_rect = None
                    if by_hand:
                        scale = windows_scale(active.handle) / 1.25
                        if key in ("bid_price_left", "ask_price_right"):
                            detected_rect = None        # the picture around it, not the number
                            if scale > 1:               # bigger numbers than the usual 150 px
                                point["bounds_width"] = round(150 * scale)
                                point["bounds_height"] = round(40 * scale)
                        problem = manual_field_problem(
                            key, active, x, y, snapshot.control_type if snapshot is not None else "",
                            snapshot.name if snapshot is not None else "",
                            self._saved_points(), lambda: self.app.windows.see_quote(active, point))
                        if problem:
                            raise AutomationError(problem)
                    if key == "position_close_button":
                        from .bulk_close_calibration import close_button_problem
                        problem = close_button_problem(active.handle, self.platform, x, y)
                        if problem:
                            raise AutomationError(problem + "沒有儲存，請再指一次。")
                    if bulk_main is not None:
                        from .calibration_scan import Control
                        from .bulk_close_calibration import match_controls
                        if snapshot is None:
                            raise AutomationError('未能辨識選單項目，沒有儲存。請將游標放在欄位文字上。')
                        probe = Control(snapshot.control_type, snapshot.name, snapshot.automation_id,
                                        detected_rect or (x-4, y-4, x+4, y+4), ancestors=(active.title,))
                        report = match_controls(self.platform, ((key, ''),), [probe])
                        if key not in report.candidates:
                            seen = f"{snapshot.control_type or '未知類型'}「{snapshot.name or '（無名稱）'}」"
                            raise AutomationError(
                                f'游標不在指定的批量平倉欄位，沒有儲存。\n'
                                f'游標下讀到的是：{seen}，所在視窗：「{active.title or "（無標題）"}」。'
                            )
                        point['calibration_role'] = bulk_role
                        point['control_name'] = snapshot.name
                    preview_rect, preview_source = manual_capture_confirmation_rect(
                        x, y, detected_rect
                    )
                    if preview_rect is not None:
                        point["bounds_width"] = preview_rect[2] - preview_rect[0]
                        point["bounds_height"] = preview_rect[3] - preview_rect[1]
                        point["bounds_source"] = "manual_uia"
                    else:
                        point["bounds_source"] = "point_only"
                        preview_source = "只有座標"
                    if abort.event.is_set():    # Esc while the place was being read
                        self.capture_finished.emit({"cancelled": True})
                        return
                    profile = self.app.store.data["platforms"][self.platform]
                    if self.platform == "TradingView":
                        stable_title = r"/\s*常用$"
                        point["window_title"] = stable_title
                        profile["window_title"]["internal"] = stable_title
                        profile["window_title"]["external"] = stable_title
                    profile["points"][key] = point
                    # (A capture used to fill in an empty window binding with
                    # this window's title, for both sides at once. Binding is
                    # 「綁定場內／場外視窗」's job: a new 方案 must bind each side
                    # itself, see config.new profile.)
                    self.app.save_config()
                    self.app.profiles.sync_calibration_point(
                        self.platform, key, point
                    )
                    self.app.store.data = self.app.profiles.load_profile()
                    self.app.store.save()
                    self.app.automation.config = self.app.store.data
                    self.app.log(
                        f"已儲存 {self.platform}「{self._label(key)}」的相對位置："
                        f"({point['x']:.3f}, {point['y']:.3f})，"
                        f"精確像素 ({point['x_px']}, {point['y_px']})，"
                        f"螢幕座標 ({x}, {y})。"
                    )
                    if self.platform in {"GooeyTrade", "cTrader"}:
                        sync_target = "cTrader 與所有方案"
                    elif self.platform in {"MT5", "BYBIT MT5", "原版MT5"}:
                        sync_target = "MT5 與所有方案"
                    else:
                        sync_target = f"{self.platform} 與所有方案"
                    self.app.log(f"已同步「{self._label(key)}」到 {sync_target}。")
                    self.capture_finished.emit({
                        "key": key,
                        "preview_rect": preview_rect,
                        "preview_source": preview_source,
                        "preview_point": (x, y),
                    })
            except Exception as exc:
                self.capture_finished.emit({"key": "", "error": str(exc)})

        threading.Thread(target=task, daemon=True).start()

    def show_position(self, *, show_all: bool = False) -> None:
        """Preview saved calibration centers without invoking automation guards."""
        if not self._calibration_operation_idle():
            # Previously the status text changed and then nothing happened.
            self.result.setText("上一個校準動作還沒結束；請等倒數完成或按 ESC 停止後再查看。")
            return
        if show_all:
            stage_index = self._calibration_tabs.currentIndex()
            keys = self._stage_keys[stage_index] if stage_index >= 0 else ()
        else:
            stage_index = self._calibration_tabs.currentIndex()
            keys = (next(
                key for key, radio in self.radios.items() if radio.isChecked()
            ),)
        rectangles, markers, unavailable = self._saved_point_rectangles(keys)
        if not rectangles and not markers:
            self._dismiss_preview_confirmation()
            detail = "\n".join(unavailable) if unavailable else "尚無已保存的位置。"
            QMessageBox.warning(self, "查看已校準位置", detail)
            return
        shown = self._stage_titles[stage_index] if show_all else dict(
            CALIBRATION_TARGETS[self.platform]
        ).get(keys[0], keys[0])
        suffix = f"；另有 {len(unavailable)} 個目前無法定位" if unavailable else ""
        summary_parts = []
        if rectangles:
            summary_parts.append(f"{len(rectangles)} 個黃色位置框")
        if markers:
            summary_parts.append(
                f"{len(markers)} 個黃色校準點（只有座標，並非完整欄位框）"
            )
        self.result.setText(f"正在顯示「{shown}」：{'、'.join(summary_parts)}{suffix}。")
        tooltip = (
            "黃色框表示實際取得的欄位外框；黃色點只表示已保存的座標，"
            "不代表完整欄位範圍。"
        )
        if unavailable:
            tooltip += "\n未能定位：" + "；".join(unavailable)
        self.result.setToolTip(tooltip)
        if unavailable:
            self.app.log(
                "部分校準位置目前未顯示（未校準或對應視窗未開啟）："
                + "；".join(unavailable)
            )
        self._preview_saved_calibration(rectangles, markers)

    def auto_find_bulk_field(self, key: str) -> None:
        """Per-field automatic search on the 全關 page (both platforms)."""
        if self.platform == "cTrader":
            self.auto_find_ctrader_bulk(key)
        else:
            self.auto_find_mt5_bulk((key,))

    def auto_find_ctrader_bulk(self, key: str) -> None:
        """Bring cTrader forward and find one 全關 field; save after confirm.

        Read-only: never clicks. The close-all button is NOT clicked to open
        the confirmation (with confirmation disabled in cTrader that click
        would close every position), so the Yes field needs the user to have
        opened the confirmation window first.
        """
        if not self._calibration_operation_idle():
            return
        labels = dict(CALIBRATION_TARGETS[self.platform])
        points_saved = self.app.store.data["platforms"][self.platform].get("points", {})
        button_point = points_saved.get("bulk_close_button")
        open_confirmation = key == "bulk_close_confirm"
        try:
            main = _bound_broker_main(self.app, self.platform, self._bulk_window_role(), display_only=True)
            if open_confirmation and not (isinstance(button_point, dict) and button_point):
                raise AutomationError("請先完成「全部平倉按鈕」那一欄。")
        except Exception as exc:
            QMessageBox.warning(self, "自動尋找欄位", _calibration_error(exc))
            return
        if open_confirmation:
            box = QMessageBox(self)
            box.setWindowTitle("叫出平倉確認視窗")
            box.setIcon(QMessageBox.Warning)
            box.setText("會按一下 cTrader 的「全部平倉」叫出確認視窗，找到 Yes 後自動按取消，不會按 Yes。")
            box.setInformativeText(
                "只在模擬帳戶執行：程式會先讀取帳戶類型，不是 Demo 就停止。\n"
                "需要至少一筆模擬持倉，確認視窗才會出現。")
            cancel = box.addButton("取消", QMessageBox.RejectRole)
            go = box.addButton("是模擬帳戶，繼續", QMessageBox.AcceptRole)
            box.setDefaultButton(cancel)
            box.exec()
            if box.clickedButton() is not go:  # ✕/Esc = cancel
                return
        self._inventory_running = True
        set_waiting_label(self.result, "正在切到 cTrader 尋找欄位……")
        self._begin_calibration_operation("正在自動尋找欄位；按 ESC 或右鍵取消")
        self.setWindowOpacity(0.0)
        abort = self._calibration_abort

        def task() -> None:
            try:
                from .mouse_guard import PhysicalMouseGuard
                with PhysicalMouseGuard(abort, suppress_physical_mouse=False):
                    controller = WindowController(abort)
                    window = controller.focus(main)
                    abort.guard()
                    if open_confirmation:
                        points, reason, yes_rect, dismiss = self._find_ctrader_yes(
                            controller, window, button_point, abort)
                        self.mt5_bulk_found.emit({"points": points,
                                                  "missing": [] if points else [labels[key]],
                                                  "reason": reason,
                                                  "rects": {key: yes_rect} if yes_rect else {},
                                                  "dismiss": dismiss})
                        return
                    fast = ctrader_close_all_rect(window) if key == "bulk_close_button" else None
                    if fast is not None:  # fixed id: no full-window scan needed
                        report = ScanReport(self.platform, ((key, labels[key]),))
                        report.candidates[key] = ScanCandidate(key, fast, "cTrader 全部平倉按鈕")
                    else:
                        report = inspect_bulk_targets(window, self.platform, ((key, labels[key]),),
                                                      self.app.windows.list_windows(), process_id_for_window)
                    points = {}
                    if not report.warnings and key in report.candidates:
                        points = candidate_calibration_points(
                            report, (key,), self.app.windows.list_windows(), window,
                            process_id_for_window(window.handle), process_id_for_window,
                        )
                    reason = "；".join(report.warnings) or report.reasons.get(key, "")
                    self.mt5_bulk_found.emit({
                        "points": points,
                        "missing": [] if points else [labels[key]],
                        "reason": reason,
                        "rects": {k: c.rect for k, c in report.candidates.items()},
                    })
            except EmergencyStopped:
                self.mt5_bulk_found.emit({"cancelled": True})
            except Exception as exc:
                self.mt5_bulk_found.emit({"error": str(exc)})

        threading.Thread(target=task, daemon=True).start()

    def _find_ctrader_yes(self, controller, window, button_point, abort):
        """Demo only: open cTrader's close-all confirmation and read its Yes.
        Yes is NEVER clicked; the caller dismisses the window afterwards.
        Returns (points, reason, yes_rect, dismiss_target)."""
        pid = process_id_for_window(window.handle)
        account = ctrader_account_type(window)
        if account.casefold() != "demo":
            raise AutomationError(
                f"帳戶類型讀到「{account or '讀不到'}」，不是 Demo，沒有按「全部平倉」。"
                f"請換成模擬帳戶、有一筆持倉再試。已經是模擬帳戶還這樣：{CT_ENGLISH}。")
        found = find_ctrader_confirmation(window, self.app.windows.list_windows(), process_id_for_window)
        if found is None:
            controller.click(window, button_point)  # opens the confirmation (demo)
            deadline = time.monotonic() + 3
            while found is None and time.monotonic() < deadline:
                abort.guard()
                time.sleep(0.2)
                found = find_ctrader_confirmation(window, self.app.windows.list_windows(),
                                                  process_id_for_window)
        if found is None:
            return {}, ("按下「全部平倉」後沒有出現確認視窗。需要至少一筆模擬持倉；"
                        "也請到 cTrader 確認持倉狀態。如果持倉已經直接平掉了，代表平倉確認被關掉："
                        "到 cTrader 的 Settings → Quick Trade，「Close all positions without warning」不要勾。"
                        f"確認視窗明明有開：先按取消關掉它，{CT_ENGLISH}。"), None, None
        report = ScanReport(self.platform, (("bulk_close_confirm", "平倉確認視窗的 Yes"),))
        report.candidates["bulk_close_confirm"] = ScanCandidate("bulk_close_confirm", found["yes"], "")
        points = candidate_calibration_points(
            report, ("bulk_close_confirm",), self.app.windows.list_windows(), window,
            pid, process_id_for_window)
        # Left open so the yellow box can be checked against it; the GUI
        # cancels it (No/Cancel, else Esc) right after the save decision.
        return points, "", found["yes"], (found["cancel"] or "esc")

    def _offer_manual_capture(self, title: str, message: str) -> None:
        """Automatic search failed: explain, and offer the manual fallback."""
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Warning)
        box.setText(message)
        box.setInformativeText("原本的校準位置沒有變更。")
        close = box.addButton("關閉", QMessageBox.RejectRole)
        manual = box.addButton("改用手動擷取", QMessageBox.AcceptRole)
        box.setDefaultButton(close)
        box.exec()
        # Only the explicit button starts a capture; the title-bar ✕ or Esc
        # leaves clickedButton() empty and must do nothing.
        if box.clickedButton() is manual:
            self.capture()

    def auto_find_mt5_bulk(self, keys: tuple[str, ...] | None = None) -> None:
        """Find MT5 bulk-close menu items automatically.

        Right-clicks the saved SL cell, left-clicks only the 批量操作 submenu
        header, then reads both items and converts them to calibration points
        WHILE the menu is open (it closes once the helper takes focus).
        Nothing is saved until the user confirms; 所有持倉平倉 is never clicked.
        """
        if not self._calibration_operation_idle():
            return
        labels = dict(CALIBRATION_TARGETS[self.platform])
        keys = tuple(keys or (key for key in labels if is_bulk_close_key(key)))
        open_submenu = "bulk_close_all" in keys
        row = self.app.store.data["platforms"][self.platform].get("points", {}).get("position_order_row")
        try:
            if not isinstance(row, dict) or not row:
                raise AutomationError("請先校準「③ 持倉列表」的 SL 欄，再自動尋找全關欄位。")
            main = _bound_broker_main(self.app, self.platform, self._bulk_window_role(), display_only=True)
        except Exception as exc:
            QMessageBox.warning(self, "自動尋找欄位", _calibration_error(exc))
            return
        self._inventory_running = True
        set_waiting_label(self.result, "正在開啟 MT5 右鍵選單並尋找全關欄位；不會點平倉……")
        self._begin_calibration_operation("正在自動尋找全關欄位；按 ESC 或右鍵取消")
        self.setWindowOpacity(0.0)
        abort = self._calibration_abort

        def task() -> None:
            try:
                import pyautogui
                from .mouse_guard import PhysicalMouseGuard
                with PhysicalMouseGuard(abort, suppress_physical_mouse=False):
                    controller = WindowController(abort)
                    # Bring MT5 forward (restores it if minimised) and use its
                    # refreshed position for every later step.
                    window = controller.focus(main)
                    open_mt5_context(controller, window, row)
                    abort.guard()
                    if open_submenu:
                        hover_mt5_bulk_actions(main, process_id_for_window,
                                               lambda x, y: pyautogui.click(x, y))
                        abort.guard()
                    report = ScanReport(self.platform, tuple((key, labels[key]) for key in keys))
                    for key in keys:
                        rect = find_mt5_menu_item(main, key, process_id_for_window)
                        if rect is None:
                            report.reasons[key] = "選單裡找不到唯一的這個項目"
                        else:
                            report.candidates[key] = ScanCandidate(key, rect, "MT5 右鍵選單項目")
                    found = tuple(key for key in keys if key in report.candidates)
                    points = {}
                    if found:
                        visible = bulk_platform_windows(window, self.app.windows.list_windows(),
                                                        process_id_for_window)
                        points = candidate_calibration_points(
                            report, found, visible, window,
                            process_id_for_window(window.handle), process_id_for_window,
                        )
                    self.mt5_bulk_found.emit({"points": points, "missing": [
                        labels[key] for key in keys if key not in report.candidates],
                        "seen": list(last_mt5_menu_items()),
                        "rects": {k: c.rect for k, c in report.candidates.items()}})
            except EmergencyStopped:
                self.mt5_bulk_found.emit({"cancelled": True})
            except Exception as exc:
                self.mt5_bulk_found.emit({"error": str(exc)})

        threading.Thread(target=task, daemon=True).start()

    def _finish_mt5_bulk_find(self, result: object) -> None:
        result = result if isinstance(result, dict) else {}
        # A cTrader confirmation opened by the search is cancelled once the
        # decision below is made (or right away if nothing is to be decided).
        self._preview_confirmation_cancel = result.get("dismiss")
        # The calibration dialog stays hidden until the user has decided, so
        # it cannot cover the platform menu / confirmation being checked.
        # The confirmation is cancelled BEFORE the dialog comes back, so the
        # cancel click can never land on this dialog.
        try:
            self._decide_found_bulk_fields(result)
        finally:
            try:
                self._dismiss_preview_confirmation()
            finally:
                self._inventory_running = False
                self._restore_calibration_operation()

    def _show_found_outlines(self, rects) -> list:
        outlines = []
        for rect in rects:
            try:
                outline = CandidateOutline()
                outline.display(tuple(rect), 600_000)
                outlines.append(outline)
            except Exception:
                crash_log.record("show found bulk-close outline")
        return outlines

    def _place_beside(self, box, rects) -> None:
        """Put the decision box beside the found targets, never over them."""
        try:
            rects = [tuple(r) for r in rects]
            if not rects:
                return
            left = min(r[0] for r in rects)
            right = max(r[2] for r in rects)
            top = min(r[1] for r in rects)
            screen = QApplication.screenAt(QPoint((left + right) // 2, top)) or QApplication.primaryScreen()
            ratio = screen.devicePixelRatio() or 1.0
            area = screen.availableGeometry()
            box.adjustSize()
            width, height = box.width(), box.height()
            # Target rects are physical pixels; Qt geometry is logical.
            left_l, right_l, top_l = int(left / ratio), int(right / ratio), int(top / ratio)
            if right_l + 24 + width <= area.right():
                x = right_l + 24
            elif left_l - 24 - width >= area.left():
                x = left_l - 24 - width
            else:
                x = area.left() + 24
            y = max(area.top() + 12, min(top_l, area.bottom() - height - 12))
            box.move(x, y)
        except Exception:
            crash_log.record("place found-fields decision box")

    def _decide_found_bulk_fields(self, result: dict) -> None:
        if result.get("cancelled"):
            self.result.setText("已取消自動尋找；沒有儲存。")
            return
        if result.get("error"):
            result["error"] = _calibration_error(result["error"])
            self.result.setText(f"自動尋找失敗：{result['error']}")
            self._dismiss_preview_confirmation()
            self._restore_calibration_operation()
            self._offer_manual_capture("自動尋找欄位", str(result["error"]))
            return
        points = result.get("points") or {}
        labels = dict(CALIBRATION_TARGETS[self.platform])
        if not points:
            seen = result.get("seen") or []
            self.result.setText("沒有找到這個欄位；沒有儲存。")
            where = "畫面上" if self.platform == "cTrader" else "右鍵選單裡"
            reason = result.get("reason") or ""
            if self.platform != "cTrader":
                reason = (NO_BULK_MENU.split("。", 1)[1] if seen else
                          "右鍵沒有跳出選單：MT5 最下面要停在「交易」分頁、要有一筆持倉，也不要被別的視窗擋住。")
            self._dismiss_preview_confirmation()
            self._restore_calibration_operation()
            self._offer_manual_capture(
                "自動尋找欄位",
                where + "找不到「" + "、".join(
                    str(name).split("：", 1)[-1] for name in result.get("missing") or []) + "」。"
                + (f"\n{reason}" if reason else "")
                + ("\n選單裡讀到的項目：" + "、".join(seen) if seen else ""),
            )
            return
        found = "、".join(labels[key] for key in points)
        missing = result.get("missing") or []
        rects = list((result.get("rects") or {}).values())
        # Yellow boxes first, with the platform menu / confirmation still
        # open and nothing of ours in front, so the user can actually see
        # what was found before any question appears.
        outlines = self._show_found_outlines(rects)
        loop = QEventLoop()
        QTimer.singleShot(2500, loop.quit)
        loop.exec()
        box = QMessageBox(None)
        box.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        # Shown on the phone, but answered only here: deciding needs the
        # yellow boxes on this screen.
        box.setProperty("desktopOnly", True)
        box.setWindowTitle("自動尋找欄位")
        box.setIcon(QMessageBox.Question)
        box.setText(f"已找到：{found}。")
        box.setInformativeText(
            ("未找到：" + "、".join(missing) + "（可改用手動擷取）。\n" if missing else "")
            + "請先核對黃色框有沒有框對位置，再決定是否儲存。只記位置，不會平倉。"
        )
        discard = box.addButton("不儲存", QMessageBox.RejectRole)
        save = box.addButton("儲存這些位置", QMessageBox.AcceptRole)
        box.setDefaultButton(discard)
        self._place_beside(box, rects)
        try:
            box.exec()
        finally:
            for outline in outlines:
                outline.hide()
                outline.close()
        if box.clickedButton() is not save:  # ✕/Esc must not save
            self.result.setText("已找到但未儲存。")
            return
        try:
            save_confirmed_points(self.app, self.platform, points)
        except Exception as exc:
            QMessageBox.warning(self, "自動尋找欄位", f"儲存失敗：{exc}")
            return
        self._refresh_stage_progress()
        self.result.setText(f"已儲存 {len(points)} 個全關欄位。")

    def _ctrader_bulk_rect_for_preview(self, main, key: str, points: dict):
        """cTrader 全關 rectangles for 「查看已校準位置」.

        Close-all button: direct id lookup (fast). Yes: on a Demo account only,
        click close-all to open the confirmation; it is cancelled (never Yes)
        when the preview ends.
        """
        if key == "bulk_close_button":
            rect = ctrader_close_all_rect(main)
            if rect is None:
                raise AutomationError("cTrader 畫面上找不到「全部平倉」按鈕。")
            return rect
        found = find_ctrader_confirmation(main, self.app.windows.list_windows(), process_id_for_window)
        if found is None:
            if ctrader_account_type(main) != "Demo":
                raise AutomationError("不是模擬帳戶，不會按「全部平倉」叫出確認視窗，所以看不到 Yes 的位置。其他位置照常可以看。")
            self.app.windows.click(main, points.get("bulk_close_button"))
            deadline = time.monotonic() + 3
            while found is None and time.monotonic() < deadline:
                QApplication.processEvents()
                time.sleep(0.2)
                found = find_ctrader_confirmation(main, self.app.windows.list_windows(),
                                                  process_id_for_window)
            if found is None:
                raise AutomationError("確認視窗沒有出現（需要至少一筆模擬持倉）。")
            # Opened by us: cancel it once the preview is over.
            self._preview_confirmation_cancel = found["cancel"] or "esc"
        return found["yes"]

    def _dismiss_preview_confirmation(self) -> None:
        """Close a confirmation the preview opened. Never clicks Yes."""
        target = getattr(self, "_preview_confirmation_cancel", None)
        self._preview_confirmation_cancel = None
        if not target:
            return
        import pyautogui
        if target == "esc":
            pyautogui.press("esc")
        else:
            left, top, right, bottom = target
            pyautogui.click((left + right) // 2, (top + bottom) // 2)

    def _open_mt5_bulk_menu_for_preview(self, main, key: str, points: dict):
        """Open (once per preview) the MT5 context menu and return the item's
        rectangle. Right-clicks the saved SL cell and, for the submenu item,
        left-clicks only the 批量操作 header; 所有持倉平倉 is never clicked."""
        import pyautogui
        if not getattr(self, "_preview_menu_open", False):
            open_mt5_context(self.app.windows, main, points.get("position_order_row"))
            self._preview_menu_open = True
        if key == "bulk_close_all":
            hover_mt5_bulk_actions(main, process_id_for_window,
                                   lambda x, y: pyautogui.click(x, y))
        rect = find_mt5_menu_item(main, key, process_id_for_window)
        if rect is None:
            raise AutomationError("右鍵選單裡找不到這個項目；請確認 MT5 持倉列表有顯示。")
        return rect

    def _platform_side(self) -> str:
        current = getattr(getattr(self.app, "internal_platform", None), "currentText", None)
        return "internal" if callable(current) and current() == self.platform else "external"

    def _bulk_window_role(self) -> str:
        """Bulk-close fields are per platform; read the window of whichever
        side this platform is bound to."""
        return bulk_binding_role(self.app, self.platform, self._platform_side())

    def _display_role(self, key: str) -> str:
        if is_bulk_close_key(key):
            return self._bulk_window_role()
        if key.startswith("position_") or key == "positions_entry_price":
            # Both platforms can be configured on either side. The native
            # post-entry column belongs to the currently selected platform,
            # not always to 'external' or always to 'internal'.
            return ("internal"
                if self.app.internal_platform.currentText()==self.platform
                else "external")
        if self.app.internal_platform.currentText() == self.platform:
            return "internal"
        return "external"

    def _finish_capture(self, result: object) -> None:
        self._capture_running = False
        for button in self._capture_buttons:
            button.setEnabled(True)
        self._refresh_field_capture_badges()  # keep the 2nd 全關 field locked if needed
        self._restore_calibration_operation()
        if isinstance(result, dict) and result.get("cancelled"):
            self.result.setText("已取消擷取；原本的校準位置沒有變更。")
            return
        if isinstance(result, dict):
            key = str(result.get("key", ""))
            preview_rect = result.get("preview_rect")
            preview_source = str(result.get("preview_source", ""))
            preview_point = result.get("preview_point")
        else:
            key = str(result or "")
            preview_rect = None
            preview_source = ""
            preview_point = None
        self._refresh_stage_progress()
        self._refresh_clear_calibration_button()
        if isinstance(result, dict) and result.get("error"):
            self.result.setText(f"擷取失敗：{result['error']}")
            self.showNormal()
            self.raise_()
            self.activateWindow()
            # The status line alone is easy to miss after the dialog returns.
            QMessageBox.warning(
                self, "擷取失敗",
                f"{result['error']}\n\n原本的校準位置沒有變更。",
            )
            return
        self.result.setText(f"已儲存：{self._label(key)}" if key else "擷取失敗。")
        if key and preview_rect:
            self._show_manual_capture_preview(
                tuple(preview_rect), preview_source, point=preview_point
            )
            return
        if key and preview_source == "只有座標":
            self._show_manual_capture_preview(
                None, preview_source, point=preview_point
            )
            return
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _show_manual_capture_preview(
        self, rect: tuple[int, int, int, int] | None, source: str,
        *, point: tuple[int, int] | None = None,
    ) -> None:
        self._manual_capture_preview_source = source
        if source == "UI 控制項外框":
            self.result.setText(f"已儲存「{source}」；請確認黃色框框住正確欄位。")
        elif point is not None:
            self.result.setText(
                "已儲存校準點；黃點只標示座標，沒有代表完整欄位外框。"
            )
        else:
            self.result.setText("已儲存座標；請用「查看已校準位置」核對標記。")
        self._active_preview_hint = "正在預覽剛擷取的位置"
        self._begin_calibration_operation(
            "正在預覽剛擷取的位置｜按 ESC 或右鍵停止"
        )
        self.setWindowOpacity(0.0)
        try:
            if rect is not None:
                self._hover_outline.display(rect, 3400)
            elif point is not None:
                marker = CandidatePointMarker()
                self._inventory_overlays.append(marker)
                marker.display(point, 3400)
            else:
                raise ValueError("缺少校準外框或座標")
        except Exception as exc:
            self.preview_finished.emit({"error": str(exc), "manual": True})
            return
        self._start_preview_countdown(3, manual=True)

    def _restore_manual_capture_preview(self) -> None:
        self._finish_manual_capture_preview({"cancelled": False})


class PostEntryCalibrationDialog(ThemedDialog):
    """Stage two: user-armed observation of an existing cTrader position only."""

    scan_finished = Signal(object)

    def __init__(self, parent: CalibrationDialog):
        super().__init__(parent)
        self.owner = parent
        self.app = parent.app
        self.setWindowTitle("② cTrader 進場後校準（唯讀）")
        self.resize(760, 540)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self._scanning = False
        self._watching = False
        self.last_report: PostEntryReport | None = None
        body = QVBoxLayout(self)
        body.addWidget(QLabel(
            "顯示持倉列表後開始辨識；沒有持倉時會等待，多筆時請先確認。\n"
            "僅辨識位置，不下單、不修改持倉。"
        ))
        self.status_label = QLabel("尚未開始")
        body.addWidget(self.status_label)
        self.results = QPlainTextEdit(self)
        self.results.setReadOnly(True)
        self.results.setPlainText(
            "先顯示 cTrader 持倉列表，再按「開始辨識持倉欄位」。\n"
            "無持倉可先關閉，不必為校準開倉。"
        )
        body.addWidget(self.results)
        self.watch_timer = QTimer(self)
        self.watch_timer.setInterval(3500)
        self.watch_timer.timeout.connect(self.scan_once)
        self.preview_note = QLabel(
            "黃色框預覽會在辨識到唯一持倉及候選欄位後出現。"
        )
        body.addWidget(self.preview_note)
        commands = QHBoxLayout()
        self.watch_button = QPushButton("開始辨識持倉欄位（唯讀）")
        self.watch_button.clicked.connect(self.toggle_watch)
        commands.addWidget(self.watch_button)
        self.preview_button = QPushButton("預覽找到的位置（1.5 秒）")
        self.preview_button.hide()
        self.preview_button.clicked.connect(self.preview_candidates)
        commands.addWidget(self.preview_button)
        end = QPushButton("關閉")
        end.clicked.connect(self.accept)
        commands.addWidget(end)
        body.addLayout(commands)
        self.scan_finished.connect(self._finish_scan)
        self.finished.connect(self._finish_session)
        self.setStyleSheet(DIALOG_THEME)
        self.install_chrome()

    def _finish_session(self, _result: int) -> None:
        self.watch_timer.stop()
        self._watching = False

    def preview_candidates(self) -> None:
        """Highlight stage-two suggestions in one go, never submit or save."""
        if (self.last_report and self.last_report.state == "single"
                and self.last_report.candidates):
            self.owner.preview_all_inventory_candidates(self, self.last_report)

    def toggle_watch(self) -> None:
        if self._watching:
            self._stop_watching("已停止辨識；未更改任何持倉")
            return
        self._watching = True
        self.watch_button.setText("停止辨識")
        self.watch_timer.start()
        self.scan_once()

    def _stop_watching(self, message: str) -> None:
        self._watching = False
        self.watch_timer.stop()
        self.watch_button.setText("開始辨識持倉欄位（唯讀）")
        self.status_label.setText(message)

    def scan_once(self) -> None:
        if self._scanning:
            return
        profile = self.app.store.data["platforms"]["cTrader"]
        role = self.owner._display_role("lot_input")
        pattern = str(profile.get("window_title", {}).get(role, "")).strip()
        try:
            if not pattern:
                raise ValueError("尚未設定 cTrader 視窗標題")
            target = _bound_broker_main(self.app, "cTrader", role)
            hwnd = int(target.handle)
            if not process_id_for_window(hwnd):
                raise ValueError("無法確認 cTrader 視窗程序")
        except Exception as exc:
            self._stop_watching("無法確認持倉視窗")
            QMessageBox.warning(self, "進場後校準", str(exc))
            return
        self._scanning = True
        set_waiting_label(self.status_label, "正在唯讀檢查 Positions 表格……")

        def worker() -> None:
            try:
                report = inspect_post_entry(hwnd)
            except Exception as exc:
                report = PostEntryReport(
                    notes=(f"檢查失敗：{exc}",)
                )
            self.scan_finished.emit(report)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_scan(self, report: PostEntryReport) -> None:
        self._scanning = False
        self.last_report = report
        if report.state == "empty":
            self.results.setPlainText(
                "目前沒有持倉，會繼續等待；不必為校準開倉。"
            )
        elif report.state == "multiple":
            self.results.setPlainText(
                "有多筆持倉，請先確認要校準哪一筆。"
            )
        elif report.state == "unknown":
            self.results.setPlainText(
                "讀不到持倉列表，請開啟 Positions 分頁再試。"
            )
        else:
            self.results.setPlainText(report.as_text())
        can_preview = report.state == "single" and bool(report.candidates)
        self.preview_button.setVisible(can_preview)
        self.preview_note.setText(
            "已找到候選！按「預覽找到的位置」即可同時查看。"
            if can_preview else
            "尚無可預覽的欄位；0 筆時會等待，修改 SL／TP 需先自行開啟修改視窗。"
        )
        if report.state == "empty":
            self.status_label.setText(
                "目前沒有持倉；" + ("正在自動等待第一筆持倉" if self._watching else "可稍後再開始辨識")
            )
        elif report.state == "single":
            self._stop_watching(
                "找到唯一持倉，已停止等待；可核對候選欄位，不會開啟修改視窗"
            )
        elif report.state == "multiple":
            self._stop_watching("發現多筆持倉：停止自動辨識，請指定目標")
        else:
            self._stop_watching("無法確定持倉數量：已安全停止")

    def closeEvent(self, event: QCloseEvent) -> None:
        self._finish_session(0)
        event.accept()


REST_CLOSE_MINUTE_CHOICES = (15, 30, 45, 60)
TEST_PROFILE_NAME = "測試"


def is_test_profile(name) -> bool:
    """「測試」 and numbered copies (「測試1」「測試2」...) share every test rule."""
    return re.fullmatch(TEST_PROFILE_NAME + r"\d*", str(name or "").strip()) is not None


REST_CLOSE_CUSTOM_RANGE = (1, 240)


def rest_close_minutes(data) -> int:
    """Minutes before the rest period; presets or a custom 1–240 value."""
    value = (data or {}).get("ui", {}).get("rest_close_minutes", 15)
    low, high = REST_CLOSE_CUSTOM_RANGE
    return value if type(value) is int and low <= value <= high else 15


def _rest_points(data, now):
    """[(rest start, note)] of this 方案: the platform rest, or the earlier
    「關單時間」 of its sheet note (備註 A28); note = (firm time, label,
    platform rest) when the note moved it."""
    from .close_time_note import TAIPEI, entries_for, entry_label, firm_close
    from .rest_reminders import rest_occurrences
    entries = entries_for(data) or []
    points = []
    for start in rest_occurrences({"enabled": True, "minutes": [60]}, now):
        found = firm_close(entries, start) if entries else None
        if found is None:
            points.append((start, None))
        else:
            moment, entry = found
            points.append((moment, (moment, entry_label(entry, moment.astimezone(TAIPEI).weekday()), start)))
    return points


def rest_close_plan(data, now):
    """(run time, rest start, note) of the next 休市前平倉, or None."""
    lead = timedelta(minutes=rest_close_minutes(data))
    rows = sorted(((rest - lead, rest, note) for rest, note in _rest_points(data, now)),
                  key=lambda row: row[0])
    return next((row for row in rows if row[0] > now), None)


def next_rest_close_time(data, now):
    """Next time the pre-close flatten runs: rest start (or the sheet
    note's earlier 關單時間) − chosen minutes."""
    plan = rest_close_plan(data, now)
    return plan[0] if plan else None


def rest_starts_for(data, now):
    """This 方案's rest starts with the sheet note applied (typed times)."""
    return [rest for rest, _ in _rest_points(data, now)]


def rest_close_suffix(data, now, when) -> str:
    """After 「（休市前 N 分鐘）」: 「依備註 04:45 調整」 when the sheet note
    moved this run, or why the note is not used; empty otherwise."""
    from .close_time_note import TAIPEI, status_suffix
    plan = rest_close_plan(data, now) if when is not None else None
    if plan is not None and plan[0] == when and plan[2] is not None:
        return f"依備註 {plan[2][0].astimezone(TAIPEI):%H:%M} 調整"
    return status_suffix(data)


def rest_close_notice(data, now) -> str:
    """The line under 休市前平倉 (computer and phone): the sheet note or a
    US holiday moved the next run earlier; empty when neither did."""
    from .rest_reminders import early_close_for_moment, normal_rest_start
    taipei = timezone(timedelta(hours=8))
    when = next_rest_close_time(data, now)
    if when is None:
        return ""
    plan = rest_close_plan(data, now)
    if plan is not None and plan[0] == when and plan[2] is not None:
        firm, label, start = plan[2]
        return (f"● 備註關單：{label}，比平台休市 {start.astimezone(taipei):%H:%M} 早，"
                f"{firm.astimezone(taipei):%m/%d} 改在 {when.astimezone(taipei):%H:%M} 平倉。")
    rest = when + timedelta(minutes=rest_close_minutes(data))
    special = early_close_for_moment(rest)
    if special is None:
        return ""
    normal = normal_rest_start(rest).astimezone(taipei)
    return (f"● {rest.astimezone(taipei):%m/%d} 美國假日（{special.name}），黃金通常提早休市 "
            f"{rest.astimezone(taipei):%H:%M}（平常 {normal:%H:%M}），改在 {when.astimezone(taipei):%H:%M} 平倉。"
            "時間以 CME 慣例推算，跟平台不同請在「自訂」改。")


def _rest_close_clock(text):
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", str(text or "").strip().replace("：", ":"))
    return (int(match.group(1)), int(match.group(2))) \
        if match and int(match.group(1)) < 24 and int(match.group(2)) < 60 else None


def rest_close_too_late(text, now, rest_starts) -> str:
    """What to say when the typed time is after the NEXT rest has begun
    (05:40 on a night that closes at 02:45: it used to count for the day
    after, and closed at a quite different time that night); else ""."""
    clock = _rest_close_clock(text)
    rest = min((t for t in rest_starts if t > now), default=None)
    if clock is None or rest is None:
        return ""
    local = rest.astimezone(timezone(timedelta(hours=8)))
    late = local.replace(hour=clock[0], minute=clock[1]) - local
    if not timedelta(0) <= late <= timedelta(minutes=REST_CLOSE_CUSTOM_RANGE[1]):
        return ""
    return (f"{local:%m/%d} 是 {local:%H:%M} 休市，填 {clock[0]:02d}:{clock[1]:02d} 會來不及平倉，沒有套用。\n"
            f"請填 {local:%H:%M} 以前的時間，或直接填休市前幾分鐘。")


def rest_close_minutes_from_text(text, now, rest_starts=None):
    """「20」 -> 20 minutes; 「05:40」 -> minutes from 05:40 to the next rest
    start (Taipei). None when it is not 1–240 minutes before a rest start, or
    after the next one (rest_close_too_late)."""
    raw = str(text or "").strip().replace("：", ":")
    low, high = REST_CLOSE_CUSTOM_RANGE
    if raw.isascii() and raw.isdigit():
        value = int(raw)
        return value if low <= value <= high else None
    typed = _rest_close_clock(raw)
    if typed is None:
        return None
    taipei = timezone(timedelta(hours=8))
    if rest_starts is None:
        from .rest_reminders import rest_occurrences
        rest_starts = rest_occurrences({"enabled": True, "minutes": [60]}, now)
    if rest_close_too_late(raw, now, rest_starts):
        return None
    for start in sorted(t for t in rest_starts if t > now):
        local = start.astimezone(taipei)
        clock = local.replace(hour=typed[0], minute=typed[1])
        if clock > local:                      # 23:45 before a rest at 02:45
            clock -= timedelta(days=1)
        minutes = int((local - clock).total_seconds() // 60)
        if low <= minutes <= high:
            return minutes
    return None


class _ChoicePicker(SmallDisclosureButton):
    """Drop-down with the same arrow as 休市提醒: presets plus 「自訂」."""

    def __init__(self, parent, choices, on_choose):
        super().__init__(parent)
        self.setPopupMode(QToolButton.InstantPopup)
        self.setFixedHeight(26)
        self.setStyleSheet("QToolButton { padding:2px 17px 2px 8px; min-height:0; }"
                           "QToolButton::menu-indicator { image:none; width:0; }")
        menu = QMenu(self)
        menu.setStyleSheet("QMenu {background:#17151e;color:#eae4f2;"
                           "border:1px solid #3c3548;border-radius:7px;padding:4px;}")
        self.actions_by_value = {}
        for value, caption in choices:
            action = menu.addAction(caption)
            action.setCheckable(True)
            action.triggered.connect(lambda _c=False, v=value: on_choose(v))
            self.actions_by_value[value] = action
        self.setMenu(menu)

    def show_choice(self, value) -> None:
        for key, action in self.actions_by_value.items():
            action.setChecked(key == value)
        action = self.actions_by_value.get(value)
        self.setText(action.text() if action is not None else "")


class RestCloseSettingsDialog(ThemedDialog):
    """Shared settings: 進場／平倉倒數 and 休市前平倉 (time, and which 方案
    run it). Saves preferences only; nothing here closes or sends."""

    ROLES = (("internal", "場內全部持倉"), ("external", "場外全部持倉"))
    CUSTOM = None

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.setWindowTitle("設定")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 12)
        layout.setSpacing(8)
        self._add_day_start_editor(layout)
        self._add_random_editor(layout)
        # 進場／平倉倒數 (same seconds for 倒數進場 and 倒數平倉).
        countdown = QHBoxLayout()
        countdown.addWidget(QLabel("進場／平倉倒數", self))
        self.countdown_picker = _ChoicePicker(
            self, [(s, f"{s} 秒") for s in ENTRY_COUNTDOWN_CHOICES] + [(self.CUSTOM, "自訂")],
            self._choose_countdown)
        self.countdown_picker.setObjectName("entryCountdownChoice")
        countdown.addWidget(self.countdown_picker)
        self.countdown_seconds = QSpinBox(self)
        self.countdown_seconds.setObjectName("entryCountdownSeconds")
        self.countdown_seconds.setRange(1, 60)
        self.countdown_seconds.setButtonSymbols(QSpinBox.NoButtons)
        # Same small centred box as 休市前 [20] 分鐘.
        self.countdown_seconds.setAlignment(Qt.AlignCenter)
        self.countdown_seconds.setFixedSize(48, 22)
        self.countdown_seconds.setStyleSheet("QSpinBox { padding: 0 2px; min-height: 0; }")
        self.countdown_seconds.editingFinished.connect(lambda: self._save_countdown())
        countdown.addWidget(self.countdown_seconds)
        self.countdown_unit = QLabel("秒", self)
        countdown.addWidget(self.countdown_unit)
        countdown.addStretch(1)
        layout.addLayout(countdown)
        countdown_note = QLabel("有一邊是「其他裝置」時，按「填入兩邊」後倒數，到 0 自動按進場。", self)
        countdown_note.setObjectName("entryCountdownNote")
        countdown_note.setWordWrap(True)
        layout.addWidget(countdown_note)
        divider = QFrame(self)
        divider.setFrameShape(QFrame.HLine)
        divider.setStyleSheet("color: #4a4458;")
        layout.addWidget(divider)
        # 休市前平倉: presets or a typed number of minutes / clock time.
        timing = QHBoxLayout()
        timing.addWidget(QLabel("休市前平倉", self))
        self.minutes_picker = _ChoicePicker(
            self, [(m, "1 小時" if m == 60 else f"{m} 分鐘") for m in REST_CLOSE_MINUTE_CHOICES]
            + [(self.CUSTOM, "自訂")], self._choose_minutes)
        self.minutes_picker.setObjectName("restCloseMinutes")
        timing.addWidget(self.minutes_picker)
        # 自訂: 「休市前 [20] 分鐘」 - a small centred box (a time such as
        # 05:40 typed in it is turned into minutes too).
        self.custom_before = QLabel("休市前", self)
        timing.addWidget(self.custom_before)
        self.custom_input = QLineEdit(self)
        self.custom_input.setObjectName("restCloseCustomMinutes")
        self.custom_input.setAlignment(Qt.AlignCenter)
        self.custom_input.setToolTip("打分鐘數，或直接打時間（例如 05:40）")
        self.custom_input.setFixedSize(48, 22)
        self.custom_input.setStyleSheet("QLineEdit { padding: 0 2px; min-height: 0; }")
        self.custom_input.editingFinished.connect(lambda: self._save_custom_text())
        timing.addWidget(self.custom_input)
        self.custom_after = QLabel("分鐘", self)
        timing.addWidget(self.custom_after)
        self.run_label = QLabel(self)
        self.run_label.setObjectName("restCloseRunTime")
        self.run_label.setStyleSheet("color:#c9c2d6;")
        timing.addWidget(self.run_label)
        # 自訂: the time is a box too - change minutes or time, the other follows.
        self.time_input = QLineEdit(self)
        self.time_input.setObjectName("restCloseCustomTime")
        self.time_input.setAlignment(Qt.AlignCenter)
        self.time_input.setToolTip("打平倉時間（例如 05:40），分鐘數會跟著改")
        self.time_input.setFixedSize(48, 22)
        self.time_input.setStyleSheet("QLineEdit { padding: 0 2px; min-height: 0; }")
        self.time_input.editingFinished.connect(lambda: self._save_custom_time())
        timing.addWidget(self.time_input)
        self.time_after = QLabel("平倉", self)
        self.time_after.setStyleSheet("color:#c9c2d6;")
        timing.addWidget(self.time_after)
        timing.addStretch(1)
        # 「套用全部項目」 (every 方案 ticked) or 「套用勾選項目」: a changed time
        # is only a draft until applied - no 方案, not even this one, changes before.
        self.draft_minutes = None
        self.apply_button = QPushButton("套用全部項目", self)
        self.apply_button.setObjectName("restCloseApply")
        self.apply_button.clicked.connect(lambda: self._apply_minutes())
        timing.addWidget(self.apply_button)
        # Red dot (same as the 設定 dot) while the draft is not applied.
        self.apply_dot = QLabel(self.apply_button)
        self.apply_dot.setObjectName("restCloseApplyDot")
        self.apply_dot.setFixedSize(6, 6)
        self.apply_dot.setStyleSheet("background:#ff516b; border:0; border-radius:3px;")
        self.apply_dot.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.apply_dot.hide()
        layout.addLayout(timing)
        self.holiday_note = QLabel(self)
        self.holiday_note.setObjectName("restCloseHolidayNote")
        self.holiday_note.setWordWrap(True)
        self.holiday_note.setStyleSheet("color:#ff8a9b; font-size:11px;")
        self.holiday_note.hide()
        layout.addWidget(self.holiday_note)
        self.custom_error = QLabel(self)
        self.custom_error.setObjectName("restCloseCustomError")
        self.custom_error.setStyleSheet("color:#ff8a9b; font-size:11px;")
        self.custom_error.hide()
        layout.addWidget(self.custom_error)
        # Every 方案, each with its own checkbox (on = runs 休市平倉).
        self.schedule_box = QFrame(self)
        self.schedule_box.setObjectName("restCloseSchedule")
        self.schedule_box.setStyleSheet(
            "QFrame#restCloseSchedule { border: 0; border-top: 1px solid #4a4458;"
            " border-bottom: 1px solid #4a4458; }")
        self.schedule_grid = QGridLayout(self.schedule_box)
        self.schedule_grid.setContentsMargins(0, 8, 0, 8)
        self.schedule_grid.setHorizontalSpacing(12)
        self.schedule_grid.setVerticalSpacing(6)
        self.profile_checks: dict[str, QCheckBox] = {}
        layout.addWidget(self.schedule_box)
        # Both sides are always closed now; the old per-side choice stays hidden.
        saved = self._data().get("ui", {}).get("rest_close_all", {})
        self.scope_checkboxes: dict[str, QCheckBox] = {}
        for role, caption in self.ROLES:
            choice = QCheckBox(caption, self)
            choice.setObjectName("bulkCloseAll_" + role)
            choice.setChecked(saved.get(role) is True)
            install_checkmark_only_indicator(choice)
            choice.toggled.connect(lambda checked, r=role: self._save_scope(r, checked))
            self.scope_checkboxes[role] = choice
            choice.hide()
        note = QLabel("休市時會平掉場內、場外兩邊的全部持倉。時間到會先倒數 10 秒，可以取消。", self)
        note.setObjectName("restCloseScopeNote")
        note.setWordWrap(True)
        layout.addWidget(note)
        close = QPushButton("儲存", self)
        close.setObjectName("restSettingsSave")
        close.clicked.connect(lambda: self._save_and_close())
        layout.addWidget(close, 0, Qt.AlignRight)
        self._load_choices()
        self._refresh_next()
        # Enter in a number box here only finishes that box. (A dialog gives
        # Enter to its first button: it pressed 「套用…」 for every ticked
        # 方案, 2026-12-25.)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
            button.setDefault(False)
        self.setStyleSheet(DIALOG_THEME)
        self.install_chrome(show_minimize=False, show_maximize=False)
        self.resize(470, 0)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # Styled fonts are only known once shown: grow so the 方案 list is never cut.
        self.fit_screen(max(self.height(), self.sizeHint().height()), scroll_rows=True)

    def _data(self) -> dict:
        return getattr(getattr(self.app, "store", None), "data", None) or {}

    # ---- 今天初始餘額 (目前方案) -------------------------------------------
    def _add_day_start_editor(self, layout) -> None:
        """Type today's 初始餘額 of the open 方案 (e.g. an exam account was
        reset): Enter saves it. Only the record changes; the flag then uses
        it for 每日盈虧 = 目前餘額 − 初始餘額. Nothing is written to the sheet."""
        self.day_start_input = None
        app = self.app
        if not callable(getattr(app, "_day_start_record", None)) or getattr(app, "profiles", None) is None:
            return
        row = QHBoxLayout()
        row.addWidget(QLabel("今天初始餘額", self))
        self.day_start_input = QLineEdit(self)
        self.day_start_input.setObjectName("dayStartBalanceInput")
        self.day_start_input.setAlignment(Qt.AlignCenter)
        self.day_start_input.setFixedWidth(90)
        self.day_start_input.setStyleSheet(
            "QLineEdit { padding: 0 6px; min-height: 28px; max-height: 28px; }")
        self.day_start_input.setPlaceholderText("還沒記錄")
        # Enter or 「儲存」 saves. Leaving the field does not: Esc and the X
        # saved what had been typed (2026-12-25).
        self.day_start_input.returnPressed.connect(lambda: self._save_day_start())
        row.addWidget(self.day_start_input)
        self.day_start_when = QLabel(self)
        self.day_start_when.setObjectName("dayStartBalanceWhen")
        self.day_start_when.setStyleSheet("color:#c9c2d6;")
        row.addWidget(self.day_start_when)
        row.addStretch(1)
        layout.addLayout(row)
        self.day_start_note = QLabel(
            f"只改目前方案「{app.profiles.active_name}」今天的初始餘額，按 Enter 或「儲存」才會存。\n"
            "按旗子時：每日盈虧＝目前餘額 − 初始餘額；換交易日會重新記錄。", self)
        self.day_start_note.setObjectName("dayStartBalanceNote")
        self.day_start_note.setWordWrap(True)
        layout.addWidget(self.day_start_note)
        self.day_start_error = QLabel(self)
        self.day_start_error.setObjectName("dayStartBalanceError")
        self.day_start_error.setStyleSheet("color:#ff8a9b; font-size:11px;")
        self.day_start_error.hide()
        layout.addWidget(self.day_start_error)
        divider = QFrame(self)
        divider.setFrameShape(QFrame.HLine)
        divider.setStyleSheet("color: #4a4458;")
        layout.addWidget(divider)
        self._show_day_start()

    def _day_start_shown(self):
        """Today's 初始餘額 of the account bound now (None = none yet)."""
        other = getattr(self.app, "_day_start_of_other", None)
        return None if callable(other) and other() else self.app._day_start_record()

    def _show_day_start(self) -> None:
        record = self._day_start_shown()
        if record is None:
            self.day_start_input.setText("")
            self.day_start_when.setText("這個帳號今天還沒有記錄" if self.app._day_start_record() is not None
                                        else "今天還沒有記錄")
            return
        value, at = record
        self.day_start_input.setText(f"{value:,.2f}")
        self.day_start_when.setText(f"{at} 記錄" if at else "")

    def keyPressEvent(self, event) -> None:
        # Enter on the button that has the focus presses it: taking Enter
        # away from 「the first button」 (see __init__) took this away too.
        focused = self.focusWidget()
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and isinstance(focused, QPushButton) and focused.isEnabled():
            focused.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def _save_day_start(self) -> bool:
        text = without_commas(halfwidth_number_text(self.day_start_input.text())).strip()
        record = self._day_start_shown()
        if not text:
            self._show_day_start()        # emptied: keep the current record
            self.day_start_error.hide()
            return False
        try:
            typed = Decimal(text)
        except (InvalidOperation, ValueError):
            typed = None
        if typed is not None and typed.is_finite() and typed >= _TYPED_NUMBER_LIMIT:
            # 99,999,999,999,999 was saved as today's 初始餘額 (2026-12-25).
            self.day_start_error.setText("數字太大，請確認有沒有打錯。")
            self.day_start_error.show()
            return False
        try:
            value = Decimal(text).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            value = None
        if value is None or not value.is_finite() or value <= 0:
            self.day_start_error.setText("請輸入大於 0 的數字。")
            self.day_start_error.show()
            return False
        if value >= _TYPED_NUMBER_LIMIT:
            self.day_start_error.setText("數字太大，請確認有沒有打錯。")
            self.day_start_error.show()
            return False
        self.day_start_error.hide()
        if record is not None and record[0].quantize(Decimal("0.01")) == value:
            self._show_day_start()
            return False
        try:
            self.app._record_day_start(self.app.profiles.active_name, value)
        except Exception as exc:
            self.day_start_error.setText(f"初始餘額未儲存：{exc}")
            self.day_start_error.show()
            return False
        self._show_day_start()
        flash_toast(self, f"今天初始餘額已改成 {value:,.2f}", 2500)
        self.app._publish_balance_note("phone", f"今天初始餘額已改成 {value:,.2f}", duration=2500)
        return True

    # ---- 隨機 TP/SL 點數 (目前方案) ------------------------------------------
    def _add_random_editor(self, layout) -> None:
        """止盈 ＋/－%, 止損 只縮小 －%, with the points and money they give.
        A new 方案 shows the suggested numbers faintly with red dots until
        it is confirmed with 「儲存」."""
        self.random_inputs: dict[str, QLineEdit] = {}
        app = self.app
        if not callable(getattr(app, "_random_tpsl_config", None)) or getattr(app, "profiles", None) is None:
            return
        cfg = app._random_tpsl_config()
        self.random_confirmed = random_targets.ranges(cfg) is not None
        title = QLabel("隨機 TP/SL 點數（主畫面勾選才生效）", self)
        title.setStyleSheet("font-weight:600;")
        layout.addWidget(title)
        self.random_warning = QLabel(
            f"新方案「{app.profiles.active_name}」還沒確認隨機範圍；確認前按填入會先擋住。", self)
        self.random_warning.setObjectName("randomTpSlWarning")
        self.random_warning.setWordWrap(True)
        self.random_warning.setStyleSheet("color:#ff8a9b;")
        self.random_warning.setVisible(not self.random_confirmed)
        layout.addWidget(self.random_warning)
        self.random_examples: dict[str, QLabel] = {}
        self.random_dots: list[QLabel] = []
        for name, fields in (("止盈", (("＋", "tp_up"), ("－", "tp_down"))),
                             ("止損", ((None, None), ("－", "sl_down")))):
            row = QHBoxLayout()
            row.setSpacing(6)
            caption = QLabel(name, self)
            caption.setFixedWidth(34)
            row.addWidget(caption)
            for sign, key in fields:
                if key is None:
                    only = QLabel("只縮小", self)
                    only.setStyleSheet("color:#99929f;")
                    only.setFixedWidth(84)
                    row.addWidget(only)
                    row.addSpacing(6)
                    continue
                row.addWidget(QLabel(sign, self))
                edit = QLineEdit(self)
                edit.setObjectName("randomTpSl_" + key)
                edit.setAlignment(Qt.AlignCenter)
                edit.setFixedWidth(48)
                edit.setStyleSheet("QLineEdit { padding: 0 6px; min-height: 28px; max-height: 28px; }")
                edit.setPlaceholderText(random_targets.SUGGESTED[key])
                if self.random_confirmed:
                    edit.setText(str(cfg.get(key, "")))
                else:
                    dot = QLabel(edit)
                    dot.setFixedSize(6, 6)
                    dot.setStyleSheet("background:#ff516b; border:0; border-radius:3px;")
                    dot.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                    dot.move(48 - 7, 1)
                    self.random_dots.append(dot)
                edit.textChanged.connect(lambda _text: self._show_random_examples())
                self.random_inputs[key] = edit
                row.addWidget(edit)
                row.addWidget(QLabel("%", self))
                row.addSpacing(6)
            row.addStretch(1)
            layout.addLayout(row)
            example = QLabel(self)
            example.setObjectName("randomTpSlExample_" + ("tp" if name == "止盈" else "sl"))
            example.setContentsMargins(40, 0, 0, 4)
            self.random_examples["tp" if name == "止盈" else "sl"] = example
            layout.addWidget(example)
        self.random_note = QLabel(
            "平倉後抽一次（自動調 SL 改完預期止損之後），到下一次進場都用同一組；"
            "進場前試算表的止盈／止損點數被改了，就整組重抽。場外照原本的差距跟著換算。試算表不改。", self)
        self.random_note.setWordWrap(True)
        self.random_note.setStyleSheet("color:#c9c2d6;")
        layout.addWidget(self.random_note)
        self.random_error = QLabel(self)
        self.random_error.setObjectName("randomTpSlError")
        self.random_error.setStyleSheet("color:#ff8a9b; font-size:11px;")
        self.random_error.hide()
        layout.addWidget(self.random_error)
        divider = QFrame(self)
        divider.setFrameShape(QFrame.HLine)
        divider.setStyleSheet("color: #4a4458;")
        layout.addWidget(divider)
        self._show_random_examples()

    def _random_values(self) -> dict[str, Decimal] | None:
        values = {}
        for key, edit in self.random_inputs.items():
            value = random_targets.percent(edit.text().strip() or edit.placeholderText())
            if value is None:
                return None
            values[key] = value
        return values

    def _show_random_examples(self) -> None:
        raw = getattr(self.app, "sheet_instruction", None)
        values = self._random_values()
        color = "color:#c9c2d6;" if self.random_confirmed else "color:#6f6a78;"
        for key, label in self.random_examples.items():
            label.setStyleSheet(color)
            if raw is None or values is None:
                label.setText("讀取試算表後會顯示點數和金額。" if values is not None else "請輸入 0～50 的數字。")
                continue
            label.setText(random_targets.example(raw, values, key))

    def _save_random(self) -> bool:
        if not self.random_inputs:
            return True
        app = self.app
        typed = any(edit.text().strip() for edit in self.random_inputs.values())
        if not self.random_confirmed and not typed and not app._random_tpsl_on():
            return True       # not used and nothing typed: leave it unconfirmed
        values = self._random_values()
        if values is None:
            self.random_error.setText("隨機範圍請輸入 0～50 的數字。")
            self.random_error.show()
            return False
        self.random_error.hide()
        cfg = app._random_tpsl_config(create=True)
        texts = {key: format(value.normalize(), "f") for key, value in values.items()}
        changed = any(str(cfg.get(key, "")) != text for key, text in texts.items())
        if changed or cfg.get("confirmed") is not True:
            cfg.update(texts, confirmed=True)
            cfg.pop("draw", None)            # a new range: a new draw
            app.save_config()
            app.log(f"隨機 TP/SL 範圍：止盈 +{texts['tp_up']}% / −{texts['tp_down']}%，"
                    f"止損 −{texts['sl_down']}%（方案「{app.profiles.active_name}」）。")
        return True

    def _save_and_close(self) -> None:
        """「儲存」: today's 初始餘額 and the 隨機 range, then close (the other
        items are saved as they are chosen)."""
        if self.day_start_input is not None:
            record = self._day_start_shown()
            shown = "" if record is None else f"{record[0]:,.2f}"
            if self.day_start_input.text().strip() not in ("", shown):
                self._save_day_start()
                if not self.day_start_error.isHidden():
                    return
        if not self._save_random():
            return
        self.accept()

    def _save(self) -> bool:
        save = getattr(self.app, "save_config", None)
        if not callable(save):
            return True
        try:
            save()
            return True
        except OSError:
            return False

    # ---- 進場／平倉倒數 ------------------------------------------------------
    def _load_choices(self) -> None:
        try:
            seconds = int(self._data().get("ui", {}).get("entry_countdown_seconds", 15))
        except (TypeError, ValueError, AttributeError):
            seconds = 15
        seconds = max(1, min(60, seconds))
        self.countdown_seconds.setValue(seconds)
        preset = seconds if seconds in ENTRY_COUNTDOWN_CHOICES else self.CUSTOM
        self.countdown_picker.show_choice(preset)
        self.countdown_seconds.setVisible(preset is self.CUSTOM)
        self.countdown_unit.setVisible(preset is self.CUSTOM)
        minutes = rest_close_minutes(self._data())
        preset = minutes if minutes in REST_CLOSE_MINUTE_CHOICES else self.CUSTOM
        self.minutes_picker.show_choice(preset)
        self.custom_input.setText("" if preset is not self.CUSTOM else str(minutes))
        self._show_custom(preset is self.CUSTOM)

    def _choose_countdown(self, value) -> None:
        self.countdown_picker.show_choice(value)
        self.countdown_seconds.setVisible(value is self.CUSTOM)
        self.countdown_unit.setVisible(value is self.CUSTOM)
        if value is not self.CUSTOM:
            self.countdown_seconds.setValue(value)
        self._save_countdown()

    def _show_custom(self, show: bool) -> None:
        for widget in (self.custom_before, self.custom_input, self.custom_after,
                       self.time_input, self.time_after):
            widget.setVisible(show)

    def _save_countdown(self) -> bool:
        ui = self._data().setdefault("ui", {})
        old = ui.get("entry_countdown_seconds", 15)
        ui["entry_countdown_seconds"] = int(self.countdown_seconds.value())
        if not self._save():
            ui["entry_countdown_seconds"] = old
            self.countdown_seconds.setValue(old)
            self.custom_error.setText("倒數時間未儲存，請重試。")
            self.custom_error.show()
            return False
        return True

    # ---- 休市前平倉 ----------------------------------------------------------
    def _choose_minutes(self, value) -> None:
        self.minutes_picker.show_choice(value)
        self._show_custom(value is self.CUSTOM)
        self.custom_error.hide()
        if value is self.CUSTOM:
            self.custom_input.setText(str(self._shown_minutes()))
            self.custom_input.setFocus()
            self._refresh_next()
            return
        self._set_draft(value)

    def _save_custom_text(self) -> None:
        if self.custom_input.isHidden():
            return
        now = datetime.now(timezone.utc)
        starts = rest_starts_for(self._data(), now)
        minutes = rest_close_minutes_from_text(self.custom_input.text(), now, starts)
        if minutes is None:
            low, high = REST_CLOSE_CUSTOM_RANGE
            self.custom_error.setText(rest_close_too_late(self.custom_input.text(), now, starts)
                                      or f"請填 {low}–{high} 分鐘，或休市前 4 小時內的時間（例如 05:40）；尚未套用。")
            self.custom_error.show()
            return
        self.custom_error.hide()
        self._set_draft(minutes)

    def _save_custom_time(self) -> None:
        if self.time_input.isHidden():
            return
        text = self.time_input.text().strip()
        now = datetime.now(timezone.utc)
        starts = rest_starts_for(self._data(), now)
        minutes = rest_close_minutes_from_text(text, now, starts) \
            if (":" in text or "：" in text) else None
        if minutes is None:
            self.custom_error.setText(rest_close_too_late(text, now, starts)
                                      or "請填休市前 4 小時內的時間（例如 05:40）；尚未套用。")
            self.custom_error.show()
            return
        self.custom_error.hide()
        self._set_draft(minutes)

    # ---- draft time → 套用 ------------------------------------------------
    @property
    def apply_pending(self) -> bool:
        return self.draft_minutes is not None

    def _shown_minutes(self) -> int:
        return self.draft_minutes if self.draft_minutes is not None else rest_close_minutes(self._data())

    def _shown_data(self) -> dict:
        """This 方案's settings with the draft time (for 「下次 … 平倉」 only)."""
        data = self._data()
        if self.draft_minutes is None:
            return data
        return dict(data, ui=dict(data.get("ui", {}), rest_close_minutes=self.draft_minutes))

    def _set_draft(self, minutes) -> None:
        saved = rest_close_minutes(self._data())
        self.draft_minutes = None if minutes is None or int(minutes) == saved else int(minutes)
        self._refresh_next()

    def _apply_label(self) -> str:
        checks = list(self.profile_checks.values())
        return "套用全部項目" if checks and all(c.isChecked() for c in checks) else "套用勾選項目"

    def _update_apply_button(self) -> None:
        self.apply_button.setText(self._apply_label())
        self.apply_button.setEnabled(any(c.isChecked() for c in self.profile_checks.values()))
        self.apply_dot.move(max(0, self.apply_button.width() - 6), 0)
        self.apply_dot.setVisible(self.apply_pending)
        self.apply_dot.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible() and QApplication.mouseButtons() == Qt.NoButton:
            QTimer.singleShot(0, self, self.stay_on_screen)     # 「自訂」 made it wider
        if getattr(self, "apply_dot", None) is not None:
            self.apply_dot.move(max(0, self.apply_button.width() - 6), 0)

    def done(self, result) -> None:
        """關閉 with a time not applied yet: ask once first."""
        if getattr(self, "draft_minutes", None) is not None and not self._ask_unapplied():
            return
        super().done(result)

    def _ask_unapplied(self) -> bool:
        """False = stay in 設定 (✕ on the question)."""
        box = QMessageBox(self)
        box.setWindowTitle("還沒套用")
        box.setIcon(QMessageBox.Question)
        box.setText(f"休市前平倉改成 {self.draft_minutes} 分鐘，還沒套用。\n要套用嗎？")
        apply = box.addButton(self._apply_label(), QMessageBox.ActionRole)
        apply.setEnabled(self.apply_button.isEnabled())
        skip = box.addButton("不套用", QMessageBox.ActionRole)
        box.setDefaultButton(apply if apply.isEnabled() else skip)
        box.exec()
        clicked = box.clickedButton()
        if clicked is skip:
            self._discarded = True
            self.draft_minutes = None
            return True
        if clicked is apply:
            self._apply_minutes(confirm=False)
            return not self.apply_pending
        return False

    def _apply_minutes(self, confirm: bool = True) -> None:
        """套用全部項目／套用勾選項目: every ticked 方案 (this one too) gets
        the shown 休市前 N 分鐘; unticked ones keep theirs."""
        profiles = getattr(self.app, "profiles", None)
        if profiles is None:
            return
        minutes = self._shown_minutes()
        active = getattr(profiles, "active_name", None)
        names = [name for name, check in self.profile_checks.items() if check.isChecked()]
        others = [name for name in names if name != active
                  and isinstance(profiles.data["profiles"].get(name), dict)]
        if not names:
            QMessageBox.information(self, "套用", "沒有勾選的方案。")
            return
        if confirm:
            box = QMessageBox(self)
            box.setWindowTitle("套用時間")
            box.setIcon(QMessageBox.Question)
            box.setText(f"把「休市前 {minutes} 分鐘」套用到：{'、'.join(names)}？")
            cancel = box.addButton("取消", QMessageBox.RejectRole)
            apply = box.addButton("套用", QMessageBox.AcceptRole)
            box.setDefaultButton(cancel)
            box.exec()
            if box.clickedButton() is not apply:
                return
        guard = getattr(self, '_phone_guard', None)
        if callable(guard) and not guard():
            QMessageBox.warning(self, "設定已改變", "方案或休市設定已改變，本次未套用。")
            return
        if active in names:
            ui = self._data().setdefault("ui", {})
            old_active = ui.get("rest_close_minutes")
            ui["rest_close_minutes"] = int(minutes)
            if not self._save():
                ui["rest_close_minutes"] = old_active
                QMessageBox.warning(self, "儲存失敗", "時間沒有套用，請重試。")
                self._refresh_next()
                return
        old = {}
        for name in others:
            ui = profiles.data["profiles"][name].setdefault("ui", {})
            old[name] = ui.get("rest_close_minutes")
            ui["rest_close_minutes"] = int(minutes)
        try:
            if others:
                profiles.save()
        except OSError:
            for name, value in old.items():
                profiles.data["profiles"][name]["ui"]["rest_close_minutes"] = value
            QMessageBox.warning(self, "儲存失敗", "時間沒有套用到其他方案，請重試。")
        else:
            self.draft_minutes = None
        self._refresh_next()

    def _refresh_next(self) -> None:
        taipei = timezone(timedelta(hours=8))
        now = datetime.now(timezone.utc)
        data = self._shown_data()
        when = next_rest_close_time(data, now)
        minutes = rest_close_minutes(data)
        text = f"下次 {when.astimezone(taipei):%m/%d %H:%M} 平倉" if when else "下次執行時間：無"
        custom = not self.custom_input.isHidden()
        if custom and when:
            # 「· 下次 12/01 [05:40] 平倉」: the time is its own box.
            text = f"下次 {when.astimezone(taipei):%m/%d}"
            if not self.time_input.hasFocus():
                self.time_input.setText(f"{when.astimezone(taipei):%H:%M}")
        for widget in (self.time_input, self.time_after):
            widget.setVisible(custom and when is not None)
        if custom:
            text = "· " + text
            if not self.custom_input.hasFocus():
                self.custom_input.setText(str(minutes))
        self.run_label.setText(text)
        notice = rest_close_notice(data, now)
        self.holiday_note.setText(notice)
        self.holiday_note.setVisible(bool(notice))
        self._refresh_profiles(now)

    def _profile_rows(self, now):
        """[(time, name, minutes, on, active, note)] of every 方案, soonest first."""
        profiles = getattr(self.app, "profiles", None)
        active = getattr(profiles, "active_name", "")
        names = profiles.names() if profiles is not None else []
        rows = []
        for name in names:
            try:
                config = self._data() if name == active else profiles.load_profile(name)
            except Exception:
                continue
            when = next_rest_close_time(config, now)
            rows.append((when, name, rest_close_minutes(config),
                         config.get("ui", {}).get("rest_close_enabled") is True, name == active,
                         rest_close_suffix(config, now, when)))
        far = datetime.max.replace(tzinfo=timezone.utc)
        return sorted(rows, key=lambda row: (row[0] or far, row[1]))

    def _refresh_profiles(self, now=None) -> None:
        grid = self.schedule_grid
        while grid.count():
            item = grid.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.profile_checks = {}
        now = now or datetime.now(timezone.utc)
        rows = self._profile_rows(now)
        grid.addWidget(QLabel("要執行休市平倉的方案（勾選就開啟，依執行順序）：", self.schedule_box), 0, 0, 1, 2)
        taipei = timezone(timedelta(hours=8))
        for index, (when, name, minutes, on, active, suffix) in enumerate(rows, 1):
            check = QCheckBox((f"{index}.  {name}" + ("（目前方案）" if active else "")).replace("&", "&&"),
                              self.schedule_box)
            check.setObjectName("restCloseProfile")
            check.setChecked(on)
            install_checkmark_only_indicator(check)
            check.toggled.connect(lambda checked, n=name: self._set_profile_enabled(n, checked))
            self.profile_checks[name] = check
            grid.addWidget(check, index, 0)
            moment = f"{when.astimezone(taipei):%m/%d %H:%M}" if when else "—"
            label = QLabel(f"{moment}（休市前 {minutes} 分鐘）" + (f"（{suffix}）" if suffix else ""),
                           self.schedule_box)
            label.setStyleSheet("color:#c9c2d6;" if on else "color:#6f6980;")
            grid.addWidget(label, index, 1)
        foot = QLabel("不管目前開哪個方案，有勾的都會執行。", self.schedule_box)
        foot.setProperty("muted", True)
        grid.addWidget(foot, len(rows) + 1, 0, 1, 2)
        grid.setColumnStretch(1, 1)
        self._update_apply_button()

    def _set_profile_enabled(self, name: str, checked: bool) -> None:
        profiles = getattr(self.app, "profiles", None)
        if name == getattr(profiles, "active_name", None):
            # The main-window checkbox asks, saves and keeps both in step.
            box = getattr(self.app, "rest_close_checkbox", None)
            if box is not None:
                box.setChecked(checked)
        elif profiles is not None:
            confirm = getattr(self.app, "_confirm_rest_close_enable", None)
            if not checked or not callable(confirm) or confirm():
                stored = profiles.data["profiles"].get(name)
                if isinstance(stored, dict):
                    ui = stored.setdefault("ui", {})
                    old = ui.get("rest_close_enabled")
                    ui["rest_close_enabled"] = bool(checked)
                    try:
                        profiles.save()
                    except OSError:
                        ui["rest_close_enabled"] = old
                        QMessageBox.warning(self, "儲存失敗", f"方案「{name}」的休市平倉設定未儲存，請重試。")
        QTimer.singleShot(0, self, self._refresh_next)

    def _confirm_all_positions(self, caption: str) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle("確認平倉範圍")
        box.setText(f"之後執行休市平倉時，會關閉{caption}帳戶的所有持倉，包括其他交易。")
        keep = box.addButton("不要勾選", QMessageBox.RejectRole)
        change = box.addButton(f"改為{caption}全部平倉", QMessageBox.AcceptRole)
        box.setDefaultButton(keep)
        box.exec()
        return box.clickedButton() is change  # ✕/Esc means no

    def _restore_choice(self, role: str, value: bool) -> None:
        choice = self.scope_checkboxes[role]
        choice.blockSignals(True)
        choice.setChecked(value)
        choice.blockSignals(False)

    def _save_scope(self, role: str, checked: bool) -> None:
        data = getattr(getattr(self.app, "store", None), "data", None)
        if data is None:
            return
        old = dict(data.get("ui", {}).get("rest_close_all", {}))
        caption = "場內" if role == "internal" else "場外"
        if checked and not self._confirm_all_positions(caption):
            self._restore_choice(role, old.get(role) is True)
            return
        data.setdefault("ui", {})["rest_close_all"] = dict(old, **{role: checked})
        try:
            self.app.save_config()
        except OSError:
            data["ui"]["rest_close_all"] = old
            self._restore_choice(role, old.get(role) is True)
            QMessageBox.warning(self, "儲存失敗", "平倉範圍未儲存，請重試。")


ACCOUNT_NOTE = ("此模式可以讀取並更新試算表。請把每個方案使用的試算表，"
                "分享給上方顯示的服務帳戶電子郵件，權限設為「編輯者」。")


class SettingsDialog(ThemedDialog):
    def __init__(self, app: TradingHelperApp):
        super().__init__(app)
        self.app = app
        self.draft = copy.deepcopy(app.store.data)
        self.read_after_save = False
        self.setWindowTitle("試算表設定")
        self.resize(760, 700)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        tabs.setObjectName("settingsTabs")
        layout.addWidget(tabs)
        self.sheet_fields: dict[str, QLineEdit] = {}
        self.column_fields: dict[str, QLineEdit] = {}
        self.title_fields: dict[tuple[str, str], QLineEdit] = {}
        self.open_panel_checks: dict[str, QCheckBox] = {}
        self.ctrader_mode_combo = ChevronCombo()    # no change by a wheel that scrolls the page past it
        self.credential_email = QLineEdit()
        self.credential_email.setObjectName("serviceAccountEmail")
        self.credential_email.setReadOnly(True)
        self.gid_preview = QLabel()
        self.gid_preview.setObjectName("spreadsheetGidPreview")
        tabs.addTab(self._sheet_tab(), "Google 試算表")
        tabs.addTab(self._defaults_tab(), "預設設定")
        self.settings_tabs = tabs
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("儲存")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.setStyleSheet(DIALOG_THEME)
        self.install_chrome()
        self.sheet_fields["spreadsheet_url"].textChanged.connect(
            self._update_gid_preview
        )
        self.sheet_fields["service_account_file"].textChanged.connect(
            self._update_credential_email
        )
        self.sheet_fields["spreadsheet_url"].textChanged.connect(
            self._refresh_sheet_tab_badge
        )
        self._update_gid_preview()
        self._update_credential_email()
        self._setup_sheet_tab_badge()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.fit_screen(self.height())      # 「儲存」 stays on a low screen

    def _sheet_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setSpacing(14)

        sheet_group = QGroupBox("目前方案的 Google 試算表")
        sheet_form = QFormLayout(sheet_group)
        url = ClearButtonLineEdit(
            str(self.draft["sheet"].get("spreadsheet_url", ""))
        )
        url.setObjectName("spreadsheetUrl")
        url.setPlaceholderText("貼上 Google 試算表網址")
        self.sheet_fields["spreadsheet_url"] = url
        sheet_form.addRow("試算表網址", url)
        sheet_form.addRow("工作表", self.gid_preview)
        layout.addWidget(sheet_group)

        account_group = QGroupBox("Google 服務帳戶（讀取與更新資料）")
        account_layout = QVBoxLayout(account_group)
        account_path_row = QHBoxLayout()
        credential = QLineEdit(
            str(self.draft["sheet"].get("service_account_file", ""))
        )
        credential.setObjectName("serviceAccountJsonPath")
        credential.setPlaceholderText("把 JSON 金鑰檔拖到這裡，或按「選擇檔案」")
        # The window takes the file, wherever it is let go: a text box in the
        # way wrote 「file:///…」 into itself, a read-only one refused it.
        for box in (credential, url, self.credential_email):
            box.setAcceptDrops(False)
        self.setAcceptDrops(True)
        self.sheet_fields["service_account_file"] = credential
        account_path_row.addWidget(credential, 1)
        browse = QPushButton("選擇檔案")
        browse.setObjectName("browseServiceAccountJson")
        browse.clicked.connect(lambda: self._browse_service_account_file())
        account_path_row.addWidget(browse)
        account_layout.addLayout(account_path_row)
        email_form = QFormLayout()
        email_form.addRow("要分享給試算表的帳戶", self.credential_email)
        account_layout.addLayout(email_form)
        self._guide_left = False
        account_note = self.account_note = QLabel(ACCOUNT_NOTE)
        account_note.setWordWrap(True)
        account_note.setObjectName("serviceAccountHelpText")
        account_layout.addWidget(account_note)
        help_row = QHBoxLayout()
        help_row.addStretch(1)
        help_button = QPushButton("一步一步教我設定")
        help_button.setObjectName("serviceAccountHelpButton")
        help_button.clicked.connect(self._show_service_account_help)
        help_row.addWidget(help_button)
        account_layout.addLayout(help_row)
        layout.addWidget(account_group)
        layout.addStretch(1)
        return tab

    def _defaults_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setObjectName("settingsDefaultsScroll")
        scroll.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName("settingsDefaultsBody")    # else it is drawn in Windows' own colour (white on a light system)
        layout = QVBoxLayout(content)
        layout.setSpacing(13)

        columns_group = QGroupBox("欄位對應")
        columns_group.setObjectName("sheetColumnsDefaults")
        form = QFormLayout(columns_group)
        for key, value in self.draft["sheet"]["columns"].items():
            if key == "expected_sl_percent" or not str(value).strip():
                continue
            entry = QLineEdit(str(value))
            self.column_fields[key] = entry
            form.addRow(FIELD_LABELS.get(key, key), entry)
        layout_name = str(self.draft["sheet"].get("data_layout", "cells"))
        note_text = (
            "目前方案使用固定儲存格位置；這些通常不需要修改。"
            if layout_name == "cells" else
            "目前方案保留舊式資料列讀取設定；欄位對應通常不需要修改。"
        )
        note = QLabel(note_text)
        note.setObjectName("defaultsHelpText")
        note.setWordWrap(True)
        form.addRow(note)
        layout.addWidget(columns_group)
        # Filled in once by the template and never changed: hidden, values kept.
        columns_group.hide()

        windows_group = QGroupBox("視窗標題與下單面板")
        windows_group.setObjectName("windowDefaults")
        windows_form = QFormLayout(windows_group)
        self._add_window_defaults(windows_form)
        layout.addWidget(windows_group)

        ctrader_group = QGroupBox("cTrader SL/TP")
        ctrader_group.setObjectName("ctraderSlTpDefaults")
        ctrader_layout = QVBoxLayout(ctrader_group)
        ctrader_form = QFormLayout()
        self._add_ctrader_defaults(ctrader_form)
        ctrader_layout.addLayout(ctrader_form)
        layout.addWidget(ctrader_group)
        layout.addStretch(1)
        scroll.setWidget(content)
        return scroll

    def _add_window_defaults(self, form: QFormLayout) -> None:
        # (TradingView is switched off: its rows are not shown; what is saved
        # for it stays as it is.)
        for platform in ("cTrader", "MT5") + (("TradingView",) if TRADINGVIEW_ENABLED else ()):
            title = QLabel(platform)
            title.setStyleSheet("font-weight: 700; margin-top: 8px;")
            form.addRow(title)
            for role in ("internal", "external"):
                entry = QLineEdit(
                    self.draft["platforms"][platform]["window_title"][role]
                )
                self.title_fields[(platform, role)] = entry
                role_text = "場內" if role == "internal" else "場外"
                form.addRow(f"{role_text}視窗標題規則", entry)
            checkbox = QCheckBox("填入資料前先點擊已校準的新增訂單按鈕")
            install_checkmark_only_indicator(checkbox)
            checkbox.setChecked(
                bool(self.draft["platforms"][platform]["open_panel_before_fill"])
            )
            self.open_panel_checks[platform] = checkbox
            form.addRow("下單面板", checkbox)
        note = QLabel("一般只需設定一次；不同帳戶視窗請使用不同標題規則。")
        note.setObjectName("defaultsHelpText")
        form.addRow(note)

    def _add_ctrader_defaults(self, form: QFormLayout) -> None:
        self.ctrader_mode_combo.addItem(
            "cTrader 原本輸入方式（每個新方案預設）", "native"
        )
        self.ctrader_mode_combo.addItem(
            "券商版 cTrader 方式：依 point_size 換算點數", "gooey"
        )
        selected = ctrader_mode_for_profile(
            self.draft, self.app.profiles.active_name
        )
        index = self.ctrader_mode_combo.findData(selected)
        self.ctrader_mode_combo.setCurrentIndex(max(0,index))
        form.addRow("止盈／止損點數輸入", self.ctrader_mode_combo)
        help_label = QLabel(
            "只有此方案及目前試算表網址會使用此設定。\n"
            "更改方案名稱，或換成另一份試算表（另一個分頁）後，視為新方案並恢復原本方式。\n"
            "原本方式若連續兩次輸入小數只留下整數，程式會停止並詢問"
            "是否切換；不會自行更換，也不會自動下單。\n"
            "綁定的是券商版 cTrader（例如 GooeyTrade cTrader）時，"
            "那一邊會自動用券商版 cTrader 方式。"
        )
        help_label.setWordWrap(True)
        form.addRow(help_label)

    def _profiles_with_this_sheet(self, url: str) -> list[str]:
        """Other 方案 (not 「測試」, which is made to share one) whose link is
        the same book and the same tab as this one."""
        here, store = sheet_place(url), self.app.profiles
        if here is None or is_test_profile(store.active_name):
            return []
        same = []
        for name in store.names():
            if name == store.active_name or is_test_profile(name):
                continue
            try:
                other = store.load_profile(name).get("sheet", {}).get("spreadsheet_url", "")
            except Exception:
                continue
            if sheet_place(other) == here:
                same.append(name)
        return same

    def _update_gid_preview(self) -> None:
        url = self.sheet_fields.get("spreadsheet_url")
        pasted = url.text() if url else ""
        saved = str(self.app.store.data["sheet"].get("spreadsheet_url", ""))
        # The one already saved stays as it is: what was learned for this
        # sheet is kept under its link.
        if pasted != plain_sheet_link(pasted) and pasted.strip() != saved.strip():
            url.setText(plain_sheet_link(pasted))       # comes back here
            return
        gid = spreadsheet_gid_from_url(pasted)
        self.gid_preview.setText(
            # 「檔案 > 共用 > 發布到網路」 gives a link LAB cannot read; it was
            # shown as a link with its tab (2026-12-26).
            "這是「發布到網路」的網址，LAB 讀不到。請開啟試算表本身，從瀏覽器網址列複製網址（結尾有 gid=數字）"
            if "/spreadsheets/d/e/" in pasted or "/pubhtml" in pasted
            else f"網址指定工作表（GID {gid}）" if gid
            # It said 「使用第一個工作表」; no tab is picked for the user.
            else "這不是 Google 試算表的網址。請開啟試算表，從瀏覽器網址列複製（docs.google.com/spreadsheets/ 開頭）"
            if pasted and "/spreadsheets/" not in pasted
            else "網址沒有指定分頁。請點到要用的分頁，從瀏覽器網址列複製網址（結尾有 gid=數字）"
        )

    def _create_service_account_file_dialog(
        self, owner: QWidget | None = None,
    ) -> tuple[ThemedDialog, QFileDialog]:
        dialog = ThemedDialog(owner or self)
        dialog.setWindowFlag(Qt.WindowStaysOnTopHint, True)     # as the window it is opened from
        dialog.setWindowTitle("選擇服務帳戶 JSON")
        dialog.resize(820, 560)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(8, 6, 8, 8)
        layout.setSpacing(4)
        picker = QFileDialog()
        picker.setOption(QFileDialog.DontUseNativeDialog, True)
        picker.setFileMode(QFileDialog.ExistingFile)
        picker.setNameFilters(["JSON 檔案 (*.json)", "所有檔案 (*.*)"])
        # Where the key is: beside the one in use, else in 「下載」 (it opened
        # in LAB's own folder, 使用者 2026-12-28).
        from PySide6.QtCore import QStandardPaths, QUrl
        from PySide6.QtWidgets import QListView, QSplitter, QTreeView
        used = self.sheet_fields["service_account_file"].text().strip()
        picker.setDirectory(str(Path(used).parent) if used and Path(used).is_file()
                            else QStandardPaths.writableLocation(QStandardPaths.DownloadLocation))
        picker.setParent(dialog, Qt.Widget)
        picker.accepted.connect(dialog.accept)
        picker.rejected.connect(dialog.reject)
        for part, word in ((QFileDialog.LookIn, "位置："), (QFileDialog.FileName, "檔名："),
                           (QFileDialog.FileType, "檔案類型："), (QFileDialog.Accept, "開啟"),
                           (QFileDialog.Reject, "取消")):
            picker.setLabelText(part, word)
        places = [QStandardPaths.writableLocation(place) for place in (
            QStandardPaths.DownloadLocation, QStandardPaths.DesktopLocation, QStandardPaths.DocumentsLocation)]
        picker.setSidebarUrls([QUrl.fromLocalFile(place) for place in places if place])
        side = picker.findChild(QListView, "sidebar")
        if side is not None:
            side.setItemDelegate(FolderNameDelegate(side))
        files = picker.findChild(QTreeView)
        if files is not None:
            files.sortByColumn(3, Qt.DescendingOrder)       # the key just downloaded is on top
            files.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            files.setColumnHidden(2, True)                  # 「application/json」
        halves = picker.findChild(QSplitter)
        if halves is not None:
            halves.setSizes([130, 670])                     # the places on the left were cut off
        layout.addWidget(picker)
        dialog.setStyleSheet(DIALOG_THEME + FILE_CHOOSER_THEME)
        dialog.install_chrome()
        return dialog, picker

    def _browse_service_account_file(self, owner: QWidget | None = None) -> None:
        dialog, picker = self._create_service_account_file_dialog(owner)
        if dialog.exec() == QDialog.Accepted:
            paths = picker.selectedFiles()
            if paths:
                self.sheet_fields["service_account_file"].setText(paths[0])
        dialog.deleteLater()

    def _update_credential_email(self) -> None:
        path_text = self.sheet_fields.get("service_account_file")
        typed = path_text.text().strip() if path_text else ""
        if len(typed) > 2 and typed[0] == typed[-1] == '"':
            path_text.setText(typed[1:-1])      # 「複製路徑」 of Windows puts it in quotes
            return
        email = _service_account_email(
            path_text.text().strip() if path_text else ""
        )
        self.credential_email.setText(email or "尚未選擇有效的 JSON 檔案")
        self._say_unsaved_key()

    def _say_unsaved_key(self) -> None:
        """Guide closed half way: the key it took is only in the box, and the
        next start of LAB was without one."""
        chosen = self.sheet_fields["service_account_file"].text().strip()
        saved = str(self.draft["sheet"].get("service_account_file", "") or "")
        waiting = self._guide_left and chosen != saved and bool(_service_account_email(chosen))
        self.account_note.setText("金鑰已經選好，但還沒儲存：請按最下面的「儲存」。" if waiting else ACCOUNT_NOTE)

    def _setup_sheet_tab_badge(self) -> None:
        """Mark the Google Sheets tab with the same quiet dot as other setup items."""
        self.sheet_tab_badge = QLabel()
        self.sheet_tab_badge.setObjectName("sheetSetupIncompleteDot")
        self.sheet_tab_badge.setFixedSize(6, 6)
        self.sheet_tab_badge.setStyleSheet(
            "background-color:#fa5362;border-radius:3px;"
        )
        self.sheet_tab_badge.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.sheet_tab_badge.setAccessibleName("目前方案尚未填入 Google 試算表網址")
        self.settings_tabs.tabBar().setTabButton(
            0, QTabBar.RightSide, self.sheet_tab_badge
        )
        self._refresh_sheet_tab_badge()

    def _refresh_sheet_tab_badge(self) -> None:
        url = self.sheet_fields.get("spreadsheet_url")
        missing_url = not url or not url.text().strip()
        if url is not None:
            url.set_missing_indicator(
                missing_url,
                "目前方案尚未填入 Google 試算表網址。"
                if missing_url else "",
            )
        self.sheet_tab_badge.setVisible(bool(missing_url))
        self.settings_tabs.setTabToolTip(
            0,
            "目前方案的 Google 試算表尚未填入網址。"
            if missing_url else "目前方案使用的 Google 試算表。",
        )

    def _show_service_account_help(self) -> None:
        from .sheet_setup_guide import SheetSetupGuide
        guide = SheetSetupGuide(self, _service_account_email)
        finished = guide.run()
        guide.deleteLater()
        self._guide_left = not finished
        self._say_unsaved_key()
        if finished:
            self.read_after_save = True
            self.save()

    # A key file can be dropped anywhere on this window (使用者 2026-12-28).
    def dragEnterEvent(self, event) -> None:
        from .sheet_setup_guide import dropped_file, dropped_link
        if dropped_file(event.mimeData()) or dropped_link(event.mimeData()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        from .sheet_setup_guide import dropped_file, dropped_link
        path = dropped_file(event.mimeData())
        event.acceptProposedAction()
        if dropped_link(event.mimeData()):
            self.sheet_fields["spreadsheet_url"].setText(dropped_link(event.mimeData()))
        elif _service_account_email(path):
            self.sheet_fields["service_account_file"].setText(str(Path(path)))
        else:
            QMessageBox.warning(self, "金鑰檔",
                                "這個檔案不是 Google 服務帳號的金鑰（JSON 檔），沒有更換。")

    def save(self) -> None:
        try:
            old_url = str(
                self.app.store.data["sheet"].get("spreadsheet_url", "")
            ).strip()
            # A link or key file that was changed here is looked at before it
            # is saved: 「abc」 and a missing file were saved as they stood and
            # only failed later, in English (2026-12-25). One that was already
            # there is left alone, so the other settings can still be saved.
            typed_url = self.sheet_fields["spreadsheet_url"].text().strip()
            if typed_url != old_url and sheet_place(typed_url) and sheet_place(typed_url) == sheet_place(old_url):
                # The same tab, copied from the browser again: not a new
                # sheet, so what belongs to this one stays (the points
                # setting below went back to the default without a word).
                typed_url = old_url
                self.sheet_fields["spreadsheet_url"].setText(old_url)
            if typed_url and typed_url != old_url and not re.search(
                    r"docs\.google\.com/spreadsheets/d/[\w-]+", typed_url):
                QMessageBox.warning(
                    self, "試算表網址",
                    "這不是 Google 試算表的網址，沒有儲存。\n"
                    "請打開試算表，複製瀏覽器上方的網址（開頭像 "
                    "https://docs.google.com/spreadsheets/d/…）再貼上。"
                )
                return
            if typed_url != old_url and ("/spreadsheets/d/e/" in typed_url or "/pubhtml" in typed_url):
                # The line under the box already said LAB cannot read it; it
                # was saved all the same (2026-12-26).
                QMessageBox.warning(
                    self, "試算表網址",
                    "這是「發布到網路」的網址，LAB 讀不到，沒有儲存。\n"
                    "請開啟試算表本身，從瀏覽器網址列複製網址（結尾有 gid=數字）再貼上。"
                )
                return
            key_entry = self.sheet_fields.get("service_account_file")
            typed_key = key_entry.text().strip() if key_entry is not None else ""
            old_key = str(self.app.store.data["sheet"].get("service_account_file", "")).strip()
            if typed_key and typed_key != old_key and not _service_account_email(typed_key):
                QMessageBox.warning(
                    self, "金鑰檔",
                    ("找不到這個金鑰檔，沒有儲存。" if not Path(typed_key).expanduser().is_file()
                     else "這個檔案不是 Google 服務帳號的金鑰（JSON 檔），沒有儲存。")
                    + "\n請按「選擇檔案」重新選一次。"
                )
                return
            for (platform, role), entry in self.title_fields.items():
                typed_rule = entry.text().strip()
                old_rule = str(self.app.store.data["platforms"].get(platform, {})
                               .get("window_title", {}).get(role, "")).strip()
                if typed_rule and typed_rule != old_rule:
                    try:
                        re.compile(typed_rule)
                    except re.error:
                        # 「([」 was saved and failed at the next 填入.
                        QMessageBox.warning(
                            self, "視窗標題",
                            f"{platform} 的視窗標題「{typed_rule}」寫法有誤，沒有儲存。\n"
                            "不確定怎麼寫，請改用「編輯」頁的「綁定場內視窗／綁定場外視窗」直接點視窗。"
                        )
                        return
            shared = self._profiles_with_this_sheet(typed_url) if typed_url != old_url else []
            if shared and QMessageBox.question(
                    self, "試算表網址",
                    # Saved without a word: the second account's balance then
                    # overwrote the first one's (2026-12-26).
                    f"方案「{'」「'.join(shared)}」已經在用這份試算表的同一個分頁。\n"
                    "兩個方案會讀寫同一組數值，場內餘額和每日盈虧會互相覆蓋；"
                    "不同帳號請各用自己的分頁。\n仍要用這個網址嗎？",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                    yes_text="仍要使用", no_text="取消") != QMessageBox.Yes:
                return
            for key, entry in self.sheet_fields.items():
                if key == "spreadsheet_url":
                    value: Any = entry.text().strip()
                    self.draft["sheet"][key] = value
                    self.draft["sheet"]["gid"] = spreadsheet_gid_from_url(value)
                elif key == "service_account_file":
                    self.draft["sheet"][key] = entry.text().strip()
            self.draft["sheet"]["mode"] = "service_account"
            for key, entry in self.column_fields.items():
                self.draft["sheet"]["columns"][key] = entry.text().strip()
            for (platform, role), entry in self.title_fields.items():
                self.draft["platforms"][platform]["window_title"][role] = (
                    entry.text().strip()
                )
            for platform, checkbox in self.open_panel_checks.items():
                self.draft["platforms"][platform]["open_panel_before_fill"] = (
                    checkbox.isChecked()
                )
            new_url = str(
                self.draft["sheet"].get("spreadsheet_url", "")
            ).strip()
            mode = (
                "native" if new_url != old_url
                else str(self.ctrader_mode_combo.currentData())
            )
            set_ctrader_mode_for_profile(
                self.draft, self.app.profiles.active_name, mode
            )
            self.app.store.data = self.draft
            self.app.save_config()
            # 休市前平倉 follows the sheet note 「關單時間:」: read it again.
            refresh = getattr(self.app, "_refresh_close_notes", None)
            if callable(refresh):
                refresh([self.app.profiles.active_name])
            self.accept()
        except Exception as exc:
            QMessageBox.critical(self, "設定", str(exc))
