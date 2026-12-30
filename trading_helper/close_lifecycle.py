"""GUI-thread close receipt updates and queued post-close sheet preparation."""
import copy
from decimal import Decimal
import time
from types import SimpleNamespace
from PySide6.QtCore import QTimer
from .progress_ruler import is_size_note


def entered_again_after(app, name, card) -> bool:
    """方案 `name` got a new entry after `card` - the end of its trade before -
    was made: what ends from then on is the new trade, not that one."""
    stamp = vars(app).get('_entered_at', {}).get(name) if hasattr(app, '__dict__') else None
    if not isinstance(stamp, (int, float)) or not card:
        return False
    try:
        made = float(card.get('observed_at') or 0)
    except (TypeError, ValueError):
        return False
    return time.time() - (time.monotonic() - stamp) > made


class CloseLifecycleMixin:
    def _auto_adjust_on(self):
        """自動調 SL: the checkbox on the GUI thread; its plain copy on others."""
        from PySide6.QtCore import QThread
        box=getattr(self,'auto_adjust_repeat_sl',None)
        if box is None:
            return False
        if QThread.currentThread() is box.thread():
            return box.isChecked()
        return getattr(self,'_auto_adjust_value',False)

    def _record_close_card(self,card,**values):
        history=getattr(self,'close_history',None)
        if history is None or not card:
            return
        try:
            history.upsert(card,**values)
            view=getattr(self,'close_history_view',None)
            if view is not None and view.isVisible():view.refresh()
        except (ValueError,OSError) as exc:
            if not getattr(self,'_close_history_error_shown',False):
                self._close_history_error_shown=True
                self.log(str(exc))

    def _next_sl_busy(self):
        return bool(getattr(self,'_next_sl_jobs',{}))

    def _queue_next_sl(self,card,resume):
        from .gui import is_test_profile
        control=getattr(self,'auto_adjust_repeat_sl',None)
        if (getattr(self,'_next_sl_resuming',False) or not card or control is None or not control.isChecked()
                or is_test_profile(card.get('profile'))
                or not card.get('balance_verified')
                or card.get('next_sl_status') in ('updated','unchanged','unavailable','ask')):
            return False
        name=card['profile']
        told=self._balance_range_warning_detail() if name==self.profiles.active_name else ''
        if self._daily_end_kind(told) or is_size_note(told):   # (a sheet of another size: no SL to prepare from it)
            return False
        jobs=self.__dict__.setdefault('_next_sl_jobs',{})
        if name in jobs:
            if jobs[name]['card'] is card:return True
            jobs.pop(name)  # a newer verified close supersedes its stale queued job
        config=self._profile_config(name)
        job=dict(card=card,config=config,context=self._close_followup_context(name,config),
                 resume=resume,started=time.monotonic(),phase='queued',
                 sheet_context=self._trade_settings_context() if name==self.profiles.active_name else None)
        jobs[name]=job;card['next_sl_status']='preparing';self._record_close_card(card)
        QTimer.singleShot(0,self,lambda:self._advance_next_sl(job))
        return True

    def _valid_next_sl_job(self,job):
        card=job['card'];name=card['profile']
        try:
            return (self._auto_adjust_on()
                    and self.__dict__.get('_next_sl_jobs',{}).get(name) is job
                    and (card.get('preparation_only') or self.__dict__.get('_close_followups',{}).get(name) is card)
                    and self._close_followup_context(name,self._profile_config(name))==job['context'])
        except Exception:
            return False

    def _advance_next_sl(self,job):
        if not self._valid_next_sl_job(job):
            self._next_sl_done(dict(job=job,kind='cancelled'));return
        if time.monotonic()-job['started']>120:
            self._next_sl_done(dict(job=job,kind='error',error='目前操作尚未結束，下一筆 SL 未準備。'));return
        if (self._active_tasks or self._parameter_write_active or self._parameter_write_pending
                or self._trade_settings_busy or self._update_in_progress or self._fill_waiting_for_sheet
                or getattr(self,'_balance_read_running',False)):
            QTimer.singleShot(250,self,lambda:self._advance_next_sl(job));return
        job['phase']='working'
        def task():
            from .demo_broker_port import DemoUiBrokerPort
            from .post_close_sl import prepare_next_sl
            proxy=SimpleNamespace(config=job['config'],windows=self.windows,emergency=self.emergency)
            port=DemoUiBrokerPort(proxy,self.log);port.view_only=True
            port.restore_minimized=True   # minimized cTrader: open, read, minimize again
            try:
                try:
                    result=prepare_next_sl(self.reader,job['config'],job['card'],
                        positions=port.snapshot_positions,valid=lambda:self._valid_next_sl_job(job),
                    unknown_ok=job.get('on_fill',False))
                finally:
                    port.put_back_minimized()
                if (result['kind']=='updated' and job['sheet_context']==self._trade_settings_context()
                        and self._valid_next_sl_job(job)):
                    self._read_sheet_task(retries=0,settings_context=job['sheet_context'],
                                          settings_config=copy.deepcopy(job['config']['sheet']))
            except Exception as exc:
                from .sheets import plain_sheet_error
                result=dict(kind='error',error=plain_sheet_error(exc)[:500])
            self.signals.next_sl_prepared.emit(dict(result,job=job))
        self._start('準備下一筆 SL',task,hide_during=False,pause_live=False)

    def _next_sl_done(self,result):
        job=result['job'];card=job['card'];name=card['profile']
        jobs=self.__dict__.get('_next_sl_jobs',{})
        key=next((k for k,value in jobs.items() if value is job),None)
        if key is None:return
        valid=self._valid_next_sl_job(job)
        jobs.pop(key)       # by the job, not by the name of now: one left there greys every key
        if not valid or result['kind']=='cancelled':
            card['next_sl_status']='cancelled'
        else:
            card['next_sl_status']=result['kind']
            if result.get('value'):
                card['next_sl_value']=result['value'];card['next_sl_previous']=result.get('previous','')
            card['next_sl_reason']=result.get('error') or result.get('reason') or ''
            if result.get('error'):self.log('下一筆 SL 尚未準備完成：'+result['error'])
            if result.get('reason'):self.log('下一筆 SL 尚未準備：'+result['reason'])
        self._record_close_card(card)
        at=result.get('internal_confirmed_at')
        if valid and at and not card.get('internal_closed_confirmed_at'):
            # The job itself read an empty 場內 account: closure confirmed.
            self._apply_closed_internal_check(card,{'confirmed_at':at},requeue=False)
        if valid:
            failures=self.__dict__.setdefault('_next_sl_sync_failures',{})
            if card.get('preparation_only') and result['kind'] in ('waiting','error','unavailable'):
                failures[name]=job['context']
                self.__dict__.setdefault('_next_sl_sync_reasons',{})[name]=card['next_sl_reason']
            elif result['kind'] in ('updated','unchanged','ask'):
                failures.pop(name,None)
        if valid:
            self._next_sl_resuming=True
            try:job['resume']()
            finally:self._next_sl_resuming=False
            if job.get('then') is not None:
                QTimer.singleShot(0,self,job['then'])

    def _prepare_sl_then(self,after,again=None):
        """填入 pressed while 自動調 SL is not ready: prepare it right now
        (a minimized cTrader is opened, read and minimized again), then carry
        on with `after` by itself. A platform that cannot be read does not
        block this run (on_fill); only positions actually seen do. A run
        already reading without that leeway is followed by `again` (填入 from
        the start, so it is prepared once more with it). False when there is
        nothing to retry."""
        name=self.profiles.active_name
        job=self.__dict__.get('_next_sl_jobs',{}).get(name)
        if job is not None and job.get('phase')=='working' and not job.get('on_fill') and again is not None:
            job['then']=again
            return True
        if job is None:
            card=self._close_followup_card()
            failures=self.__dict__.get('_next_sl_sync_failures',{})
            if card is None and self._auto_adjust_on() and name in failures:
                # The start-up preparation (no close card, e.g. after a
                # restart) did not finish: run it again now instead of asking
                # for a manual 預期止損點. Nothing left to prepare (value
                # already changed / new row): the old block is dropped.
                if not self._prepare_sl_after_sync():
                    failures.pop(name,None)
                    QTimer.singleShot(0,self,after)
                    return True
            elif (card is None or not self._auto_adjust_on()
                    or card.get('next_sl_status') not in ('error','waiting')
                    or not self._queue_next_sl(card,lambda:None)):
                return False
            job=self._next_sl_jobs.get(name)
            if job is None:
                return False
        job['on_fill']=True
        job['then']=after   # one continuation, however often 填入 is pressed
        return True

    def _next_sl_block_text(self):
        card=self._close_followup_card()
        reason=(card.get('next_sl_reason','') if card is not None else
                self.__dict__.get('_next_sl_sync_reasons',{}).get(self.profiles.active_name,''))
        return ('自動調 SL 還沒完成'+(f'：{reason}' if reason else '')+'。\n'
                '請確認兩邊都已平倉；或手動改「預期止損點」並按更新後再填入。')

    def _entry_sl_ready(self):
        if self._next_sl_busy():
            return False
        name=self.profiles.active_name
        if (self._auto_adjust_on()
                and self.__dict__.get('_next_sl_sync_failures',{}).get(name)==self._close_followup_context(name)):
            return False
        card=self._close_followup_card()
        return not (card and card.get('next_sl_status') in ('error','waiting','unavailable')
                    and self._auto_adjust_on())

    def _register_manual_closes(self,text,rest=False,reason='手動平倉'):
        from .close_both import close_result_status
        by_profile={}
        for line in text.splitlines():
            if not line.strip():continue
            name=line.rsplit('｜',1)[0] if '｜' in line else self.profiles.active_name
            detail=line.rsplit('｜',1)[-1]
            role='internal' if detail.startswith('場內') else 'external'
            by_profile.setdefault(name,{})[role]=close_result_status(line)
        for name,roles in by_profile.items():
            closed=[r for r,s in roles.items() if s=='closed']
            if not closed:continue
            side='external' if 'external' in closed else 'internal'
            captured=getattr(self,'_close_both_target_roles',{})
            ticket=next((t for (n,t),r in captured.items() if n==name and r==side),None)
            previous=self._close_followup_card(name)
            # What an earlier press left open is closed by this one: the same
            # trade, so the same row (兩邊平倉 again, 休市平倉 again: it made a
            # second row, 2026-12-28).
            history=getattr(self,'close_history',None)
            seen={}
            for (n,t),r in captured.items():
                if n==name:seen.setdefault(r,[]).append(str(t))
            left=history.row_ended_by_press(name,roles,seen) if history is not None else None
            before=tuple((previous or {}).get('manual_closed_sides') or ()) if left is not None else ()
            if left is not None and (previous is None or previous.get('close_id')!=left['id']):
                previous=dict(left,close_id=left['id'],profile=name,ticket=left.get('ticket') or 'manual-'+str(time.time_ns()),
                              observed_at=time.time())
            # (within 30 s it is the same close pressed again - unless the 方案
            # was entered again in between: that close then got the time and
            # the 本筆盈虧 of the trade before, 2026-12-26)
            if previous and (left is not None or (ticket and str(previous.get('ticket'))==str(ticket)) or
                             (time.time()-previous.get('observed_at',0)<30
                              and not entered_again_after(self,name,previous))):
                card=previous
            else:
                history=getattr(self,'close_history',None)
                entry=history.open_entry(name) if history is not None else None
                card=dict(profile=name,ticket=ticket or 'manual-'+str(time.time_ns()),side=side,
                          outcome='closed',balance='',tp='',sl='',close_id=entry or str(time.time_ns()),
                          observed_at=time.time())
            if left is not None:
                self._left_side_ends(card,left,tuple(closed))
                card['observed_at']=time.time()      # what MT5 tells next is of this press
                if card.get('balance_verified') and not card.get('balance_recovery_pending'):
                    card.pop('balance_before_retry',None)      # written since: the sheet has the balance to compare with
            card.update(manual_operation=True,manual_closed_sides=tuple(dict.fromkeys((*before,*closed))),balance_verified=False,
                        balance_recovery_pending=True,close_reason='休市前平倉' if rest else reason,
                        followup_context=self._close_followup_context(name))
            card['counter_side']=self._close_counter_side(name)
            self._take_pending_close_pnl(name,card)
            if roles.get('internal') in ('closed','empty'):
                card.setdefault('internal_closed_confirmed_at',time.time())
                # This press closed 場內 (or found nothing there): what an
                # earlier look said about it is over. (場外 closed by 止盈,
                # 場內 closed by this press: every message and the record
                # still ended with 「場內平倉尚待確認 · 仍有持倉」.)
                card.pop('closure_note',None)
                card['internal_close_state']='closed'
            elif left is not None and card.get('internal_closed_confirmed_at'):
                pass                                 # closed by the press before
            elif self._profile_config(name).get('ui',{}).get('internal_platform') in ('cTrader','MT5'):
                card.setdefault('closure_note','場內平倉尚待確認')
            self.__dict__.setdefault('_close_followups',{})[name]=card
            self._after_close_cards()[name]=card
            self._record_close_card(card)
        self._refresh_after_close_card()

    def _prepare_sl_after_sync(self):
        """Recover a missed close while the app was away, only after cash sync.

        This is a preparation job, never a fabricated close card/history entry.
        The same worker requires BOTH bound accounts empty before changing SL.
        """
        from .post_close_sl import repeat_context,preparation_scope
        name=self.profiles.active_name;item=self.instruction
        if self._close_followup_card() is not None or item is None:return False
        ui=self.store.data.get('ui',{})
        if ui.get('last_auto_entry_sl_scope')!=preparation_scope(self.store.data):return False
        if ui.get('last_auto_entry_sl_context')!=repeat_context(name,self.store.data['sheet'].get('spreadsheet_url',''),item):return False
        try:
            if Decimal(str(ui.get('last_auto_entry_sl_points','')))!=item.expected_sl_points:return False
        except Exception:return False
        card=dict(profile=name,ticket='preparation-only',side='external' if ui.get('external_platform') in ('cTrader','MT5') else 'internal',
                  preparation_only=True,manual_operation=True,balance_verified=True,
                  followup_context=self._close_followup_context(name))
        return self._queue_next_sl(card,lambda:None)
