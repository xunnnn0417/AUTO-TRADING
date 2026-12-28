"""Small dropdown affordances for compact desktop controls; no workflow state."""
from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QPainter, QPen
from PySide6.QtWidgets import (QComboBox, QListView, QSizePolicy, QStyle, QStyledItemDelegate, QToolButton,
                               QToolTip)


def paint_chevron(painter, x, y, opened=False):
    painter.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor('#c0b5d0'), 1.2)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    direction = -1 if opened else 1
    painter.drawLine(int(x-3), int(y-direction), int(x), int(y+direction*2))
    painter.drawLine(int(x), int(y+direction*2), int(x+3), int(y-direction))


class SmallDisclosureButton(QToolButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.setStyleSheet('QToolButton { padding:4px 17px 4px 6px; } '
                           'QToolButton::menu-indicator { image:none; width:0; }')

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        paint_chevron(painter, self.width()-9, self.height()/2,
                      self.isChecked() or bool(self.menu() and self.menu().isVisible()))


def hide_current_row(combo, hide: bool) -> None:
    """方案下拉：打開時清單不列出目前選的方案（只有一個方案時照列）。"""
    view = combo.view()
    current = combo.currentIndex()
    hide = hide and combo.count() > 1
    for row in range(combo.count()):
        view.setRowHidden(row, hide and row == current)


LIST_TEXT = '#eae4f2'      # names in an open list


class HoverStageCombo(QComboBox):
    # 方案 lists set this: the open list leaves out the one already chosen.
    hide_current_in_list = False
    # Where a name too long for the box is cut. 方案 names are cut in the
    # middle: what tells two of them apart (考試／實戰) is at the end.
    cut_at = Qt.ElideRight

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(74, 24)
        self.setStyleSheet('QComboBox {font-size:11px;background:transparent;border:0;min-height:0;}'
                           'QComboBox::drop-down {border:0;width:0;}'
                           'QComboBox::down-arrow {image:none;}')
        view = QListView()
        view.setSpacing(0)
        view.setUniformItemSizes(True)
        view.setMinimumWidth(self.width())
        view.setStyleSheet('QListView {background:#17151e;color:' + LIST_TEXT + ';'
            'border:1px solid #3c3548;border-radius:7px;padding:4px;outline:0;font-size:11px;}'
            )
        # The rows have no colours of their own: Windows draws them, the same
        # light-grey row with a small bar as the main screen's drop-downs.
        self.setView(view)
        # Same instant name as the closed box, for the items of the open list.
        self._list_tip_row = -1
        view.viewport().installEventFilter(self)

    def eventFilter(self, watched, event):
        # 方案清單打開時：滑鼠移到選項上就馬上顯示完整名稱（不等提示延遲）。
        view = self.view()
        if getattr(self, "instant_name_tooltip", False) and watched is view.viewport():
            kind = event.type()
            if kind in (QEvent.MouseMove, QEvent.HoverMove, QEvent.ToolTip):
                pos = event.pos() if kind == QEvent.ToolTip else event.position().toPoint()
                index = view.indexAt(pos)
                tip = index.data(Qt.ToolTipRole) if index.isValid() else None
                if not tip:
                    if self._list_tip_row != -1:
                        QToolTip.hideText()
                    self._list_tip_row = -1
                elif index.row() != self._list_tip_row or kind == QEvent.ToolTip:
                    self._list_tip_row = index.row()
                    QToolTip.showText(view.viewport().mapToGlobal(pos), str(tip),
                                      view.viewport(), view.visualRect(index))
                return kind == QEvent.ToolTip   # the delayed one is already shown
            if kind == QEvent.Leave:
                QToolTip.hideText()
                self._list_tip_row = -1
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        # Highlight only while the pointer is really over it or the list is
        # open. Keyboard focus (kept after choosing an item) and Qt's stale
        # under-mouse flag after the popup closes left it looking hovered.
        pointer_inside = self.rect().contains(self.mapFromGlobal(QCursor.pos()))
        active = pointer_inside or self.view().isVisible()
        text = self.currentText() if self.currentIndex() >= 0 else self.placeholderText()
        text = self.fontMetrics().elidedText(text, self.cut_at, self.width()-23)
        width = self.fontMetrics().horizontalAdvance(text)
        if active and self.isEnabled():
            # Up to the arrow only: no empty strip to its right.
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor('#262030'))
            painter.drawRoundedRect(QRectF(0, 0, min(self.width(), width + 21), self.height()), 5, 5)
        painter.setPen(QColor('#eee8f4' if active else '#b8a8d5') if self.isEnabled() else QColor('#77717f'))
        painter.drawText(QRectF(4, 0, width, self.height()), Qt.AlignVCenter | Qt.AlignLeft, text)
        if self.isEnabled():
            paint_chevron(painter, width+12, self.height()/2, self.view().isVisible())

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()
        if (getattr(self, "instant_name_tooltip", False) and self.isEnabled()
                and self.name_is_cut() and not self.view().isVisible()):
            QToolTip.showText(QCursor.pos(), self.currentText(), self)

    def leaveEvent(self, event):
        if getattr(self, "instant_name_tooltip", False):
            QToolTip.hideText()
        super().leaveEvent(event)
        self.update()

    def showPopup(self):
        if getattr(self, "instant_name_tooltip", False):
            QToolTip.hideText()
            self._list_tip_row = -1
        if self.hide_current_in_list:
            hide_current_row(self, True)
        super().showPopup()
        if self.hide_current_in_list and self.view().isRowHidden(self.currentIndex()):
            # The chosen 方案 is left out, so nothing is lit when the list
            # opens (Qt lit the next row): only the row under the pointer is.
            self.view().selectionModel().clear()

    def hidePopup(self):
        super().hidePopup()
        if getattr(self, "instant_name_tooltip", False):
            QToolTip.hideText()
            self._list_tip_row = -1
        if self.hide_current_in_list:
            hide_current_row(self, False)

    def name_is_cut(self) -> bool:
        text = self.currentText()
        room = self.width() - (8 if getattr(self, "locked", False) else 23)
        return bool(text) and self.fontMetrics().horizontalAdvance(text) > room

    def event(self, event):
        # Hovering (list closed): show the full name - only when it is cut off.
        if event.type() == QEvent.ToolTip:
            if self.name_is_cut():
                QToolTip.showText(event.globalPos(), self.currentText(), self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)


class SmallWindowDelegate(QStyledItemDelegate):
    """「方案名稱 │ ▣」: the small-window icon opens / closes that 方案's own
    目前持倉 window (LiveProfileCombo.small_windows)."""
    ZONE = 34          # width of 「│ ▣」 at the row's right end

    def __init__(self, combo):
        super().__init__(combo)
        self.combo = combo

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        return QSize(size.width() + self.ZONE, size.height())

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        rect, name = option.rect, index.data(Qt.DisplayRole)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        x, middle = rect.right() - self.ZONE, rect.center().y() + 0.5
        if self.combo.hover_icon == name:
            # Pointing at the icon: the row stays lit, the icon gets a
            # lighter square of its own.
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255, 28))
            painter.drawRoundedRect(QRectF(x + 4, rect.top() + 3, self.ZONE - 8, rect.height() - 6), 4, 4)
        painter.setPen(QPen(QColor('#4a4357'), 1))
        painter.drawLine(int(x), rect.top() + 5, int(x), rect.bottom() - 4)
        opened = name in self.combo.small_windows
        # The same colour as the names; filled while its window is open.
        color = QColor('#ffffff' if option.state & QStyle.State_Selected
                       or self.combo.hover_icon == name else LIST_TEXT)
        left, top = x + 10, middle - 5.5
        painter.setPen(QPen(color, 1.2))
        fill = QColor(color)
        fill.setAlpha(70)
        painter.setBrush(fill if opened else Qt.NoBrush)
        painter.drawRoundedRect(QRectF(left, top, 15, 11), 2, 2)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(QRectF(left + 7.5, top + 5, 6, 4.5), 1, 1)
        painter.restore()


class LiveProfileCombo(HoverStageCombo):
    """目前持倉's 方案 name, styled like the side panel's subtitle. With one
    方案 holding a position it is plain text: no arrow, no hover, no click.
    With two or more it is a normal drop-down."""

    # Side panel: a 方案's small-window icon in the open list was pressed.
    smallWindowToggled = Signal(str)
    cut_at = Qt.ElideMiddle

    def __init__(self, parent=None):
        self.offers_small_window = False   # set first: the list's event filter asks
        super().__init__(parent)
        self.locked = True
        self.row_height = 24
        self.small_windows = frozenset()   # 方案 shown in their own window now
        self.hover_icon = None
        self.setFocusPolicy(Qt.NoFocus)
        # As wide as the longest 方案 name (plus the arrow), never wider;
        # in a narrow header it may still shrink and cut the name.
        self.setMinimumSize(74, 24)
        self.setMaximumSize(16777215, 24)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)

    def sizeHint(self):
        names = [self.itemText(i) for i in range(self.count())] or [self.currentText()]
        text = max((self.fontMetrics().horizontalAdvance(n) for n in names), default=0)
        return QSize(max(74, text + (12 if self.locked else 34)), self.row_height)

    def set_scale(self, k: float) -> None:
        """側邊持倉大小: the name grows / shrinks with its window."""
        self.row_height = round(24 * k)
        self.setMinimumSize(round(74 * k), self.row_height)
        self.setMaximumSize(16777215, self.row_height)
        size = max(9, round(11 * k))
        self.setStyleSheet(f'QComboBox {{font-size:{size}px;background:transparent;border:0;min-height:0;}}'
                           'QComboBox::drop-down {border:0;width:0;}'
                           'QComboBox::down-arrow {image:none;}')
        self.updateGeometry()

    def offer_small_windows(self) -> None:
        self.offers_small_window = True
        self.setItemDelegate(SmallWindowDelegate(self))
        self.view().viewport().setMouseTracking(True)

    def _icon_at(self, pos):
        """The 方案 whose small-window icon is at this point of the list."""
        view = self.view()
        index = view.indexAt(pos)
        if not index.isValid():
            return None
        rect = view.visualRect(index)
        return index.data(Qt.DisplayRole) if pos.x() >= rect.right() - SmallWindowDelegate.ZONE else None

    def eventFilter(self, watched, event):
        if self.offers_small_window and watched is self.view().viewport():
            kind = event.type()
            if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick,
                        QEvent.MouseMove):
                name = self._icon_at(event.position().toPoint())
                if kind == QEvent.MouseMove:
                    if name != self.hover_icon:
                        self.hover_icon = name
                        self.view().viewport().update()
                        if name:
                            QToolTip.showText(event.globalPosition().toPoint(),
                                              '收起它的小視窗' if name in self.small_windows else '另外開一個小視窗',
                                              self.view().viewport())
                        else:
                            QToolTip.hideText()
                elif name is not None:
                    # Never chooses the row: only its window opens / closes.
                    if kind == QEvent.MouseButtonRelease:
                        self.hidePopup()
                        self.smallWindowToggled.emit(name)
                    return True
            elif kind == QEvent.Leave and self.hover_icon is not None:
                self.hover_icon = None
                self.view().viewport().update()
        return super().eventFilter(watched, event)

    def show_payload(self, value, active_name: str) -> None:
        """Same 方案 list / choice on the main screen, side panel and phone."""
        from PySide6.QtCore import QSignalBlocker
        value = value or {}
        name = value.get('profile') or active_name
        choices = list(value.get('choices') or [])
        items = choices if name in choices else [name] + choices
        with QSignalBlocker(self):
            if [self.itemText(i) for i in range(self.count())] != items:
                self.clear()
                self.addItems(items)
            self.setCurrentText(name)
        self.set_locked(len(choices) < 2)
        self.updateGeometry()                 # width follows the names

    def set_locked(self, locked: bool) -> None:
        self.locked = bool(locked)
        self.setCursor(Qt.ArrowCursor if self.locked else Qt.PointingHandCursor)
        self.update()

    # Side 目前持倉: presses go to the panel so the name can be dragged too;
    # a click without moving opens the list there (see SideQuickPanel).
    drag_passthrough = False

    def mousePressEvent(self, event):
        if self.drag_passthrough:
            event.ignore()
            return
        if not self.locked:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self.drag_passthrough:
            event.ignore()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self.drag_passthrough:
            event.ignore()
            return
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event):
        event.ignore()      # as gui.ChevronCombo: a closed list is not changed by the wheel

    def paintEvent(self, event):
        if not self.locked:
            return super().paintEvent(event)
        painter = QPainter(self)
        text = self.fontMetrics().elidedText(self.currentText(), self.cut_at, self.width() - 8)
        painter.setPen(QColor('#b8a8d5'))
        painter.drawText(QRectF(4, 0, self.width() - 4, self.height()), Qt.AlignVCenter | Qt.AlignLeft, text)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def showPopup(self):
        # The list delegate also reserves space for its selection indicator.
        room = 48 + (SmallWindowDelegate.ZONE if self.offers_small_window else 0)
        width = max((self.view().fontMetrics().horizontalAdvance(self.itemText(i)) + room
                     for i in range(self.count())), default=self.width())
        self.view().setMinimumWidth(max(self.width(), width))
        super().showPopup()

    def hidePopup(self):
        super().hidePopup()
        self.clearFocus()
        self.update()
