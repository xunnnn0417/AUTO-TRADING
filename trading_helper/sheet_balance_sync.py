"""One explicit full refresh -> one flag read -> verified write/readback.

Parameter writes call _read_sheet_task directly, so manual custom values never
enter this pipeline. No entry, closing or SL/TP action is available here.
"""
import threading
import time
from PySide6.QtCore import QObject,QTimer
from PySide6.QtWidgets import QApplication


class SheetBalanceSync(QObject):
    # A phone that opens within this time after a verified sync (same 方案,
    # same sheet values, no trade / close since) is ready at once.
    FRESH_SECONDS=180.0
    # Read the 場內 balance (read-only) while the sheet is being read.
    PREFETCH=True
    PREFETCH_WAIT=20.0
    # A balance read earlier and kept waiting longer than this (a question
    # stayed open) is read again, never written as it was.
    SAMPLE_KEEPS=30.0
    DRAFT_CHANGED='輸入資料已變更，本次未自動載入餘額；請完成手動更新後再重新讀取。'

    def __init__(self, app):
        super().__init__(app)
        self.app=app
        self.phase=None
        self.context=None
        self.balance_context=None
        self.expected=None
        self.sample=None
        self.sample_at=0.0
        # The check of this context ended without the platform's balance (not
        # open yet): the next read that works finishes it (see take_late).
        self.unfinished=None
        # This run belongs to an 「開啟平台」 (its notice waits for the end).
        self.opened=False
        # (when, context) of the last check that ended well.
        self.confirmed=None
        self.write_over=False
        self.source='main'
        self.started=0
        self.raw=None
        self.fresh=None
        self.prefetch=None
        self.phone_started=None
        # 交易數值 messages of a sheet read whose 餘額／今日盈虧 are still to be
        # checked (yesterday's are often the whole reason): shown at the end,
        # unless the re-read after the write-back replaced them.
        self.held={}
        # Diagnostics: which step a slow 「核對餘額與每日盈虧」 spent its time on.
        self.marks=None
        self.marks_at=0.0
        self.waits={}
        self.timer=QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.advance)

    @property
    def phase(self):
        return getattr(self,'_phase',None)

    @phase.setter
    def phase(self, value):
        if (value is not None and value != getattr(self,'_phase',None)
                and getattr(self,'marks',None) is not None):
            self.marks.append((value, round((time.monotonic()-self.marks_at)*1000)))
        self._phase=value

    def _start_marks(self):
        self.marks=[]
        self.marks_at=time.monotonic()
        self.waits={}

    def _waited(self, reason):
        self.waits[reason]=self.waits.get(reason,0)+1

    @property
    def busy(self):
        return self.phase is not None

    @property
    def active(self):
        """Really reading / writing now (not just waiting for its turn):
        only then are the controls locked."""
        return self.phase in ('starting', 'sheet', 'balance', 'write')

    def _fresh_key(self):
        a=self.app
        return (a._trade_settings_context(), a._balance_context(), a._cash_reference_values())

    def mark_fresh(self):
        self.confirmed=(time.monotonic(), self.app._trade_settings_context())
        self.unfinished=None
        try:
            self.fresh=(time.monotonic(), self._fresh_key())
        except Exception:
            self.fresh=None

    def invalidate(self):
        self.fresh=None

    def is_fresh(self):
        if self.fresh is None:
            return False
        at,key=self.fresh
        try:
            return time.monotonic()-at <= self.FRESH_SECONDS and key == self._fresh_key()
        except Exception:
            return False

    def request(self, source='phone'):
        context=self.app._trade_settings_context()
        if self.busy and self.context == context:
            return  # phone retries / more devices share this same refresh
        if source == 'phone' and self.is_fresh():
            age=time.monotonic()-self.fresh[0]
            self.app.log(f'手機開啟：{age:.0f} 秒前剛同步確認過，直接就緒（未重新讀取試算表與餘額）。')
            return
        self.phone_started=time.monotonic() if source == 'phone' else None
        self.source=source
        self.context=context
        self._start_marks()
        self.phase='queued'
        self.started=time.monotonic()
        self.sample=None
        self.unfinished=None
        self.opened=False
        self.raw=self._cash_drafts()
        self.timer.start()

    def _cash_drafts(self):
        """What stands in the two boxes this writes (a 預期止損 or 進場價
        being typed is neither read nor touched by it)."""
        a=self.app
        balance,pnl=(a.parameter_inputs[key].text() for key in ('internal_balance','daily_pnl'))
        if self.opened:
            # After an 「開啟平台」 what LAB itself put there is no draft of
            # his: the 「~」 while the balance after a close is read, a read
            # by hand waiting for 打勾. It is read again and replaced.
            if (balance.strip() == '~' or getattr(a,'_balance_button_state','') == 'ready'
                    and balance == getattr(a,'_balance_ready_body',None)):
                balance=''
            if getattr(a,'_day_start_button_state','') == 'ready' and pnl == getattr(a,'_pnl_ready_text',None):
                pnl=''
        return balance,pnl

    def _typing(self):
        return self.raw != self._cash_drafts()

    def _for_opening(self):
        """From here on this check belongs to an 「開啟平台」."""
        untouched=not self._typing()
        self.opened=True
        if untouched:
            self.raw=self._cash_drafts()

    def close_began(self):
        """A trade closed: its own update reads and writes the balance next.
        A check that follows an 「開啟平台」 and has not read yet waits for that
        (see advance) and then does today's 每日盈虧; others end here."""
        if self.opened and self.phase in ('queued','ready'):
            self.sample=None
            return
        self.finish(again=self.opened)

    def _opening(self):
        """Platforms are being opened, or whether to open them is still asked."""
        a=self.app
        return bool(getattr(a,'_startup_platform_check_pending',False)
                    or getattr(a,'_launching_platforms',False)
                    or getattr(a,'_platform_keys_in_progress',None)
                    or getattr(a,'_startup_open_box',None) is not None and self._modal_blocks())

    def begin_sheet(self, context):
        if self.phase != 'starting':
            self.opened=False
        if self.marks is None:
            self._start_marks()
        self.context=context
        self.phase='sheet'
        self.started=time.monotonic()
        self.expected=None
        self.sample=None
        self.unfinished=None
        self.raw=self._cash_drafts()
        self.timer.start()

    def platform_opened(self):
        """The platform was opened after the check was over (it could not be
        read then): its balance goes the same way as after a sheet read -
        written by itself and read back, no 「按打勾」 left. It is read again
        now: a trade may have closed since the opening read it."""
        a=self.app
        self._start_marks()
        self.context=a._trade_settings_context()
        self.source='main'
        self.unfinished=self.sample=self.prefetch=self.expected=None
        self.started=time.monotonic()
        self.opened=True
        self.raw=self._cash_drafts()
        if any(text.strip() for text in self.raw):
            self.finish(self.DRAFT_CHANGED)     # he is typing them himself
            return
        if a._cash_reference_values() == (None, None):
            self.phase=None
            self.request('main')                # the sheet was not read either: that first
            self._for_opening()
        else:
            self.phase='ready'
            self.timer.start()

    def not_read(self):
        """The platform's balance is still missing: the next read by hand
        that works finishes the check. Not over values typed by hand today,
        nor for a 測試 方案 (never written by itself)."""
        a=self.app
        from .gui import is_test_profile
        own=a._manual_cash_today() or is_test_profile(a.profiles.active_name)
        self.unfinished=None if own else self._today()

    def _today(self):
        return (self.app._trade_settings_context(), self.app._trading_day_now())

    def take_late(self):
        """The balance just read by hand finishes the check that could not
        read the platform (once)."""
        late=not self.busy and self.unfinished is not None and self.unfinished == self._today()
        self.unfinished=None
        return late

    def finish_late(self, value, pnl, origin):
        self._start_marks()
        self.context=self.app._trade_settings_context()
        self.source=origin
        self.phase='balance'
        self.started=time.monotonic()
        self.timer.start()
        self.balance_ready(value, pnl, True)

    def will_check(self, context):
        """The sheet just read is followed by a 場內餘額／今日盈虧 check."""
        a=self.app
        reading=self.context == context and self.phase in ('sheet','ready')
        if not (reading or getattr(a,'_trade_settings_busy',False)):
            return False
        if context != a._trade_settings_context() or getattr(a,'_fill_waiting_for_sheet',None) is not None:
            return False
        from .gui import is_test_profile
        platform=a.internal_platform.currentText()
        if platform not in ('cTrader','MT5') or is_test_profile(a.profiles.active_name):
            return False
        account=a.store.data.get('platforms',{}).get(platform,{}).get('account_number',{}).get('internal')
        return bool(account or self.sample is not None) and not a._manual_cash_today()

    def hold(self, key, context, show):
        self.held[key]=(context,show)

    def drop_held(self):
        self.held={}

    def show_held(self):
        """After the check: what is still wrong is told now, never over
        another 方案."""
        held,self.held=self.held,{}
        for context,show in held.values():
            if context == self.app._trade_settings_context():
                show()

    def sheet_read(self, context, failed=False):
        if not self.busy or context != self.context:
            return
        if failed:
            from .balance_audit import fail
            fail(self.app)
            self.finish('試算表讀取失敗，本次未繼續讀取或寫入餘額。')
        elif self.phase == 'sheet':
            self.balance_context=self.app._balance_context()
            self.phase='ready'
        elif self.phase == 'write':
            actual=self.app._cash_reference_values()
            if actual == self.expected:
                from .balance_audit import verify
                verify(self.app)
                self.finish('試算表與場內餘額已重新同步，餘額與每日盈虧已寫回並讀回確認。')
                self.mark_fresh()
                self._prepare_sl()
            else:
                from .balance_audit import fail
                fail(self.app)
                self.finish('更新結果尚未確認，請重新讀取試算表；本次不會重複寫入。')

    def use_platform_sample(self, value, read_at=None):
        """The balance the opening just read. Read before this check began or
        too long ago: left out, and read again when it is needed."""
        if not self.busy:
            return False
        self._for_opening()
        now=time.monotonic()
        if self.app._cash_moved_since(read_at):
            self.sample=None                # a trade closed after that read
        elif read_at is None or (read_at >= self.started and now-read_at <= self.SAMPLE_KEEPS):
            self.sample=str(value)
            self.sample_at=now if read_at is None else read_at
        return True

    def operation_reason(self):
        """Which operation the sync is waiting for ('' = none); logged so a
        slow start can be traced (pip-card.jsonl balance_sync waits)."""
        a=self.app
        if a._active_tasks:
            return 'task:'+str(getattr(a,'_active_task_name','') or '')
        for key in ('_parameter_write_active','_parameter_write_pending','_trade_settings_busy',
                    '_update_in_progress','_fill_waiting_for_sheet','_balance_read_running'):
            if getattr(a,key,False):
                return key.strip('_')
        return 'next_sl' if a._next_sl_busy() else ''

    def operation_busy(self):
        return bool(self.operation_reason())

    def advance(self):
        if not self.busy:
            return
        a=self.app
        if self.context != a._trade_settings_context():
            self.finish()  # changed profile: its own read starts a fresh job
            return
        if time.monotonic()-self.started > 180:
            if self.phase in ('queued','ready') and self._opening() and not self._typing():
                # The question left open, or a slow login: never given up (the
                # old balance stayed and nothing stopped an entry with it).
                # The sheet read is old by now: all over again after that.
                self.phase='queued'
                self.started=time.monotonic()
                self.sample=self.prefetch=None
                return
            self.finish('重新同步尚未完成，請等目前操作結束後再重新讀取。', again=self.phase in ('queued','ready'))
            return
        operation=self.operation_reason()
        if operation or self._modal_blocks():
            self._waited('operation:'+operation if operation else 'dialog')
            return
        if self.phase == 'ready' and getattr(a,'_pending_direction',None) is not None:
            # A 方向 picked during the read is written (and read back) first
            # (a sheet write only: it never waits for the platforms to open).
            a._apply_pending_direction()
            if getattr(a,'_pending_direction',None) is not None or self.operation_busy():
                self._waited('direction')
                return
        if (getattr(a,'_startup_platform_check_pending',False)
                or getattr(a,'_launching_platforms',False)
                or getattr(a,'_platform_keys_in_progress',None)):
            self._waited('platform_start')
            return
        ask=getattr(a,'_switch_open_ask',None)
        if self.phase == 'ready' and ask is not None and time.monotonic()-ask['at'] < 10:
            # Just switched: whether this 方案's platforms are open is being
            # looked up (0.5 s). Not open -> it asks first, then the balance.
            self._waited('platform_start')
            return
        if self.opened and self.phase in ('queued','ready') and (
                a._close_followup_live() or getattr(a,'_deferred_close_balance',None) is not None):
            # A trade closed meanwhile: that update writes its balance first.
            self._waited('close')
            return
        if (self.phase == 'ready' and getattr(a,'_platform_preparation',None) is not None and self.sample is None
                and not self.opened):
            self._waited('platform_preparation')
            return
        if self.phase == 'ready' and self.prefetch is not None and self.sample is None:
            box=self.prefetch
            if not box['done'] and time.monotonic()-box['started'] < self.PREFETCH_WAIT:
                self._waited('prefetch')
                return  # the parallel read is nearly done: do not read twice
            self.prefetch=None
            if (box['done'] and box.get('value') is not None
                    and box['platform'] == a.internal_platform.currentText()
                    and box['context'] == a._balance_context()):
                self.sample=box['value']
                self.sample_at=time.monotonic()
        if self.phase == 'queued':
            self.phase='starting'
            self._start_prefetch()
            a.read_sheet()
        elif self.phase == 'write':
            if not self.write_over:
                # Just over: what it read back may still be on its way here
                # (told now and then that it was not confirmed, though it was).
                self.write_over=True
                return
            self.finish('沒有寫入餘額，試算表沒有變。請照剛才的說明處理後，再按「重新讀取」。' if getattr(a,'_nothing_written',False) is True
                        else '寫回結果尚未讀回確認，請重新讀取試算表；本次不會重複寫入。')
        elif self.phase == 'ready':
            platform=a.internal_platform.currentText()
            profile=a.profiles.active_name
            from .gui import is_test_profile
            if platform not in ('cTrader','MT5') or is_test_profile(profile):
                self.finish()
                return
            account=a.store.data.get('platforms',{}).get(platform,{}).get('account_number',{}).get('internal')
            from .account_step import never_read
            if not account and never_read(a):
                account=a._internal_account()       # (MT5: the number is in the bound title)
                if not account and not a.store.data.get('platforms',{}).get(platform,{}).get('window_bound',{}).get('internal'):
                    self.finish()       # (換新帳號 said it: bind it next)
                    return
            if not account and self.sample is None and not self.opened:
                # (「試算表已讀取」 was also said over 「…必須是數字」: the
                # values of that read were not accepted)
                self.finish(('試算表已讀取；' if getattr(a,'instruction',None) is not None else '')
                            +'請先完成場內帳號綁定，再讀取餘額。')
                return
            if a._manual_cash_today():
                # 手動模式: the sheet is re-read, the two cash values are not
                # re-calculated or written (quietly: no 快訊 every re-read).
                a._balance_read_message=a.MANUAL_CASH_NOTE
                self.finish()
                return
            if self._typing():
                self.finish(self.DRAFT_CHANGED)
                return
            if self.opened:
                # What LAB itself left there (see _cash_drafts) is read anew.
                for key,draft in zip(('internal_balance','daily_pnl'),self._cash_drafts()):
                    if not draft:
                        a.parameter_inputs[key].clear()
            self.balance_context=a._balance_context()
            self.phase='balance'
            a._pnl_from_start_pending=a._day_start_record() is not None
            if self.sample is not None and time.monotonic()-self.sample_at > self.SAMPLE_KEEPS:
                self.sample=None
            if self.sample is not None:
                value=self.sample
                self.sample=None
                a._balance_read_origin='sync'
                a._apply_internal_balance_read(dict(platform=platform,value=value,context=self.balance_context))
            else:
                a.read_internal_balance('sync')

    def _modal_blocks(self):
        """A dialog pauses the sync, except the start-up 「開啟平台」 question
        when the current 方案's platforms are already open: its balance is
        read and written meanwhile (reading only; nothing is clicked)."""
        modal=QApplication.activeModalWidget()
        if modal is None:
            return False
        a=self.app
        box=getattr(a,'_startup_open_box',None)
        return not (box is not None and modal is box
                    and a.profiles.active_name not in getattr(a,'_startup_closed_profiles',()))

    def _prepare_sl(self):
        """Preparing the next SL may restore a minimized cTrader: never while
        the start-up 「開啟平台」 question is open - it runs once it is closed."""
        a=self.app
        if getattr(a,'_startup_open_box',None) is not None:
            a._startup_sl_pending=True
        else:
            a._prepare_sl_after_sync()

    def _start_prefetch(self):
        """Read the 場內 Balance read-only alongside the sheet. Skipped when
        the normal read does more (a close still to confirm) or none is due."""
        self.prefetch=None
        if not self.PREFETCH:
            return
        a=self.app
        try:
            platform=a.internal_platform.currentText()
            from .gui import is_test_profile
            if platform not in ('cTrader','MT5') or is_test_profile(a.profiles.active_name):
                return
            if not a.store.data.get('platforms',{}).get(platform,{}).get('account_number',{}).get('internal'):
                return
            if a._manual_cash_today() or getattr(a,'_platform_preparation',None) is not None:
                return
            card=a._close_followup_card()
            if card is not None and not card.get('internal_closed_confirmed_at'):
                return
            box=dict(platform=platform, context=a._balance_context(), started=time.monotonic(),
                     done=False, value=None)
        except Exception:
            return
        self.prefetch=box
        read=a._read_internal_balance_value

        def task():
            try:
                box['value']=str(read(platform))
            except Exception:
                box['value']=None   # falls back to the normal read after the sheet
            finally:
                box['done']=True

        threading.Thread(target=task, daemon=True).start()

    def accept_balance(self):
        return (self.phase == 'balance' and self.context == self.app._trade_settings_context()
                and self.balance_context == self.app._balance_context()
                and not self._typing())

    def balance_ready(self, value, pnl, changed):
        if self.phase != 'balance':
            return
        a=self.app
        if a._day_start_record() is None:
            self.finish('請先確認今天的初始餘額，本次未自動寫回。')
        elif not changed:
            self.finish('已重新讀取並計算，餘額與每日盈虧皆無變動，不需更新。')
            self.mark_fresh()
            self._prepare_sl()
        else:
            self.expected=(value,pnl)
            self.phase='write'
            self.write_over=False
            self.drop_held()   # the re-read after this write tells what is left
            # Written automatically: no 「按打勾寫回」 check left beside the
            # balance (same as the start-up 「開啟平台」 write-back).
            a._set_day_start_button_state('idle')
            a._set_balance_button_state('idle')
            a._balance_read_message='正在自動寫回餘額與每日盈虧，完成後會讀回確認。'
            a._auto_parameter_update=True
            try:
                # Automatic sync writes only its own two values, never a
                # direction / SL / entry-price draft the user is editing.
                current=a._cash_reference_values()
                values={key:format(value,'f') for key,value,old in (
                    ('internal_balance',value,current[0]),('daily_pnl',pnl,current[1]))
                    if value is not None and value != old}
                a._write_trade_parameter_values(values,'場內餘額、每日獲利/虧損')
            finally:
                a._auto_parameter_update=False

    def finish(self, message=None, again=False):
        if again and self.context == self.app._trade_settings_context():
            self.not_read()
        self.phase=None
        self.opened=False
        self.timer.stop()
        if self.marks is not None:
            try:
                from . import pip_diag
                pip_diag.note('balance_sync', source=self.source,
                              ms=round((time.monotonic()-self.marks_at)*1000), steps=self.marks,
                              waits={k: round(n*self.timer.interval()/1000,1) for k,n in self.waits.items()},
                              result=message or '')
            except Exception:
                pass  # diagnostics never break the sync
            self.marks=None
        self.sample=None
        self.prefetch=None
        if self.phone_started is not None:
            seconds=time.monotonic()-self.phone_started
            self.phone_started=None
            self.app.log(f'手機開啟同步：{seconds:.1f} 秒後就緒。')
        if message:
            self.app._balance_read_message=message
            self.app._publish_balance_note(self.source if self.source in ('phone','side') else 'main',message)
            # (the line at the bottom stayed at 「讀取場內…餘額中……」 after it was over)
            self.app.log(message.replace('\n',' '))
        if self.held:
            QTimer.singleShot(0, self, self.show_held)
        # A limit that was reached is shown once it is checked (see
        # gui._refresh_ruler): this check is over now.
        refresh=getattr(self.app,'_refresh_ruler',None)
        if callable(refresh) and getattr(self.app,'_ruler_end_waits',False) is True:
            QTimer.singleShot(0, self, refresh)
