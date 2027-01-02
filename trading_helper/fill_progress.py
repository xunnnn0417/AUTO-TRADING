"""Display-only progress of an operation with two sides (「填入兩邊」, 「兩邊平倉」):
the phone's progress card and the two lines at the top of the screen.

Steps are reported from the existing workflow milestones (both forms filled,
each leg's confirmed fill, the verified SL/TP sync, each side seen closed).
Listeners only record what already happened; nothing here triggers, retries or
changes a trade.
"""
from __future__ import annotations

import threading
import time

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


def _tell(step: str) -> None:
    with _LOCK:
        listeners = list(_LISTENERS)
    for callback in listeners:
        try:
            callback(step)
        except Exception:
            pass  # display only: never disturb the trading workflow


def notify(step: str) -> None:
    with _LOCK:
        if _PAIR[0] is not None and not _PAIR[0]["over"]:
            _PAIR[0] = dict(_PAIR[0], done=_PAIR[0]["done"] | {step})
    _tell(step)


def forget(step: str) -> None:
    """It was not so after all (a list read empty for a moment)."""
    with _LOCK:
        if _PAIR[0] is not None and step in _PAIR[0]["done"]:
            _PAIR[0] = dict(_PAIR[0], done=_PAIR[0]["done"] - {step})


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


# -- the two lines: 場內 from the left, 場外 from the right (使用者 2027-01-01) ----
SIDES = {"internal": "場內", "external": "場外"}
FILLING, FILLED = 0.3, 0.4      # how far a line is: its form is being filled / is filled
OPENED = 0.86                   # 平倉 started: the two lines come apart
ENDED_SECONDS = 1.6             # the last picture stays this long once it went well
LATE_SECONDS = 6.0              # ... with one side only
NOT_STOPPABLE, STOPPABLE = "｜完成前不能停止", "｜按 ESC 或右鍵停止"

_PAIR: list = [None]
_COUNT: list = [0]


def begin(kind: str, roles, *, entry: bool = True, sync: bool = False, done=(), lots=None,
          directions=None) -> None:
    """An operation starts (any thread). kind: 「enter」 / 「close」; roles: the
    sides this computer works on; done: steps that are true already (補進)."""
    roles = tuple(role for role in SIDES if role in roles)
    if not roles:
        return
    with _LOCK:
        _COUNT[0] += 1
        _PAIR[0] = dict(id=_COUNT[0], kind=kind, roles=roles, entry=bool(entry), sync=bool(entry and sync),
                        done=frozenset(done), lots=dict(lots or {}), directions=dict(directions or {}),
                        start=frozenset(done), over=False, at=time.monotonic())
    _tell("began")


def finish(stopped: bool = False) -> None:
    """The operation ended, whichever way: the steps stay as they are."""
    with _LOCK:
        if _PAIR[0] is None or _PAIR[0]["over"]:
            return
        _PAIR[0] = dict(_PAIR[0], over=True, stopped=bool(stopped), at=time.monotonic())
    _tell("over")


def put_away(seen: int | None = None) -> None:
    """Another operation starts: the end of the one before is no longer shown.
    seen: the last one the window knows. A newer one is this very operation,
    over before the window came to it: that one stays."""
    with _LOCK:
        if _PAIR[0] is not None and _PAIR[0]["over"] and (seen is None or _PAIR[0]["id"] <= seen):
            _PAIR[0] = None


def pair() -> dict | None:
    """What the two lines show now; None: no such operation (or long over)."""
    with _LOCK:
        state = _PAIR[0]
    if state is None:
        return None
    picture = look(state)
    if state["over"]:
        last = LATE_SECONDS if picture["late"] else ENDED_SECONDS if picture["good"] else 0.0
        if time.monotonic() - state["at"] >= last:
            return None
    return picture


def look(state: dict) -> dict:
    """{id, kind, roles, line, ok, lock, late, good, over, say, stop, moved, before, lots, directions}
    from the steps that are done. line: 0..1, 1 = reaches the middle. ok: this
    side is in (or, for 平倉, still in). lock: everything is done (平倉: still
    joined). late: the one side that did not follow. stop: what ESC does now.
    moved: the sides that went in / were closed; before: already at the start."""
    done, roles, over = state["done"], state["roles"], state["over"]
    enter = state["kind"] == "enter"
    went = {role: ("entered_" if enter else "closed_") + role in done or (not enter and "empty_" + role in done)
            for role in roles}
    good = all(went.values())
    late = next((role for role in roles if not went[role] and (
        "late_" + role in done or over) and (any(went.values()) or not enter and "late_" + role in done)), "")
    if enter:
        filled = {role: "form_" + role in done for role in roles}
        now = next((role for role in roles if not (went[role] or filled[role])), "")
        line = {role: 1.0 if went[role] else FILLED if filled[role]
                else FILLING if role == now and not over else 0.0 for role in roles}
        lock = good and (not state["sync"] or "synced" in done)
        ok = dict(went)
    else:
        filled, now, lock, ok = {}, "", False, {role: not went[role] for role in roles}
        line = {role: 0.0 if went[role] else OPENED for role in roles}
        good = good and any("closed_" + role in done for role in roles)     # nothing was open: nothing to tell
    committed = "committed" in done     # only then does ESC no longer stop it
    word = "entered_" if enter else "closed_"
    return dict(id=state["id"], moved=[role for role in roles if word + role in done],
                before=[role for role in roles if word + role in state["start"]],
                kind=state["kind"], roles=list(roles), line=line, ok=ok, lock=lock, late=late,
                good=good, over=over, lots=state["lots"], directions=state["directions"],
                say=(_say_enter if enter else _say_close)(state, went, now, late, committed),
                stop="" if over or good
                else NOT_STOPPABLE if committed else STOPPABLE)


def _say_enter(state, went, now, late, committed) -> str:
    roles, done = state["roles"], state["done"]
    came = [SIDES[role] for role in roles if went[role]]
    both = len(roles) == 2
    if late:
        return f"{came[0]}進了，{SIDES[late]}沒有確認到"
    if len(came) == len(roles):
        if not both:
            return f"{came[0]}進了"
        if not state["sync"]:
            return "兩邊都進了"
        if "synced" in done:
            return "兩邊都好了"
        return "兩邊都進了，場外 SL／TP 還沒同步好" if state["over"] else "兩邊都進了，正在同步場外 SL／TP"
    if committed and came:
        return f"{came[0]}進了，正在核對{SIDES[next(r for r in roles if not went[r])]}"
    if committed:
        return "正在進場"
    if now:
        return f"正在填{SIDES[now]}"
    if not state["entry"]:
        return "兩邊都填好了" if both else f"{SIDES[roles[0]]}填好了"
    return "填好了，進場前再核對一次"


def _say_close(state, went, _now, late, _committed) -> str:
    roles = state["roles"]
    gone = [SIDES[role] for role in roles if "closed_" + role in state["done"]]
    if late:
        return (f"{gone[0]}平掉了，" if gone else "") + f"{SIDES[late]}還沒平掉"
    if all(went.values()) and gone:
        return "兩邊都平倉了" if len(gone) == 2 else f"{gone[0]}平倉了"
    return f"{gone[0]}平掉了，正在平{SIDES[next(r for r in roles if not went[r])]}" if gone else "正在平倉"


class ClosedSides(dict):
    """label -> result text of 「兩邊平倉」, exactly as a plain dict. Each time
    a result is written or taken back, the lines are told how 場內／場外 is now
    (several 方案: a side is closed when it is closed in all of them)."""

    def __init__(self, labels):
        super().__init__()
        self._labels = {role: [label for label in labels if label.rsplit("｜", 1)[-1].startswith(word)]
                        for role, word in SIDES.items()}

    def __setitem__(self, label, text) -> None:
        super().__setitem__(label, text)
        self._told(label)

    def __delitem__(self, label) -> None:
        super().__delitem__(label)
        self._told(label)

    def _told(self, label) -> None:
        try:
            from .close_both import close_result_status
            for role, labels in self._labels.items():
                if label not in labels:
                    continue
                states = {close_result_status(f"{SIDES[role]} {self[one]}") if one in self else "" for one in labels}
                done = states <= {"closed", "empty"}
                for word, now in (("closed_", done and "closed" in states), ("empty_", states == {"empty"})):
                    (notify if now else forget)(word + role)
        except Exception:
            pass    # display only: never disturb the close
