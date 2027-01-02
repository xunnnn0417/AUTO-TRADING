"""The small movements on the phone page (2027-01-01): the two lines of an
entry / 平倉, the result going into the balance, the price dot, the
connection line. What must hold: the last picture is the same with and
without them, they end by themselves, and nothing waits for them."""
import json
import re
import unittest
from dataclasses import replace
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

from tests import test_mobile_remote as remote
from tests.test_progress_ruler import sheet_values
from trading_helper import fill_progress, progress_ruler
from trading_helper.progress_ruler import calculate_ruler_from_sheet, render_mobile_ruler, render_mobile_ruler_way
from trading_helper.remote_control import MobileServer
from trading_helper.remote_mobile import ASSETS, CSS
from trading_helper.remote_ui import RemoteController

SCRIPT = ASSETS["/app.js"][1]
HTML = ASSETS["/"][1]

# A page just big enough: elements, a clock that only moves when told to.
PAGE = r'''
"use strict";
var clock=1000,timers=[],frames=[],serial=0,drawn=0,rects={},state={motion:true},pairingRequired=false,rulerSignature="",asked=[];
var Date={now(){return clock;}},performance={now(){return clock;}};
function setTimeout(f,ms){timers.push({id:++serial,f,at:clock+(ms||0)});return serial;}
function clearTimeout(id){timers=timers.filter(t=>t.id!==id);}
function requestAnimationFrame(f){frames.push({id:++serial,f});return serial;}
function cancelAnimationFrame(id){frames=frames.filter(t=>t.id!==id);}
function run(ms){const end=clock+ms;while(clock<end){clock+=10;const due=timers.filter(t=>t.at<=clock);timers=timers.filter(t=>t.at>clock);due.forEach(t=>t.f());const now=frames;frames=[];now.forEach(t=>t.f());}}
var gradient={addColorStop(){}};
function context(c){return {canvas:c,dots:[],setTransform(){},clearRect(){},fillRect(){},beginPath(){},roundRect(){},rect(){},fill(){},moveTo(){},lineTo(){},stroke(){},
 arc(x,y,r){if(r===5)c.dot=x;},createLinearGradient(){return gradient;},createRadialGradient(){return gradient;},measureText(s){return {width:String(s).length*6};},fillText(){},drawImage(){drawn++;}};}
function make(cls){const names=new Set(String(cls||"").split(" ").filter(Boolean)),e={style:{setProperty(){}},dataset:{},hidden:false,textContent:"",children:[],attrs:{},clientWidth:358,offsetWidth:45,width:0,height:0,complete:true,naturalWidth:680,naturalHeight:330,
 classList:{add(...n){n.forEach(x=>names.add(x));},remove(...n){n.forEach(x=>names.delete(x));},contains(n){return names.has(n);},toggle(n,on){if(on===undefined)on=!names.has(n);on?names.add(n):names.delete(n);return on;}},
 getContext(){return this.ctx||(this.ctx=context(this));},getBoundingClientRect(){return {left:10,top:20,width:100,height:20};},setAttribute(k,v){this.attrs[k]=v;},animate(f,o){this.played=o.duration;},
 append(x){this.children.push(x);x.parentElement=this;},remove(){if(this.parentElement)this.parentElement.children=this.parentElement.children.filter(x=>x!==this);},querySelectorAll(){return [];},querySelector(){return make();},addEventListener(){},replaceChildren(){}};
 Object.defineProperty(e,"className",{get(){return [...names].join(" ");},set(v){names.clear();String(v).split(" ").filter(Boolean).forEach(x=>names.add(x));}});return e;}
var elements={},document={hidden:false,getElementById(id){if(!elements[id]){elements[id]=make();elements[id].parentElement=make();}return elements[id];},createElement(){return make();},addEventListener(){},body:make()};
var $=id=>document.getElementById(id);
function node(tag,text,cls){const e=make(cls);if(text!==undefined)e.textContent=text;return e;}
function Image(){const e=make();Object.defineProperty(e,"src",{set(v){asked.push(v);}});return e;}
function row(role){const e=make("fps"),strong=make(),em=make();e.dataset.role=role;e.querySelector=s=>s==="em"?em:strong;e.strong=strong;e.em=em;return e;}
var rows=[row("internal"),row("external")],lines=[make(),make()];
$("fillProgress").hidden=true;$("fpPair").hidden=true;$("fpPair").querySelectorAll=s=>s==="i"?lines:rows;
function drawRuler(value,version){rulerSignature=value?version:rulerSignature;$("ruler").hidden=!value;}
function health(){}
function getComputedStyle(e){return {color:e.style.color||"green"};}
function look(){const b=$("fillProgress");return b.hidden?"gone":b.classList.contains("out")?"going":b.classList.contains("two")?"lines":"list";}
function bits(){return [$("trade").children.length,$("ruler").parentElement.children.length,frames.length,timers.length].join();}
'''


def piece(start, end):
    return SCRIPT[SCRIPT.index(start):SCRIPT.index(end, SCRIPT.index(start))]


class PageTests(unittest.TestCase):
    PARTS = (("let pairUp=null", "function lpBar("), ("function lpBar(", "if(typeof addEventListener"),
             ("const RULER_WAY", "const newsOpen"), ("let linkLost=0", "document.addEventListener(\"visibilitychange\",()=>{if(document.hidden)cashStop"))

    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.engine = QJSEngine()
        self.js(PAGE)
        self.js('"use strict";' + "\n".join(piece(*part) for part in self.PARTS))

    def js(self, text):
        value = self.engine.evaluate(text)
        self.assertFalse(value.isError(), value.toString())
        return value.toVariant()

    def card(self, state, steps=None):
        self.js(f"renderFill({json.dumps(steps)},{json.dumps(state)})")

    def lines(self):
        return self.js('lines.map(l=>l.hidden?"-":l.style.transform).join(" ")')


def steps(kind, roles, *names, **more):
    """What the computer sends, one after the other (the real thing)."""
    fill_progress.begin(kind, roles, **more)
    sent = [fill_progress.pair()]
    for name in names:
        fill_progress.finish() if name == "over" else fill_progress.notify(name)
        sent.append(fill_progress.pair())
    return json.loads(json.dumps(sent))


BOTH = ("internal", "external")
LOTS = dict(lots={"internal": "0.4", "external": "0.3"}, directions={"internal": "BUY", "external": "SELL"})


class TwoLinesTests(PageTests):
    def test_a_whole_entry_ends_with_both_lines_in_the_middle_and_goes(self):
        sent = steps("enter", BOTH, "form_internal", "form_external", "committed", "entered_internal",
                     "entered_external", "synced", "over", sync=True, **LOTS)
        for state in sent:
            self.card(state)
            self.js("run(300)")
            self.assertEqual(self.js('$("fpSay").textContent'), state["say"])
            self.assertEqual(self.lines(), " ".join(f"scaleX({state['line'][r]:g})" for r in BOTH))
        self.assertEqual(self.lines(), "scaleX(1) scaleX(1)")
        self.assertTrue(self.js('$("fpPair").classList.contains("lock")'))
        self.assertEqual(self.js('rows.map(r=>r.em.textContent+r.strong.textContent).join()'), "做多0.40,做空0.30")
        self.card(None)
        self.js("run(1000)")
        self.assertEqual(self.js("look()"), "gone")

    def test_a_good_end_is_there_long_enough_a_bad_one_goes_at_once(self):
        good = steps("close", BOTH, "committed", "closed_external", "closed_internal", "over")
        self.card(good[-2])
        self.js("run(100)")
        self.card(None)
        self.js("run(400)")
        self.assertEqual(self.js("look()"), "lines")
        self.js("run(400)")
        self.assertEqual(self.js("look()"), "gone")
        self.card(steps("close", BOTH, "committed", "closed_external", "late_internal")[-1])
        self.assertTrue(self.js('lines[0].classList.contains("late")&&rows[0].classList.contains("late")&&$("fpPair").classList.contains("warn")'))
        self.js("run(100)")
        self.card(None)
        self.js("run(200)")
        self.assertEqual(self.js("look()"), "gone")

    def test_an_ended_card_never_stays_by_itself(self):
        last = steps("enter", BOTH, "form_internal", "form_external", "committed", "entered_internal",
                     "entered_external", "over", **LOTS)[-1]
        self.card(last)
        self.js("run(3000)")
        self.assertEqual(self.js("look()"), "gone")
        self.card(last)                 # the same snapshot again: still over
        self.assertEqual(self.js("look()"), "gone")
        self.card(None)                 # LAB opened again: its numbers start anew
        self.card(dict(last, over=False, good=False))
        self.assertEqual(self.js("look()"), "lines")

    def test_one_side_only_is_one_whole_line_without_the_middle(self):
        self.card(steps("enter", ("external",), "form_external")[-1])
        self.assertTrue(self.js('$("fpPair").classList.contains("one")&&$("fpPair").classList.contains("nolot")'))
        self.assertEqual(self.js("rows.map(r=>r.hidden).join()"), "true,false")
        self.assertTrue(self.lines().startswith("- "))

    def test_once_it_is_over_the_page_can_be_pressed_and_a_touch_puts_the_card_away(self):
        sent = steps("close", BOTH, "committed", "closed_external", "late_internal", "over")
        self.card(sent[-2])
        self.assertFalse(self.js('$("fillProgress").classList.contains("over")'))
        self.js('pairSeen()')                        # still going on: stays
        self.assertEqual(self.js("look()"), "lines")
        self.card(sent[-1])
        self.assertTrue(self.js('$("fillProgress").classList.contains("over")'))
        self.js('pairSeen();run(200)')
        self.assertEqual(self.js("look()"), "gone")
        self.card(sent[-1])                                     # sent again: stays away
        self.assertEqual(self.js("look()"), "gone")
        self.card(steps("close", BOTH)[0])                      # the next one covers the page again
        self.assertEqual(self.js("look()"), "lines")
        self.assertFalse(self.js('$("fillProgress").classList.contains("over")'))
        self.assertIn("#fillProgress.over{pointer-events:none}", CSS)
        self.assertIn(".over .fpc{pointer-events:auto}", CSS)

    def test_a_step_of_it_never_makes_a_command_out_of_date(self):
        """As the live numbers: a small message of its own, the revision stays."""
        import time
        sent = []
        fake = SimpleNamespace(LIVE_KEYS=MobileServer.LIVE_KEYS, _last_encoded=None, lease_until=0.0, revision=0,
                               lease="", state=None, sockets={"sock": "phone"}, send=lambda _sock, data: sent.append(data),
                               store=SimpleNamespace(authorized=lambda _d: True, latest=lambda _d: None))
        first, second = steps("close", BOTH, "closed_external")
        MobileServer.publish(fake, dict(phase="就緒", pair=first))
        fake.lease_until, revision = time.monotonic() + 30, fake.revision
        self.assertEqual((sent[-1]["type"], sent[-1]["state"]["pair"]), ("state", first))
        for pair in (second, None):
            MobileServer.publish(fake, dict(phase="就緒", pair=pair))
            self.assertEqual((sent[-1]["type"], sent[-1]["pair"], fake.revision), ("live", pair, revision))
        self.assertIn('if("pair" in message){state.pair=message.pair;renderFill(', SCRIPT)

    def test_a_new_operation_starts_from_the_beginning(self):
        first = steps("enter", BOTH, "form_internal", "form_external", **LOTS)
        self.card(first[-1])
        self.js("run(100)")
        self.js('var starts=[];lines.forEach(l=>{let v="";l.style={set transform(x){starts.push(x);v=x;},get transform(){return v;}};})')
        self.card(steps("close", BOTH)[0])
        self.assertEqual(self.js("starts.slice(0,2).join()"), "scaleX(1),scaleX(1)")     # joined first

    def test_no_movement_when_switched_off_but_the_same_card(self):
        self.js("state.motion=false")
        self.card(steps("enter", BOTH, "form_internal", **LOTS)[-1])
        self.assertTrue(self.js('$("fillProgress").classList.contains("still")'))
        self.assertEqual(self.js("lines[0].style.transition"), "none")
        self.card(None)
        self.assertEqual(self.js("look()"), "gone")

    def test_an_older_computer_or_a_broken_value_shows_the_list(self):
        listed = [{"label": "場內填寫", "done": True}]
        self.js(f"renderFill({json.dumps(listed)},undefined)")
        self.assertEqual(self.js("look()"), "list")
        self.js("renderFill([],undefined)")
        self.assertEqual(self.js("look()"), "gone")
        self.card({"id": 1}, listed)
        self.assertEqual(self.js("look()"), "list")

    def test_only_the_words_are_told_to_a_screen_reader(self):
        self.assertRegex(HTML, r'id="fillProgress" role="status" aria-live="polite" aria-atomic="false"')
        self.assertIn('class="fpt" aria-hidden="true"', HTML)


def live(x, **more):
    return dict(dict(external=dict(direction="SELL", pnl=10.0, sl=-240, tp=270), internal=None, zero=.47, x=x, top_role="external",
                     price=4100.0, entry_price=4100.0, sl_price=4108.0, tp_price=4091.0, to_sl=5, to_tp=5), **more)


class PriceDotTests(PageTests):
    def setUp(self):
        super().setUp()
        self.js('state.live_profile="甲";function lpTexts(){}')     # (the texts need the real card)

    def paint(self, x, **more):
        self.js(f"state.live_pnl={json.dumps(live(x, **more))};lpPaint(state.live_pnl)")
        return self.js('$("lpCanvas").dot')

    def test_it_slides_to_where_it_would_be_painted_and_stops(self):
        self.js("state.motion=false")
        end = self.paint(.8)
        self.js("state.motion=true")
        start = self.paint(.3, sl_price=1)          # other card: at once
        self.assertEqual(self.js("frames.length"), 0)
        self.assertAlmostEqual(self.paint(.8, sl_price=1), start, places=3)
        self.js("run(150)")
        self.assertTrue(start < self.js('$("lpCanvas").dot') < end)
        self.assertEqual(self.js("frames.length"), 1)
        self.js("run(1100)")
        self.assertAlmostEqual(self.js('$("lpCanvas").dot'), end, places=3)
        self.assertEqual(self.js("frames.length"), 0)

    def test_quick_prices_share_one_loop(self):
        self.paint(.3)
        for x in (.4, .35, .5, .45, .6, .55, .7, .2):
            self.paint(x)
            self.js("run(60)")
            self.assertEqual(self.js("frames.length"), 1)
        self.js("run(1100)")
        self.assertEqual(self.js("frames.length"), 0)

    def test_at_once_for_another_position_profile_size_side_or_a_hidden_page(self):
        changes = {"方案": 'state.live_profile="乙"', "size": '$("lpCanvas").clientWidth=300', "hidden": "document.hidden=true",
                   "off": "state.motion=false", "reduced": "var matchMedia=()=>({matches:true})"}
        for name, change in changes.items():
            with self.subTest(name):
                self.setUp()
                self.paint(.3)
                self.js(change)
                self.paint(.8)
                self.assertEqual(self.js("frames.length"), 0)
        for name, more in {"SL": dict(sl_price=4109.0), "entry": dict(entry_price=4101.0), "side": dict(top_role="internal", internal=live(0)["external"])}.items():
            with self.subTest(name):
                self.setUp()
                self.paint(.3)
                self.paint(.5)
                self.js("run(50)")
                self.paint(.8, **more)              # in the middle of a slide
                self.assertEqual(self.js("frames.length"), 0)

    def test_nothing_runs_when_it_did_not_move(self):
        self.paint(.3)
        self.paint(.3)
        self.paint(.301)
        self.assertEqual(self.js("frames.length"), 0)


CARD = dict(profile="甲", ticket="1", balance="")
DONE = dict(CARD, balance="50,400.00")


class BalanceTests(PageTests):
    def setUp(self):
        super().setUp()
        self.js('var num=node("span","+400.00");$("lpClosed").querySelectorAll=()=>[node("span"),num];rulerSignature="old"')

    def show(self, closed, version="old", came="", profile="甲", live_pnl=None):
        self.js("state=%s;renderRuler(state)" % json.dumps(dict(
            motion=True, profile=profile, live_pnl=live_pnl, live_closed=closed, ruler="ruler.png", ruler_revision=version, ruler_from=came)))

    def test_after_a_close_it_goes_there_once_and_nothing_is_left(self):
        self.show(CARD)
        self.show(DONE, "new", "old")
        self.assertEqual(self.js("bits()").split(",")[:2], ["1", "1"])
        self.assertEqual(self.js("asked.join()"), "/api/ruler-way.png?v=new&from=old")
        self.js("run(700)")
        self.assertGreater(self.js("drawn"), 1)
        self.js("run(500)")
        self.assertEqual(self.js("bits()"), "0,0,0,0")
        self.show(DONE, "new", "old")
        self.assertEqual(self.js("bits()"), "0,0,0,0")

    def test_never_for_anything_but_a_close_seen_here(self):
        cases = {"seen with its balance": [dict(closed=DONE, version="new", came="old")],
                 "live number": [dict(closed=CARD), dict(closed=DONE, version="new", came="old", live_pnl={"x": 1})],
                 "another 方案": [dict(closed=CARD), dict(closed=dict(DONE, profile="乙"), version="new", came="old", profile="乙")],
                 "not the 方案 on the page": [dict(closed=CARD, profile="乙"), dict(closed=DONE, version="new", profile="乙")],
                 "another trade": [dict(closed=CARD), dict(closed=dict(DONE, ticket="2"), version="new", came="old")]}
        for name, shown in cases.items():
            with self.subTest(name):
                self.setUp()
                for one in shown:
                    self.show(**one)
                self.assertEqual(self.js("bits()"), "0,0,0,0")
                self.assertEqual(self.js("asked.length"), 0)

    def test_another_picture_in_the_middle_ends_it(self):
        self.show(CARD)
        self.show(DONE, "new", "old")
        self.js("run(200)")
        self.show(dict(DONE, profile="乙"), "other", "", "乙")
        self.assertEqual(self.js("bits()"), "0,0,0,0")

    def test_without_the_strip_the_new_picture_is_simply_there(self):
        self.js("var real=Image;Image=function(){const e=real();e.naturalWidth=0;return e;}")
        self.show(CARD)
        self.show(DONE, "new", "old")
        self.js("run(560)")
        self.assertEqual(self.js("bits()"), "0,0,0,0")

    def test_a_ruler_of_which_more_changed_is_not_slid(self):
        self.show(CARD)
        self.show(DONE, "new", "")
        self.assertEqual(self.js("bits()").split(",")[:2], ["1", "0"])      # the number only
        self.js("run(700)")
        self.assertEqual(self.js("bits()"), "0,0,0,0")


class ConnectionLineTests(PageTests):
    def test_the_words_wait_for_four_seconds(self):
        self.assertFalse(self.js("showLink(true)"))
        self.assertTrue(self.js("showLink(false)"))
        self.assertTrue(self.js('$("link").classList.contains("off")'))
        self.js("run(3900)")
        self.assertTrue(self.js("showLink(false)"))
        self.js("run(200)")
        self.assertFalse(self.js("showLink(false)"))
        self.assertFalse(self.js("showLink(true)"))
        self.assertEqual(self.js('$("link").className'), "back")
        self.js("run(1100)")
        self.assertEqual(self.js('$("link").className'), "")

    def test_pairing_is_said_at_once_and_time_away_does_not_count(self):
        self.js("pairingRequired=true")
        self.assertFalse(self.js("showLink(false)"))
        self.assertTrue(self.js('$("link").classList.contains("asks")'))
        self.js("pairingRequired=false;showLink(true);document.hidden=true;showLink(false);run(6000)")
        self.assertTrue(self.js("showLink(false)"))

    def test_the_card_of_an_entry_does_not_stay_without_a_connection(self):
        self.card(steps("enter", BOTH, "form_internal", **LOTS)[-1])
        self.js("showLink(false);run(1000);showLink(false)")
        self.assertEqual(self.js("look()"), "lines")
        self.js("run(3100);showLink(false);run(200)")
        self.assertEqual(self.js("look()"), "gone")

    def test_it_takes_no_room_on_the_page(self):
        self.assertIn(".link,.words{position:relative;height:0;pointer-events:none}", CSS)
        self.assertIn(".words #healthDetail{position:absolute", CSS)
        self.assertRegex(HTML, r'</header>\s*<div id="link" class="link" aria-hidden="true">')
        self.assertRegex(HTML, r'<div class="words"><p id="healthDetail" class="muted" hidden></p></div>\s*<nav')


class StyleTests(unittest.TestCase):
    def test_only_transform_and_opacity_move(self):
        mine = CSS[CSS.index(".two{animation:"):]
        for frames in re.findall(r"@keyframes \w+\{((?:[^{}]*\{[^{}]*\})+)\}", mine):
            for body in re.findall(r"\{([^{}]*)\}", frames):
                for rule in filter(None, body.split(";")):
                    self.assertIn(rule.split(":")[0], ("transform", "opacity"))
        for moved in re.findall(r"transition:(\w+)", mine):
            self.assertIn(moved, ("transform", "opacity", "none"))


class StripTests(unittest.TestCase):
    """The balance on its way, painted by the computer."""
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def state(self, balance, daily="0"):
        state, reason = calculate_ruler_from_sheet(sheet_values(), balance=D(balance), daily_pnl=D(daily))
        self.assertFalse(reason)
        return state

    def after(self):
        """Before and after a close: only the balance is another one."""
        old = self.state("50000")
        return old, replace(old, balance=D("50400"), daily_pnl=D("400"), markers=tuple(
            (name, D("50400") if name == "當前餘額" else value) for name, value in old.markers))

    def parts(self, raw, picture):
        """Every step of the strip, and the same parts of the normal picture on the page."""
        strip, normal = QImage.fromData(raw), QImage.fromData(picture)
        rows = strip.height() // progress_ruler.WAY_STEPS
        low, end = progress_ruler.WAY_SCALE, progress_ruler.WAY_END
        page = QImage(680, normal.height(), QImage.Format_RGB32)
        page.fill(QColor("#09090c"))
        painter = QPainter(page)
        painter.drawImage(0, 0, normal)
        painter.end()
        cut = lambda image, at: (image.copy(0, at, progress_ruler.WAY_WIDE, rows - low), image.copy(0, at + rows - low, 680, low))
        return ([cut(strip, n * rows) for n in range(progress_ruler.WAY_STEPS)],
                (page.copy(0, 0, progress_ruler.WAY_WIDE, rows - low), page.copy(0, normal.height() - end, 680, low)))

    def far(self, one, other):
        """The largest difference of a colour between two pictures."""
        self.assertEqual(one.size(), other.size())
        a, b = (bytes(image.convertToFormat(QImage.Format_RGB888).constBits()) for image in (one, other))
        return max(abs(x - y) for x, y in zip(a, b))

    def test_it_lies_exactly_over_the_normal_picture(self):
        state = self.state("50400", "400")
        picture = render_mobile_ruler(state)
        frames, normal = self.parts(render_mobile_ruler_way(state, state, picture), picture)
        self.assertEqual(len(frames), progress_ruler.WAY_STEPS)
        for got, wanted in zip(frames[3], normal):
            self.assertLessEqual(self.far(got, wanted), 2)      # (blending rounds; letters smoothed the same way)

    def test_it_starts_at_the_old_balance_and_goes_to_the_new_one(self):
        old, new = self.after()
        before, after = render_mobile_ruler(old), render_mobile_ruler(new)
        frames, last = self.parts(render_mobile_ruler_way(old, new, after), after)
        first = self.parts(render_mobile_ruler_way(old, old, before), before)[1]
        for got, wanted in zip(frames[0], first):
            self.assertLessEqual(self.far(got, wanted), 2)
        for other in (first, last):                             # the scale: on its way (numbers need real letters)
            self.assertGreater(self.far(frames[5][1], other[1]), 50)

    def controller(self, **app):
        controller = SimpleNamespace(app=SimpleNamespace(account_ruler=SimpleNamespace(scope=("甲", "sheet"))),
                                     server=SimpleNamespace(ruler_image=b""), _ruler_revision="")
        controller.app.__dict__.update(app)
        return controller

    def moved(self, controller, state, revision, side="external"):
        if state is not None:
            controller._ruler_revision, controller.server.ruler_image = revision, render_mobile_ruler(state)
        RemoteController._ruler_moved(controller, state, side)
        return controller._ruler_from

    def test_only_a_changed_balance_of_the_same_sheet_has_a_way_there(self):
        old, new = self.after()
        c = self.controller()
        self.assertEqual(self.moved(c, old, "a" * 16), "")
        self.assertEqual(self.moved(c, None, ""), "")               # the sheet is read again
        self.assertEqual(self.moved(c, new, "b" * 16), "a" * 16)
        with patch.object(progress_ruler, "render_mobile_ruler_way", wraps=render_mobile_ruler_way) as paint:
            self.assertEqual(RemoteController._ruler_way(c, "a" * 16, ""), b"")
            with patch("trading_helper.windows.operating", return_value=True):
                self.assertEqual(RemoteController._ruler_way(c, "b" * 16, "a" * 16), b"")
            paint.assert_not_called()                               # nothing painted before a phone asks
            strip = RemoteController._ruler_way(c, "b" * 16, "a" * 16)
            self.assertTrue(strip.startswith(b"\x89PNG"))
            self.assertEqual(RemoteController._ruler_way(c, "b" * 16, "c" * 16), b"")       # from another balance
            self.assertIs(RemoteController._ruler_way(c, "b" * 16, "a" * 16), strip)
            paint.assert_called_once()
        c.app.account_ruler.scope = ("乙", "sheet")
        self.assertEqual(self.moved(c, old, "c" * 16), "")
        self.assertEqual(self.moved(c, new, "d" * 16, "internal"), "")
        with patch("trading_helper.motion.chosen", return_value=False):
            self.assertEqual(self.moved(c, old, "e" * 16, "internal"), "")
        lines = tuple((name, value + 1 if name == "帳號獲利目標" else value) for name, value in new.markers)
        self.assertNotEqual(lines, new.markers)
        self.assertEqual(self.moved(c, replace(new, markers=lines), "f" * 16, "internal"), "")

    def test_an_error_while_painting_leaves_the_picture_alone(self):
        c, (old, new) = self.controller(), self.after()
        self.moved(c, old, "a" * 16)
        self.moved(c, new, "b" * 16)
        with patch.object(progress_ruler, "render_mobile_ruler_way", side_effect=ValueError), patch("trading_helper.crash_log.record") as note:
            self.assertEqual(RemoteController._ruler_way(c, "b" * 16, "a" * 16), b"")
            self.assertEqual(RemoteController._ruler_way(c, "b" * 16, "a" * 16), b"")
        note.assert_called_once()


class StripRouteTests(unittest.TestCase):
    setUpClass = classmethod(lambda cls: remote.MobileTransportTests.setUpClass.__func__(cls))
    setUp, tearDown = remote.MobileTransportTests.setUp, remote.MobileTransportTests.tearDown
    http, pair = remote.MobileTransportTests.http, remote.MobileTransportTests.pair

    def test_only_a_paired_phone_gets_it(self):
        wanted = []
        self.server.ruler_way = lambda version, before: wanted.append(version) or (b"strip" if (version, before) == ("a" * 16, "c" * 16) else b"")
        path, end = "/api/ruler-way.png?v=", "&from=" + "c" * 16
        self.assertEqual(self.http(path=path + "a" * 16 + end)[0], 401)
        self.assertEqual(wanted, [])
        cookie = {"Cookie": self.pair()[1]["Set-Cookie"].split(";")[0]}
        status, headers, body = self.http(path=path + "a" * 16 + end, headers=cookie)
        self.assertEqual((status, headers["Content-Type"], body), (200, "image/png", b"strip"))
        self.assertEqual(self.http(path=path + "b" * 16 + end, headers=cookie)[0], 404)
        self.server.ruler_way = None
        self.assertEqual(self.http(path=path + "a" * 16 + end, headers=cookie)[0], 404)


if __name__ == "__main__":
    unittest.main()
