"""Display-only waiting dots shared by desktop notices and holdings cards."""
import re
import time

_WAITING = re.compile(r'((?:正在[^。\n<>]{1,60}?)|中|請稍候|請稍等)(?:…+|[.．]{1,3})[\u2008]*')


def waiting_text(text, *, now=None):
    text = str(text)
    if not _WAITING.search(text):
        return text
    phase = int((time.monotonic() if now is None else now) * 2) % 3 + 1
    dots = '.' * phase + '\u2008' * (3 - phase)
    return _WAITING.sub(lambda match: match[1] + dots, text)


def has_waiting_text(text):
    return bool(_WAITING.search(str(text)))


def set_waiting_label(label, text):
    """Keep the original text; animation never changes stored messages/data."""
    from PySide6.QtCore import QTimer
    label._waiting_source = str(text)
    if not hasattr(label, '_waiting_timer'):
        label._waiting_timer = QTimer(label)
        label._waiting_timer.setInterval(500)
        def tick():
            if label.text() != label._waiting_last:
                label._waiting_timer.stop()  # completed/failed via the original setter
            elif label.isVisible():
                label._waiting_last = waiting_text(label._waiting_source)
                label.setText(label._waiting_last)
        label._waiting_timer.timeout.connect(tick)
    label._waiting_last = waiting_text(text)
    label.setText(label._waiting_last)
    if has_waiting_text(text):
        label._waiting_timer.start()
    else:
        label._waiting_timer.stop()
