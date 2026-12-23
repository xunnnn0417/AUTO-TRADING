"""Read-only evidence for a closed result; no order or platform actions."""
from types import SimpleNamespace
import json
import time


def public_closed_card(card):
    if card is None:
        return None
    fields = ('profile', 'ticket', 'outcome', 'side', 'balance', 'tp', 'sl',
              'internal_closed_confirmed_at', 'closure_note', 'balance_status', 'counter_side',
              'pnl_internal', 'pnl_external', 'observed_at')
    return {key: card[key] for key in fields if key in card}


def binding_context(config, day):
    sheet = config.get('sheet', {})
    ui = config.get('ui', {})
    return (day, tuple(str(sheet.get(k, '')) for k in ('spreadsheet_url', 'gid', 'worksheet')),
            ui.get('internal_platform'), ui.get('external_platform'),
            json.dumps(config.get('platforms', {}), sort_keys=True, default=str))


def read_internal_closure(config, platform, windows, emergency):
    """Only a verified empty internal account establishes closure here.

    A changed Balance alone is insufficient. If other positions remain, this
    conservative account-level check leaves the result pending confirmation.
    """
    from .demo_broker_port import DemoUiBrokerPort
    if platform not in ('cTrader', 'MT5'):
        return {'error': '場內需由使用者確認'}
    try:
        proxy = SimpleNamespace(config=config, windows=windows, emergency=emergency)
        port = DemoUiBrokerPort(proxy, lambda _text: None)
        port.view_only = True
        port.restore_minimized = True   # minimized cTrader: open, read, minimize again
        try:
            positions = port.snapshot_positions(platform, 'internal')
        finally:
            port.put_back_minimized()
        if not isinstance(positions, (list, tuple)) or any(not getattr(p, 'ticket', None) for p in positions):
            return {'error': '無法確認場內持倉清單'}
        return {'open': True} if positions else {'confirmed_at': time.time()}
    except Exception as exc:
        return {'error': str(exc)[:200]}
