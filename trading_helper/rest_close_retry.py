"""休市平倉 that did not get everything closed is tried again every minute
until shortly before the rest (使用者 2026-12-22). What is being tried is kept
on disk: LAB closed and opened again in the middle goes on with it."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

AGAIN = timedelta(seconds=60)
# The last try starts this long before the rest: 10 s of countdown, then two
# platforms one after the other. Later than that one side might be closed and
# the other refused by a market that has already shut.
LAST = timedelta(minutes=2)
# How long before the run LAB looks whether something is in the way.
LOOK_AHEAD = timedelta(minutes=10)


class RestCloseRetry:
    """rows: 方案 -> {"start" of the rest, "next" try, "key" of the run,
    "held": False until it is known to hold something (its platforms were not
    open), "empty": seen holding nothing once, "text" of the last result}."""

    def __init__(self, path=None, now=None):
        self.path = Path(path) if path else None
        self.rows: dict[str, dict] = {}
        self.cancelled: dict[str, str] = {}     # run key -> rest start
        self._load(now or datetime.now(timezone.utc))

    # ---- on disk -------------------------------------------------------------
    def _load(self, now) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8")) if self.path else {}
            for name, row in dict(data.get("rows") or {}).items():
                start = datetime.fromisoformat(row["start"])
                if start > now:
                    self.rows[str(name)] = dict(start=start, next=now + AGAIN / 2, key=str(row.get("key") or ""),
                                                held=row.get("held") is not False, empty=False, text="")
            self.cancelled = {str(key): start for key, start in dict(data.get("cancelled") or {}).items()
                              if datetime.fromisoformat(start) > now}
        except Exception:
            self.rows, self.cancelled = {}, {}

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            data = dict(rows={name: dict(start=row["start"].isoformat(), key=row["key"], held=row["held"])
                              for name, row in self.rows.items()}, cancelled=self.cancelled)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(temp, self.path)
        except OSError:
            pass

    # ---- one 方案 --------------------------------------------------------------
    def begin(self, name, start, now, key="") -> None:
        """Its time has come. Tried again unless a result says it is done."""
        self.rows[name] = dict(start=start, next=now + AGAIN, key=key, held=True, empty=False, text="")
        self._save()

    def postpone(self, name, now, *, held=None, text=None, empty=False) -> None:
        row = self.rows.get(name)
        if row is None:
            return
        row["next"], row["empty"] = now + AGAIN, empty
        if text is not None:
            row["text"] = text
        if held is not None and held != row["held"]:
            row["held"] = held
            self._save()

    def move(self, name, start) -> None:
        if self.rows[name]["start"] != start:
            self.rows[name]["start"] = start
            self._save()

    def drop(self, names, *, cancelled=False) -> None:
        """Done, or (cancelled) not wanted: that run does not come back, also
        when LAB is opened again a moment later."""
        for name in names:
            row = self.rows.pop(name, None)
            if row and cancelled and row["key"]:
                self.cancelled[row["key"]] = row["start"].isoformat()
        self._save()

    # ---- when ------------------------------------------------------------------
    def until(self, name) -> datetime:
        """Never depends on the other rows: 方案 that share an account must
        end together, or the last try would close one without the other."""
        return self.rows[name]["start"] - LAST

    def time_left(self, name, now) -> bool:
        return now + AGAIN <= self.until(name)

    def due(self, now) -> list:
        """All that are not done yet as soon as one's minute is over: 方案 that
        share an account must be closed in the same run."""
        if not any(row["next"] <= now <= self.until(name) for name, row in self.rows.items()):
            return []
        return [name for name in self.rows if now <= self.until(name)]

    def soon(self, now) -> bool:
        return any(row["next"] - timedelta(seconds=40) <= now < row["next"] for row in self.rows.values())

    def over(self, now) -> list:
        return [name for name in self.rows if now > self.until(name)]
