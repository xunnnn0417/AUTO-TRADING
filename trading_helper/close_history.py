"""Local 交易紀錄: a row at entry, the close result merged into the same row.
No broker configuration, credentials or trading actions."""
from datetime import datetime, timedelta, timezone
import json
import os
import math
from pathlib import Path
import time

FIELDS=('profile','ticket','side','outcome','balance','tp','sl','counter_side','daily_pnl',
        'internal_closed_confirmed_at','closure_note','balance_status','close_reason',
        'next_sl_value','next_sl_status',
        # entry (交易紀錄): written when the entry is confirmed
        'state','entry_at','internal_dir','external_dir','balance_before','entry_spread',
        # when the close result first arrived (any side): the day it belongs to
        'closed_at',
        # 本筆盈虧 per side ("約 " = estimated from the sheet)
        'pnl_internal','pnl_external',
        # an entry that stopped with one side: the side not entered ('' = it
        # was added later), the filled one's ticket and account (half_entry)
        'half','entry_ticket','entry_account',
        # the entry's position per side, {'internal': …, 'external': …}: which
        # close belongs to this row (another order of the same account does not)
        'tickets','left_open')


def current_day_rows(store, app):
    from .trading_day import trading_day_key
    settings = app.store.data.get('ui', {}).get('trading_day_separator', {}) or {}
    day = app._trading_day_now()
    rows = []
    for row in store.rows():
        if row.get('state') == 'open' and not row.get('outcome'):
            rows.append(row)        # still 持倉中 (even from an earlier day): always listed
            continue
        # The day of the CLOSE (a row opened yesterday and closed today is
        # today's); late balance repair never moves a close to another day.
        at = row.get('internal_closed_confirmed_at') or row.get('closed_at') or row.get('recorded_at', 0)
        if not isinstance(at,(int,float)) or not math.isfinite(at):
            at = row.get('recorded_at',0)
        try:
            moment = datetime.fromtimestamp(at, timezone(timedelta(hours=8)))
        except (ValueError,OverflowError,OSError):
            continue
        key, _, _ = trading_day_key(moment,
            summer_reset_hour=int(settings.get('summer_reset_hour', 6)),
            winter_reset_hour=int(settings.get('winter_reset_hour', 7)))
        if key == day:
            rows.append(row)
    return rows


class CloseHistory:
    def __init__(self,path):
        self.path=Path(path);self.error='';self._rows={}
        if self.path.exists():
            try:
                payload=json.loads(self.path.read_text(encoding='utf-8'))
                if not isinstance(payload,dict) or payload.get('version')!=1 or not isinstance(payload.get('rows'),list):
                    raise ValueError('格式不符')
                rows=payload['rows']
                if any(not isinstance(row,dict) or not isinstance(row.get('id'),str) or not row['id']
                       or not isinstance(row.get('recorded_at',0),(int,float)) or not math.isfinite(row.get('recorded_at',0)) for row in rows):
                    raise ValueError('紀錄列格式不符')
                if len({row['id'] for row in rows})!=len(rows):raise ValueError('紀錄識別重複')
                self._rows={row['id']:row for row in rows}
            except (ValueError,KeyError,OSError) as exc:
                self.error=f'平倉紀錄無法讀取，已保留原檔：{exc}'

    KEEP_DAYS = 90

    def _recent(self, rows):
        """Only the last KEEP_DAYS days are kept (the page shows today)."""
        cutoff = time.time() - self.KEEP_DAYS * 86400
        return {key: row for key, row in rows.items() if row.get('recorded_at', 0) >= cutoff}

    def open_entry(self, profile):
        """The 方案's latest entry still 持倉中 (its close joins that row)."""
        found=[r for r in self._rows.values() if r.get('profile')==profile and r.get('state')=='open'
               and not r.get('outcome')]
        return max(found,key=lambda r:r.get('entry_at') or 0)['id'] if found else None

    def record_entry(self, profile, *, internal_dir, external_dir, balance_before, spread='', at=None,
                     half='', ticket='', account='', tickets=None):
        """A row as soon as an entry is confirmed; an older 持倉中 row of the
        same 方案 that never got its close is marked 結果未記錄."""
        at=time.time() if at is None else at
        for row in list(self._rows.values()):
            if row.get('profile')==profile and row.get('state')=='open' and not row.get('outcome'):
                self.upsert(dict(close_id=row['id'],state='unknown',closure_note='平倉結果未記錄'))
        # The clock may give the same time to two entries recorded back to
        # back (Windows ticks are ~1 ms or more): never reuse another row's id.
        stamp=time.time_ns()
        while 'entry-'+str(stamp) in self._rows:
            stamp+=1
        self.upsert(dict(close_id='entry-'+str(stamp),profile=profile,state='open',entry_at=at,
                         internal_dir=internal_dir,external_dir=external_dir,
                         balance_before=balance_before,entry_spread=spread,
                         **(dict(tickets=dict(tickets)) if tickets else {}),
                         **(dict(half=half,entry_ticket=ticket,entry_account=account) if half else {})))

    def _save(self, updated):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        temp=self.path.with_suffix('.json.tmp')
        temp.write_text(json.dumps(dict(version=1,rows=list(updated.values())),ensure_ascii=False,indent=2),encoding='utf-8')
        os.replace(temp,self.path)
        self._rows=updated

    def rename_profile(self, old, new):
        """The 方案 was renamed: its rows go with it. (They stayed under the
        old name: the open trade's row never got its close, and the close
        made a second row without the entry.) Returns how many rows moved."""
        if self.error or not old or not new or old==new:
            return 0
        moved=[key for key,row in self._rows.items() if row.get('profile')==old]
        if not moved:
            return 0
        updated={key:(dict(row,profile=new) if key in moved else row) for key,row in self._rows.items()}
        self._save(updated)
        return len(moved)

    def end_unrecorded(self, profile, note):
        """The 方案 is gone (deleted): its 持倉中 rows can never get their
        close. They are marked like an entry whose close was never seen, so a
        new 方案 of the same name does not start as 持倉中."""
        if self.error:
            return 0
        found=[row['id'] for row in self._rows.values()
               if row.get('profile')==profile and row.get('state')=='open' and not row.get('outcome')]
        for identifier in found:
            self.upsert(dict(close_id=identifier,state='unknown',closure_note=note))
        return len(found)

    def row(self, identifier):
        found = self._rows.get(identifier) if identifier else None
        return dict(found) if found else None

    def left_row(self, profile, role, ticket=''):
        """The row of a close that left this side open. By its position number
        it is found at any time (LAB restarted, 方案 renamed, day changed);
        without one ("") only while it is the 方案's latest row."""
        found = [r for r in self._rows.values() if r.get('profile') == profile and r.get('outcome')
                 and role in (r.get('left_open') or {}) and (not ticket or r['left_open'][role] == ticket)]
        if not found:
            return None
        newest = max(found, key=lambda r: r.get('recorded_at') or 0)
        if not ticket and any(r.get('profile') == profile and (r.get('recorded_at') or 0) > (newest.get('recorded_at') or 0)
                              for r in self._rows.values()):
            return None
        return dict(newest)

    def row_ended_by_press(self, profile, sides, tickets):
        """The row whose side left open is closed by this press. ``sides``:
        what it found, {role: closed / empty / review}; ``tickets``: the
        position numbers it saw, {role: [...]}. The number decides. Without
        one (cTrader) only when nothing was open where that row had closed
        already, and no number is another one: else it is another trade (it
        was written over the one before, 2026-12-28)."""
        closed = [role for role, status in sides.items() if status == 'closed']
        found = {role for role, status in sides.items() if status != 'empty'}
        for role in closed:
            for ticket in filter(None, tickets.get(role) or ()):
                row = self.left_row(profile, role, ticket)
                if row is not None:
                    return row
        for role in closed:
            row = self.left_row(profile, role)
            if row is None or not found <= set(row['left_open']):
                continue
            known = {**(row.get('tickets') or {}), **{r: t for r, t in row['left_open'].items() if t}}
            if all(ticket == known[r] for r in known if known[r] for ticket in tickets.get(r) or ()):
                return row
        return None

    def rows(self):
        return sorted((dict(row) for row in self._rows.values()),key=lambda row:row.get('recorded_at',0),reverse=True)

    def upsert(self,card,**values):
        if self.error:
            raise ValueError(self.error)
        identifier=card.get('close_id')
        if not identifier:
            return
        old=self._rows.get(identifier,{})
        row=dict(old,id=identifier,recorded_at=old.get('recorded_at',time.time()))
        for key in FIELDS:
            if key in card:
                row[key]=card[key]
            if key in values:
                row[key]=values[key]
        if old.get('internal_closed_confirmed_at'):
            row['internal_closed_confirmed_at']=old['internal_closed_confirmed_at']
        if (card.get('internal_closed_confirmed_at') and 'closure_note' not in card
                and str(row.get('closure_note','')).startswith('場內平倉尚待確認')):
            row.pop('closure_note')        # confirmed since: the card dropped the note, the row kept it
        if row.get('outcome') and row.get('state')=='open':
            row['state']='closed'          # the close result joined the entry row
        if row.get('outcome') and not row.get('closed_at'):
            row['closed_at']=time.time()   # first time a close result is known
        if row.get('balance'):
            row.pop('balance_status',None)
        if row==old:
            return
        updated=self._recent(dict(self._rows));updated[identifier]=row
        self.path.parent.mkdir(parents=True,exist_ok=True)
        temp=self.path.with_suffix('.json.tmp')
        temp.write_text(json.dumps(dict(version=1,rows=list(updated.values())),ensure_ascii=False,indent=2),encoding='utf-8')
        os.replace(temp,self.path)
        self._rows=updated


def _ago(at, now=None):
    now = time.time() if now is None else now
    s = max(0, int(now - at))
    if s < 60:
        return f"{s} 秒前"
    if s < 3600:
        return f"{s // 60} 分 {s % 60} 秒前"
    if s < 86400:
        return f"{s // 3600} 小時 {s % 3600 // 60} 分前"
    return f"{s // 86400} 天 {s % 86400 // 3600} 小時前"


def _hms(at):
    try:
        return datetime.fromtimestamp(at, timezone(timedelta(hours=8))).strftime('%H:%M:%S')
    except (OverflowError, OSError, ValueError, TypeError):
        return '—'


def is_open(row):
    return row.get('state') == 'open' and not row.get('outcome')


# 交易紀錄 排序：電腦、手機共用（點一下在兩種之間切換）。
SORT_LABELS = {'entry': '進場時間', 'close': '平倉時間'}


def close_time(row):
    """When the trade ended: 場內平倉確認, else the first close result, else
    the row's own time (an entry row's recorded_at is its 進場 time)."""
    for key in ('internal_closed_confirmed_at', 'closed_at', 'recorded_at'):
        at = row.get(key)
        if isinstance(at, (int, float)) and math.isfinite(at) and at > 0:
            return at
    return 0


def sort_rows(rows, by='entry'):
    """持倉中 always on top (newest entry first); the rest newest first by
    進場 time (default) or 平倉 time."""
    def entry(row):
        at = row.get('entry_at') or row.get('recorded_at', 0)
        return at if isinstance(at, (int, float)) and math.isfinite(at) else 0
    held = sorted((r for r in rows if is_open(r)), key=entry, reverse=True)
    done = sorted((r for r in rows if not is_open(r)),
                  key=close_time if by == 'close' else entry, reverse=True)
    return held + done


def history_widget(store,parent=None,app=None):
    """交易紀錄: the same closed-card painter as 目前持倉, an entry line under it.
    Open from the top down to the first closed row (持倉中 ones above it
    too); the others are one line, click to open / fold (back to that each
    time the page is opened)."""
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QGridLayout,QComboBox,QLabel,
                                   QScrollArea,QFrame,QPushButton)
    from .live_pnl_view import LivePnlBar, GAIN, LOSS, MUTED
    from PySide6.QtGui import QPainter
    from .compact_controls import paint_chevron

    ROW = 'QFrame#closeHistoryRow{background:#101015;border:1px solid #2c2933;border-radius:7px;}'
    SMALL = f'color:{MUTED};font-size:11px;'

    def rich(text, style=SMALL, align=Qt.AlignLeft | Qt.AlignVCenter):
        label = QLabel(text); label.setTextFormat(Qt.RichText)
        label.setStyleSheet(style); label.setAlignment(align)
        return label

    class RowName(QLabel):
        """The 方案 name of a row. When the row has no room it is the name
        that gives way (cut in the middle, as the 方案 boxes do; the whole
        name on hover) - one long name used to cut the right end off every
        row: 「持倉中」 → 「持」, the amounts and the times."""
        def __init__(self, name, size=12):
            super().__init__()
            self.name = str(name)
            self.setTextFormat(Qt.PlainText)
            self.setStyleSheet(f'color:#ffffff;font-size:{size}px;font-weight:bold;')
            self.setToolTip(self.name)
            self.setText(self.name)

        def _full(self):
            self.ensurePolished()
            return self.fontMetrics().horizontalAdvance(self.name) + 2

        def sizeHint(self):
            hint = super().sizeHint(); hint.setWidth(self._full()); return hint

        def minimumSizeHint(self):
            hint = super().minimumSizeHint(); hint.setWidth(min(self._full(), 72)); return hint

        def resizeEvent(self, event):
            super().resizeEvent(event)
            text = self.fontMetrics().elidedText(self.name, Qt.ElideMiddle, self.width())
            if text != self.text():
                self.setText(text)

    def trade_pnl_html(row):
        """「本筆 場內 -$1,240.00 場外 約 +$1,260.00」 for the folded line."""
        out = '本筆'
        for word, key in (('場內', 'pnl_internal'), ('場外', 'pnl_external')):
            value = str(row.get(key) or '—')
            approx = '約 ' if value.startswith('約 ') else ''
            number = value[len(approx):]
            color = GAIN if number.startswith('+') else LOSS if number.startswith('-') else MUTED
            out += f"　{word} {approx}<span style='color:{color}'>{number}</span>"
        return out

    def side(word, value):
        text = {'BUY': '多', 'SELL': '空'}.get(value, value or '—')
        color = GAIN if text == '多' else LOSS if text == '空' else MUTED
        return f"{word} <span style='color:{color}'>{text}</span>"

    class ProfileFilter(QComboBox):
        def wheelEvent(self,event):
            event.ignore()      # the list below scrolls, the filter stays (as gui.ChevronCombo)

        def paintEvent(self,event):
            super().paintEvent(event)
            painter=QPainter(self)
            paint_chevron(painter,self.width()-14,self.height()/2,self.view().isVisible())

    class Clickable(QFrame):
        def __init__(self, toggle):
            super().__init__(); self._toggle = toggle
            self.setCursor(Qt.PointingHandCursor)

        def mouseReleaseEvent(self, event):
            if event.button() == Qt.LeftButton:
                self._toggle()
            super().mouseReleaseEvent(event)

    class HistoryView(QWidget):
        def __init__(self):
            super().__init__(parent);self.limit=25;self.toggled={};self._clocks=[];self._cards={}
            layout=QVBoxLayout(self);layout.setContentsMargins(0,12,0,0)
            head=QHBoxLayout();self.filter=ProfileFilter();self.filter.setFixedWidth(190)
            self.filter.setStyleSheet('QComboBox{padding-right:26px;}QComboBox::down-arrow{image:none;}')
            self.filter.currentTextChanged.connect(self._from_top);head.addWidget(self.filter,0,Qt.AlignVCenter)
            # 排序：點一下就在 進場時間／平倉時間 之間切換（持倉中永遠在最上面）
            from .ui_theme import themed_icon
            self.sort_by='entry'
            self.sort_button=QPushButton();self.sort_button.setObjectName('closeHistorySort')
            self.sort_button.setIcon(themed_icon('arrow-up-down','#c9c3d6',14))
            self.sort_button.setCursor(Qt.PointingHandCursor);self.sort_button.setFixedHeight(self.filter.sizeHint().height())
            self.sort_button.setAccessibleName('交易紀錄排序')
            self.sort_button.clicked.connect(self.toggle_sort);head.addWidget(self.sort_button,0,Qt.AlignVCenter)
            self._show_sort()
            self.caption=QLabel();head.addWidget(self.caption);head.addStretch();layout.addLayout(head)
            self.scroll=QScrollArea();self.scroll.setWidgetResizable(True);self.scroll.setFrameShape(QFrame.NoFrame)
            self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)   # a row never scrolls sideways
            layout.addWidget(self.scroll)
            # 「N 分 N 秒前」 keeps counting while the page is shown
            self.clock=QTimer(self);self.clock.setInterval(1000);self.clock.timeout.connect(self._tick)
            self.refresh()

        def showEvent(self,event):
            # Each time the page is opened: only the first row open again.
            super().showEvent(event);self.toggled.clear();self._from_top();self.clock.start()

        def hideEvent(self,event):
            super().hideEvent(event);self.clock.stop()

        def _show_sort(self):
            self.sort_button.setText(' 依'+SORT_LABELS[self.sort_by])
            self.sort_button.setToolTip('持倉中在最上面，其餘依'+SORT_LABELS[self.sort_by]+'新到舊。點一下改成依'
                                        +SORT_LABELS['close' if self.sort_by=='entry' else 'entry'])

        def toggle_sort(self):
            self.sort_by='close' if self.sort_by=='entry' else 'entry'
            self._show_sort();self._from_top()

        def _from_top(self,*_):
            """A different list (page opened, other 方案, other order): from its start."""
            self.refresh();self.scroll.verticalScrollBar().setValue(0)

        def _tick(self):
            for label, make in self._clocks:
                try:label.setText(make())
                except RuntimeError:pass

        def _flip(self, key, expanded):
            """Only this row changes, where it is: building all 25 again took
            0.3 s and put the list back at its top (2026-12-25)."""
            self.toggled[key] = not expanded
            old, row = self._cards.get(key, (None, None))
            body = self.scroll.widget().layout() if self.scroll.widget() is not None else None
            index = body.indexOf(old) if body is not None and old is not None else -1
            if index < 0:
                self.refresh(); return
            self._clocks = [(label, make) for label, make in self._clocks if not old.isAncestorOf(label)]
            new = self._card(row, key, not expanded); self._cards[key] = (new, row)
            body.insertWidget(index, new); body.removeWidget(old); old.hide(); old.deleteLater()

        def _entry_grid(self, row):
            grid=QGridLayout();grid.setHorizontalSpacing(12);grid.setVerticalSpacing(3)
            right=Qt.AlignRight|Qt.AlignVCenter
            before=row.get('balance_before')
            grid.addWidget(rich(f"{side('場內',row.get('internal_dir'))}　{side('場外',row.get('external_dir'))}　·　"
                                f"進場前餘額 <span style='color:#ffffff'>{before or '—'}</span>"
                                +(f"　·　進場點差 <span style='color:#ffffff'>{row['entry_spread']}</span>"
                                  if row.get('entry_spread') else '')),0,0)
            entry=row.get('entry_at')
            if is_open(row):
                make=lambda r=row:f"進場 {_hms(r.get('entry_at'))} · {_ago(r.get('entry_at') or 0)}"
                label=rich(make(),SMALL,right);self._clocks.append((label,make));grid.addWidget(label,0,1)
            else:
                closed=close_time(row)
                make=lambda e=entry,c=closed:((f"進場 {_hms(e)}　→　" if e else '')+f"平倉 {_hms(c)} · {_ago(c)}")
                label=rich(make(),SMALL,right);self._clocks.append((label,make));grid.addWidget(label,0,1)
                pnl=str(row.get('daily_pnl','—'))
                color=GAIN if pnl.startswith('+') else LOSS if pnl.startswith('-') else '#c1bacc'
                grid.addWidget(rich(f"每日盈虧 <span style='color:{color}'>{pnl}</span>"),1,0)
                done=bool(row.get('balance'))
                grid.addWidget(rich('餘額與每日盈虧已寫回、讀回確認' if done else '餘額尚待更新',
                                    'color:'+('#8fbaa0' if done else '#c8ad7b')+';font-size:11px;',right),1,1)
            grid.setColumnStretch(0,1)
            return grid

        def _card(self, row, key, expanded):
            frame=Clickable(lambda k=key,e=expanded:self._flip(k,e));frame.setObjectName('closeHistoryRow')
            frame.setStyleSheet(ROW)
            if not expanded:
                line=QHBoxLayout(frame);line.setContentsMargins(16,8,16,8);line.setSpacing(10)
                line.addWidget(rich("<span style='color:#8d879b'>▸</span>",''))
                line.addWidget(RowName(row.get('profile','')))
                outcome=row.get('outcome');where='場內' if row.get('side')=='internal' else '場外'
                if outcome in ('tp','sl'):
                    fg,bg=(GAIN,'#173626') if outcome=='tp' else (LOSS,'#3a1d24')
                    tag=QLabel(where+('止盈' if outcome=='tp' else '止損'))
                else:
                    fg,bg,tag=('#d8d2e6','#2b2735',QLabel(row.get('close_reason') or '已平倉'))
                tag.setStyleSheet(f'color:{fg};background:{bg};border-radius:4px;padding:1px 7px;font-size:11px;')
                line.addWidget(tag)
                pnl=str(row.get('daily_pnl','—'))
                color=GAIN if pnl.startswith('+') else LOSS if pnl.startswith('-') else '#c1bacc'
                line.addWidget(rich(f"每日盈虧 <span style='color:{color}'>{pnl}</span>"))
                if row.get('pnl_internal') or row.get('pnl_external'):
                    line.addWidget(rich(trade_pnl_html(row)))
                line.addStretch()
                entry=row.get('entry_at');closed=close_time(row)
                make=lambda e=entry,c=closed:((f"進場 {_hms(e)}　→　" if e else '')+f"平倉 {_hms(c)} · {_ago(c)}")
                label=rich(make(),SMALL,Qt.AlignRight|Qt.AlignVCenter);self._clocks.append((label,make))
                line.addWidget(label)
                return frame
            cell=QVBoxLayout(frame);cell.setContentsMargins(16,10,16,10);cell.setSpacing(6)
            if is_open(row):
                top=QHBoxLayout()
                top.addWidget(RowName(row.get('profile',''),13))
                top.addStretch();top.addWidget(rich('持倉中',SMALL));cell.addLayout(top)
            else:
                bar=LivePnlBar(compact=True)
                # its own 「場內平倉確認 …」 footer is the line under the card now
                shown={k:v for k,v in row.items() if k!='internal_closed_confirmed_at'}
                bar.set_closed(dict(shown,ticket=row['id']))
                bar.setFixedHeight(bar.minimumHeight());cell.addWidget(bar)   # 128, +1 row with 本筆盈虧
            cell.addLayout(self._entry_grid(row))
            return frame

        def refresh(self,*_):
            rows=current_day_rows(store,app) if app is not None else store.rows()
            rows=sort_rows(rows,self.sort_by)
            chosen=self.filter.currentText() or '全部方案'
            names=['全部方案',*sorted({r.get('profile','') for r in rows if r.get('profile')})]
            self.filter.blockSignals(True);self.filter.clear();self.filter.addItems(names)
            self.filter.setCurrentText(chosen if chosen in names else '全部方案');self.filter.blockSignals(False)
            if self.filter.currentText()!='全部方案':rows=[r for r in rows if r.get('profile')==self.filter.currentText()]
            self.caption.setText(store.error or ('本交易日 · ' if app is not None else '')
                                 +f'共 {len(rows)} 筆 · 持倉中在最上面 · 點一下展開／收合')
            content=QWidget();content.setObjectName('closeHistoryRows');content.setStyleSheet('QWidget#closeHistoryRows{background:#09090c;}')
            body=QVBoxLayout(content);body.setContentsMargins(0,0,8,0);body.setSpacing(12)
            self._clocks=[];self._cards={}
            # Open from the top: every 持倉中 row, down to and including the
            # first closed one; everything after it is one line.
            opened=set()
            for row in rows:
                opened.add(row['id'])
                if not is_open(row):
                    break
            for row in rows[:self.limit]:
                key=row['id']
                expanded=key in opened
                if key in self.toggled:expanded=self.toggled[key]
                card=self._card(row,key,expanded);self._cards[key]=(card,row);body.addWidget(card)
            if not rows:body.addWidget(QLabel('尚無交易紀錄。',alignment=Qt.AlignCenter))
            if len(rows)>self.limit:
                more=QPushButton('載入更多');more.clicked.connect(self.more);body.addWidget(more)
            # The list stays where it was: a record that changes while it is
            # read, 載入更多 and the like must not throw it back to its top.
            bar=self.scroll.verticalScrollBar();at=bar.value()
            body.addStretch();old=self.scroll.takeWidget();self.scroll.setWidget(content)
            if old:old.deleteLater()
            if at:
                content.adjustSize();bar.setRange(0,max(0,content.sizeHint().height()-self.scroll.viewport().height()))
                bar.setValue(at)

        def more(self):
            self.limit+=25;self.refresh()
    return HistoryView()
