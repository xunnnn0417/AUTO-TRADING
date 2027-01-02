"""Short sounds (使用者 2027-01-01): what happened can be heard without looking.

場內 is the lower tone, from the left; 場外 the higher one, from the right: both
heard = both in. 平倉 is the same the other way round. Something that did not
finish has two low tones, never like a success; 止損 is one plain low tone.

Every sound is calculated here (no sound files of others) and played by
Windows from a thread of its own: play() only leaves a note and returns.
"""
from __future__ import annotations

import queue
import threading
import time
import wave

from PySide6.QtGui import QGuiApplication

from . import crash_log

# event -> [(tone Hz, after s, how loud, left -1 .. right 1)]
EVENTS = {
    "internal": [(784, 0, 1, -.7)], "external": [(1047, 0, 1, .7)],
    "done": [(784, 0, 1, -.7), (1047, .16, 1, .7)],
    "tp": [(523, 0, .9, 0), (659, .09, .9, 0), (784, .18, 1, 0)], "sl": [(262, 0, 1.15, 0)],
    "fail": [(330, 0, 1.1, 0), (330, .17, 1.1, 0)], "press": [(1568, 0, .3, 0)],
}
# name -> (loudness, how fast it starts (s), [(partial, how strong, how long (s))])
VOICES = {
    "木琴": (.5, .002, [(1, 1, .34), (3.93, .24, .09), (9.2, .06, .03)]),
    "玻璃": (.34, .003, [(1, 1, .75), (2.76, .3, .42), (5.4, .1, .2)]),
    "低調": (.62, .007, [(.5, 1, .17), (1, .35, .1)]),
}
OFF, FIRST_VOICE, FIRST_VOLUME = "關閉", "木琴", 45
RATE = 44100
APART_SECONDS = .2      # 場內 and 場外 almost together: still two tones, one after the other
LATE_SECONDS = 3.0      # the computer was too busy: nobody wants it any more
AGAIN_SECONDS = 1.2     # the same thing told twice (the strip and the window after it) sounds once

_SET = {"voice": OFF, "volume": FIRST_VOLUME, "press": False}
_LAST: dict = {}
_NOTES: queue.SimpleQueue = queue.SimpleQueue()
_THREAD: list = [None]
_LOCK = threading.Lock()


def configure(voice, volume, press: bool = False) -> None:
    """顯示設定. Calculated at once (in the thread), so the first one is not late."""
    _SET["voice"] = voice if voice in VOICES else OFF
    try:
        _SET["volume"] = max(0, min(100, int(volume)))
    except (TypeError, ValueError):
        _SET["volume"] = FIRST_VOLUME
    _SET["press"] = bool(press)
    if _SET["voice"] != OFF and _can_be_heard():
        _note(None)


def _can_be_heard() -> bool:
    return QGuiApplication.instance() is not None and QGuiApplication.platformName() != "offscreen"


def play(event: str, *, again: bool = False) -> None:
    """Any thread; returns at once. again: also when it was played just now."""
    try:
        if (_SET["voice"] == OFF or not _SET["volume"] or event not in EVENTS
                or (event == "press" and not _SET["press"]) or not _can_be_heard()):
            return
        now = time.monotonic()
        if not again and event != "press" and now - _LAST.get(event, -1e9) < AGAIN_SECONDS:
            return
        _LAST[event] = now
        _note(event)
    except Exception:
        crash_log.record("sound")


def _note(event) -> None:
    with _LOCK:
        if _THREAD[0] is None:
            _THREAD[0] = threading.Thread(target=_work, name="sounds", daemon=True)
            _THREAD[0].start()
    _NOTES.put((event, _SET["voice"], _SET["volume"], time.monotonic()))


def _work() -> None:
    last = -1e9
    while True:
        event, voice, volume, at = _NOTES.get()
        try:
            if event is None:
                _prepare(voice, volume)
            elif time.monotonic() - at <= LATE_SECONDS:
                path = _file(event, voice, volume)
                if event != "press":
                    time.sleep(max(0.0, last + APART_SECONDS - time.monotonic()))
                    last = time.monotonic()
                _out(path)
        except Exception:       # no sound device, a full disk: never anyone's business
            crash_log.record("sound")


def _out(path) -> None:
    import winsound
    try:
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    except RuntimeError:
        pass                    # no sound device


def _folder():
    from .config import APP_DIR
    return APP_DIR / "sounds"


def _file(event, voice, volume):
    path = _folder() / f"{list(VOICES).index(voice)}-{volume}-{event}.wav"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".part")
        write(part, samples(event, voice, volume))
        part.replace(path)
    return path


def _prepare(voice, volume) -> None:
    keep = {_file(event, voice, volume) for event in EVENTS}
    for old in _folder().glob("*.wav"):
        if old not in keep:
            try:
                old.unlink()
            except OSError:
                pass            # being played: next time


def samples(event, voice, volume):
    """Both ears, -1 .. 1, as [n, 2]."""
    import numpy
    loud, attack, partials = VOICES[voice]
    loud *= (volume / 100) ** 1.5 * 1.1
    short = event == "press"
    tones = EVENTS[event]
    longest = attack + max(min(d, .05) if short else d for _, _, d in partials)
    out = numpy.zeros((int((max(t[1] for t in tones) + longest + .03) * RATE), 2))
    for tone, after, strong, side in tones:
        begin = int(after * RATE)
        at = numpy.arange(int((longest + .02) * RATE)) / RATE
        sound = numpy.zeros_like(at)
        for times, part, lasts in partials:
            lasts = min(lasts, .05) if short else lasts
            peak = part * strong * loud
            shape = numpy.where(at < attack, at / attack * peak,
                                peak * (.0001 / peak) ** numpy.clip((at - attack) / lasts, 0, 1))
            shape[at > attack + lasts] = 0
            sound += shape * numpy.sin(2 * numpy.pi * tone * times * at)
        angle = (side + 1) * numpy.pi / 4       # the same loudness from any direction
        for ear, share in enumerate((numpy.cos(angle), numpy.sin(angle))):
            out[begin:begin + len(at), ear] += sound * share
    return numpy.clip(out, -1, 1)


def write(path, data) -> None:
    with wave.open(str(path), "wb") as file:
        file.setnchannels(2)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes((data * 32767).astype("<i2").tobytes())
