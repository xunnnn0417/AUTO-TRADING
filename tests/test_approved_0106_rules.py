from decimal import Decimal as D
import unittest
from unittest.mock import patch
from PySide6.QtCore import QEvent,QPointF
from PySide6.QtGui import QEnterEvent
from PySide6.QtWidgets import QApplication
from trading_helper.expected_sl_adjustment import choose_repeat_adjustment, random_repeat_adjustment_range, widened_sl_range
from trading_helper.compact_controls import HoverStageCombo


class ApprovedSlRules(unittest.TestCase):
    def test_random_repeats_are_capped_at_original_minus_two_and_half(self):
        self.assertEqual(random_repeat_adjustment_range(D('-7.5'),D('-9.8')),(D('-10'),D('-7.5')))
        for _ in range(100):
            value=choose_repeat_adjustment(D('-7.5'),D('-9.8'))
            self.assertGreaterEqual(value,D('-10'))
            self.assertGreater(abs(value-D('-9.8')),D('.15'))

    def test_every_slot_excludes_previous_plus_minus_fifteen_cents_inclusively(self):
        class Slot:
            def __init__(self,slot):self.slot=slot
            def randrange(self,count):return self.slot%count
        values={choose_repeat_adjustment(D('-7.5'),D('-8'),rng=Slot(i)) for i in range(300)}
        self.assertTrue(values)
        self.assertFalse(any(D('-8.15')<=v<=D('-7.85') for v in values))
        self.assertIn(D('-8.16'),values)
        self.assertIn(D('-7.84'),values)

    def test_warning_suggestion_is_also_two_and_half(self):
        self.assertEqual(widened_sl_range(D('-7.5')),(D('-10'),D('-7.5')))


class InstantNameTooltip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def test_sidebar_opt_in_shows_native_tooltip_on_enter_without_a_timer(self):
        combo=HoverStageCombo();combo.instant_name_tooltip=True
        combo.addItem('Long profile name that is definitely elided')
        with patch('trading_helper.compact_controls.QToolTip.showText') as show:
            combo.enterEvent(QEnterEvent(QPointF(1,1),QPointF(1,1),QPointF(1,1)))
        show.assert_called_once()
        self.assertEqual(show.call_args.args[1],combo.currentText())
        with patch('trading_helper.compact_controls.QToolTip.hideText') as hide:
            combo.leaveEvent(QEvent(QEvent.Leave))
        hide.assert_called_once()
        combo.deleteLater()

    def test_open_list_items_show_their_full_name_at_once(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QMouseEvent
        def move(combo,row):
            view=combo.view();point=view.visualRect(view.model().index(row,0)).center()
            event=QMouseEvent(QEvent.MouseMove,QPointF(point),QPointF(view.viewport().mapToGlobal(point)),
                              Qt.NoButton,Qt.NoButton,Qt.NoModifier)
            return combo.eventFilter(view.viewport(),event)
        names=['測試','Lark_50k_考試','Lark_50k_真金']
        for instant in (True,False):
            with self.subTest(instant=instant):
                combo=HoverStageCombo();combo.instant_name_tooltip=instant;combo.hide_current_in_list=True
                combo.addItems(names)
                for i,name in enumerate(names):combo.setItemData(i,name,Qt.ToolTipRole)
                combo.show();combo.showPopup();self.app.processEvents()
                with patch('trading_helper.compact_controls.QToolTip.showText') as show:
                    move(combo,1);move(combo,1)      # same item: shown once
                    move(combo,2)
                    self.assertEqual([c.args[1] for c in show.call_args_list],
                                     names[1:] if instant else [])
                with patch('trading_helper.compact_controls.QToolTip.hideText') as hide:
                    combo.hidePopup()
                self.assertEqual(hide.called,instant)
                combo.deleteLater()
