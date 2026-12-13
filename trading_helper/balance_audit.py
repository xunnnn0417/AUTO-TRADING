"""Session-only evidence of real platform reads; never a trading permission."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
import time


def number(value):
    try:
        value = Decimal(str(value).replace(',', ''))
        return value.quantize(Decimal('0.01')) if value.is_finite() else None
    except (ValueError, InvalidOperation):
        return None


class BalanceAudit:
    def __init__(self, clock=time.time):
        self.clock = clock
        self.rows = {}

    def begin(self, context):
        row = self.rows.setdefault(context, {})
        row['state'] = 'reading'
        row.pop('expected', None)
        if len(self.rows) > 128:
            self.rows.pop(next(iter(self.rows)))

    def sample(self, context, balance, pnl, changed, *, baseline=True):
        row = self.rows.setdefault(context, {})
        row.update(expected=(number(balance), number(pnl)), sampled_at=self.clock())
        row['state'] = 'pending' if changed else 'same' if baseline else 'baseline'
        if not changed and baseline:
            row.update(at=self.clock(), verified=row['expected'])

    def verify(self, context, balance, pnl):
        row = self.rows.get(context, {})
        expected = row.get('expected')
        actual = (number(balance), number(pnl))
        if (row.get('state') != 'pending' or expected is None or expected[0] != actual[0]
                or expected[1] is not None and expected[1] != actual[1]):
            return False
        row.update(state='updated', at=self.clock(), verified=actual)
        return True

    def fail(self, context):
        row = self.rows.setdefault(context, {})
        row['state'] = 'failed'

    def payload(self, context, actual=None, drafts=None):
        row = self.rows.get(context, {})
        state = row.get('state', 'unknown')
        if state in ('same', 'updated'):
            verified = row.get('verified')
            if actual is not None and verified and (number(actual[0]) != verified[0]
                    or verified[1] is not None and number(actual[1]) != verified[1]):
                state = 'changed'
            if drafts and any(str(v or '').strip() for v in drafts):
                state = 'draft'
        return dict(state=state, at=row.get('at'), sampled_at=row.get('sampled_at'))


def context_key(context):
    context = list(context)
    if context and isinstance(context[0], tuple) and len(context[0]) == 5:
        context[0] = context[0][:-1]
    if len(context) == 6:
        context.pop(4)  # stage does not change the bound account's cash read
    return json.dumps(context, ensure_ascii=False, default=str)


def profile_context(app, name, config):
    sheet, ui = config.get('sheet', {}), config.get('ui', {})
    return ((name, sheet.get('spreadsheet_url',''), sheet.get('gid',''), sheet.get('worksheet',''),0),
            app._trading_day_now(),ui.get('internal_platform'),ui.get('external_platform'),None,
            repr(config.get('platforms',{})))


def audit(app):
    if not callable(getattr(app, '_balance_context', None)):
        return None, None
    store = app.__dict__.get('_balance_audit')
    if store is None:
        store = app.__dict__['_balance_audit'] = BalanceAudit()
    # Sheet generations reject stale workers, but a successful readback itself
    # starts a new generation. Verification evidence belongs to the binding.
    context = context_key(app._balance_context())
    return store, context


def begin(app):
    store, context = audit(app)
    if store is not None:
        store.begin(context)


def sample(app, balance, pnl, changed, *, baseline=True):
    store, context = audit(app)
    if store is not None:
        store.sample(context, balance, pnl, changed, baseline=baseline)


def verify(app):
    store, context = audit(app)
    if store is not None:
        return store.verify(context, *app._cash_reference_values())
    return False


def fail(app, captured_context=None):
    store, context = audit(app)
    if store is not None:
        store.fail(context if captured_context is None else context_key(captured_context))


def payload(app):
    store, context = audit(app)
    if store is None:
        return dict(state='unknown', at=None)
    value = store.payload(context)
    if value['state'] not in ('same', 'updated'):
        return value
    return store.payload(context, app._cash_reference_values(),
                         [app.parameter_inputs[k].text() for k in ('internal_balance', 'daily_pnl')])


def display(value, now=None):
    state, at = value.get('state'), value.get('at')
    stamp = datetime.fromtimestamp(at, timezone(timedelta(hours=8))).strftime('%H:%M:%S') if at else ''
    age = max(0, int((time.time() if now is None else now) - at)) if at else 0
    ago = f'{age} 秒前' if age < 60 else f'{age // 60} 分前' if age < 3600 else f'{age // 3600} 小時前'
    if state in ('same', 'updated'):
        prefix = '已核對' if state == 'same' else '已更新並核對'
        return f'{prefix} {stamp} · {ago}' + ('｜數值相同' if state == 'same' else ''), '#a3c4ac'
    text = {'unknown': '尚未核對平台餘額', 'reading': '正在核對餘額與每日盈虧…',
            'pending': '已讀到新數值｜待按打勾寫回確認', 'baseline': '已讀取餘額｜今天初始餘額待確認',
            'draft': '手動輸入尚待更新／核對', 'changed': '數值已變更｜尚未重新核對平台',
            'failed': '本次核對失敗' + ('｜上次成功 ' + stamp if stamp else '')}.get(state, '')
    return text, '#e18a96' if state == 'failed' else '#c8ad7b' if state in ('reading', 'pending', 'baseline') else '#99929f'
