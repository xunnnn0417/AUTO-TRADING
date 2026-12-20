"""Execute the phone's actual live-position JavaScript in strict mode."""
import json
import unittest

from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

from trading_helper.remote_mobile import ASSETS


class MobileLiveRenderingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.engine = QJSEngine()
        setup = self.engine.evaluate('''
            "use strict";
            var elements = {}, drawn = [];
            var gradient = {addColorStop() {}};
            var context = {
                setTransform() {}, clearRect() {}, beginPath() {}, roundRect() {}, rect() {},
                fill() {}, fillRect() {}, moveTo() {}, lineTo() {}, stroke() {}, arc() {},
                createLinearGradient() { return gradient; }, createRadialGradient() { return gradient; },
                measureText(s) { return {width: String(s).length * 6}; },
                fillText(s) { drawn.push(String(s)); }
            };
            function element(id) {
                if (!elements[id]) elements[id] = {
                    style: {}, options: [], hidden: false, textContent: "",
                    clientWidth: 300, offsetWidth: 45, width: 0, height: 0,
                    getContext() { return context; },
                    classList: {add(){}, remove(){}, toggle(){}},
                    parentElement: {classList: {toggle(){}}},
                    replaceChildren(...items) { this.options = items; }
                };
                return elements[id];
            }
            var document = {
                getElementById: element,
                querySelector: element,
                createElement: function() { return {value: "", textContent: ""}; }
            };
            var $ = id => document.getElementById(id);
            var state = {
                live_profile: "Exam", live_choices: ["Exam", "Funded"],
                live_closed: null
            };
        ''')
        self.assertFalse(setup.isError(), setup.toString())
        script = ASSETS["/app.js"][1]
        renderer = script[script.index("function lpMoney(v)"):script.index("var pip=")]
        loaded = self.engine.evaluate('"use strict";\n' + renderer)
        self.assertFalse(loaded.isError(), loaded.toString())

    def render(self, state):
        result = self.engine.evaluate("drawn.length = 0; renderLive(" + json.dumps(state) + ");")
        self.assertFalse(result.isError(), result.toString())

    def drawn(self):
        return json.loads(self.engine.evaluate("JSON.stringify(drawn)").toString())

    @staticmethod
    def position():
        return {
            "external": {"tp": 50, "sl": -35, "pnl": 12},
            "internal": {"tp": 30, "sl": -22, "pnl": -4},
            "x": 0.6, "zero": 0.4, "sl_price": 2320, "tp_price": 2340,
            "entry_price": 2330, "price": 2331,
        }

    def test_two_sided_position_renders_and_keeps_profile_choices(self):
        self.render(self.position())
        # The desktop picture is painted: big +$12 (cents apart), 場內 row too.
        # QJSEngine may omit the browser's Intl fractional-digit formatting.
        self.assertIn("+$12", self.drawn())
        self.assertIn("盈虧 ", self.drawn())
        self.assertEqual(self.engine.evaluate('$("lpCanvas").style.height').toString(), "158px")
        self.assertEqual(self.engine.evaluate('$("lpProfile").options.length').toInt(), 2)
        self.assertFalse(self.engine.evaluate('$("lpProfile").disabled').toBool())

    def test_one_sided_position_renders_and_hides_the_second_row(self):
        self.render(dict(self.position(), internal=None, top_role="internal"))
        self.assertIn("場內｜多", self.drawn())
        self.assertNotIn("盈虧 ", self.drawn())   # no second row with one real side
        self.assertEqual(self.engine.evaluate('$("lpCanvas").style.height').toString(), "128px")

    def test_live_updates_can_transition_between_position_states(self):
        self.render(self.position())
        self.render(None)
        self.assertTrue(self.engine.evaluate('$("livePnl").hidden').toBool())
        self.render({"no_quote": True, "top_role": "internal"})
        self.assertFalse(self.engine.evaluate('$("livePnl").hidden').toBool())
        self.render(dict(self.position(), internal=None, top_role="internal"))
        self.render(self.position())
        self.assertIn("盈虧 ", self.drawn())


class MobilePipMetadataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.engine = QJSEngine()
        self.engine.evaluate('''
            var state = null, pip = {video: null};
            var navigator = {mediaSession: {metadata: null}};
            function MediaMetadata(value) { Object.assign(this, value); }
            var window = {MediaMetadata: MediaMetadata};
            function pipSilentSync() {}
            function pipActive() { return false; }
        ''')
        script = ASSETS["/app.js"][1]
        metadata = script[script.index("function pipArtProbe()"):script.index("function pipLiveEdge()")]
        loaded = self.engine.evaluate('"use strict";\n' + metadata)
        self.assertFalse(loaded.isError(), loaded.toString())

    def update(self, position, profile="Funded"):
        value = {"live_pnl": position, "live_profile": profile}
        result = self.engine.evaluate("state=" + json.dumps(value) + ";pipMeta();")
        self.assertFalse(result.isError(), result.toString())
        metadata = self.engine.evaluate("JSON.stringify(navigator.mediaSession.metadata)")
        return json.loads(metadata.toString())

    def test_single_position_initializes_lock_screen_artwork(self):
        position = dict(MobileLiveRenderingTests.position(), internal=None, top_role="internal")
        metadata = self.update(position)
        self.assertIsNotNone(metadata)
        self.assertEqual(metadata["title"], "場內 +$12.00")
        self.assertIn("Funded", metadata["artist"])
        self.assertTrue(metadata["artwork"][0]["src"].startswith("data:image/png;base64,"))

    def test_missing_quote_still_initializes_artwork(self):
        metadata = self.update({"no_quote": True, "top_role": "internal"})
        self.assertIsNotNone(metadata)
        self.assertIn("沒有 MT5 報價", metadata["title"])
        self.assertTrue(metadata["artwork"])

    def test_switch_to_single_updates_text_without_replacing_artwork(self):
        first = self.update(MobileLiveRenderingTests.position(), "Exam")
        self.engine.evaluate("var firstMetadata=navigator.mediaSession.metadata;")
        second = self.update(dict(MobileLiveRenderingTests.position(), internal=None), "Funded")
        self.assertEqual(second["title"], "場外 +$12.00")
        self.assertIn("Funded", second["artist"])
        self.assertEqual(first["artwork"], second["artwork"])
        self.assertTrue(self.engine.evaluate("firstMetadata===navigator.mediaSession.metadata").toBool())

    def test_no_position_keeps_lock_screen_artwork(self):
        metadata = self.update(None)
        self.assertEqual(metadata["title"], "目前沒有持倉")
        self.assertTrue(metadata["artwork"])


class MobilePipFollowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.engine = QJSEngine()
        self.engine.evaluate('''
            var state = {live_profile: "Exam"}, edge = 10, active = true;
            var draws = 0, metadataUpdates = 0;
            var pip = {video: {dataset: {hls: "same-stream"}, currentTime: 4,
                seekable: {length: 1, end() {return edge;}}}};
            function pipDraw() {draws++;}
            function pipMeta() {metadataUpdates++;}
            function pipActive() {return active;}
        ''')
        script = ASSETS["/app.js"][1]
        loaded = self.engine.evaluate(script[script.index("function pipSync()"):script.index("function pipUseStream(v)")])
        self.assertFalse(loaded.isError(), loaded.toString())

    def evaluate(self, code):
        result = self.engine.evaluate(code)
        self.assertFalse(result.isError(), result.toString())
        return result

    def test_profile_switch_catches_up_and_follows_new_segments(self):
        # Catches up to 4 s behind the newest picture (PIP_BEHIND), not right
        # to it: a thin buffer made iOS pause the PiP (2026-12-14).
        self.evaluate('pipSync();state.live_profile="Funded";pipSync();')
        self.assertEqual(self.evaluate('pip.video.currentTime').toNumber(), 6)
        self.evaluate('edge=11;pipCatchUp();')
        self.assertEqual(self.evaluate('pip.video.currentTime').toNumber(), 7)
        self.assertEqual(self.evaluate('pip.video.dataset.hls').toString(), "same-stream")
        self.assertEqual(self.evaluate('draws').toInt(), 2)

    def test_normal_ticks_do_not_seek_or_extend_catch_up_window(self):
        self.evaluate('pipSync();pipSync();')
        self.assertEqual(self.evaluate('pip.video.currentTime').toNumber(), 4)
        self.evaluate('state.live_profile="Funded";pipSync();pip.catchUpUntil=Date.now()-1;pip.video.currentTime=4;pipSync();pipCatchUp();')
        self.assertEqual(self.evaluate('pip.video.currentTime').toNumber(), 4)

    def test_same_profile_closure_catches_up_without_changing_stream(self):
        self.evaluate('state.live_pnl={price:10};pipSync();state.live_pnl=null;state.live_closed={ticket:"T1",outcome:"tp"};pipSync();')
        self.assertEqual(self.evaluate('pip.video.currentTime').toNumber(), 6)
        self.assertEqual(self.evaluate('pip.video.dataset.hls').toString(), "same-stream")

    def test_closed_balance_result_catches_up_once(self):
        self.evaluate('state.live_closed={ticket:"T1",balance:""};pipSync();state.live_closed.balance="53000";pipSync();')
        self.assertEqual(self.evaluate('pip.video.currentTime').toNumber(), 6)
        self.evaluate('pip.catchUpUntil=0;pip.video.currentTime=4;pipSync();')
        self.assertEqual(self.evaluate('pip.video.currentTime').toNumber(), 4)

    def test_catch_up_does_not_rewind_or_seek_inactive_video(self):
        self.evaluate('pipSync();state.live_profile="Funded";pipSync();pip.video.currentTime=9.5;pipCatchUp();')
        self.assertEqual(self.evaluate('pip.video.currentTime').toNumber(), 9.5)
        self.evaluate('active=false;pip.video.currentTime=4;pipCatchUp();')
        self.assertEqual(self.evaluate('pip.video.currentTime').toNumber(), 4)


class MobilePipRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.engine=QJSEngine()
        self.engine.evaluate('''
            var now=100000, end=10, reloads=0, plays=0, seeks=0;
            Date.now=()=>now;
            var document={hidden:false},state={pip_stream:"live"};
            var pip={video:{dataset:{hls:"live"},currentTime:4,paused:false,
                seekable:{length:1,end:()=>end},play:()=>{plays++;return {catch(){}};}}};
            function pipDraw(){}function pipMeta(){}function pipActive(){return true;}
            function pipUseStream(v){reloads++;v.dataset.hls=state.pip_stream;}
            function pipLiveEdge(){seeks++;pip.video.currentTime=end-1.5;}
        ''')
        script=ASSETS['/app.js'][1]
        helpers=script[script.index('function pipSync()'):script.index('function pipUseStream(v)')]
        resume=script[script.index('function pipResume()'):script.index('["visibilitychange","pageshow","focus"]')]
        result=self.engine.evaluate(helpers+resume)
        self.assertFalse(result.isError(),result.toString())

    def runjs(self,code):
        result=self.engine.evaluate(code)
        self.assertFalse(result.isError(),result.toString())
        return result

    def test_stalled_video_seeks_before_reloading(self):
        self.runjs('pipWatch();now+=7000;pipWatch();')
        self.assertEqual(self.runjs('seeks').toInt(),1)
        self.assertEqual(self.runjs('reloads').toInt(),0)

    def test_still_stalled_at_live_edge_reloads_same_player_once(self):
        self.runjs('pip.video.currentTime=9;pipWatch();now+=7000;pipWatch();pipWatch();')
        self.assertEqual(self.runjs('reloads').toInt(),1)
        self.assertEqual(self.runjs('pip.video.dataset.hls').toString(),'live')

    def test_healthy_return_does_not_reload(self):
        self.runjs('pipWatch();now+=100;pipResume();')
        self.assertEqual(self.runjs('reloads').toInt(),0)

    def test_failed_seek_eventually_reloads_instead_of_resetting_progress_clock(self):
        self.runjs('Object.defineProperty(pip.video,"currentTime",{get:()=>4,set:value=>{}});pipLiveEdge=()=>{seeks++;};pipWatch();for(var i=0;i<5;i++){now+=7000;pipWatch();}')
        self.assertGreater(self.runjs('reloads').toInt(),0)
        self.assertLess(self.runjs('reloads').toInt(),5)

    def test_actual_video_progress_clears_the_failed_seek_attempt(self):
        self.runjs('pipWatch();now+=7000;pipWatch();now+=1000;pipWatch();now+=1000;pip.video.currentTime=9;pipWatch();')
        self.assertEqual(self.runjs('reloads').toInt(),0)

    def test_helper_restart_replaces_the_expired_stream_without_page_reload(self):
        self.runjs('state.pip_stream="new-stream";pipResume();pipResume();')
        self.assertEqual(self.runjs('reloads').toInt(),1)
        self.assertEqual(self.runjs('pip.video.dataset.hls').toString(),'new-stream')

    def test_yielded_audio_is_not_restarted_while_hidden(self):
        self.runjs('pipWatch();pip.yielded=true;document.hidden=true;now+=7000;pipResume();pipWatch();')
        self.assertEqual(self.runjs('reloads').toInt(),0)
        self.assertEqual(self.runjs('plays').toInt(),0)
