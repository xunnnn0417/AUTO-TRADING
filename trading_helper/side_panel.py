"""Floating quick controls: a view of the main window, never a second trader."""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPainterPath, QPalette, QPen, QRegion
import shiboken6
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QSizePolicy, QStyle, QStyleOptionToolButton, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from .calendar_events import TAIPEI, UTC, format_event_time
from .event_summary import event_summary, trading_session
from .progress_ruler import AccountRuler, is_size_note, money
from .ui_theme import themed_icon
from .sidebar_geometry import ensure_native_sidebar
from .compact_controls import HoverStageCombo


class EventFlyout(QFrame):
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(245, 243, 250, 70), 0.7))
        painter.setBrush(QColor('#111116'))
        painter.drawRoundedRect(QRectF(0.35, 0.35, self.width()-0.7, self.height()-0.7), 10, 10)


class EventSummaryButton(QToolButton):
    """One elided line; the tooltip retains the full event details."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(30)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

    def sizeHint(self):
        return QSize(100, 30)

    def minimumSizeHint(self):
        return QSize(40, 30)

    def paintEvent(self, event):
        painter = QPainter(self)
        option = QStyleOptionToolButton()
        self.initStyleOption(option)
        option.text = ''
        option.arrowType = Qt.NoArrow
        option.icon = QIcon()  # the triangle is painted below, once
        self.style().drawComplexControl(QStyle.CC_ToolButton, option, painter, self)
        # Small equilateral triangle instead of the style's wide, flat arrow.
        from .ui_theme import triangle_icon
        triangle_icon("right" if self.isChecked() else "left").paint(
            painter, QRect(3, (self.height()-12)//2, 12, 12))
        painter.setPen(QColor('#ece8f1'))
        rect = QRect(23, 0, max(1, self.width()-27), self.height())
        painter.drawText(rect, Qt.AlignVCenter | Qt.AlignLeft,
                         self.fontMetrics().elidedText(self.text(), Qt.ElideRight, rect.width()))


class WarningFlyout(QFrame):
    """Nonmodal explanation beside the sidebar; never a trade confirmation."""
    tip_y = 30

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(.35, .35, self.width()-8.7, self.height()-.7), 9, 9)
        tip = QPainterPath()
        tip.moveTo(self.width()-9, self.tip_y-5)
        tip.lineTo(self.width()-.35, self.tip_y)
        tip.lineTo(self.width()-9, self.tip_y+5)
        tip.closeSubpath()
        painter.setPen(QPen(QColor(245, 243, 250, 70), .7))
        painter.setBrush(QColor('#17171e'))
        painter.drawPath(shape.united(tip))


class SideQuickPanel(QWidget):
    WIDTH = 340
    HANDLE_HEIGHT = 40
    PARKED_HEIGHT = 28  # parked tab at the screen edge: shorter than the drag ball

    def __init__(self, app):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        # An independent tool window survives hiding/minimizing the main UI.
        # The main owner explicitly closes it before shutting down.
        self.app = app
        self.setWindowTitle('對沖小幫手・側邊快捷')
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.collapsed = False
        self._ball = None       # position_status.ball(), while folded
        self._drag_offset = None
        self._drag_widgets = ()
        self._handle_press = None
        self._handle_pointer = None
        self._handle_dragging = False
        self._collapse_press = None
        self._collapse_moved = False
        self.collapse_button = None
        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.setInterval(180)
        self._hold_timer.timeout.connect(self._begin_handle_drag)
        # One click on the ball opens the side panel; a quick second click
        # instead opens / closes 目前持倉 on its own (ball stays parked).
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(min(300, QGuiApplication.styleHints().mouseDoubleClickInterval()))
        self._click_timer.timeout.connect(lambda: self.set_collapsed(False))
        self._screen = app.screen() or QGuiApplication.primaryScreen()
        self._dock_timer = QTimer(self)
        self._dock_timer.setSingleShot(True)
        self._dock_timer.timeout.connect(self.dock)
        self._y = int(app.store.data['ui'].get('side_panel_y', 70))
        self.setStyleSheet('''
            QWidget { color: #ece8f1; font-family: "Segoe UI", "Microsoft JhengHei UI"; font-size: 11px; }
            QLabel { background: transparent; }
            QLabel[muted="true"] { color: #a6a0b2; font-size: 10px; }
            QLineEdit, QComboBox { background: #1c1b23; border: 1px solid #393642;
                border-radius: 7px; padding: 3px 8px; min-height: 24px; }
            QLineEdit:focus, QComboBox:focus { border-color: #9a86ec; }
            QComboBox::drop-down { border: 0; width: 24px; background: transparent; }
            QComboBox::down-arrow { image: none; width: 0; height: 0; }
            QPushButton, QToolButton { background: transparent; border: 0; border-radius: 6px; padding: 4px; }
            QPushButton:hover, QToolButton:hover { background: #34303f; }
            QPushButton:disabled, QToolButton:disabled { color: #706a7a; }
            QPushButton#sideFill { background: #7053d9; border: 1px solid #9278ed; min-height: 26px; padding: 3px; }
            QPushButton#sideFill:hover { background: #8063e9; }
            QPushButton#sideFill:disabled { background: #393442; border-color: #494050; }
            QPushButton#sideCloseBoth { background: transparent; border: 1px solid #6a55d8; border-radius: 7px; }
            QPushButton#sideCloseBoth:hover { background: #1f1a33; border-color: #8a75ee; }
            QPushButton#sideHome { border: 1px solid rgba(245,243,250,55); border-radius: 7px; }
            QToolButton#sideHandle, QToolButton#sideHandle:hover { background: transparent; border: 0; padding: 0; }
            QScrollArea { background: transparent; border: 0; }
            QScrollBar:vertical { background: transparent; width: 5px; }
            QScrollBar::handle:vertical { background: #51495f; min-height: 20px; border-radius: 2px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
            QFrame#eventFlyout { background: #111116; border: 1px solid #38353f; border-radius: 10px; }
            QTabWidget::pane { border: 0; background: transparent; }
            QTabBar::tab { background: transparent; color: #aaa2b6; padding: 7px 8px; border-bottom: 2px solid transparent; }
            QTabBar::tab:selected { color: #f1edf7; border-bottom-color: #9a84e5; }
        ''')
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 10, 14, 10)
        outer.setSpacing(0)
        self.handle = self._icon_button('panel-right-open', '展開側邊快捷')
        self.handle.setObjectName('sideHandle')
        self.handle.setToolTip('按一下展開，長按拖動')
        self.handle.setCursor(Qt.OpenHandCursor)
        self.handle.installEventFilter(self)
        self.handle.clicked.connect(lambda: self.set_collapsed(False))
        outer.addWidget(self.handle)
        self.handle.hide()
        self.body = QWidget(self)
        outer.addWidget(self.body)
        root = QVBoxLayout(self.body)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)
        header = QFrame(self.body)
        row = QHBoxLayout(header)
        row.setContentsMargins(0, 2, 0, 7)
        row.setSpacing(6)
        title = QLabel('對沖小幫手')
        title.setStyleSheet('font-size: 13px; font-weight: 600;')
        self.stage_selector = HoverStageCombo()
        self.stage_selector.setObjectName('sideStageSelector')
        self.stage_selector.setAccessibleName('側邊階段')
        self.stage_selector.setPlaceholderText('尚未讀取')
        self.stage_selector.currentTextChanged.connect(self._stage_selected)
        # 方案 first, then 階段 (a stage belongs to the chosen 方案).
        self.profile_selector = HoverStageCombo()
        self.profile_selector.instant_name_tooltip = True
        self.profile_selector.hide_current_in_list = True
        self.profile_selector.cut_at = Qt.ElideMiddle
        self.profile_selector.setObjectName('sideProfileSelector')
        self.profile_selector.setAccessibleName('側邊方案')
        # Hovering a cut-off 方案 name shows it in full (HoverStageCombo).
        self.setAttribute(Qt.WA_AlwaysShowToolTips, True)
        self.profile_selector.currentTextChanged.connect(self._profile_selected)
        row.addWidget(title)
        row.addWidget(self.profile_selector, 0, Qt.AlignBottom)
        row.addWidget(self.stage_selector, 0, Qt.AlignBottom)
        row.addStretch()
        self.live_button = self._icon_button('chart', '目前持倉')
        self.live_button.setObjectName('sideLivePnlButton')
        self.live_button.setCheckable(True)
        self.live_button.toggled.connect(self._toggle_live)
        self.live_button.clicked.connect(self._live_button_clicked)
        row.addWidget(self.live_button)
        self.update_button = self._icon_button('refresh', '更新數值')
        self.update_button.clicked.connect(self.update_values)
        row.addWidget(self.update_button)
        self.collapse_button = self._icon_button('panel-right-close', '收起側邊快捷')
        self.collapse_button.setToolTip('按一下收起，按住可上下拖動')
        self.collapse_button.installEventFilter(self)
        self.collapse_button.clicked.connect(lambda: self.set_collapsed(True))
        row.addWidget(self.collapse_button)
        root.addWidget(header)
        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet('background: rgba(218,210,233,50);')
        root.addWidget(divider)
        for widget in (header, title):
            widget.installEventFilter(self)
        self._drag_widgets = (header, title)

        lots_row = QHBoxLayout()
        self.lots = {}
        for role, caption in (('internal', '場內手數'), ('external', '場外手數')):
            column = QVBoxLayout()
            label = QLabel(caption)
            label.setProperty('muted', True)
            label.setAlignment(Qt.AlignCenter)
            value = QLabel('—')
            value.setAlignment(Qt.AlignCenter)
            value.setStyleSheet('font-size: 20px; font-weight: 400;')
            column.addWidget(label)
            column.addWidget(value)
            lots_row.addLayout(column, 1)
            self.lots[role] = value
        root.addLayout(lots_row)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        # Reuse the existing combo's arrow rendering and item values.
        self.direction = type(app.internal_direction_input)()
        self.direction.addItem('買入', 'BUY')
        self.direction.addItem('賣出', 'SELL')
        self.direction.setAccessibleName('側邊場內方向')
        self.direction.currentIndexChanged.connect(app.internal_direction_input.setCurrentIndex)
        # 商品 mirrors the main window's 商品: the same D2 write, 預期 SL redraw
        # and read-back (TradingHelperApp._product_selection_changed).
        self.product = type(app.internal_direction_input)()
        self.product.setObjectName('sideProductSelector')
        self.product.setAccessibleName('側邊商品')
        self.product.setPlaceholderText('尚未讀取')
        self.product.currentIndexChanged.connect(self._product_selected)
        self.inputs = {}
        self.warnings = {}
        controls = [('商品', self.product), ('場內方向', self.direction)]
        # 商品 | 場內方向 / 場內餘額 | 每日獲利／虧損 / 預期 SL | 平倉 主頁 / 填入兩邊.
        for key, caption in (('internal_balance', '場內餘額'), ('daily_pnl', '每日獲利／虧損'),
                             ('expected_sl_combined', '預期 SL')):
            entry = QLineEdit()
            palette = entry.palette()
            palette.setColor(QPalette.PlaceholderText, QColor('#8b8498'))
            entry.setPalette(palette)
            entry.setAccessibleName('側邊' + caption)
            entry.textEdited.connect(app.parameter_inputs[key].setText)
            entry.returnPressed.connect(
                lambda k=key: (self.mark_origin(), app.parameter_inputs[k].returnPressed.emit()))
            self.inputs[key] = entry
            if key in ('expected_sl_combined', 'internal_balance', 'daily_pnl'):
                entry.setTextMargins(0, 0, 16, 0)
                badge = type(app.expected_sl_warning_badge)(entry)
                badge.setCursor(Qt.PointingHandCursor)
                badge.setToolTip('請先確認保證金比例相關規則。點一下可以改。' if key == 'expected_sl_combined'
                                 else '每日獲利/虧損數值可能有誤，請確認後修改並更新。' if key == 'daily_pnl'
                                 else '請確認並修改場內餘額，更新成功後再操作。')
                badge.hide()
                badge.installEventFilter(self)
                entry.installEventFilter(self)
                self.warnings[key] = badge
            if key == 'internal_balance':
                # Same as the main window: read icon flush inside the box.
                from .gui import _InlineFieldControls
                self.read_balance_button = QToolButton(entry)
                self.read_balance_button.setObjectName('sideReadBalance')
                self.read_balance_button.setIcon(app.read_balance_button.icon())
                self.read_balance_button.setCursor(Qt.PointingHandCursor)
                self.read_balance_button.setFixedSize(28, 28)
                self.read_balance_button.setToolTip('讀取場內餘額')
                self.read_balance_button.setStyleSheet(
                    'QToolButton#sideReadBalance { background: transparent; border: 0; border-radius: 5px;'
                    ' padding: 0; }'
                    'QToolButton#sideReadBalance:hover { background: #26232f; }')
                self.read_balance_button.clicked.connect(
                    lambda: (self.mark_origin(), app.balance_button_clicked('side')))
                entry.setTextMargins(0, 0, 44, 0)
                self._balance_inline = _InlineFieldControls(entry, (), self.read_balance_button)
                self.balance_intro_badge = type(app.expected_sl_warning_badge)(entry, color='#5b9bf0')
                self.balance_intro_badge.setObjectName('sideBalanceIntroBadge')
                self.balance_intro_badge.setAccessibleName('認識餘額與今日盈虧功能')
                self.balance_intro_badge.setCursor(Qt.PointingHandCursor)
                self.balance_intro_badge.setToolTip('認識餘額與今日盈虧功能')
                self.balance_intro_badge.installEventFilter(self)
            if key == 'daily_pnl':
                # Same flag as the main window: 目前餘額 − 今天的初始餘額.
                from .gui import _DayStartButton, _InlineFieldControls
                self.day_start_button = _DayStartButton(entry, app._day_start_tooltip)
                self.day_start_button.setObjectName('sideDayStartPnl')
                self.day_start_button.setIcon(themed_icon('flag-start', '#9a90b0', 14))
                self.day_start_button.setCursor(Qt.PointingHandCursor)
                self.day_start_button.setFixedSize(28, 28)
                self.day_start_button.setStyleSheet(
                    'QToolButton#sideDayStartPnl { background: transparent; border: 0; border-radius: 5px;'
                    ' padding: 0; }'
                    'QToolButton#sideDayStartPnl:hover { background: #26232f; }')
                self.day_start_button.clicked.connect(
                    lambda: (self.mark_origin(), app.fill_pnl_from_day_start('side')))
                entry.setTextMargins(0, 0, 44, 0)
                self._day_start_inline = _InlineFieldControls(entry, (), self.day_start_button)
            controls.append((caption, entry))
        for index, (caption, widget) in enumerate(controls):
            label = QLabel(caption)
            label.setProperty('muted', True)
            if widget is self.inputs.get('internal_balance'):
                # 「~」「−」 on the caption row's right: no width taken from the box.
                head = QWidget()
                head_layout = QHBoxLayout(head)
                head_layout.setContentsMargins(0, 0, 0, 0)
                head_layout.setSpacing(3)
                head_layout.addWidget(label)
                head_layout.addStretch(1)
                self.balance_prefix_buttons = {}
                for symbol in ('~',):   # no 「−」 key: ~ sits at the right end
                    key_button = QToolButton(head)
                    key_button.setObjectName('sideBalancePrefix' + ('Tilde' if symbol == '~' else 'Minus'))
                    key_button.setText('~' if symbol == '~' else '\u2212')
                    key_button.setCheckable(True)
                    key_button.setFixedSize(16, 16)
                    key_button.setCursor(Qt.PointingHandCursor)
                    key_button.setStyleSheet(
                        'QToolButton { padding: 0; min-height: 0; font-size: 11px; border: 1px solid #4a4356;'
                        ' border-radius: 3px; background: #1d1b24; color: #d8d2e4; }'
                        'QToolButton:hover { background: #292733; border-color: #62568e; }'
                        'QToolButton:checked { background: #3a2f6e; border-color: #8a6fe0; color: #ffffff; }')
                    key_button.clicked.connect(lambda _c=False, s=symbol: app._toggle_balance_prefix(s))
                    head_layout.addWidget(key_button)
                    self.balance_prefix_buttons[symbol] = key_button
                grid.addWidget(head, (index // 2) * 2, index % 2)
                grid.addWidget(widget, (index // 2) * 2 + 1, index % 2)
                continue
            grid.addWidget(label, (index // 2) * 2, index % 2)
            grid.addWidget(widget, (index // 2) * 2 + 1, index % 2)
        # 預期 SL 右邊：平倉、主頁（圖示＋字一起置中，補滿右半格）。
        side_actions = QWidget()
        side_actions_row = QHBoxLayout(side_actions)
        side_actions_row.setContentsMargins(0, 0, 0, 0)
        side_actions_row.setSpacing(7)
        self.close_both_button = QPushButton('平倉')
        self.close_both_button.setObjectName('sideCloseBoth')
        self.close_both_button.setAccessibleName('兩邊平倉')
        self.close_both_button.setToolTip('兩邊平倉：選擇平倉方案，關閉綁定帳戶全部持倉（會先確認）')
        self.close_both_button.setIcon(themed_icon('square-x', '#c9b8ff', 16))
        self.close_both_button.clicked.connect(app.close_both_from_side_panel)
        self.home_button = QPushButton('主頁')
        self.home_button.setObjectName('sideHome')
        self.home_button.setAccessibleName('開啟主畫面')
        self.home_button.setToolTip('開啟主畫面')
        self.home_button.setIcon(themed_icon('home'))
        self.home_button.clicked.connect(self.open_main)
        for button in (self.close_both_button, self.home_button):
            button.setFixedHeight(36)
            button.setMinimumWidth(36)
            side_actions_row.addWidget(button, 1)
        grid.addWidget(side_actions, ((len(controls) - 1) // 2) * 2 + 1, 1)
        root.addLayout(grid)
        self.balance_audit_label = QLabel()
        self.balance_audit_label.setObjectName('sideBalanceAuditStatus')
        self.balance_audit_label.setFixedHeight(16)
        # 有沒有持倉／距上次平倉多久 at the right of the same line.
        audit_row = QHBoxLayout()
        audit_row.setContentsMargins(0, 0, 0, 0)
        audit_row.setSpacing(4)
        audit_row.addWidget(self.balance_audit_label, 1)
        self.position_status_label = QLabel()
        self.position_status_label.setObjectName('sidePositionStatus')
        self.position_status_label.setTextFormat(Qt.RichText)
        self.position_status_label.setFixedHeight(16)
        self.position_status_label.setStyleSheet('font-size:10px;')
        audit_row.addWidget(self.position_status_label, 0, Qt.AlignRight)
        # A long message in front is cut (its tooltip has it all); the panel
        # never gets wider.
        self.balance_audit_label.setMinimumWidth(0)
        self.balance_audit_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        root.addLayout(audit_row)
        self.fill_button = QPushButton('填入兩邊')
        self.fill_button.setObjectName('sideFill')
        self.fill_button.setFixedHeight(36)
        self.fill_button.setIcon(themed_icon('arrow-left-right', '#ffffff', 16))
        self.fill_button.clicked.connect(app.fill_both_from_side_panel)
        root.addWidget(self.fill_button)
        progress = QLabel('帳號進度')
        self.progress_label = progress
        progress.setAlignment(Qt.AlignCenter)
        # Same title look as the main window / 目前持倉 (13px, semi-bold, white).
        progress.setStyleSheet('font-size: 13px; font-weight: 600; color: #f5f5fa;')
        progress_layout = QVBoxLayout()
        progress_layout.setContentsMargins(0, 20, 0, 0)
        progress_layout.setSpacing(0)
        progress_layout.addWidget(progress)
        self.ruler = AccountRuler(compact=True)
        self.ruler.key_pressed.connect(self._ruler_key)
        progress_layout.addWidget(self.ruler)
        root.addLayout(progress_layout)

        self.events_button = EventSummaryButton()
        self.events_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.events_button.setCheckable(True)
        # Small equilateral triangle instead of Qt's wide, flat arrow.
        from .ui_theme import triangle_icon
        self.events_button.setArrowType(Qt.NoArrow)
        self.events_button.setIconSize(QSize(12, 12))
        self.events_button.setIcon(triangle_icon("left"))
        self.events_button.setAccessibleName('重大事件')
        self.events_button.toggled.connect(self._expand_events)
        root.addWidget(self.events_button)
        self.event_flyout = EventFlyout(self, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.event_flyout.setObjectName('eventFlyout')
        self.event_flyout.setWindowTitle('重大事件')
        self.event_flyout.setAttribute(Qt.WA_TranslucentBackground)
        self.event_flyout.installEventFilter(self)
        flyout_layout = QVBoxLayout(self.event_flyout)
        flyout_layout.setContentsMargins(12, 10, 12, 12)
        from .event_feed import EventFeedView
        self.calendar = app._get_event_calendar()
        self.event_view = EventFeedView(lambda: self.calendar, self.event_flyout,
                                        title='重大事件', close=self.events_button.setChecked, compact=True,
                                        show_countdown=False)
        flyout_layout.addWidget(self.event_view)
        # Shared view attributes retained for the sidebar's preview controls.
        for name in ('event_tabs', 'event_rows', 'news_rows', 'event_status', 'source_details'):
            setattr(self, name, getattr(self.event_view, name))
        self.event_flyout.hide()
        self.live_flyout = EventFlyout(self, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.live_flyout.setObjectName('liveFlyout')
        self.live_flyout.setFixedWidth(self.FLYOUT_WIDTH)
        self.live_flyout.setWindowTitle('目前持倉')
        self.live_flyout.setAttribute(Qt.WA_TranslucentBackground)
        self.live_flyout.setAttribute(Qt.WA_AlwaysShowToolTips, True)
        live_layout = QVBoxLayout(self.live_flyout)
        live_layout.setContentsMargins(14, 8, 10, 10)
        live_head = QHBoxLayout()
        live_title = QLabel('目前持倉', self.live_flyout)
        live_title.setStyleSheet('font-size: 13px; font-weight: 600;')
        live_head.addWidget(live_title)
        # Which 方案's position is shown (same look as the panel's subtitle).
        from .compact_controls import LiveProfileCombo
        self.live_profile = LiveProfileCombo(self.live_flyout)
        self.live_profile.setObjectName('liveProfileSelector')
        self.live_profile.setAccessibleName('目前持倉方案')
        self.live_profile.drag_passthrough = True
        # 側邊快捷與手機：清單不列出目前的方案（主畫面照舊全部列出）。
        self.live_profile.hide_current_in_list = True
        self.live_profile.textActivated.connect(self.app.set_live_preference)
        live_head.addWidget(self.live_profile, 1, Qt.AlignLeft | Qt.AlignBottom)
        # 「›」 at the header's top-right closes the panel.
        self.live_collapse = QToolButton(self.live_flyout)
        self.live_collapse.setObjectName('liveFlyoutCollapse')
        self.live_collapse.setText('›')
        self.live_collapse.setToolTip('收起目前持倉')
        self.live_collapse.clicked.connect(lambda: self.live_button.setChecked(False))
        live_head.addWidget(self.live_collapse)
        live_layout.addLayout(live_head)
        from .live_pnl_view import LivePnlBar
        self.live_bar = LivePnlBar(self.live_flyout, compact=True)
        live_layout.addWidget(self.live_bar)
        # 側邊持倉大小 (顯示設定); other 方案's own 目前持倉 windows.
        from .extra_live import LiveHeader
        self.live_parts = LiveHeader(live_layout, live_title, self.live_profile,
                                     self.live_collapse, self.live_bar)
        self.extra_live = {}          # 方案 -> ExtraLiveWindow
        self._extra_wanted = set()    # to open once the helper is not operating a platform
        self._live_folded = None      # what fold_live put away: (目前持倉's 方案 or None, the others')
        self._extra_prev_shown = None
        self.live_profile.offer_small_windows()
        self.live_profile.smallWindowToggled.connect(self.toggle_extra_live)
        self.apply_live_size()
        self.live_flyout.hide()
        self.live_flyout.installEventFilter(self)
        app.signals.live_pnl.connect(self._show_live)
        self._warning_key = None
        self._warning_context = None
        self.warning_flyout = WarningFlyout(self, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.warning_flyout.setWindowTitle('側欄提醒說明')
        self.warning_flyout.setWindowModality(Qt.NonModal)
        self.warning_flyout.setAttribute(Qt.WA_TranslucentBackground)
        self.warning_flyout.setFocusPolicy(Qt.StrongFocus)
        warning_layout = QVBoxLayout(self.warning_flyout)
        warning_layout.setContentsMargins(13, 9, 21, 13)
        warning_layout.setSpacing(10)
        warning_header = QHBoxLayout()
        self.warning_title = QLabel()
        self.warning_title.setTextFormat(Qt.PlainText)
        warning_header.addWidget(self.warning_title, 1)
        warning_close = type(app.chrome_close)('close', self.warning_flyout)
        warning_close.setFixedSize(24, 24)
        warning_close.setAccessibleName('關閉提醒說明')
        warning_close.clicked.connect(self._hide_warning)
        warning_header.addWidget(warning_close)
        warning_layout.addLayout(warning_header)
        self.warning_numbers = QLabel()
        self.warning_numbers.setTextFormat(Qt.PlainText)
        self.warning_numbers.setTextInteractionFlags(Qt.TextSelectableByMouse)
        warning_layout.addWidget(self.warning_numbers)
        self.warning_text = QLabel()
        self.warning_text.setTextFormat(Qt.PlainText)
        self.warning_text.setWordWrap(True)
        self.warning_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        warning_layout.addWidget(self.warning_text)
        self.warning_flyout.hide()
        QApplication.instance().installEventFilter(self)
        self.calendar.changed.connect(self.update_events)
        self.sync_timer = QTimer(self)
        self.sync_timer.setInterval(300)
        self.sync_timer.timeout.connect(self.sync_from_main)
        self.sync_timer.start()
        self.event_timer = QTimer(self)
        self.event_timer.setInterval(30_000)
        self.event_timer.timeout.connect(self.update_events)
        self.event_timer.timeout.connect(self.calendar.refresh)
        self.event_timer.start()
        self.summary_timer = QTimer(self)
        self.summary_timer.setInterval(1000)
        self.summary_timer.timeout.connect(self.update_event_summary)
        self.summary_timer.start()
        self._screen.availableGeometryChanged.connect(self.dock)
        self.sync_from_main()
        self.update_events()
        self.set_collapsed(False)

    def _icon_button(self, icon, caption):
        button = QToolButton(self)
        button.setIcon(themed_icon(icon))
        button.setToolTip(caption)
        button.setAccessibleName(caption)
        button.setFixedSize(24, 24)
        return button

    def start(self):
        self.sync_timer.start()
        self.event_timer.start()
        self.summary_timer.start()
        self.show()
        self.dock()
        self.calendar.refresh()

    def suspend(self):
        self._cancel_collapse_drag()
        self._cancel_handle_drag()
        self.hide()
        self.sync_timer.stop()
        self.event_timer.stop()
        self.summary_timer.stop()

    def _show_ball(self):
        """Folded: which sides are open, and orange when it is only one."""
        value = None
        if self.collapsed:
            try:
                from .position_status import ball
                value = ball(self.app)
            except Exception:               # display only: the plain ball
                value = None
        if value == self._ball:
            return
        self._ball = value
        tip = '按一下展開，長按拖動'
        if value and value['alone']:
            side, other = ('場內', '場外') if value['open'] == ('internal',) else ('場外', '場內')
            tip = f"{value['name']}：只有{side}有持倉，{other}沒有\n{tip}"
        elif value and value['open']:
            word = '場內、場外都有持倉' if len(value['open']) == 2 else '持倉中'
            if value.get('unread'):
                side, other = ('場內', '場外') if value['open'] == ('internal',) else ('場外', '場內')
                word = f'{side}有持倉，{other}沒有讀到'
            tip = f"{value['name']}：{word}\n{tip}"
        self.handle.setToolTip(tip)
        self.update()

    def _paint_ball_line(self, painter, shape):
        """場內 is the left half of the line, 場外 the right one; both open:
        one line. Only one of them: that one and the edge are orange."""
        value = self._ball
        if not value or value['open'] is None:
            return
        left, right = ('internal' in value['open']), ('external' in value['open'])
        painter.setBrush(Qt.NoBrush)
        if value['alone']:
            painter.setPen(QPen(QColor('#e4ac70'), 1.5))
            painter.drawRoundedRect(shape.adjusted(.4, .4, -.4, -.4), 10, 10)
        for lit, begin, end in (((left, 8.6, 12.6), (right, 15.4, 19.4)) if not (left and right)
                                else ((True, 8.6, 19.4),)):
            color = '#e4ac70' if lit and value['alone'] else '#efeaff' if lit else '#7455c4'
            painter.setPen(QPen(QColor(color), 2.4 if lit and value['alone'] else 1.8, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(begin, 24), QPointF(end, 24))

    def show_position_status(self):
        """The longest wording that fits beside 「已核對 …」."""
        from .position_status import side_choices
        value = getattr(self.app, 'position_status_value', None)
        self._show_ball()
        self.live_bar.set_held(value['held'] if value else False)
        label, html = self.position_status_label, ''
        if value:
            from .ui_theme import rich_text_width, steady_digits
            for widget in (label, self.balance_audit_label):
                widget.ensurePolished()
            # Measured with every number as wide as it can get, so a ticking
            # second never changes the wording or moves the line.
            room = (self.WIDTH - 28 - 4
                    - self.balance_audit_label.fontMetrics().horizontalAdvance(
                        steady_digits(self.balance_audit_label.text())))
            options = [h for _text, h in side_choices(value)]
            widths = [rich_text_width(steady_digits(h), label.font()) for h in options]
            index = next((i for i, width in enumerate(widths) if width <= room), len(options) - 1)
            html = options[index]
            label.setFixedWidth(widths[index])
            if value['held'] and value.get('entry_ago'):
                tip = f"本筆已進場 {value['entry_ago']}（{value['entered']}）"
            else:
                tip = f"距上次平倉 {value['ago']}（{value['clock']}）" if value['ago'] else '沒有平倉紀錄'
            label.setToolTip(f"{value['word']}\n{tip}")
        if label.text() != html:
            label.setText(html)

    def sync_from_main(self):
        if self.isVisible() and not self._handle_dragging:
            self.dock()
        app = self.app
        from .operation_state import busy as operation_busy
        from .balance_audit import payload, display
        busy = operation_busy(app)
        text, color = display(payload(app))
        from .waiting_text import set_waiting_label
        set_waiting_label(self.balance_audit_label, text)
        self.balance_audit_label.setToolTip(text)
        self.balance_audit_label.setStyleSheet(f'color:{color};font-size:10px;')
        self.show_position_status()
        for key, entry in self.inputs.items():
            source = app.parameter_inputs[key]
            if entry.text() != source.text():
                entry.setText(source.text())
            if key == 'internal_balance' and hasattr(self, 'balance_prefix_buttons'):
                tilde, minus, _body = app._split_balance_prefix(source.text())
                for symbol, state in (('~', tilde), ('-', minus)):
                    button = self.balance_prefix_buttons.get(symbol)
                    if button is None:
                        continue
                    if button.isChecked() != state:
                        button.setChecked(state)
                    button.setEnabled(not busy and source.isEnabled())
            entry.setPlaceholderText(source.placeholderText())
            entry.setEnabled(not busy and source.isEnabled())
        with QSignalBlocker(self.direction):
            self.direction.setCurrentIndex(app.internal_direction_input.currentIndex())
        from .operation_state import only_reading
        # 讀取中也能先選方向（同主畫面）：讀完再寫。
        self.direction.setEnabled((not busy or only_reading(app)) and app.internal_direction_input.isEnabled())
        for role, label in self.lots.items():
            raw = app.data_labels[role + '_lot'].text()
            try:
                value = Decimal(raw)
                label.setText(f'{value:.2f}' if value.is_finite() else '—')
            except InvalidOperation:
                label.setText(raw or '—')
        profiles = app.profile_combo
        with QSignalBlocker(self.profile_selector):
            names = [profiles.itemText(i) for i in range(profiles.count())]
            if names != [self.profile_selector.itemText(i) for i in range(self.profile_selector.count())]:
                self.profile_selector.clear()
                self.profile_selector.addItems(names)
                # A long 方案 name is cut off here: hovering shows it in full.
                for index, name in enumerate(names):
                    self.profile_selector.setItemData(index, name, Qt.ToolTipRole)
            self.profile_selector.setCurrentIndex(profiles.currentIndex())
        self.profile_selector.setEnabled(not busy and profiles.isEnabled())
        source = app.product_selector
        options = [(source.itemText(i), source.itemData(i)) for i in range(source.count())]
        if not options:
            # Old sheet / CSV without the D2 list: 商品 is shown, not switchable.
            symbol = app.data_labels['symbol'].text().strip()
            options = [(symbol, None)] if symbol and symbol != '-' else []
        with QSignalBlocker(self.product):
            if options != [(self.product.itemText(i), self.product.itemData(i))
                           for i in range(self.product.count())]:
                self.product.clear()
                for text, data in options:
                    self.product.addItem(text, data)
            self.product.setCurrentIndex(source.currentIndex() if source.count() else (0 if options else -1))
        self.product.setEnabled(not busy and source.count() > 0 and source.isEnabled())
        self.product.setToolTip(source.toolTip() if source.count()
                                else '試算表沒有商品選單：商品只能看，不能在這裡切換。')
        source = app.stage_selector
        with QSignalBlocker(self.stage_selector):
            options = [source.itemText(i) for i in range(source.count())]
            if options != [self.stage_selector.itemText(i) for i in range(self.stage_selector.count())]:
                self.stage_selector.clear()
                self.stage_selector.addItems(options)
            self.stage_selector.setCurrentIndex(source.currentIndex())
        self.stage_selector.setEnabled(not busy and source.isEnabled())
        self.stage_selector.setToolTip(source.toolTip())
        if (self.ruler.state != app.account_ruler.state
                or self.ruler.scope != app.account_ruler.scope
                or self.ruler.reading != app.account_ruler.reading
                or self.ruler.placeholder != app.account_ruler.placeholder):
            self.ruler.scope, self.ruler.reading = app.account_ruler.scope, app.account_ruler.reading
            self.ruler.set_state(app.account_ruler.state, app.account_ruler.placeholder)
        self.fill_button.setEnabled(not busy and app.action_buttons['填入兩邊'].isEnabled())
        self.close_both_button.setEnabled(not operation_busy(app, sync=False))   # a sync never locks 平倉
        self.update_button.setEnabled(not busy)
        # Same rule as the main window: a 每日獲利/虧損 reason (e.g. 「已達到
        # 獲利目標」) puts the "!" on that field instead of 場內餘額.
        balance_active = app._balance_warning_active()
        on_pnl = balance_active and app._pnl_warning(app._balance_range_warning_detail())
        for key, visible in (
            ('expected_sl_combined', app._expected_sl_warning_values() is not None),
            ('internal_balance', balance_active and not on_pnl),
            ('daily_pnl', on_pnl),
        ):
            badge = self.warnings[key]
            badge.setVisible(visible)
            if key == 'internal_balance':
                badge.setToolTip(app.balance_warning_badge.toolTip())
            badge.move(max(0, self.inputs[key].width() - 14), 1)
            badge.raise_()
        self.day_start_button.hide()
        self.read_balance_button.setIcon(app.read_balance_button.icon())
        self.read_balance_button.setToolTip(app.read_balance_button.toolTip())
        intro = self.balance_intro_badge
        intro.move(max(0, self.inputs['internal_balance'].width() - 14), 1)
        intro.setVisible(not app._shared_setting('balance_intro_seen', False)
                         and not self.warnings['internal_balance'].isVisible())
        intro.raise_()
        if self._warning_key is not None:
            if (busy or self._warning_context != app._trade_settings_context()
                    or not self.warnings[self._warning_key].isVisible()):
                self._hide_warning()
            else:
                self._update_warning_content(self._warning_key)
                self._position_warning_flyout()

    def mark_origin(self):
        """Asked for here: answers (also later ones) appear beside the panel
        until the main window is used again."""
        self.app._side_last_origin = True

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange and self.isActiveWindow():
            self.mark_origin()

    def update_values(self):
        if not self.update_button.isEnabled():
            return
        self.mark_origin()
        if any(entry.text().strip() for entry in self.app.parameter_inputs.values()):
            self.app.parameter_update_button.click()
        else:
            self.app.reload_sheet_pressed("side")
        self.calendar.refresh()

    def _ruler_key(self):
        """進下一階段／出金／換新帳號: its window appears beside the panel."""
        self.mark_origin()
        self.app._side_action_active = True
        try:
            self.app.account_step_pressed('side')
        finally:
            self.app._side_action_active = False
        self.sync_from_main()

    def open_main(self):
        self.set_collapsed(True)
        self.app._side_fill_active = False
        if self.app.isMinimized():
            self.app.showNormal()
        else:
            self.app.show()
        self.app.raise_()
        self.app.activateWindow()

    def _show_warning(self, key):
        if key == 'expected_sl_combined':
            # The main screen's own question (改為 … 並更新／維持原值), beside the panel.
            self._hide_warning()
            self.mark_origin()
            self.app._side_action_active = True
            try:
                self.app._show_expected_sl_warning()
            finally:
                self.app._side_action_active = False
            self.sync_from_main()
            return
        if self._warning_key == key and self.warning_flyout.isVisible():
            self._hide_warning()
            return
        if self.collapsed or not self.isVisible() or not self._update_warning_content(key):
            return
        self.events_button.setChecked(False)
        self._warning_key = key
        self._warning_context = self.app._trade_settings_context()
        self._position_warning_flyout()
        self.warning_flyout.show()
        self.warning_flyout.raise_()
        self.warning_flyout.activateWindow()
        self.warning_flyout.setFocus(Qt.OtherFocusReason)

    def _update_warning_content(self, key):
        if key == 'daily_pnl':
            reason = self.app._balance_range_warning_detail()
            if not self.app._balance_warning_active() or not self.app._pnl_warning(reason):
                return False
            title = '每日獲利／虧損提醒'
            value = self.inputs['daily_pnl'].text().strip() or self.inputs['daily_pnl'].placeholderText()
            numbers = '每日獲利／虧損：' + value if value else ''
            message = reason.rstrip('。') + '。\n請確認平台實際數值後修改並更新，再操作。'
        else:
            if not self.app._balance_warning_active():
                return False
            title = '場內餘額提醒'
            balance, _ = self.app._cash_reference_values()
            numbers = '' if balance is None else '場內餘額：'+money(balance)
            reason = self.app._balance_range_warning_detail()
            message = reason.rstrip('。')+'。' if is_size_note(reason) else reason+'\n請確認並修改數值，更新後再操作。'
        for label, text in ((self.warning_title, title), (self.warning_numbers, numbers), (self.warning_text, message)):
            if label.text() != text:
                label.setText(text)
        self.warning_numbers.setVisible(bool(numbers))
        return True

    def _beside_left(self):
        """Left edge of the panel and its open 目前持倉 windows."""
        windows = (self.live_flyout, *self.extra_live.values())
        return min([self.x()] + [w.x() for w in windows if w.isVisible()])

    def _position_warning_flyout(self):
        if self._warning_key is None or self._valid_screen() is None:
            return
        area = self._screen.availableGeometry()
        popup = self.warning_flyout
        left = self._beside_left()
        popup.setFixedWidth(min(268, max(160, left-area.left()-8), area.width()))
        popup.adjustSize()
        anchor = self.warnings[self._warning_key].mapToGlobal(
            self.warnings[self._warning_key].rect().center())
        y = max(area.top(), min(anchor.y()-popup.height()//2, area.bottom()-popup.height()+1))
        left = self._beside_left()
        popup.move(max(area.left(), left-popup.width()-8), y)
        popup.tip_y = max(16, min(popup.height()-16, anchor.y()-y))
        popup.update()

    def _hide_warning(self):
        self._warning_key = None
        self.warning_flyout.hide()

    def _expand_events(self, expanded):
        from .ui_theme import triangle_icon
        self.events_button.setIcon(triangle_icon("right" if expanded else "left"))
        self.event_flyout.setVisible(expanded and not self.collapsed)
        self.layout_beside()               # notices move down / back up
        if expanded:
            self._hide_warning()
            self.event_status.setChecked(False)
            self._position_event_flyout()
            self._position_live_flyout()
            self.event_flyout.raise_()
            self.event_flyout.activateWindow()
            self.calendar.refresh()

    def fold_live(self):
        """Two quick clicks on the ball: every open 目前持倉 is put away at
        once; the next two clicks bring back the same ones (one stays one)."""
        if self.live_button.isChecked() or self.extra_live:
            self._fold_all_live(self.live_button.isChecked())
        else:
            self._restore_live()

    def _live_button_clicked(self, opened):
        """The chart icon of the open panel is the same switch (on = 目前持倉
        itself is open; its own window has a button that folds only that)."""
        if opened:
            self._restore_live()
        else:
            self._fold_all_live(True)

    def _fold_all_live(self, main):
        payload = getattr(self.app, 'live_pnl_payload', None) or {}
        shown = payload.get('profile') or self.app.profiles.active_name
        others = list(self.extra_live)
        self.live_button.setChecked(False)
        for name in others:
            self._drop_extra(name)
        if others:
            self._extra_changed()
            self.layout_beside()
        self._live_folded = (shown if main else None, others)

    def _restore_live(self):
        main, others = self._live_folded or (True, [])
        self._live_folded = None
        payload = getattr(self.app, 'live_pnl_payload', None) or {}
        shown = payload.get('profile') or self.app.profiles.active_name
        if shown in others:
            # 目前持倉 shows that one by now: the two have traded places.
            others = [main if name == shown else name for name in others]
            main = shown
        others = [name for name in others if name in (payload.get('choices') or ())]
        if main or not others:              # (their positions may be gone)
            self.live_button.setChecked(True)
        for name in others:
            self.open_extra_live(name)

    def _toggle_live(self, opened):
        if not opened:
            self._live_folded = None        # closed on its own: only fold_live remembers
            # Folding 目前持倉 never removes the 「訂單已結束」 card.
            self._live_free_pos = None
        self._show_live(getattr(self.app, 'live_pnl_payload', None), track=False)
        self.live_flyout.setVisible(opened)
        # One column: 目前持倉, notices, 重大事件 (shorter / taller to fit).
        self.layout_beside()
        if opened:
            self.live_flyout.raise_()

    def _show_live(self, value, track=True):
        """value: {"profile", "choices", "state"}; no position anywhere -> the
        active 方案's name, plain."""
        previous_height = self.live_bar.minimumHeight()
        self.live_bar.set_state((value or {}).get('state'))
        self.live_bar.set_closed(self.app.shown_after_close_card(value or {})
                                 if hasattr(self.app, 'shown_after_close_card') else None)
        self.live_profile.show_payload(value, self.app.profiles.active_name)
        if self.live_bar.minimumHeight() != previous_height and self.live_flyout.isVisible():
            self._position_live_flyout()
        self._update_extra_live(value)
        if not track:                       # opening / folding by hand: no change
            return
        # Only a 方案 that NEWLY holds a position counts as a new position
        # (a closed card going away is not one). A 「已結束」 card is listed
        # among the choices too, but holds nothing: the next entry on that
        # 方案 must still open 目前持倉.
        cards = (self.app._after_close_cards()
                 if hasattr(self.app, '_after_close_cards') else {})
        held = {name for name in (value or {}).get("choices") or () if name not in cards}
        has = bool((value or {}).get("state"))
        if has:
            held.add((value or {}).get("profile"))
        seen = getattr(self, "_live_seen_profiles", None)
        self._live_seen_profiles = held
        # Reopened with positions open (2026-12-12): every 目前持倉 opens, the
        # panel itself stays parked. The first prices may come minutes later
        # (nothing is read while the helper operates a platform), and the
        # position may be another 方案's while this one's 「已結束」 card shows.
        models = getattr(self.app, '_live_models', None) or {}
        first = (not getattr(self, "_auto_live_done", False)
                 and (has or any(models.get(name) for name in held)))
        if first or (seen is not None and held - seen):
            self._auto_live_done = True      # a new position: closing it keeps it closed
            self._live_open_pending = True
            self._want_extra_live(held)
        self._open_live_when_free()

    def _open_live_when_free(self):
        """Open 目前持倉 on its own only when the side panel is on and shown
        and the helper is not operating a platform (it would cover the
        windows being clicked); otherwise wait until then."""
        if not getattr(self, "_live_open_pending", False):
            return
        toggle = getattr(self.app, "side_panel_checkbox", None)
        if toggle is not None and not toggle.isChecked():
            self._live_open_pending = False   # 側邊快捷 is off: never on its own
            return
        if not self.isVisible() or getattr(self.app, "_active_tasks", 0):
            return                            # after the operation, when the panel is back
        self._live_open_pending = False
        if not self.live_button.isChecked():
            self.live_button.setChecked(True)
        wanted, self._extra_wanted = self._extra_wanted, set()
        payload = getattr(self.app, 'live_pnl_payload', None) or {}
        for name in wanted:
            if name in (payload.get('choices') or ()) and name != payload.get('profile'):
                self.open_extra_live(name)

    # -- more than one 目前持倉 ------------------------------------------------
    def apply_live_size(self):
        """側邊持倉大小 was chosen (顯示設定)."""
        from .extra_live import live_scale
        scale = live_scale(self.app)
        self.live_parts.set_scale(scale)
        self.live_flyout.setFixedWidth(self.live_parts.width())
        for window in self.extra_live.values():
            window.parts.set_scale(scale)
            window.fit()
            window.place()
        if self.live_flyout.isVisible():
            self._position_live_flyout()
        elif self.extra_live:
            self.layout_beside()

    def _want_extra_live(self, held):
        """Two 方案 hold positions: the other one gets its own window too
        (顯示設定「側邊同時顯示兩個持倉」). Which one is 目前持倉 itself is
        looked at when they open: it can change while this waits."""
        if self.app._shared_setting('side_live_two', True):
            self._extra_wanted = {name for name in held if name}

    def toggle_extra_live(self, name):
        (self.close_extra_live if name in self.extra_live else self.open_extra_live)(name)

    def open_extra_live(self, name):
        if name in self.extra_live:
            return
        from .extra_live import ExtraLiveWindow
        self.extra_live[name] = window = ExtraLiveWindow(self, name)
        self._extra_changed()
        self._show_extra_value(window)
        if self.isVisible():
            window.show()
            self.layout_beside()

    def _drop_extra(self, name):
        window = self.extra_live.pop(name, None)
        if window is not None:
            window.hide()
            window.deleteLater()
        return window

    def close_extra_live(self, name):
        if self._drop_extra(name) is not None:
            self._live_folded = None
            self._extra_changed()
            self.layout_beside()

    def show_two_changed(self, on):
        """顯示設定「側邊同時顯示兩個持倉」 ticked / unticked."""
        self._live_folded = None
        if not on:
            self._extra_wanted = set()
            for name in list(self.extra_live):
                self.close_extra_live(name)
            return
        payload = getattr(self.app, 'live_pnl_payload', None) or {}
        cards = self.app._after_close_cards()
        if self.live_button.isChecked():
            for name in payload.get('choices') or ():
                if name != payload.get('profile') and name not in cards:
                    self.open_extra_live(name)

    def _extra_changed(self):
        self.live_profile.small_windows = frozenset(self.extra_live)
        self.app.set_live_extra(list(self.extra_live))

    def _show_extra_value(self, window):
        name = window.profile
        state = (self.app.__dict__.get('_live_models') or {}).get(name)
        card = self.app._after_close_cards().get(name)
        height = window.parts.height()
        window.show_value(None if card else state, card)
        if window.isVisible() and window.parts.height() != height:
            window.place()
            self.layout_beside()

    def _update_extra_live(self, value):
        shown, previous = (value or {}).get('profile'), self._extra_prev_shown
        choices = list((value or {}).get('choices') or ())
        self._extra_prev_shown = shown
        if not self.extra_live or getattr(self, '_extra_updating', False):
            return
        self._extra_updating = True      # _extra_changed shows everything again
        try:
            changed = False
            if shown in self.extra_live:
                # 目前持倉 now shows this one: the two windows trade places.
                if previous != shown and previous in choices and previous not in self.extra_live:
                    window = self.extra_live.pop(shown)
                    window.set_profile(previous)
                    self.extra_live[previous] = window
                else:
                    self._drop_extra(shown)
                changed = True
            for name in [n for n in self.extra_live if n not in choices]:
                self._drop_extra(name)
                changed = True
            if changed:
                self._extra_changed()
            for window in list(self.extra_live.values()):
                self._show_extra_value(window)
            if changed:
                self.layout_beside()
        finally:
            self._extra_updating = False

    LIVE_FLYOUT_HEIGHT = 176

    def _live_flyout_height(self):
        return self.live_parts.height()

    def _live_flyout_width(self):
        return self.live_parts.width()

    def _live_drag(self, event) -> bool:
        """Drag 目前持倉 anywhere. Dropped over the ball / side panel it goes
        back next to it; past a screen edge it moves back in just enough
        (taskbar = bottom limit). Not remembered: reopening starts docked."""
        kind = event.type()
        if kind == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton:
            # Double-click: back to the default spot next to the ball / panel.
            self._live_drag_offset = None
            self._live_free_pos = None
            self._position_live_flyout()
            return True
        if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            point = event.globalPosition().toPoint()
            self._live_drag_offset = point - self.live_flyout.pos()
            self._live_press_point, self._live_moved = point, False
            return True
        offset = getattr(self, '_live_drag_offset', None)
        if offset is None:
            return False
        if kind == QEvent.MouseMove:
            point = event.globalPosition().toPoint()
            if not self._live_moved and (point - self._live_press_point).manhattanLength() <                     QGuiApplication.styleHints().startDragDistance():
                return True
            self._live_moved = True
            self.live_flyout.move(point - offset)
            return True
        if kind == QEvent.MouseButtonRelease:
            self._live_drag_offset = None
            if self._live_moved:
                self._live_free_pos = self.live_flyout.pos()
                self._position_live_flyout()
            else:
                # A plain click on the 方案 name (2+ 方案 hold positions): open its list.
                combo = self.live_profile
                inside = combo.rect().contains(combo.mapFromGlobal(self._live_press_point))
                if inside and not combo.locked:
                    combo.showPopup()
            return True
        return False

    def _place_free_live_flyout(self) -> bool:
        """Apply the dragged spot; False = go back to the docked spot."""
        pos = getattr(self, '_live_free_pos', None)
        if pos is None:
            return False
        rect = QRect(pos, self.live_flyout.size())
        if rect.intersects(self.frameGeometry()):
            self._live_free_pos = None  # covers the ball / panel: snap back
            return False
        screen = (QGuiApplication.screenAt(rect.center())
                  or QGuiApplication.screenAt(pos) or self._valid_screen())
        if screen is None:
            return False
        area = screen.availableGeometry()  # excludes the taskbar
        x = max(area.left(), min(rect.left(), area.right() - rect.width() + 1))
        y = max(area.top(), min(rect.top(), area.bottom() - rect.height() + 1))
        moved = QRect(QPoint(x, y), rect.size())
        if moved.intersects(self.frameGeometry()):
            self._live_free_pos = None
            return False
        self._live_free_pos = moved.topLeft()
        self.live_flyout.move(moved.topLeft())
        return True
    FLYOUT_WIDTH = 360

    def popup_left_edge(self) -> int:
        """Left edge of the panel plus its open 目前持倉 / 重大事件 panels:
        notifications go to the left of all of them, never on top."""
        edges = [self.frameGeometry().left()]
        for flyout in (self.live_flyout, self.event_flyout, *self.extra_live.values()):
            if flyout.isVisible():
                edges.append(flyout.frameGeometry().left())
        return min(edges)

    def toast_top(self) -> int:
        """快訊 start at the top of the 帳號進度 numbers, like the main window."""
        return self.ruler.mapTo(self, QPoint(0, 0)).y() + 44

    EVENT_MIN_HEIGHT = 180

    def _live_docked(self) -> bool:
        return (self.live_flyout.isVisible() and getattr(self, '_live_free_pos', None) is None
                and getattr(self, '_live_drag_offset', None) is None)

    def beside_notices(self, extra=None) -> list:
        """Notices / 重大消息 placed beside the panel, oldest first."""
        found = [w for w in QApplication.topLevelWidgets()
                 if getattr(w, '_beside_side_panel', False) is True
                 and (w.isVisible() or w is extra)]
        return sorted(found, key=lambda w: getattr(w, '_beside_order', 0))

    def layout_beside(self, extra=None) -> None:
        """One column left of the panel, top to bottom: 目前持倉 (the ones that
        sit there), the notices one under another, then 重大事件 squeezed into
        what is left down to the panel's bottom. The column starts at the
        panel's top; too long for the screen: it ends at the panel's bottom
        and goes up from there (nothing behind the taskbar), and is back at
        the top as soon as it fits again. More than a whole screen: the rest
        in a column further left, by the same rule. Called whenever one of
        them appears, closes, changes size or is dragged away / back."""
        if getattr(self, '_laying_out', False) or self._valid_screen() is None:
            return
        self._laying_out = True
        try:
            area = self._screen.availableGeometry()
            frame = self.frameGeometry()
            gap = 8
            right = frame.left() - gap
            first = area.top() + gap
            top = max(first, frame.top())
            screen_bottom = area.bottom() + 1
            # The ball has no bottom to line up with: just clear of the edge.
            base = screen_bottom - gap if self.collapsed else min(screen_bottom, frame.bottom() + 1)
            limit = max(base, screen_bottom - gap)

            def start(total):
                return top if top + total <= limit else max(first, base - total)

            def height_of(items):
                return sum(size.height() + gap for _w, size in items) - gap if items else 0

            events = self.event_flyout.isVisible()
            reserve = (self.EVENT_MIN_HEIGHT + gap) if events else 0
            column, columns = [], []
            if self._live_docked():
                self.live_flyout.setFixedSize(self._live_flyout_width(), self._live_flyout_height())
                column.append((self.live_flyout, self.live_flyout.size()))
            others = [window for window in self.extra_live.values() if window.docked()]
            for window in others:
                window.fit()
            boxes = self.beside_notices(extra)
            for box in boxes:
                self._fit_notice(box)
            room = limit - first
            for item in [(w, w.size()) for w in others] + [(b, b.frameGeometry().size()) for b in boxes]:
                # The first column with room (重大事件 always sits in the one
                # beside the panel).
                if (not column and not reserve) or height_of([*column, item]) <= room - reserve:
                    column.append(item)
                    continue
                into = next((items for items in columns if height_of([*items, item]) <= room), None)
                if into is None:
                    columns.append([item])
                else:
                    into.append(item)

            def place(items, y, edge):
                for widget, size in items:
                    spot = QPoint(max(area.left(), edge - size.width()), y)
                    widget.move(spot)
                    y += size.height() + gap
                return y

            used = height_of(column)
            y = start(used + reserve if column else self.EVENT_MIN_HEIGHT if events else 0)
            y = place(column, y, right)
            left = min([right, *(widget.x() for widget, _size in column)])
            if events:
                width = min(self.FLYOUT_WIDTH, max(160, frame.left() - area.left() - gap))
                # Down to the panel's bottom; only as far below it as needed.
                bottom = min(screen_bottom - gap, max(frame.bottom() + 1, top + 401))
                height = min(max(self.EVENT_MIN_HEIGHT, bottom - y), 420, area.height() - 16)
                self.event_flyout.setFixedSize(width, height)
                self.event_flyout.move(max(area.left(), right - width), max(area.top(), y, bottom - height))
                left = min(left, self.event_flyout.x())
            for items in columns:
                place(items, start(height_of(items)), left - gap)
                left = min(widget.x() for widget, _size in items)
            for box in boxes:
                self._note_keys(box)
        finally:
            self._laying_out = False

    MOVED_CLICK_GUARD = 0.5             # seconds: Windows' own double-click time

    @staticmethod
    def _note_keys(box):
        """Where each key (and 方案 row) of this notice is, and where they
        were before every move of the last MOVED_CLICK_GUARD."""
        keys = {key: QRect(key.mapToGlobal(QPoint(0, 0)), key.size())
                for key in (*box.findChildren(QAbstractButton), *getattr(box, '_close_cells', {}).values())
                if key.isVisibleTo(box)}
        before, now = getattr(box, '_beside_keys', None), time.monotonic()
        moves = [move for move in getattr(box, '_beside_moves', ()) if now - move[0] < SideQuickPanel.MOVED_CLICK_GUARD]
        if before is not None and before != keys:
            moves.append((now, before))
        box._beside_keys, box._beside_moves = keys, moves

    def _moved_under_the_pointer(self, point) -> bool:
        """The key under the pointer has not been there for half a second, as
        the column moved: the second half of a double click on 「知道了」, or
        a press meant for a 方案 row, must never press the 「立即平倉」 that
        has just come there. (One that is new where nothing was, or a notice
        with only 「知道了」: any time.)"""
        now = time.monotonic()
        for box in self.beside_notices():
            moves = [move for move in getattr(box, '_beside_moves', ()) if now - move[0] < self.MOVED_CLICK_GUARD]
            if not moves or not box.frameGeometry().contains(point) or len(getattr(box, '_buttons', ())) == 1:
                continue
            key = box.childAt(box.mapFromGlobal(point))
            while key is not None and key not in box._beside_keys:
                key = key.parentWidget() if key is not box else None
            for _at, before in moves if key is not None else ():
                if key in before:
                    if not before[key].contains(point):
                        return True
                elif any(rect.contains(point) for rect in before.values()):
                    return True
        return False

    @staticmethod
    def _fit_notice(box):
        """The size it is going to keep: measured at its real width. (adjustSize
        measures wrapped text squeezed narrower: too tall, then corrected.)"""
        layout = box.layout()
        if not box.isVisible() or not hasattr(box, '_fit_height') or layout is None or not layout.hasHeightForWidth():
            box.adjustSize()
            return
        layout.activate()                   # texts changed a moment ago count
        width = max(box.minimumWidth(), min(box.maximumWidth(), box.sizeHint().width()))
        if width != box.width():
            box.resize(width, box.height())
        box._fit_height()

    def _position_live_flyout(self):
        if not self.live_flyout.isVisible() or self._valid_screen() is None:
            self.layout_beside()            # the others beside the panel follow it
            return
        if getattr(self, '_live_drag_offset', None) is not None:
            return  # being dragged: the pointer decides (no jump back = no flicker)
        if getattr(self, '_live_free_pos', None) is None:
            self.layout_beside()            # docked: the shared column
            return
        area = self._screen.availableGeometry()
        width, height = self._live_flyout_width(), self._live_flyout_height()
        self.live_flyout.setFixedSize(width, height)
        if self._place_free_live_flyout():
            self.layout_beside()            # dragged away: the notices move up
            return
        self.layout_beside()                # snapped back next to the panel

    def _position_event_flyout(self):
        if not self.event_flyout.isVisible() or self._valid_screen() is None:
            return
        self.layout_beside()

    def _profile_selected(self, value):
        if not self.profile_selector.isEnabled() or value == self.app.profile_combo.currentText():
            return
        # Any question the switch asks appears beside the side panel.
        self.app._side_action_active = True
        try:
            self.app.profile_combo.setCurrentText(value)
        finally:
            self.app._side_action_active = False
        self.sync_from_main()

    def _product_selected(self, index):
        value = self.product.itemData(index) if index >= 0 else None
        source = self.app.product_selector
        target = source.findData(value) if value else -1
        if not self.product.isEnabled() or target < 0 or target == source.currentIndex():
            return
        # Any message the switch shows appears beside the side panel.
        self.app._side_action_active = True
        try:
            source.setCurrentIndex(target)
        finally:
            self.app._side_action_active = False
        self.sync_from_main()

    def _stage_selected(self, value):
        if self.stage_selector.isEnabled():
            self.app.stage_selector.setCurrentText(value)
            self.sync_from_main()

    def update_event_summary(self):
        from .calendar_events import events_for_display
        now = datetime.now(UTC)
        events = events_for_display(self.calendar, now)
        upcoming = [event for event in events if now < event.when <= now + timedelta(days=45)]
        stale = self.calendar.error or not self.calendar.is_fresh(now)
        settings = self.app.store.data.get('ui', {}).get('trading_day_separator', {})
        start, end = trading_session(now, settings)
        summary = event_summary(upcoming+[e for e in events if start <= e.when <= now],
                                now, settings, self.calendar.covers_day(start, end, now), self.calendar.title)
        self.events_button.setText(summary)
        tooltip = (summary+f'\n今日事件範圍：{start:%m/%d %H:%M}–{end:%m/%d %H:%M}（台北，依切日設定）'
                   '\n按一下查看詳情。'+ ('\n部分來源資料待更新。' if stale else ''))
        for event in upcoming[:6]:
            tooltip += f'\n{event.when.astimezone(TAIPEI):%m/%d} {format_event_time(event.when)} · {event.currency} · {self.calendar.title(event.title)}'
        self.events_button.setToolTip(tooltip)

    def update_events(self):
        self.update_event_summary()
        self.event_view.update_events()

    def set_collapsed(self, collapsed):
        was_collapsed = self.collapsed
        if collapsed and not was_collapsed:
            self._y = self.y()
            self.app.store.data['ui']['side_panel_y'] = self._y
            self.app.save_ui_state()
        if collapsed:
            self._hide_warning()
            self.events_button.setChecked(False)
            # 目前持倉 stays open on its own next to the small ball.
        self.collapsed = collapsed
        self.clearMask()
        self.body.setVisible(not collapsed)
        self.handle.setVisible(collapsed)
        self._show_ball()
        self.layout().setContentsMargins(*((0, 0, 0, 0) if collapsed else (14, 10, 14, 10)))
        self._fit_contents()
        self.dock()
        self.live_flyout.setVisible(self.live_button.isChecked())
        self._position_live_flyout()

    def _fit_contents(self):
        if self.collapsed:
            self.handle.setFixedSize(28, self.PARKED_HEIGHT)
            self.setFixedSize(28, self.PARKED_HEIGHT)
            return
        # adjustSize alone retains the expanded layout's old minimum height
        # after hiding its scroll area. Recompute before fixing the height.
        self.setFixedWidth(self.WIDTH)
        self.setMinimumHeight(0)
        self.setMaximumHeight(16777215)
        self.body.layout().invalidate()
        self.body.layout().activate()
        self.body.updateGeometry()
        self.layout().invalidate()
        self.layout().activate()
        self.setFixedHeight(self.layout().sizeHint().height())

    def _valid_screen(self):
        """The docking screen, re-resolved if Windows replaced it.

        Display sleep/wake or a resolution/RDP change can delete the QScreen
        captured at startup; using it then raised "Internal C++ object
        (QScreen) already deleted" (seen when switching profiles).
        """
        screen = self._screen
        if screen is not None and shiboken6.isValid(screen):
            return screen
        replacement = self.screen() or QGuiApplication.primaryScreen()
        if replacement is not None and shiboken6.isValid(replacement):
            replacement.availableGeometryChanged.connect(self.dock)
            self._screen = replacement
            return replacement
        self._screen = None
        return None

    def dock(self, *_):
        if self._valid_screen() is None or self._handle_dragging:
            return
        area = self._screen.availableGeometry()
        x = area.right() - self.width() + 1
        y = max(area.top(), min(self._y, area.bottom() - self.height() + 1))
        # ensure_native_sidebar parks it on the exact pixel, which at 90 % /
        # 125 % is 1-2 px off Qt's rounded place. Moving it back to that place
        # every time made it (and everything beside it) tremble for ever.
        if abs(self.x() - x) > 2 or self.y() != y:
            self.move(x, y)
        if self.isVisible():
            ensure_native_sidebar(self, self._screen,
                max(area.top(), min(self._y, area.bottom()-self.height()+1)),
                self.app.store.path.parent/'diagnostics'/'side-panel-geometry.json')
        self._position_event_flyout()
        self._position_warning_flyout()
        self._position_live_flyout()

    def _schedule_dock(self):
        # Windows can deliver the native resize/move after set_collapsed has
        # already parked the old size. Re-evaluate once that geometry settles.
        timer = getattr(self, '_dock_timer', None)
        if timer is not None and self.isVisible() and not self._handle_dragging and not self._sliding():
            timer.start(0)

    def _sliding(self) -> bool:
        """Dragged up / down along the edge: every move docks already, so the
        move it causes must not dock (and lay out the column) a second time."""
        return ((getattr(self, '_collapse_press', None) is not None and getattr(self, '_collapse_moved', False))
                or (getattr(self, '_handle_press', None) is not None and getattr(self, '_edge_moved', False)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._schedule_dock()

    def moveEvent(self, event):
        super().moveEvent(event)
        self._schedule_dock()

    def showEvent(self, event):
        super().showEvent(event)
        self._schedule_dock()
        if hasattr(self, 'live_button') and self.live_button.isChecked():
            self.live_flyout.show()
            self._position_live_flyout()
        if getattr(self, 'extra_live', None):
            for window in self.extra_live.values():
                window.show()
                window.place()
            self.layout_beside()
        if hasattr(self, 'live_button'):
            # A position that appeared while the panel was hidden opens now.
            QTimer.singleShot(0, self, self._open_live_when_free)

    def _begin_handle_drag(self):
        if self._handle_pointer is None or not self.collapsed:
            return
        if self.live_flyout.isVisible():
            return  # 目前持倉 open: the ball only slides along the edge
        self._handle_dragging = True
        self.handle.setCursor(Qt.ClosedHandCursor)
        self.handle.setFixedSize(self.HANDLE_HEIGHT, self.HANDLE_HEIGHT)
        self.setFixedSize(self.HANDLE_HEIGHT, self.HANDLE_HEIGHT)
        self.setMask(QRegion(self.rect(), QRegion.Ellipse))
        self._move_handle_drag(self._handle_pointer)
        self.update()

    def _move_handle_drag(self, point):
        screen = QGuiApplication.screenAt(point) or self._valid_screen()
        if screen is not None and screen is not self._screen:
            if self._screen is not None and shiboken6.isValid(self._screen):
                self._screen.availableGeometryChanged.disconnect(self.dock)
            self._screen = screen
            self._screen.availableGeometryChanged.connect(self.dock)
        if self._screen is None:
            return
        area = self._screen.availableGeometry()
        radius = self.HANDLE_HEIGHT // 2
        self.move(max(area.left(), min(point.x() - radius, area.right() - self.width() + 1)),
                  max(area.top(), min(point.y() - radius, area.bottom() - self.height() + 1)))

    def _release_handle(self, point):
        self._hold_timer.stop()
        dragging = self._handle_dragging
        if dragging:
            self._move_handle_drag(point)
            # Centre the (shorter) parked tab on where the ball was dropped.
            self._y = self.y() + self.HANDLE_HEIGHT // 2 - self.PARKED_HEIGHT // 2
        self._handle_dragging = False
        self._handle_press = self._handle_pointer = None
        self.handle.releaseMouse()
        self.handle.setCursor(Qt.OpenHandCursor)
        self.set_collapsed(dragging)
        if dragging:
            # Persist only the parked handle, never the temporary upward
            # offset needed to fit the expanded panel above the taskbar.
            self.app.store.data['ui']['side_panel_y'] = self._y
            self.app.save_ui_state()

    def _cancel_handle_drag(self):
        self._hold_timer.stop()
        if self._handle_press is None:
            return
        self._handle_dragging = False
        self._handle_press = self._handle_pointer = None
        self.handle.releaseMouse()
        self.handle.setCursor(Qt.OpenHandCursor)
        self.set_collapsed(True)

    def _cancel_collapse_drag(self):
        if self._collapse_press is not None:
            self._collapse_press = None
            self._collapse_moved = False
            self.collapse_button.releaseMouse()

    def mousePressEvent(self, event):
        # Opened from the ball: a click where the ball was folds it back
        # (that spot is the panel's empty top-right corner now).
        if (not self.collapsed and event.button() == Qt.LeftButton
                and QRect(self.width() - self.PARKED_HEIGHT, 0, self.PARKED_HEIGHT,
                          self.PARKED_HEIGHT).contains(event.position().toPoint())):
            self.set_collapsed(True)
            event.accept()
            return
        super().mousePressEvent(event)

    # On the application too: see TradingHelperApp._FILTERED_EVENTS.
    _FILTERED_EVENTS = frozenset((
        QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick, QEvent.MouseMove,
        QEvent.KeyPress, QEvent.Resize, QEvent.Close, QEvent.ApplicationDeactivate,
    ))

    def eventFilter(self, watched, event):
        if event.type() not in self._FILTERED_EVENTS:
            return False
        if (event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick)
                and self._moved_under_the_pointer(event.globalPosition().toPoint())):
            return True
        if (watched is getattr(self, 'balance_intro_badge', None)
                and event.type() == QEvent.MouseButtonRelease
                and event.button() == Qt.LeftButton):
            self.app._show_balance_intro('side')
            return True
        news = getattr(self, 'event_flyout', None)
        if news is not None and news.isVisible():
            if event.type() == QEvent.ApplicationDeactivate:
                self.events_button.setChecked(False)
            elif event.type() == QEvent.MouseButtonPress:
                # Native QWindow receives the press before its QWidget child.
                # Testing only QWidget.window() misclassifies real inside clicks.
                point = event.globalPosition().toPoint()
                target = watched if isinstance(watched, QWidget) else None
                inside = ((target in (self, news) or news.isAncestorOf(target) or self.isAncestorOf(target))
                          if target is not None else
                          (news.frameGeometry().contains(point) or self.frameGeometry().contains(point)))
                # (folding it makes the others jump: the press on 「立即平倉」
                # was lost, its release landed beside it)
                inside = inside or any(box.frameGeometry().contains(point) for box in self.beside_notices())
                if not inside:
                    self.events_button.setChecked(False)
            elif event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
                self.events_button.setChecked(False)
                return True
        popup = getattr(self, 'warning_flyout', None)
        if popup is not None and popup.isVisible():
            if event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
                self._hide_warning()
                return True
            if event.type() == QEvent.ApplicationDeactivate:
                self._hide_warning()
            elif event.type() == QEvent.MouseButtonPress:
                point = event.globalPosition().toPoint()
                on_badge = any(badge.isVisible() and QRect(badge.mapToGlobal(QPoint()), badge.size()).contains(point)
                               for badge in self.warnings.values())
                if not popup.frameGeometry().contains(point) and not on_badge:
                    self._hide_warning()
        if watched is getattr(self, 'event_flyout', None) and event.type() == QEvent.Close:
            self.events_button.setChecked(False)
        if watched is self.collapse_button:
            if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self._collapse_press = event.globalPosition().toPoint()
                self._collapse_start_y = self.y()
                self._collapse_moved = False
                self.collapse_button.grabMouse()
                return True
            if event.type() == QEvent.MouseMove and self._collapse_press is not None:
                delta = event.globalPosition().toPoint() - self._collapse_press
                self._collapse_moved |= delta.manhattanLength() >= QGuiApplication.styleHints().startDragDistance()
                if self._collapse_moved:
                    self._y = self._collapse_start_y + delta.y()
                    self.dock()
                return True
            if event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and self._collapse_press is not None:
                self._collapse_press = None
                self.collapse_button.releaseMouse()
                if self._collapse_moved:
                    self._y = self.y()
                    self.app.store.data['ui']['side_panel_y'] = self._y
                    self.app.save_ui_state()
                    self._schedule_dock()   # settle once, as a move would have
                else:
                    self.set_collapsed(True)
                return True
        if watched is self.handle:
            # Windows delivers a quick second press as a double-click event.
            if (event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick)
                    and event.button() == Qt.LeftButton):
                self._handle_press = self._handle_pointer = event.globalPosition().toPoint()
                self._edge_start_y, self._edge_moved = self.y(), False
                self._hold_timer.start()
                self.handle.grabMouse()
                return True
            if (event.type() == QEvent.MouseMove and self._handle_press is not None
                    and self.live_flyout.isVisible()):
                # 目前持倉 open: slide ball + panel together, up / down only.
                delta = event.globalPosition().toPoint() - self._handle_press
                if delta.manhattanLength() >= QGuiApplication.styleHints().startDragDistance():
                    self._hold_timer.stop()
                    self._edge_moved = True
                if self._edge_moved:
                    self._y = self._edge_start_y + delta.y()
                    self.dock()
                return True
            if (event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton
                    and self._handle_press is not None and getattr(self, '_edge_moved', False)):
                self._hold_timer.stop()
                self._handle_press = self._handle_pointer = None
                self._edge_moved = False
                self.handle.releaseMouse()
                self._y = self.y()
                self.app.store.data['ui']['side_panel_y'] = self._y
                self.app.save_ui_state()
                self._schedule_dock()   # settle once, as a move would have
                return True
            if event.type() == QEvent.MouseMove and self._handle_press is not None:
                self._handle_pointer = event.globalPosition().toPoint()
                if not self._handle_dragging and (self._handle_pointer - self._handle_press).manhattanLength() >= QGuiApplication.styleHints().startDragDistance():
                    self._hold_timer.stop()
                    self._begin_handle_drag()
                if self._handle_dragging:
                    self._move_handle_drag(self._handle_pointer)
                return True
            if event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and self._handle_press is not None:
                if self._handle_dragging:
                    self._release_handle(event.globalPosition().toPoint())
                    return True
                self._hold_timer.stop()
                self._handle_press = self._handle_pointer = None
                self.handle.releaseMouse()
                if self._click_timer.isActive():
                    self._click_timer.stop()
                    self.fold_live()
                else:
                    self._click_timer.start()
                return True
        for key, badge in getattr(self, 'warnings', {}).items():
            if watched is badge and event.type() == QEvent.MouseButtonRelease:
                if event.button() == Qt.LeftButton:
                    self._show_warning(key)
                    return True
            if watched is self.inputs[key] and event.type() == QEvent.Resize:
                badge.move(max(0, watched.width() - 14), 1)
                badge.raise_()
        if watched is getattr(self, 'live_flyout', None) and self._live_drag(event):
            return True
        if watched not in self._drag_widgets:
            return super().eventFilter(watched, event)
        if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self._drag_offset = event.globalPosition().toPoint().y() - self.y()
        elif event.type() == QEvent.MouseMove and self._drag_offset is not None:
            self._y = event.globalPosition().toPoint().y() - self._drag_offset
            self.dock()
        elif event.type() == QEvent.MouseButtonRelease and self._drag_offset is not None:
            self._drag_offset = None
            self._y = self.y()
            self.app.store.data['ui']['side_panel_y'] = self._y
            self.app.save_ui_state()
        return super().eventFilter(watched, event)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(245, 243, 250, 70), 0.7))
        painter.setBrush(QColor('#08080b'))
        rect = QRectF(0.35, 0.35, self.width() - 0.7, self.height() - 0.7)
        if self._handle_dragging or self.collapsed:
            # Parked / dragged handle: deep purple, so it does not vanish
            # against dark windows the way the near-black body did.
            painter.setPen(QPen(QColor('#8a6fe0'), 0.9))
            painter.setBrush(QColor('#4a2f96'))
        if self._handle_dragging:
            painter.drawEllipse(rect)
        elif self.collapsed:
            # The rounded left cap extends beyond the right edge so the
            # parked handle meets the screen with no transparent gap.
            painter.drawRoundedRect(rect.adjusted(0, 0, 12, 0), 10, 10)
            self._paint_ball_line(painter, rect.adjusted(0, 0, 12, 0))
        else:
            painter.drawRoundedRect(rect, 10, 10)

    def closeEvent(self, event):
        self._hide_warning()
        QApplication.instance().removeEventFilter(self)
        self._cancel_collapse_drag()
        self.event_flyout.close()
        for window in self.extra_live.values():
            window.close()
        self._cancel_handle_drag()
        self.sync_timer.stop()
        self.event_timer.stop()
        self.summary_timer.stop()
        super().closeEvent(event)

    def hideEvent(self, event):
        if hasattr(self, 'warning_flyout'):
            self._hide_warning()
        self._cancel_collapse_drag()
        if hasattr(self, 'events_button'):
            self.events_button.setChecked(False)
        if hasattr(self, 'live_flyout'):
            # Hidden for an operation: never leave it over the broker windows.
            self.live_flyout.hide()
            for window in getattr(self, 'extra_live', {}).values():
                window.hide()
        super().hideEvent(event)
