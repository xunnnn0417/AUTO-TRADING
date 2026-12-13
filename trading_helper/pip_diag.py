"""Small local diagnostics: phone PiP / connection / 「訂單已結束」 card events.

Written only to the app's own diagnostics folder (never sent anywhere), so a
"the PiP stopped updating" or "the card never showed" report can be traced
afterwards: when the phone disconnected, when the PiP stream paused, when the
card appeared and why it went away.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

MAX_BYTES = 1_000_000
_lock = threading.Lock()


def _path() -> Path:
    from .config import APP_DIR
    return APP_DIR / "diagnostics" / "pip-card.jsonl"


def note(event: str, **fields) -> None:
    """Append one event; never raises (diagnostics must not break the app)."""
    try:
        path = _path()
        row = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "event": event, **fields}
        line = json.dumps(row, ensure_ascii=False, default=str) + "\n"
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size > MAX_BYTES:
                path.replace(path.with_suffix(".jsonl.1"))
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line)
    except Exception:
        pass
