"""考試商備註 A28 的「關單時間:」(對沖總表固定寫法，hedge-bot SPEC 2026-12-19).

The sheet says when the firm itself closes every position (e.g. Lark
「週六04:45(夏令03:45)」). 休市前平倉 then runs N minutes before the earlier
of that time and the platform's rest. Read only: nothing here trades or
writes to the sheet. Times are Taipei; 冬令／夏令 follow US daylight time,
the same way LAB finds the platform rest.
"""
from __future__ import annotations

import itertools
import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .trading_day import is_us_dst

TAIPEI = timezone(timedelta(hours=8))
NOTE_CELL = "A28"
DAYS = "一二三四五六日"
_KEY = re.compile(r"關單時間\s*[:：]\s*(.*)$")
_ENTRY = re.compile(
    r"(每天|週([一二三四五六日])(?:至週([一二三四五六日]))?)\s*(\d{1,2})\s*[:：]\s*(\d{2})"
    r"\s*[(（]\s*夏令\s*(\d{1,2})\s*[:：]\s*(\d{2})\s*[)）]")
# A firm time only moves the rest of the same session (never a day back).
SAME_SESSION = timedelta(hours=20)
# How often the note is read again while LAB runs; sooner after a failed read.
REREAD_SECONDS = 1800
RETRY_SECONDS = 120

_lock = threading.Lock()
_numbers = itertools.count(1)       # every read gets the next number when it starts
_newest: dict[str, int] = {}        # sheet -> number of the read in use
_notes: dict[str, dict] = {}
_path: Path | None = None


def rule_text(note) -> str | None:
    """The part after 「關單時間:」 (to the end of its line), or None."""
    for line in str(note or "").splitlines():
        match = _KEY.search(line)
        if match:
            return match.group(1).strip()
    return None


def _clock(hour, minute):
    hour, minute = int(hour), int(minute)
    if hour > 23 or minute > 59:
        raise ValueError
    return hour, minute


def parse_rule(text) -> dict | None:
    """{"exam": [entry], "live": [entry]} or None when the text is not the
    fixed format. entry = (weekdays, (冬令 h, m), (夏令 h, m)); [] = 無."""
    text = str(text or "").strip()
    if not text:
        return None
    result: dict[str, list] = {}
    for part in (p.strip() for p in re.split(r"[；;]", text)):
        if not part:
            continue
        who = ("exam", "live")
        for word, key in (("考試", ("exam",)), ("真金", ("live",))):
            if part.startswith(word):
                who, part = key, part[len(word):].strip()
                break
        entries = []
        if part != "無":
            for piece in re.split(r"[、，,]", part):
                match = _ENTRY.fullmatch(piece.strip())
                if not match:
                    return None
                if match.group(1) == "每天":
                    days = frozenset(range(7))
                else:
                    first = DAYS.index(match.group(2))
                    last = DAYS.index(match.group(3)) if match.group(3) else first
                    if last < first:
                        return None
                    days = frozenset(range(first, last + 1))
                try:
                    winter = _clock(match.group(4), match.group(5))
                    summer = _clock(match.group(6), match.group(7))
                except ValueError:
                    return None
                entries.append((days, winter, summer))
        for key in who:
            if key in result:
                return None
            result[key] = entries
    return result if set(result) == {"exam", "live"} else None


def entries_for_stage(rule: dict, stage) -> list:
    return rule["live" if str(stage or "").strip().startswith("真金") else "exam"]


def firm_close(entries, rest_start: datetime):
    """(time, entry) the firm closes before this platform rest, else None.
    The session starts the day before: 「週五23:30」 is before Saturday's rest."""
    rest_day = rest_start.astimezone(TAIPEI).date()
    best = None
    for entry in entries:
        days, winter_at, summer_at = entry
        for day, earliest in ((rest_day, 0), (rest_day - timedelta(days=1), 12)):
            if day.weekday() not in days:
                continue
            noon = datetime.combine(day, datetime.min.time(), TAIPEI).replace(hour=12)
            hour, minute = summer_at if is_us_dst(noon) else winter_at
            moment = noon.replace(hour=hour, minute=minute)
            if hour >= earliest and rest_start - SAME_SESSION < moment < rest_start and (
                    best is None or moment < best[0]):
                best = (moment, entry)
    return best


def entry_label(entry, weekday: int) -> str:
    """「週六 04:45（夏令 03:45）」 for the day it applied to."""
    days, (wh, wm), (sh, sm) = entry
    name = "每天" if len(days) == 7 else f"週{DAYS[weekday]}"
    return f"{name} {wh:02d}:{wm:02d}（夏令 {sh:02d}:{sm:02d}）"


# ---- what each 方案's sheet says (kept per spreadsheet) ----------------------
def sheet_key(config) -> str:
    url = str(((config or {}).get("sheet") or {}).get("spreadsheet_url", "") or "").strip()
    match = re.search(r"/d/([A-Za-z0-9_-]+)", url)
    return match.group(1) if match else url


def load(path) -> None:
    """Remember the notes read before (a restart keeps them until re-read)."""
    global _path
    _path = Path(path) if path else None
    try:
        data = json.loads(_path.read_text(encoding="utf-8")) if _path else {}
    except Exception:
        data = {}
    with _lock:
        _notes.clear()
        _notes.update({str(k): v for k, v in (data.items() if isinstance(data, dict) else ())
                       if isinstance(v, dict)})


def remember(key: str, entry: dict) -> None:
    if not key:
        return
    with _lock:
        _notes[key] = dict(entry)
        snapshot = dict(_notes)
    if _path is not None:
        try:
            _path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass


def read_number() -> int:
    return next(_numbers)


def is_newest(key: str, started: int) -> bool:
    """Reads run side by side (a stalled one must not hold up the others): a
    result counts only when no read started later was used already."""
    with _lock:
        if started < _newest.get(key, started):
            return False
        _newest[key] = started
        return True


def after_read(old, entry: dict) -> dict:
    """What to keep after a read. A failed read (no network, sheet busy)
    never throws away a note read before: that one stays in use, marked
    "stale" until a read works again; a stage that was read still counts."""
    if entry.get("status") != "error" or not old or old.get("status") in (None, "error"):
        return dict(entry)
    kept = dict(old, stale=entry.get("error") or "讀取失敗")
    if entry.get("tab") and entry["tab"] == old.get("tab") and entry.get("stage"):
        kept["stage"] = entry["stage"]
    return kept


def with_stage(old, tab, stage) -> dict | None:
    """The kept note with the firm tab's stage just seen in another read of
    the same sheet (B1, B4); None when nothing is new. Another firm tab:
    its note must be read, the old one stays in use until then."""
    tab, stage = str(tab or "").strip(), str(stage or "").strip()
    if "階段" not in stage or tab.startswith("#"):      # "#N/A", "Loading..."
        return None
    if not old or not old.get("tab") or not tab or not stage or (tab, stage) == (old.get("tab"), old.get("stage")):
        return None
    return dict(old, stage=stage) if tab == old.get("tab") else dict(old, stale="平台換了，還沒讀到新備註")


def needs_read(config, tried_at: float, now=None) -> bool:
    """Is it time to read this sheet's note again?"""
    now = time.time() if now is None else now
    entry = note_for(config) or {}
    wait = RETRY_SECONDS if entry.get("stale") or entry.get("status") in (None, "error") else REREAD_SECONDS
    return now - tried_at >= wait


def forget_all() -> None:
    with _lock:
        _notes.clear()


def note_for(config) -> dict | None:
    with _lock:
        entry = _notes.get(sheet_key(config))
    return dict(entry) if entry else None


def entries_for(config) -> list | None:
    """The firm's close entries for this 方案's current stage; None when the
    sheet has no usable 「關單時間:」 (then only the platform rest counts)."""
    entry = note_for(config)
    if not entry or entry.get("status") != "ok":
        return None
    rule = parse_rule(entry.get("rule"))
    return entries_for_stage(rule, entry.get("stage")) if rule else None


def read_note(reader, sheet_config: dict) -> dict:
    """Read only: 運算區 B1 (the firm tab) and B4 (階段), then that tab's A28."""
    entry = {"read_at": time.time(), "tab": "", "stage": "", "rule": None}
    try:
        cells = reader.read_tabs_a1_values(sheet_config, {"運算區": ("B1", "B4")}).get("運算區", {})
        tab, stage = str(cells.get("B1", "")).strip(), str(cells.get("B4", "")).strip()
        if tab.startswith("#") or stage.startswith("#") or stage.startswith("Loading"):
            return dict(entry, status="error", error="運算區 B1／B4 還沒算好")
        entry.update(tab=tab, stage=stage)
        if not tab:
            return dict(entry, status="error", error="運算區 B1 沒有平台名稱")
        note = reader.read_a1_values(
            {**sheet_config, "worksheet": tab, "_worksheet_name_override": True}, [NOTE_CELL]
        ).get(NOTE_CELL, "")
    except Exception as exc:
        from .sheets import plain_sheet_error
        return dict(entry, status="error", error=plain_sheet_error(exc)[:160])
    raw = rule_text(note)
    entry["rule"] = raw
    if raw is None:
        return dict(entry, status="missing")
    return dict(entry, status="ok" if parse_rule(raw) is not None else "invalid")


def status_suffix(config) -> str:
    """Shown after 「（休市前 N 分鐘）」 when the sheet note is not usable."""
    entry = note_for(config)
    if not entry:
        return ""
    if entry.get("stale"):
        return "備註讀取失敗，先用上次的"
    return {"missing": "備註沒寫關單時間", "invalid": "備註關單時間格式不對",
            "error": "備註讀取失敗"}.get(entry.get("status"), "")
