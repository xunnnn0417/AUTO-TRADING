"""Read-only profile selection. Execution delegates to the existing close workflow."""
import copy
import threading
from types import SimpleNamespace
from PySide6.QtCore import Qt,QTimer,QSignalBlocker
from PySide6.QtWidgets import QFrame,QWidget,QVBoxLayout,QHBoxLayout,QLabel,QCheckBox,QPushButton,QScrollArea
from .live_pnl_view import SIDE_LONG,SIDE_SHORT
from .close_followup import binding_context
from .waiting_text import set_waiting_label


QUICK_MT5_AGE = 6.0   # seconds: 目前持倉's MT5 read still counts as fresh


class QuickPort:
    """Answers 「which positions does this side hold」 from what the helper
    already knows, and only reads the platform's whole list when it must:
    - MT5: 目前持倉 reads every account all the time (no screen reading);
    - cTrader: only the 「全部平倉」 button's text (how many / none), the
      direction from 交易紀錄 of the entry the helper made.
    Anything unclear falls back to the full read. Closing re-checks anyway."""

    def __init__(self, app, name, config, port):
        self.app, self.name, self.config, self.port = app, name, config, port
        self._account_binding = getattr(port, '_account_binding', {})

    def snapshot_positions(self, platform, role):
        try:
            quick = (self._mt5(role) if platform == 'MT5' else
                     self._ctrader(role) if platform == 'cTrader' else None)
        except Exception:
            quick = None
        if quick is not None:
            return quick
        result = self.port.snapshot_positions(platform, role)
        self._account_binding = getattr(self.port, '_account_binding', {})
        return result

    def _expected(self, platform, role):
        return str(self.config.get('platforms', {}).get(platform, {})
                   .get('account_number', {}).get(role, '') or '').strip()

    def _mt5(self, role):
        import time
        monitor = getattr(self.app, '_live_pnl_monitor', None)
        expected = self._expected('MT5', role)
        if monitor is None or not expected:
            return None
        found, fresh = [], False
        for key, tickets in list((getattr(monitor, '_open', None) or {}).items()):
            if str(key[1]) != expected:
                continue
            if time.monotonic() - getattr(monitor, '_read_at', {}).get(key, -1e9) > QUICK_MT5_AGE:
                return None                    # not read lately: read it now
            fresh = True
            for ticket in tickets:
                direction = getattr(monitor, '_directions', {}).get(int(ticket))
                if direction not in ('BUY', 'SELL'):
                    return None
                found.append(SimpleNamespace(ticket=str(ticket), direction=direction, account_id=expected))
        return found if fresh else None

    def _ctrader(self, role):
        import re
        from .close_both import NOTHING_TO_CLOSE
        from .bulk_close_calibration import ctrader_close_all_state
        _profile, window = self.port._bound('cTrader', role)   # account checked on screen
        _rect, caption = ctrader_close_all_state(window)
        expected = self._expected('cTrader', role)
        if not caption or not expected:
            return None
        if NOTHING_TO_CLOSE.search(caption):
            return []
        count = re.search(r'(\d+)', caption)
        history = getattr(self.app, 'close_history', None)
        entry_id = history.open_entry(self.name) if history is not None else None
        row = next((r for r in history.rows() if r['id'] == entry_id), None) if entry_id else None
        direction = (row or {}).get('internal_dir' if role == 'internal' else 'external_dir')
        if not count or direction not in ('BUY', 'SELL'):
            return None                         # not the helper's own entry: read the list
        return [SimpleNamespace(ticket=f'ctrader-{role}-{i}', direction=direction, account_id=expected)
                for i in range(int(count.group(1)))]

    def recorded_direction(self, role):
        """The direction of the helper's own open entry for this 方案 (None if none)."""
        history = getattr(self.app, 'close_history', None)
        try:
            entry_id = history.open_entry(self.name) if history is not None else None
            row = next((r for r in history.rows() if r['id'] == entry_id), None) if entry_id else None
        except Exception:
            return None
        direction = (row or {}).get('internal_dir' if role == 'internal' else 'external_dir')
        return direction if direction in ('BUY', 'SELL') else None


def _minimized(exc):
    """cTrader minimized: its list cannot be read, but closing opens the
    window and reads it again before pressing anything."""
    return '縮小' in str(exc)


def _deferred_side(port, name, config, role, label, platform):
    expected = str(config.get('platforms', {}).get(platform, {}).get('account_number', {}).get(role, '') or '').strip()
    if not expected:
        return None
    launch = (config.get('platforms', {}).get(platform, {}).get('launch', {}) or {}).get(role) or {}
    server = str(launch.get('profile_hex') or launch.get('profile') or name)
    recorded = getattr(port, 'recorded_direction', None)
    direction = recorded(role) if callable(recorded) else None
    return dict(role=role, label=label, platform=platform, directions=[direction] if direction else [],
                account_key=(platform, expected, server), check_on_close=True)


def _window_missing(exc):
    """The bound window is not open at all (same words as the close result's
    「未找到綁定視窗」): nothing on that side can be read or closed."""
    text=str(exc)
    return 'No visible window matched:' in text or '綁定帳號對應 0 個主視窗' in text


def nothing_to_read_word(app,name):
    """What to call a listed 方案 that holds nothing: 「沒持倉」 when a
    platform of it was read, else why nothing could be read on this computer
    (it was 「沒持倉」 also with no platform chosen at all)."""
    try:
        ui=app.profiles.load_profile(name).get('ui',{})
        chosen=[ui.get(role+'_platform') for role in ('internal','external')]
    except Exception:
        return '沒持倉'
    if any(platform in ('cTrader','MT5') for platform in chosen):return '沒持倉'
    return '平台在其他裝置' if '其他裝置' in chosen else '沒選平台'


def collect_close_profiles(configs,factory,*,progress=None,cancelled=lambda:False):
    rows=[];unknown=[];read=[]
    # 方案 -> unread 場內/場外, and those of them whose window is not open.
    unread_sides={};not_open={}
    for name,config in configs:
        if cancelled():break
        sides=[];unread=[];deferred=[];port=factory(name,config)
        for role,label in (('internal','場內'),('external','場外')):
            if cancelled():return dict(rows=rows,unknown=unknown)
            platform=config.get('ui',{}).get(role+'_platform')
            if platform not in ('cTrader','MT5'):continue
            try:
                positions=port.snapshot_positions(platform,role)
                if not isinstance(positions,(tuple,list)) or any(not getattr(p,'ticket',None) for p in positions):
                    raise ValueError('持倉未確認')
                if not positions:continue
                identities={str(p.account_id) for p in positions}
                if len(identities)!=1:raise ValueError('帳戶不唯一')
                expected=str(config.get('platforms',{}).get(platform,{}).get('account_number',{}).get(role,'') or '').strip()
                if expected and identities!={expected}:
                    raise ValueError('目前平台帳戶與方案綁定不符')
                account=getattr(port,'_account_binding',{}).get((platform,role))
                server=str(getattr(account,'server','')).casefold()
                if platform=='cTrader':
                    # cTrader shows no server: two brokers' same number must
                    # not count as one account - its own cTrader profile does.
                    launch=(config.get('platforms',{}).get(platform,{}).get('launch',{}) or {}).get(role) or {}
                    server=str(launch.get('profile_hex') or launch.get('profile') or name)
                key=(platform,next(iter(identities)),server)
                directions=sorted({p.direction for p in positions if p.direction in ('BUY','SELL')})
                if not directions:raise ValueError('方向未確認')
                sides.append(dict(role=role,label=label,platform=platform,directions=directions,account_key=key))
            except Exception as exc:
                side=_deferred_side(port,name,config,role,label,platform) if platform=='cTrader' and _minimized(exc) else None
                if side is None:
                    unread.append(label)
                    if _window_missing(exc):not_open.setdefault(name,[]).append(label)
                else:deferred.append(side)
        if cancelled():break
        # A minimized cTrader does not block the 方案: it is closed with the
        # rest (closing opens it and re-reads). Listed when the other side
        # holds a position or the helper's own entry says this side does.
        for side in deferred:
            if sides or side['directions']:sides.append(side)
            else:unread.append(side['label'])
        sides.sort(key=lambda side:side['role']!='internal')
        if unread:unknown.append(name);unread_sides[name]=list(unread)
        if sides:
            rows.append(dict(name=name,sides=sides,config=config,enabled=not unread,unread=unread))
        read.append(name)
        if progress:progress(dict(rows=list(rows),unknown=list(unknown),read=list(read),ready=False))
    return dict(rows=rows,unknown=unknown,read=read,unread_sides=unread_sides,not_open=not_open)


def begin_selection(app):
    from .gui import QMessageBox
    current=getattr(app,'_close_selection_dialog',None)
    if current is not None and current.isVisible():current.reject();return
    emergency=getattr(app,'emergency',None)
    if emergency is not None and not getattr(app,'_active_tasks',0) and emergency.event.is_set():
        # A stop that is over (兩邊平倉 stopped a moment ago, nothing running
        # now) made every read of this list fail: 「持倉未確認」, the key grey,
        # until something else was pressed (2026-12-26). As for any other new
        # operation it ends here.
        emergency.reset();app.signals.status.emit('就緒');app.log('已解除緊急停止，重新讀取持倉。')
    box=QMessageBox(app);box.setWindowTitle('兩邊平倉');box.setIcon(QMessageBox.Critical)
    box.setProperty('phoneDialog',True);box.setProperty('closeSelection',True)
    box.setProperty('noticeText','正在讀取各方案持倉，請稍候…')
    box.setText('正在讀取各方案持倉，請稍候…')
    panel=getattr(box,'_side_panel',None)
    if panel is not None:
        box.setFixedWidth(panel.FLYOUT_WIDTH)
        # The sidebar button remains clickable to toggle only this selection.
        box.setWindowModality(Qt.NonModal)
    head=QHBoxLayout();box.selection_count=QLabel();head.addWidget(box.selection_count);head.addStretch()
    box.select_all=QPushButton('全選');box.select_all.setProperty('phoneHidden',True);box.select_all.setEnabled(False);head.addWidget(box.select_all)
    box._auxiliary_layout.addLayout(head)
    box.selection_scroll=QScrollArea();box.selection_scroll.setWidgetResizable(True);box.selection_scroll.setFrameShape(QFrame.NoFrame)
    box.selection_scroll.setStyleSheet('QScrollArea{background:transparent;border:0;}QScrollBar:vertical{background:#16141c;width:6px;}QScrollBar::handle:vertical{background:#645b73;min-height:28px;border-radius:3px;}QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}')
    box.selection_scroll.viewport().setStyleSheet('background:#101015;');box._auxiliary_layout.addWidget(box.selection_scroll)
    box.selection_scroll.setFixedHeight(65)
    content=QWidget();content.setObjectName('closePlanChoices');content.setStyleSheet('QWidget#closePlanChoices{background:#101015;}')
    layout=QVBoxLayout(content);layout.setContentsMargins(0,0,6,0);layout.setSpacing(8);layout.addStretch()
    box.selection_scroll.setWidget(content);box._close_layout=layout
    box.selection_problem=QLabel();box.selection_problem.setWordWrap(True);box.selection_problem.setStyleSheet('color:#c8ad7b;font-size:11px;');box._auxiliary_layout.addWidget(box.selection_problem)
    warning=QLabel('會關閉所選方案綁定帳戶的全部持倉，\n包含同帳戶其他交易，無法復原。')
    warning.setWordWrap(True);warning.setStyleSheet('color:#ff909b;font-size:12px;');box._auxiliary_layout.addWidget(warning)
    box.selection_warning=warning
    cancel=box.addButton('取消',QMessageBox.RejectRole);box.setDefaultButton(cancel)
    box.execute_button=box.addButton('立即平倉',QMessageBox.AcceptRole);box.execute_button.setProperty('danger',True);box.execute_button.setEnabled(False)
    box.execute_button.setStyleSheet('QPushButton{background:#8f2f3f;border:1px solid #c25466;color:white;}QPushButton:disabled{background:#29242c;border-color:#443644;color:#786d7c;}')
    box._close_rows=[];box._close_checks={};box._close_cells={};box._close_ready=False
    box._close_cancel=threading.Event()
    box.finished.connect(lambda *_:box._close_cancel.set())
    box.destroyed.connect(box._close_cancel.set)
    box.countdown_hint=QLabel();box.countdown_hint.setWordWrap(True);box.countdown_hint.hide()
    box.countdown_hint.setStyleSheet('color:#a79bc1;font-size:11px;');box._auxiliary_layout.addWidget(box.countdown_hint)
    def toggle():
        box._close_touched=True
        checks=[box._close_checks[r['name']] for r in box._close_rows
                if r['enabled'] and not needs_countdown(r)]
        value=not all(c.isChecked() for c in checks)
        for check in checks:check.setChecked(value)
    box.select_all.clicked.connect(toggle)
    box.execute_button.clicked.connect(lambda:execute_selection(app,box))
    app._close_selection_dialog=box
    # The owner is explicit even when the command came from the phone.
    box._close_from_side=bool(getattr(app,'_side_action_active',False))
    box._close_phone=app._phone_started_action('close_both')
    if panel is not None:box.show()
    else:box.open()
    names=app.profiles.names()
    # The visible/current plan is useful first; never wait for unused plans.
    names=sorted(names,key=lambda name:name!=app.profiles.active_name)
    configs=[(name,app._profile_config(name)) for name in names]
    day=app._trading_day_now()
    box._close_configs=configs;box._close_day=day
    inventory=getattr(app,'_close_inventory',None)
    if inventory is not None:
        apply_selection(app,dict(inventory.cache.snapshot(configs,day),box=box,day=day))
        inventory.tick(force=True)
        return
    stop=box._close_cancel
    signal=app.signals.close_selection_read
    def publish(result):
        if not stop.is_set():
            try:signal.emit(dict(result,box=box,day=day))
            except RuntimeError:stop.set()  # owner was destroyed
    def task():
        from .demo_broker_port import DemoUiBrokerPort
        def factory(name,config):
            proxy=SimpleNamespace(config=config,windows=app.windows,emergency=app.emergency)
            port=DemoUiBrokerPort(proxy,app.log);port.view_only=True
            return QuickPort(app,name,config,port)
        try:
            result=collect_close_profiles(configs,factory,progress=publish,cancelled=stop.is_set)
        except Exception:
            result=dict(rows=[],unknown=[name for name,_ in configs])
        publish(dict(result,ready=True))
    app._start('讀取平倉方案',task,hide_during=False,pause_live=False,read_only=True)


class _ChoiceFrame(QFrame):
    """A 方案 row: a click anywhere in its box ticks it, not only the checkbox."""
    check=None
    def mousePressEvent(self,event):
        if event.button()==Qt.LeftButton and self.check is not None and self.check.isEnabled():event.accept()
        else:super().mousePressEvent(event)
    def mouseReleaseEvent(self,event):
        check=self.check
        if event.button()==Qt.LeftButton and check is not None and check.isEnabled() and self.rect().contains(event.position().toPoint()):
            check.click();event.accept()
        else:super().mouseReleaseEvent(event)


def apply_selection(app,payload):
    if payload.get('inventory'):
        inventory=getattr(app,'_close_inventory',None)
        if inventory is not None:inventory.accept(payload)
        return
    box=payload['box']
    if box is not getattr(app,'_close_selection_dialog',None) or not box.isVisible():return
    if box._close_cancel.is_set():return
    previous={row['name']:row for row in box._close_rows}
    box._close_rows=payload['rows'];box._close_day=payload['day'];box._close_ready=payload.get('ready',True)
    present={row['name'] for row in box._close_rows}
    for name in set(box._close_checks)-present:
        frame=box._close_cells.pop(name);box._close_layout.removeWidget(frame);frame.deleteLater()
        del box._close_checks[name]
    if box._close_rows or box._close_ready:
        box.setText('選擇要平倉的方案');box.setProperty('noticeText','選擇要平倉的方案')
    layout=box._close_layout
    for i,row in enumerate(box._close_rows):
        check=box._close_checks.get(row['name'])
        if check is not None and previous.get(row['name'])==row:continue
        if check is not None:
            old=box._close_cells[row['name']];layout.removeWidget(old)
            check.setParent(None);old.deleteLater()
        frame=_ChoiceFrame();frame.setObjectName('choice'+str(i));frame.setStyleSheet(f'QFrame#choice{i}{{background:#18161f;border:1px solid #393441;border-radius:6px;}}')
        box._close_cells[row['name']]=frame
        cell=QVBoxLayout(frame);cell.setContentsMargins(12,10,12,10);cell.setSpacing(8)
        head=QHBoxLayout()
        if check is None:
            check=QCheckBox(row['name'])
            from .ui_theme import install_checkmark_only_indicator
            install_checkmark_only_indicator(check)
            check.setChecked(False)
            check.toggled.connect(lambda _value,b=box:update_selection(b))
            check.clicked.connect(lambda *_a,b=box:setattr(b,'_close_touched',True))
        with QSignalBlocker(check):
            check.setEnabled(row['enabled'])
            if not row['enabled']:check.setChecked(False)
        box._close_checks[row['name']]=check;head.addWidget(check);head.addStretch()
        frame.check=check;frame.setCursor(Qt.PointingHandCursor if row['enabled'] else Qt.ArrowCursor)
        check.show()
        if row['name']==app.profiles.active_name:
            label=QLabel('目前方案');label.setStyleSheet('color:#a79bc1;font-size:11px;');head.addWidget(label)
        cell.addLayout(head);chips=QHBoxLayout();chips.setContentsMargins(24,0,0,0);chips.setSpacing(8)
        for side in row['sides']:
            for direction in side['directions']:
                long=direction=='BUY';tag=QLabel(side['label']+(' 做多' if long else ' 做空'))
                tag.setStyleSheet(f'color:{SIDE_LONG if long else SIDE_SHORT};background:{"#173626" if long else "#3a1d24"};border:0;border-radius:4px;padding:3px 7px;')
                chips.addWidget(tag,0,Qt.AlignLeft)
            if not side['directions']:
                tag=QLabel(side['label']);tag.setStyleSheet('color:#c9c4d4;background:#2b2735;border:0;border-radius:4px;padding:3px 7px;')
                chips.addWidget(tag,0,Qt.AlignLeft)
            label=QLabel(side['platform']);label.setStyleSheet('color:#aba4b9;border:0;font-size:11px;');chips.addWidget(label)
        chips.addStretch();cell.addLayout(chips)
        later=[side['label'] for side in row['sides'] if side.get('check_on_close')]
        if later:
            note=QLabel('、'.join(later)+' cTrader 縮小中：平倉時會先打開視窗再核對。');note.setStyleSheet('color:#a79bc1;font-size:11px;');cell.addWidget(note)
        if row['unread']:
            note=QLabel('、'.join(row['unread'])+'持倉未確認，暫不可選。');note.setStyleSheet('color:#c8ad7b;font-size:11px;');cell.addWidget(note)
        layout.insertWidget(i,frame)
    # 方案 read and holding nothing: listed greyed out as 「沒持倉」.
    shown_empty=set(getattr(box,'_close_empty_cells',{}))
    read_names=payload.get('read',None)
    empty=[] if read_names is None else [n for n in read_names
                                         if n not in present and n not in payload.get('unknown',[])]
    box.__dict__.setdefault('_close_empty_cells',{})
    for name in shown_empty-set(empty):
        cell=box._close_empty_cells.pop(name);layout.removeWidget(cell);cell.deleteLater()
    for name in empty:
        if name in box._close_empty_cells:continue
        cell=QLabel(f'{name}　<span style="color:#6f6a7a">{nothing_to_read_word(app,name)}</span>');cell.setTextFormat(Qt.RichText)
        cell.setStyleSheet('color:#8d879b;background:#141219;border:1px solid #2a2631;border-radius:6px;padding:7px 12px;')
        box._close_empty_cells[name]=cell;layout.insertWidget(layout.count()-1,cell)
    # Pre-tick only when exactly one 方案 can be closed (never several).
    if box._close_ready and not getattr(box,'_close_touched',False):
        enabled=[r for r in box._close_rows if r['enabled']]
        for row in box._close_rows:
            with QSignalBlocker(box._close_checks[row['name']]):
                box._close_checks[row['name']].setChecked(len(enabled)==1 and row is enabled[0])
    box.selection_scroll.setFixedHeight(min(300,max(65,(len(box._close_rows)*78)+len(box._close_empty_cells)*40)))
    unknown=payload.get('unknown',[])
    problem=('持倉未確認：'+'、'.join(unknown)+'。請確認平台持倉分頁後重新開啟此選單。') if unknown else ''
    if not box._close_ready:
        problem+=('　' if problem else '')+'其餘方案讀取中…'
    elif not problem:
        problem='目前沒有已確認的持倉方案。' if not box._close_rows else '僅列出有持倉的方案；同帳戶的其他交易也會一併平倉。'
    set_waiting_label(box.selection_problem,problem)
    box.select_all.setEnabled(any(row['enabled'] for row in box._close_rows))
    # Nothing that can be closed: no 「無法復原」 warning over an empty list.
    box.selection_warning.setVisible(not box._close_ready or any(row['enabled'] for row in box._close_rows))
    update_selection(box)
    if getattr(box,'_side_panel',None) is not None:
        # Sized and stacked in one go, never too tall for a moment first.
        from .gui import place_beside_side_panel
        place_beside_side_panel(box,box._side_panel)
    else:box.adjustSize()


def needs_countdown(row):
    """A 方案 with one side on 其他裝置: closed with the countdown, alone."""
    ui=row['config'].get('ui',{})
    return '其他裝置' in (ui.get('internal_platform'),ui.get('external_platform'))


def update_selection(box):
    rows=[row for row in box._close_rows if box._close_checks[row['name']].isChecked()]
    countdown=[row for row in rows if needs_countdown(row)]
    # 倒數 方案: only that one. Others: several together, never mixed.
    for row in box._close_rows:
        check=box._close_checks[row['name']]
        allowed=row['enabled'] and (check.isChecked() or not rows
                                    or (not countdown and not needs_countdown(row)))
        with QSignalBlocker(check):check.setEnabled(allowed)
    n=len(rows);box.selection_count.setText(f'有持倉 {len(box._close_rows)} 個 · 已選 {n} 個方案')
    enabled=[r for r in box._close_rows if r['enabled'] and not needs_countdown(r)]
    box.select_all.setEnabled(bool(enabled) and not countdown)
    box.select_all.setText('取消全選' if enabled and all(box._close_checks[r['name']].isChecked() for r in enabled) else '全選')
    # A ticked 方案 has already been read: no waiting for the slow other 方案.
    box.execute_button.setEnabled(n>0)
    if countdown:
        box.execute_button.setText('開始倒數平倉')
        note='有一邊在其他裝置：按下後倒數，到 0 時電腦平這一邊，請同時在另一台裝置平倉。倒數的方案一次只能選一個。'
    else:
        box.execute_button.setText('立即兩邊平倉' if n==1 and len(rows[0]['sides'])==2 else '立即平倉' if n==1 else f'立即平倉（{n} 個方案）')
        note=('有一邊在其他裝置的方案要倒數平倉，只能單獨選。' if any(needs_countdown(r) for r in box._close_rows) else '')
    hint=getattr(box,'countdown_hint',None)
    if hint is not None:
        hint.setText(note);hint.setVisible(bool(note))


def selection_snapshot(box):
    return dict(ready=box._close_ready,total=len(box._close_rows),
        rows=[dict(check=str(id(box._close_checks[row['name']])),name=row['name'],
                   current=box._close_checks[row['name']].isChecked(),
                   sides=[{key:side[key] for key in ('role','label','platform','directions')} for side in row['sides']])
              for row in box._close_rows],problem=getattr(box.selection_problem,'_waiting_source',box.selection_problem.text()))


def execute_selection(app,box):
    from .gui import QMessageBox
    if not app.can_update():
        QMessageBox.warning(app,'兩邊平倉','目前正在執行其他操作，本次未平倉。');return
    selected=[row for row in box._close_rows if box._close_checks[row['name']].isChecked() and row['enabled']]
    if not selected:return
    plan=[];seen={};aliases={};problems=[]
    for row in selected:
        name=row['name'];config=row['config']
        try:current=app._profile_config(name)
        except Exception:
            problems.append(name+'：方案已移除或無法讀取，請重新確認。');continue
        if binding_context(current,app._trading_day_now())!=binding_context(config,box._close_day):
            problems.append(name+'：方案或帳戶綁定已變更，請重新確認。');continue
        roles={side['role'] for side in row['sides']}
        part,issues=app._close_both_sides_plan(config=config,close_roles=roles)
        problems += [name+'：'+issue for issue in issues]
        captured=copy.deepcopy(config)
        context=SimpleNamespace(store=SimpleNamespace(data=captured),windows=app.windows,profiles=SimpleNamespace(active_name=name))
        for role,label,platform,points in part:
            side=next(s for s in row['sides'] if s['role']==role);key=tuple(side['account_key']);full=name+'｜'+label
            captured['platforms'][platform].setdefault('account_number',{})[role]=key[1]
            if key in seen:
                aliases.setdefault(seen[key],[]).append(full);continue
            seen[key]=full;plan.append((role,full,platform,points,context))
    if problems or not plan:
        QMessageBox.warning(app,'兩邊平倉','\n'.join(problems) or '目前沒有可平倉的帳戶。');return
    app._close_account_aliases=aliases
    app._close_both_from_side=box._close_from_side;app._side_fill_active=box._close_from_side
    app._close_both_at=__import__('time').monotonic()
    app._close_both_result_profiles=[row['name'] for row in selected]
    app._close_both_closed_tickets=set()
    if any(needs_countdown(r) for r in selected) and len(selected)>1:
        QMessageBox.warning(app,'兩邊平倉','有一邊在其他裝置的方案要倒數平倉，一次只能選一個。');return
    countdown=app.entry_countdown_seconds() if any(needs_countdown(r) for r in selected) else 0
    app._start('兩邊平倉',lambda:app._run_close_both(plan,countdown=countdown,phone=box._close_phone))
