"""Closed results never hide another profile's live position. Offline only."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
from trading_helper import gui
import test_compact_followup_controls as fixtures


class MultiProfileClosedCardTests(unittest.TestCase):
    setUp = fixtures.CompactFollowUpControlsTests.setUp
    tearDown = fixtures.CompactFollowUpControlsTests.tearDown

    @classmethod
    def setUpClass(cls):
        cls.qtapp = QApplication.instance() or QApplication([])

    def emit_live(self, name, names, price=10):
        state = dict(external=dict(sl=-35, tp=50, pnl=12), internal=dict(sl=-22, tp=30, pnl=-4),
                     x=.6, zero=.4, sl_price=5, tp_price=25, entry_price=10, price=price)
        self.w._on_live_raw({'profile': name, 'choices': names,
                             'state': state if name in names else None})

    def close_profile(self, name, ticket):
        with patch.object(self.w, '_after_close_update'), \
             patch.object(self.w, '_after_close_background'), \
             patch.object(gui.QTimer, 'singleShot') as later:
            self.w._live_pnl_closed({'profile': name, 'ticket': ticket, 'outcome': 'tp'})
        return [c.args[-1] for c in later.call_args_list
                if c.args[0] == gui.AFTER_CLOSE_CARD_SECONDS * 1000]

    def test_closed_a_and_live_b_stay_selectable_and_b_keeps_quotes(self):
        a = self.w.profiles.active_name
        self.emit_live(a, [a, 'B'])
        self.emit_live('B', [a, 'B'], 20)
        self.w.set_live_preference('B')
        self.close_profile(a, 1)
        self.emit_live('B', ['B'], 21)
        value = self.w.live_pnl_payload
        self.assertEqual(value['profile'], 'B')
        self.assertEqual(value['state']['price'], 21)
        self.assertEqual(set(value['choices']), {a, 'B'})
        self.assertFalse(self.w.live_pnl_profile.locked)
        self.w.set_live_preference(a)
        self.assertIsNone(self.w.live_pnl_payload['state'])
        self.assertEqual(self.w.shown_after_close_card()['ticket'], 1)
        self.w.set_live_preference('B')
        self.assertEqual(self.w.live_pnl_payload['state']['price'], 21)
        self.assertIsNone(self.w.shown_after_close_card())
        self.w.set_live_preference(a)
        self.assertEqual(self.w.shown_after_close_card()['ticket'], 1)

    def test_two_closures_keep_both_results_and_expire_independently(self):
        a = self.w.profiles.active_name
        self.emit_live(a, [a, 'B'])
        first = self.close_profile(a, 1)
        self.emit_live('B', ['B'])
        self.close_profile('B', 2)
        self.emit_live('B', [])
        for name, ticket in [(a, 1), ('B', 2)]:
            self.w.set_live_preference(name)
            self.assertEqual(self.w.shown_after_close_card()['ticket'], ticket)
        first[0]()
        self.assertEqual(self.w.shown_after_close_card()['ticket'], 2)
        self.assertNotIn(a, self.w.live_pnl_payload['choices'])

    def test_new_position_only_clears_its_own_old_card(self):
        a = self.w.profiles.active_name
        self.emit_live(a, [a, 'B'])
        self.close_profile(a, 1)
        self.emit_live('B', ['B'])
        self.close_profile('B', 2)
        self.emit_live('B', [])
        self.emit_live('B', ['B'], 30)
        self.w.set_live_preference(a)
        self.assertEqual(self.w.shown_after_close_card()['ticket'], 1)
        self.w.set_live_preference('B')
        self.assertIsNone(self.w.shown_after_close_card())
        self.assertEqual(self.w.live_pnl_payload['state']['price'], 30)

    def test_old_expiry_cannot_remove_replacement_card(self):
        a = self.w.profiles.active_name
        self.emit_live('B', ['B'])
        first = self.close_profile(a, 1)
        self.close_profile(a, 3)
        first[0]()
        self.w.set_live_preference(a)
        self.assertEqual(self.w.shown_after_close_card()['ticket'], 3)

    def test_background_result_does_not_change_a_different_visible_card(self):
        a = self.w.profiles.active_name
        self.emit_live('B', ['B'])
        self.close_profile(a, 1)
        self.close_profile('B', 2)
        self.w.set_live_preference('B')
        with patch.object(self.w, '_after_close_notice'), patch.object(self.w, '_mark_day'):
            self.w._after_close_background_done({'profile': a, 'kind': 'done', 'value': '50200'})
        self.w.set_live_preference(a)
        self.assertEqual(self.w.shown_after_close_card()['balance'], '')
        self.w.set_live_preference('B')
        self.assertEqual(self.w.shown_after_close_card()['balance'], '')

    def test_sidebar_uses_the_same_choices_and_selected_card(self):
        a = self.w.profiles.active_name
        self.emit_live(a, [a, 'B'])
        self.close_profile(a, 1)
        self.emit_live('B', ['B'], 21)
        with patch('trading_helper.calendar_events.EconomicCalendar.refresh'):
            self.w.toggle_side_panel(True)
        panel = self.w.side_panel
        self.w.set_live_preference(a)
        self.assertEqual(panel.live_bar.closed['ticket'], 1)
        self.assertFalse(panel.live_profile.locked)
        self.w.set_live_preference('B')
        self.assertIsNone(panel.live_bar.closed)
        self.assertEqual(panel.live_bar.state['price'], 21)
        self.assertEqual(panel.live_profile.currentText(), 'B')

    def test_rename_carries_card_and_its_expiry_to_new_name(self):
        a = self.w.profiles.active_name
        self.emit_live('B', ['B'])
        expiry = self.close_profile(a, 1)[0]
        self.w._follow_profile_rename(a, 'Renamed')
        self.w.set_live_preference('Renamed')
        self.assertEqual(self.w.shown_after_close_card()['profile'], 'Renamed')
        expiry()
        self.assertNotIn('Renamed', self.w.live_pnl_payload['choices'])

    def test_switching_active_profile_starts_the_visible_last_card_countdown(self):
        a = self.w.profiles.active_name
        self.emit_live(a, [])
        self.assertEqual(self.close_profile(a, 1), [])
        with patch.object(self.w, 'profiles', SimpleNamespace(active_name='B')), \
             patch.object(gui.QTimer, 'singleShot') as later:
            self.w._after_close_user_action()
        callbacks = [c.args[-1] for c in later.call_args_list
                     if c.args[0] == gui.AFTER_CLOSE_CARD_SECONDS * 1000]
        self.assertEqual(len(callbacks), 1)
        callbacks[0]()
        self.assertIsNone(self.w.shown_after_close_card())
