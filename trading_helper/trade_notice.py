"""Shared trade-result words/colors; this module never queries a platform."""
from html import escape

GAIN, LOSS = '#55e597', '#ff6b74'


def count_lines(state, side='external'):
    def hint(value):
        value = str(value or '—')
        return value + '結束' if value.startswith('接近') else value
    if side == 'internal':
        return (f'場內止盈 · {hint(state.win_hint)}', f'場內止損 · {hint(state.loss_hint)}')
    return (f'場外止盈 · {hint(state.loss_hint)}', f'場外止損 · {hint(state.win_hint)}')


def result_presentation(card):
    if not card:
        return None
    if card.get('left_closed'):       # a close press had left this side open
        return dict(kind='neutral',label=('場內' if card['left_closed'] == 'internal' else '場外')+'也平掉了',
                    color='#d8d2e6',background='#2b2735')
    side = '場內' if card.get('side') == 'internal' else '場外'
    kind = card.get('outcome')
    if kind == 'tp':
        return dict(kind='tp',label=side+'止盈 · 已結束',color=GAIN,background='#173626')
    if kind == 'sl':
        return dict(kind='sl',label=side+'止損 · 已結束',color=LOSS,background='#3a1d24')
    label = side+'手動平倉' if card.get('closed_by_hand') else side+'已平倉 · 原因待確認'
    return dict(kind='neutral',label=label,color='#d8d2e6',background='#2b2735')


def balance_text(card):
    if card.get('balance'):
        return card['balance']
    return {'same':'等待餘額更新','error':'讀取失敗，請重新讀取',
            'open':'等待場內平倉'}.get(card.get('balance_status'),'更新中…')


def colored_body(text):
    rows=[]
    for line in str(text).splitlines():
        safe=escape(line)
        for label in ('場內止盈','場外止盈','場內止損','場外止損'):
            if line.startswith(label):
                color=GAIN if label.endswith('止盈') else LOSS
                safe=f'<span style="color:{color}">{label}</span>'+escape(line[len(label):])
                break
        if line.startswith('本筆盈虧'):
            import re
            safe=re.sub(r'([+-])\$[\d,]+\.\d{2}',
                        lambda m:f'<span style="color:{GAIN if m.group(1)=="+" else LOSS}">{m.group(0)}</span>',safe)
        rows.append(safe)
    return '<br>'.join(rows)


def decorate_notice(box, text, presentation):
    from PySide6.QtCore import Qt,QPointF,QRectF
    from PySide6.QtGui import QPixmap,QPainter,QColor,QPen,QPolygonF
    from PySide6.QtWidgets import QLabel,QSizePolicy
    box.setProperty('tradeNotice',presentation)
    box.setProperty('noticeText',text)
    box._primary_text.setTextFormat(Qt.RichText)
    box._primary_text.setText(colored_body(text))
    badge=QLabel(presentation['label'],box)
    badge.setObjectName('tradeResultBadge')
    badge.setSizePolicy(QSizePolicy.Fixed,QSizePolicy.Fixed)
    badge.setStyleSheet('QLabel{color:'+presentation['color']+';background:'+presentation['background']+
                       ';border-radius:5px;padding:3px 7px;font-size:12px;font-weight:600;}')
    stack = box._body.itemAt(0).layout().itemAt(1).layout()
    stack.setSpacing(9)
    stack.setAlignment(Qt.AlignTop)
    box._primary_text.setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Fixed)
    box._body.itemAt(0).layout().itemAt(1).layout().insertWidget(0,badge,0,Qt.AlignLeft|Qt.AlignTop)
    pix=QPixmap(60,60);pix.setDevicePixelRatio(2);pix.fill(Qt.transparent)
    p=QPainter(pix);p.setRenderHint(QPainter.Antialiasing)
    color=QColor(presentation['color'])
    p.setPen(QPen(color,.7));p.setBrush(QColor(presentation['background']))
    p.drawEllipse(QRectF(1,1,28,28))
    p.setPen(QPen(color,2,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin));p.setBrush(Qt.NoBrush)
    if presentation['kind'] in ('tp','sl'):
        points=[(6,22),(11,17),(15,20),(23,8)] if presentation['kind']=='tp' else [(6,8),(11,13),(15,10),(23,22)]
        p.drawPolyline(QPolygonF([QPointF(x,y) for x,y in points]))
        x,y=points[-1];dy=6 if presentation['kind']=='tp' else -6
        p.drawPolyline(QPolygonF([QPointF(x-6,y),QPointF(x,y),QPointF(x,y+dy)]))
    else:
        p.drawLine(QPointF(8,15),QPointF(22,15))
    p.end();box._icon_label.setPixmap(pix)


def fill_progress(steps):
    done=steps['done'];directions=steps.get('directions',{})
    roles=steps.get('roles',('internal','external'))
    if steps['entry'] and steps.get('together') and len(roles)==1:
        # One side, entered right after filling: one step (it is that quick).
        role=roles[0]
        return [dict(label=('場內' if role=='internal' else '場外')+'填寫並進場',
                     done='entered_'+role in done,direction=directions.get(role,''))]
    rows=[dict(label=('場內' if role=='internal' else '場外')+'填寫',
               done='form_'+role in done or 'entered_'+role in done,direction=directions.get(role,'')) for role in roles]
    if steps['entry']:
        label='場內／外進場' if len(roles)==2 else ('場內進場' if 'internal' in roles else '場外進場')
        rows.append(dict(label=label,done=all('entered_'+role in done for role in roles)))
        if steps['sync'] and len(roles)==2:
            rows.append(dict(label='同步場外 SL／TP',done='synced' in done))
    return rows
