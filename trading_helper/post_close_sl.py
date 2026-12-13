"""Prepare a future sheet value after closure; never submit or modify a position."""
from decimal import Decimal, InvalidOperation
import hashlib
import json
import time
from .expected_sl_adjustment import choose_repeat_adjustment


def repeat_context(profile, sheet_url, item):
    identity=json.dumps([str(profile),str(sheet_url).strip(),int(item.source_row),str(item.symbol).upper()],
                        ensure_ascii=False,separators=(',',':'))
    return hashlib.sha256(identity.encode('utf-8')).hexdigest()


def preparation_scope(config):
    from .close_followup import binding_context
    return hashlib.sha256(json.dumps(binding_context(config,''),default=str,ensure_ascii=False).encode('utf-8')).hexdigest()


def prepare_next_sl(reader, config, card, *, positions, valid, unknown_ok=False):
    """Work from a fresh Sheet and read-only position evidence, then verify both readbacks.

    `valid` is checked again before the only write. It invalidates a queued job
    after a changed day/binding, newer position, manual update or cancellation.
    `unknown_ok` (填入 pressed): a platform that cannot be read (e.g. a
    minimized cTrader) no longer blocks; only positions actually seen do. The
    entry itself checks both accounts again before anything is sent.
    """
    if not valid():
        return dict(kind='cancelled')
    sheet=config['sheet'];profile=card['profile']
    item=reader.read(sheet)
    ui=config.get('ui',{})
    context=repeat_context(profile,sheet.get('spreadsheet_url',''),item)
    try:
        previous=Decimal(str(ui.get('last_auto_entry_sl_points','')))
    except InvalidOperation:
        return dict(kind='unchanged')
    if (ui.get('last_auto_entry_sl_context') != context
            or item.expected_sl_points != previous):
        return dict(kind='unchanged')  # already prepared, new row, or deliberate custom value
    # Tighter than 原始 SL (the 「!」): no automatic value exists - that rule only
    # goes farther than 原始 SL. 填入 asks instead, with the 「!」's suggestion.
    original,scale=item.original_sl_points,getattr(item,'point_multiplier',None)
    ask=(original is not None and abs(previous)<abs(original)
         and choose_repeat_adjustment(original,previous,scale=scale) is None)
    platform_i=ui.get('internal_platform')
    role=card.get('side','external')
    # 場內 not confirmed yet (e.g. its check ran while cTrader was minimized):
    # this job reads the internal account anyway, and only an EMPTY internal
    # account confirms it - the same rule as read_internal_closure.
    unconfirmed=(platform_i in ('cTrader','MT5') and not card.get('internal_closed_confirmed_at')
                 and not card.get('preparation_only'))
    if ask and not unconfirmed:
        return dict(kind='ask')    # nothing to write: no platform is opened for it
    confirmed={}
    roles={role}
    if platform_i in ('cTrader','MT5'):
        roles.add('internal')
    for checked_role in sorted(roles,reverse=True):   # 場內 first
        platform=ui.get(checked_role+'_platform')
        if platform not in ('cTrader','MT5'):
            continue
        try:
            rows=positions(platform,checked_role)
        except Exception:
            if not unknown_ok:
                raise
            rows=None
        if (not isinstance(rows,(tuple,list)) or any(not getattr(p,'ticket',None) for p in rows)):
            if unknown_ok:
                continue
            return dict(kind='waiting',reason='持倉狀態未確認')
        if checked_role=='internal' and unconfirmed:
            if rows:
                return dict(kind='waiting',reason='場內平倉尚待確認 · 仍有持倉')
            confirmed=dict(internal_confirmed_at=time.time())
        if checked_role==role:
            if rows and (card.get('manual_operation') or any(str(p.ticket)==str(card.get('ticket')) for p in rows)):
                return dict(kind='waiting',reason='本筆持倉仍在',**confirmed)
        elif rows:
            return dict(kind='waiting',reason='場內仍有持倉',**confirmed)
    proposed=choose_repeat_adjustment(original,previous,scale=scale)
    if proposed is None:
        if ask:
            return dict(kind='ask',**confirmed)
        return dict(kind='unavailable',reason='沒有符合排除範圍與上限的 SL 候選值',**confirmed)
    if not valid():
        return dict(kind='cancelled')
    values={'expected_sl_points':format(proposed,'f')}
    targets=reader.write_field_values(sheet,values,source_row=item.source_row)
    back=reader.read_field_values(sheet,list(values),source_row=item.source_row)
    try:
        actual=Decimal(str(back.get(targets['expected_sl_points'],'')))
    except InvalidOperation:
        actual=None
    if actual != proposed:
        raise ValueError('下一筆預期 SL 寫回後讀回不符；未宣告準備完成。')
    final=reader.read(sheet)
    if repeat_context(profile,sheet.get('spreadsheet_url',''),final)!=context or final.expected_sl_points!=proposed:
        raise ValueError('下一筆預期 SL 計算結果尚未讀回確認。')
    return dict(kind='updated',previous=str(previous),value=str(proposed),**confirmed)
