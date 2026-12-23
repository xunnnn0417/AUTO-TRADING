"""Run the phone's actual recovery helpers without sockets or desktop actions."""
import unittest

from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

from trading_helper.remote_mobile import ASSETS


class MobileReconnectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.engine = QJSEngine()
        self.evaluate('''
            var now=10000; Date.now=()=>now;
            var state={profile:'Exam',stage:'One'}, seen=9500;
            var socketFresh=true, probeAt=0, pairingRequired=false;
            var connecting=false, dirty={}, draftContext='', draftNeedsReview=false;
            var heldDrafts=new Map(), inFlightDraft=null, draftTimer=null;
            var healthCalls=0, retries=0, closes=0, connects=0, messages=[];
            var connectingAt=0, tries=0, lostWhy='open', retryDelay=500;
            var WebSocket={OPEN:1};
            var socket={readyState:1,send(m){messages.push(JSON.parse(m));},close(){closes++;}};
            var document={hidden:false};
            function pipActive(){return false;}
            function health(){healthCalls++;}
            function retryConnection(){retries++;}
            function connect(){connects++;connecting=true;connectingAt=now;probeAt=0;tries++;}
            function clearTimeout(){}
        ''')
        script = ASSETS['/app.js'][1]
        self.evaluate(script[script.index('function connected()'):script.index('function disable()')])

    def evaluate(self, code):
        value = self.engine.evaluate(code)
        self.assertFalse(value.isError(), value.toString())
        return value

    def test_socket_and_pong_are_not_ready_until_a_full_snapshot(self):
        self.evaluate('socketFresh=false;')
        self.assertFalse(self.evaluate('connected()').toBool())
        self.evaluate('socketFresh=true;')
        self.assertTrue(self.evaluate('connected()').toBool())

    def test_suspended_open_socket_is_probed_before_it_is_closed(self):
        self.evaluate('seen=1000;connectionTick();')
        self.assertEqual(self.evaluate('closes').toInt(), 0)
        self.assertEqual(self.evaluate('messages.length').toInt(), 1)
        self.assertEqual(self.evaluate('messages[0].type').toString(), 'ping')
        self.assertFalse(self.evaluate('connected()').toBool())
        self.evaluate('now+=1500;connectionTick();')
        self.assertEqual(self.evaluate('messages.length').toInt(), 1)
        self.assertEqual(self.evaluate('connects').toInt(), 0)
        # No answer for 5 s: replaced (an iPhone may never report a close()).
        self.evaluate('now+=3500;connectionTick();')
        self.assertEqual(self.evaluate('connects').toInt(), 1)
        self.assertEqual(self.evaluate('lostWhy').toString(), 'silent')

    def test_a_step_that_hangs_is_replaced_by_itself(self):
        # 使用者 2026-12-22: after a refresh 重新連線 had to be pressed.
        self.evaluate('socket=null;connecting=true;connectingAt=now;tries=1;now+=7900;connectionTick();')
        self.assertEqual(self.evaluate('connects').toInt(), 0)      # 6 s limit of its own + 2 s
        self.evaluate('now+=200;connectionTick();')
        self.assertEqual(self.evaluate('connects').toInt(), 1)
        self.assertEqual(self.evaluate('lostWhy').toString(), 'stuck')

    def test_coming_back_to_the_page_reconnects_at_once(self):
        self.evaluate('socket=null;retryDelay=3000;connectionTick(true);')
        self.assertEqual(self.evaluate('connects').toInt(), 1)
        self.assertEqual(self.evaluate('retryDelay').toInt(), 500)
        # A step left hanging while away is not waited for either.
        self.evaluate('now+=2600;connectionTick(true);')
        self.assertEqual(self.evaluate('connects').toInt(), 2)

    def test_a_slow_line_gets_more_time_with_every_try(self):
        limits = [self.evaluate(f'tries={n};stepLimit()').toInt() for n in (1, 2, 3, 9)]
        self.assertEqual(limits, [6000, 8000, 10000, 10000])

    def test_foreground_resume_requires_a_snapshot_and_does_not_duplicate_probe(self):
        self.evaluate('connectionTick(true);connectionTick(true);')
        self.assertFalse(self.evaluate('connected()').toBool())
        self.assertEqual(self.evaluate('messages.length').toInt(), 1)

    def test_background_without_pip_does_not_start_reconnect_loops(self):
        self.evaluate('document.hidden=true;socket=null;connectionTick();')
        self.assertEqual(self.evaluate('retries').toInt(), 0)

    def test_unsent_draft_survives_and_needs_review_on_the_same_profile(self):
        self.evaluate("draftContext=draftKey(state);dirty={internal_balance:'54321'};retainDraft();restoreDraft(state);")
        self.assertEqual(self.evaluate('dirty.internal_balance').toString(), '54321')
        self.assertTrue(self.evaluate('draftNeedsReview').toBool())

    def test_recovered_draft_does_not_overwrite_another_profile_or_stage(self):
        self.evaluate("draftContext=draftKey(state);dirty={daily_pnl:'321'};retainDraft();state={profile:'Funded',stage:'One'};restoreDraft(state);")
        self.assertEqual(self.evaluate('Object.keys(dirty).length').toInt(), 0)
        self.evaluate("state={profile:'Exam',stage:'Two'};restoreDraft(state);")
        self.assertEqual(self.evaluate('Object.keys(dirty).length').toInt(), 0)
        self.evaluate("state={profile:'Exam',stage:'One'};restoreDraft(state);")
        self.assertEqual(self.evaluate('dirty.daily_pnl').toString(), '321')

    def test_failed_older_draft_never_replaces_a_newer_local_edit(self):
        self.evaluate("draftContext=draftKey(state);dirty={internal_balance:'55000'};retainDraft({internal_balance:'51000'},draftContext);restoreDraft(state);")
        self.assertEqual(self.evaluate('dirty.internal_balance').toString(), '55000')
