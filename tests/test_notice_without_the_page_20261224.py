"""使用者 2026-12-24：平倉後手機還是沒通知，「是不是因為網頁跑到背景了？」

是：iPhone 要先叫醒背景裡的網頁才能顯示，離開久了就叫不醒。改用系統自己顯示的
格式。另外改一次休市平倉時間，「提早休市」就重跳一次。只用假資料，不碰平台和網路。"""
import json
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import test_compact_followup_controls as window_fixture
import test_mobile_notifications as push_fixture
from trading_helper.calendar_events import CalendarEvent
from trading_helper.remote_mobile import JS
from trading_helper.remote_notifications import (
    MobileNotifications, combined_payload, send_notification, shown_by_the_phone)

TPE = timezone(timedelta(hours=8))
ORIGIN = "https://phone.example.test"
NODE = shutil.which("node") or shutil.which("D:/node.exe")


def message(**fields):
    fields = dict(dict(title="對沖小幫手", body="目前持倉已結束\n本筆盈虧", kind="trade", tag="trade-1"), **fields)
    return shown_by_the_phone(combined_payload([("phone", "e", json.dumps(fields), 9e9, "{}")]), ORIGIN)


class ShownBySystemTests(unittest.TestCase):
    setUpClass = classmethod(push_fixture.MobileNotificationTests.setUpClass.__func__)
    setUp = push_fixture.MobileNotificationTests.setUp
    tearDown = push_fixture.MobileNotificationTests.tearDown

    def test_every_kind_is_one_the_iphone_shows_without_the_page(self):
        """WebKit's own rules (NotificationJSONParser.cpp, WebPushDaemon.mm)."""
        when = "2026-12-24T18:45:00+00:00"
        for fields in (dict(), dict(kind="test", body="手機通知已接通。"), dict(body=""),
                       dict(kind="rest:30", when=when, rest_window="休市時段", rest_close="休市平倉"),
                       dict(kind="release", headline="美國 CPI", when=when, values={"actual": "0.5%"}),
                       dict(kind="breaking", headline="突發", when=when, category="戰爭", source="FT")):
            sent = message(**fields)
            notice = sent["notification"]
            self.assertIs(type(sent["web_push"]), int)
            self.assertEqual(sent["web_push"], 8030)
            self.assertTrue(notice["title"])
            self.assertTrue(all(type(value) is str for value in notice.values()))
            self.assertTrue(notice["navigate"].startswith(ORIGIN + "/#"))
            # Any of these makes the phone wake the page first.
            self.assertFalse({"mutable", "app_badge"} & (set(sent) | set(notice)) or "data" in notice)
            # Other phones: the same text from the older fields.
            self.assertEqual((sent["title"], sent["body"], sent["tag"]),
                             (notice["title"], notice["body"], notice["tag"]))

    def test_a_tap_opens_the_right_page(self):
        self.assertEqual(message()["notification"]["navigate"], ORIGIN + "/#trade=trade-1")
        self.assertEqual(message(kind="test", tag="test-1")["notification"]["navigate"], ORIGIN + "/#news=test-1")
        self.assertEqual(message(tag="有 空格")["notification"]["navigate"], ORIGIN + "/#trade")

    def test_the_longest_text_still_fits_in_one_push(self):
        sent = message(body="漲" * 79 + "\n" + "跌\"" * 200, tag="t" * 80)
        self.assertLess(len(json.dumps(sent, ensure_ascii=False).encode()), 3900)

    def test_what_is_really_sent_has_it(self):
        import time
        from test_mobile_remote import wait_for
        with patch("trading_helper.remote_notifications.send_notification", return_value=201) as send:
            self.service.notify_all("目前持倉已結束 · 餘額已更新", "本筆盈虧")
            MobileNotifications._dispatch(self.service, time.time())    # the fixture holds it back
            self.assertTrue(wait_for(lambda: not self.service._busy))
        payload = send.call_args.args[1]
        self.assertEqual(payload["notification"]["title"], "目前持倉已結束 · 餘額已更新")
        self.assertTrue(payload["notification"]["navigate"].startswith(self.origin + "/#trade=trade-"))

    def test_it_is_encrypted_whole_for_apple(self):
        import http_ece
        import requests
        self.service.public_key()
        taken = {}
        with patch.object(requests.Session, "post", lambda session, url, **kw: taken.update(kw) or NS(
                status_code=201, text="", headers={})):
            self.assertEqual(send_notification(self.sub, message(), self.store.setting("push_private_key"), 90), 201)
        clear = json.loads(http_ece.decrypt(taken["data"], private_key=self.key,
                                            auth_secret=b"0123456789abcdef", version="aes128gcm"))
        self.assertEqual(clear, message())
        self.assertEqual(taken["headers"]["Content-Encoding"], "aes128gcm")

    def test_listed_and_tapped_ones_are_recorded_without_a_made_up_time(self):
        self.service.notify_all("目前持倉已結束", "…", tag="sent-1")
        event, created = self.store.db.execute("SELECT event,created FROM push_deliveries").fetchone()
        at = created * 1000 + 1500
        self.service.seen(self.device, [dict(tag="sent-1", at=at, how="listed"), dict(tag="zz-9", at=at, how="opened"),
                                        dict(tag="sent-1", at=at)])
        rows = json.loads((self.service.db_path.parent / "diagnostics" / "mobile-notifications.json").read_text())
        self.assertEqual([(r["event"], r.get("how"), r["after_ms"]) for r in rows],
                         [(event[:24], "listed", None), ("zz-9", "opened", None), (event[:24], None, 1500)])
        for bad in ("x", None, 1, ["listed"]):
            with self.assertRaises(ValueError):
                self.service.seen(self.device, [dict(tag="a", at=1, how=bad)])


@unittest.skipUnless(NODE, "node 不在")
class PhonePageTests(unittest.TestCase):
    def run_page(self, body, opened_at=""):
        """The page's real functions, with a stand-in for the phone."""
        def cut(start, end):
            at = JS.index(start)
            return JS[at:JS.index(end, at)]
        script = """
const sent=[],pages=[],store={},listeners={};let rows=[],listed=[],fail=false;
globalThis.localStorage={getItem:k=>k in store?store[k]:null,setItem:(k,v)=>{store[k]=String(v);}};
globalThis.location={hash:''+OPENED+'',pathname:'/',search:''};globalThis.history={replaceState:(a,b,c)=>{location.hash='';}};
globalThis.window={addEventListener:(n,f)=>listeners[n]=f};
const workspace=news=>pages.push(news?'news':'trade');
const workerReady=Promise.resolve({getNotifications:async()=>listed.map(tag=>({tag}))});
const arrivedNotices=async clear=>{const now=rows;if(clear)rows=[];return now;};
const pushRequest=async(path,body)=>{if(fail)throw new Error('offline');sent.push(body.seen.map(r=>[r.tag,r.how||'']));};
""" + cut("async function tellArrived()", "async function pushRequest(") + \
            cut("function openedFromNotice()", "if('serviceWorker' in navigator)navigator.serviceWorker.addEventListener('message'") + \
            "(async()=>{" + body + "console.log(JSON.stringify([sent,pages,location.hash]));})();"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "run.js"
            path.write_text(script.replace("'+OPENED+'", opened_at), encoding="utf-8")
            done = subprocess.run([NODE, str(path)], capture_output=True, text=True, timeout=20, encoding="utf-8")
        self.assertEqual(done.stderr, "")
        return json.loads(done.stdout)

    def test_a_tap_opens_its_page_and_says_it_arrived_once(self):
        sent, pages, left = self.run_page(
            "location.hash='#trade=trade-1';listeners.hashchange();await tellArrived();await tellArrived();"
            "location.hash='#news';listeners.hashchange();location.hash='#else';listeners.hashchange();")
        self.assertEqual((sent, pages, left), ([[["trade-1", "opened"]]], ["trade", "news"], "#else"))

    def test_a_tap_while_the_page_was_gone_opens_its_page_too(self):
        for opened_at, page in (("#trade=trade-9", "trade"), ("#news=n-1", "news"), ("#news", "news")):
            sent, pages, left = self.run_page("await tellArrived();", opened_at)
            tag = opened_at.partition("=")[2]
            self.assertEqual((sent, pages, left), ([[[tag, "opened"]]] if tag else [], [page], ""))

    def test_more_than_twenty_are_told_in_turns_and_two_reports_at_once_are_one(self):
        sent, _pages, _left = self.run_page(
            "listed=[...Array(25).keys()].map(n=>'t'+n);location.hash='#trade=tap';listeners.hashchange();"
            "await Promise.all([tellArrived(),tellArrived()]);await tellArrived();await tellArrived();")
        self.assertEqual([len(batch) for batch in sent], [20, 6])
        self.assertEqual(sent[0][0], ["tap", "opened"])
        self.assertEqual(len({row[0] for batch in sent for row in batch}), 26)

    def test_the_ones_still_listed_are_told_once(self):
        sent, _pages, _left = self.run_page(
            "listed=['a','b','a','','bad one'];await tellArrived();listed=['b','c'];await tellArrived();")
        self.assertEqual(sent, [[["a", "listed"], ["b", "listed"]], [["c", "listed"]]])

    def test_the_older_way_is_not_told_twice_and_a_failed_report_is_sent_later(self):
        sent, _pages, _left = self.run_page(
            "rows=[{tag:'a',at:1}];listed=['a','b'];fail=true;await tellArrived().catch(()=>{});fail=false;"
            "await tellArrived();")
        self.assertEqual(sent, [[["a", ""]], [["b", "listed"]]])

    def test_a_phone_without_any_of_it_still_works(self):
        sent, _pages, _left = self.run_page(
            "localStorage.getItem=()=>{throw new Error('no');};localStorage.setItem=localStorage.getItem;"
            "workerReady.then=undefined;await tellArrived();")
        self.assertEqual(sent, [])


class SpecialDayTests(unittest.TestCase):
    setUpClass = classmethod(window_fixture.CompactFollowUpControlsTests.setUpClass.__func__)
    setUp = window_fixture.CompactFollowUpControlsTests.setUp
    tearDown = window_fixture.CompactFollowUpControlsTests.tearDown
    EVE = datetime(2026, 12, 24, 3, tzinfo=TPE)         # before that morning's usual 6:00 AM rest

    def look(self, now, configs=None):
        """Texts pushed to the phone by one look."""
        configs = {"甲": 38} if configs is None else configs
        schemes = [(name, dict(ui=dict(rest_close_enabled=True, rest_close_minutes=minutes)))
                   for name, minutes in configs.items()]
        with patch.object(self.w, "_queue_news_alerts") as queued, \
             patch.object(self.w, "_rest_close_schemes", return_value=schemes), \
             patch.object(self.w, "_push_trade_message") as push:
            self.w._check_special_days(now)
        self.queued = [item for call in queued.call_args_list for item in call.args[0]]
        return [call.args for call in push.call_args_list]

    def test_changing_the_close_time_does_not_tell_it_again(self):
        self.assertEqual(len(self.look(self.EVE, {"甲": 38})), 1)
        for minutes in (35, 65, 38, 20):
            self.assertEqual(self.look(self.EVE + timedelta(minutes=minutes), {"甲": minutes}), [])
            self.assertEqual(self.queued, [])

    def test_it_names_the_run_before_the_early_rest_not_todays_usual_one(self):
        """At 2:45 AM it said 「改在 5:25 AM 執行」: that was the usual run of the 24th."""
        (title, text), = self.look(self.EVE)
        self.assertEqual(title, "提早休市 · 2:45 AM")
        self.assertEqual(text, "黃金提早休市（聖誕節前夕），平常 6:00 AM；休市平倉改在 2:07 AM 執行")
        self.assertTrue(self.queued[0].title.endswith("休市平倉改在 2:07 AM 執行"))

    def test_schemes_with_other_minutes_are_named(self):
        (_title, text), = self.look(self.EVE, {"甲": 38, "乙": 15, "丙": 38})
        self.assertTrue(text.endswith("；休市平倉改在 甲、丙 2:07 AM、乙 2:30 AM 執行"), text)

    def test_a_run_already_over_is_not_named(self):
        told = dict(self.look(datetime(2026, 12, 25, 2, 30, tzinfo=TPE)))          # after 2:07, before 2:45
        self.assertEqual(told["提早休市 · 2:45 AM"], "黃金提早休市（聖誕節前夕），平常 6:00 AM")
        self.assertEqual(told["整天休市"], "黃金整天休市（聖誕節）")

    def test_no_run_is_named_when_it_is_off(self):
        (_title, text), = self.look(self.EVE, {})
        self.assertEqual(text, "黃金提早休市（聖誕節前夕），平常 6:00 AM")

    def test_told_by_the_version_before_is_still_told(self):
        self.w._special_day_notified = {
            "early@2026-12-24T18:45:00+00:00@提早休市 · 2:45 AM · 黃金提早休市（聖誕節前夕），平常 6:00 AM"
            "；休市平倉改在 5:25 AM 執行"}
        self.assertEqual(self.look(self.EVE), [])

    def test_bank_holidays_of_one_day_are_one_notice(self):
        day = datetime(2026, 12, 25, 15, 1, tzinfo=TPE)
        names = [("EUR", "French Bank Holiday", 0), ("EUR", "German Bank Holiday", 1),
                 ("GBP", "Bank Holiday", 59), ("USD", "Bank Holiday", 359)]
        events = [CalendarEvent(day + timedelta(minutes=minutes), currency, title, "銀行假日", "")
                  for currency, title, minutes in names]
        now = day - timedelta(hours=24)
        with patch("trading_helper.calendar_events.holiday_events", return_value=[]), \
             patch.object(self.w._get_event_calendar(), "events", events):
            self.assertEqual(self.look(now - timedelta(minutes=5)), [])
            self.assertEqual(self.look(now), [(
                "流動性低 · 12/25", "EUR French Bank Holiday、EUR German Bank Holiday、GBP Bank Holiday、USD Bank Holiday")])
            self.assertEqual(self.look(now + timedelta(hours=6)), [])


if __name__ == "__main__":
    unittest.main()
