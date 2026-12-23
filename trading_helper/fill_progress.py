"""Display-only progress of 「填入兩邊」 for the phone's progress card.

Steps are reported from the existing workflow milestones (both forms filled,
each leg's confirmed fill, the verified SL/TP sync). Listeners only record
what already happened; nothing here triggers, retries or changes a trade.
"""
from __future__ import annotations

import threading

_LOCK = threading.Lock()
_LISTENERS: list = []
_ENTERED: list = []     # told (with the journal entry) once both sides are confirmed in

# Journal statuses that mean a step is done.
STEP_OF_STATUS = {
    "filled_internal": "entered_internal", "confirmed_internal": "entered_internal",
    "filled_external": "entered_external", "confirmed_external": "entered_external",
    "synchronized": "synced",
}


def add_listener(callback) -> None:
    with _LOCK:
        if callback not in _LISTENERS:
            _LISTENERS.append(callback)


def add_entered_listener(callback) -> None:
    with _LOCK:
        if callback not in _ENTERED:
            _ENTERED.append(callback)


def remove_listener(callback) -> None:
    with _LOCK:
        for listeners in (_LISTENERS, _ENTERED):
            if callback in listeners:
                listeners.remove(callback)


def notify(step: str) -> None:
    with _LOCK:
        listeners = list(_LISTENERS)
    for callback in listeners:
        try:
            callback(step)
        except Exception:
            pass  # display only: never disturb the trading workflow


def notify_status(status: str, entry: dict | None = None) -> None:
    step = STEP_OF_STATUS.get(status)
    if step:
        notify(step)
    if status == "both_confirmed" and entry:
        with _LOCK:
            listeners = list(_ENTERED)
        for callback in listeners:
            try:
                callback(dict(entry))
            except Exception:
                pass  # display only: never disturb the trading workflow
