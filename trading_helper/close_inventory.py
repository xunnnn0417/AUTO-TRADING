"""Background read-only close inventory. Evidence stays in memory, per binding/day."""
import copy
import threading
import time
from types import SimpleNamespace

from .close_followup import binding_context

MAX_AGE = 20.0
# While nothing else runs, re-read every 60 s (was 2 s, then 15 s: with
# three cTrader windows open each round took 10-30 s and kept cTrader busy,
# so a fill's first account check waited). Opening the list reads again at
# once; closing re-checks anyway; the rest close reads just before its time.
REFRESH_INTERVAL = 60.0


class InventoryCache:
    def __init__(self):
        self.records = {}

    def remember(self, name, config, day, result, *, now=None):
        self.records[name] = (binding_context(config, day),
                              time.monotonic() if now is None else now, copy.deepcopy(result))

    def snapshot(self, configs, day, *, now=None):
        now = time.monotonic() if now is None else now
        rows, unknown, ready, read = [], [], True, []
        unread_sides, not_open = {}, {}
        for name, config in configs:
            record = self.records.get(name)
            if (record is None or record[0] != binding_context(config, day)
                    or not 0 <= now - record[1] <= MAX_AGE):
                ready = False
                continue
            result = record[2]
            read.append(name)
            rows.extend(copy.deepcopy(result['rows']))
            unknown.extend(result['unknown'])
            unread_sides.update(copy.deepcopy(result.get('unread_sides') or {}))
            not_open.update(copy.deepcopy(result.get('not_open') or {}))
        return dict(rows=rows, unknown=unknown, ready=ready, read=read,
                    unread_sides=unread_sides, not_open=not_open)


def note_read_time(text):
    """How long the 選方案平倉 list took to read (diagnostics; tests stub it)."""
    try:
        from .config import APP_DIR
        with open(APP_DIR / "diagnostics" / "close-list-read.log", "a", encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%m-%d %H:%M:%S')} {text}" + chr(10))
    except Exception:
        pass


def likely_open(app):
    """方案 the helper already knows hold a position, without reading any
    platform: 目前持倉's MT5 reads and the one-side (cTrader) tracking."""
    names = set()
    monitor = getattr(app, '_live_pnl_monitor', None)
    for tickets in list((getattr(monitor, '_open', None) or {}).values()):
        names.update(tickets.values())
    single = getattr(app, 'single_live', None)
    names.update((getattr(single, 'targets', None) or {}).keys())
    return names


class CloseInventory:
    def __init__(self, app):
        self.app, self.cache = app, InventoryCache()
        self.generation = 0
        self.cancel = threading.Event()
        self.running = self.stopped = False
        self.last_read = -1e9
        self.contexts = None

    def start(self):
        from PySide6.QtCore import QTimer
        self.timer = QTimer(self.app)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    def invalidate(self):
        self.generation += 1
        self.cancel.set()
        self.cache.records.clear()
        self.last_read = -1e9

    def stop(self):
        self.stopped = True
        self.invalidate()
        if hasattr(self, 'timer'):
            self.timer.stop()

    def tick(self, *, force=False):
        from .operation_state import busy
        app = self.app
        if self.stopped or busy(app) or not app.can_update():
            self.cancel.set()
            return
        if self.running or (not force and time.monotonic() - self.last_read < REFRESH_INTERVAL):
            return
        from PySide6.QtWidgets import QApplication
        modal = QApplication.activeModalWidget()
        if modal is not None and modal is not getattr(app, '_close_selection_dialog', None):
            return
        # 方案 already known to hold a position are read first.
        known = likely_open(app)
        names = sorted(app.profiles.names(),
                       key=lambda name: (name not in known, name != app.profiles.active_name))
        configs = []
        for name in names:
            try:configs.append((name, app._profile_config(name)))
            except Exception:continue
        day = app._trading_day_now()
        contexts = {name: binding_context(config, day) for name, config in configs}
        if contexts != self.contexts:
            self.invalidate()
            self.contexts = contexts
        self.running = True
        generation = self.generation
        self.worker_generation = generation
        stop = self.cancel = threading.Event()
        signal = app.signals.close_selection_read
        windows, emergency = app.windows, app.emergency

        def emit(**payload):
            try:signal.emit(dict(inventory=True, generation=generation, **payload))
            except RuntimeError:stop.set()

        def work():
            from .close_selection import collect_close_profiles
            from .demo_broker_port import DemoUiBrokerPort
            from .close_selection import QuickPort
            def factory(name, config):
                proxy = SimpleNamespace(config=config, windows=windows, emergency=emergency)
                port = DemoUiBrokerPort(proxy, lambda _text: None)
                port.view_only = True
                return QuickPort(app, name, config, port)
            started = time.monotonic()
            times = []
            try:
                for name, config in configs:
                    if stop.is_set():break
                    began = time.monotonic()
                    try:
                        result = collect_close_profiles([(name, config)], factory, cancelled=stop.is_set)
                    except Exception:
                        result = dict(rows=[], unknown=[name])
                    times.append(f"{name} {time.monotonic() - began:.1f}s")
                    if not stop.is_set():
                        emit(name=name, config=config, day=day, result=result)
            finally:
                note_read_time(f"讀取平倉清單 共 {time.monotonic() - started:.1f}s：" + "、".join(times))
                emit(done=True)
        threading.Thread(target=work, name='close-inventory', daemon=True).start()

    def accept(self, payload):
        if payload.get('done'):
            if payload['generation'] == getattr(self, 'worker_generation', None):
                self.running = False
                if payload['generation'] == self.generation:
                    self.last_read = time.monotonic()
            return
        if self.stopped or payload['generation'] != self.generation or self.cancel.is_set():
            return
        app, name = self.app, payload['name']
        try:
            if binding_context(app._profile_config(name), app._trading_day_now()) != binding_context(payload['config'], payload['day']):
                return
        except Exception:return
        self.cache.remember(name, payload['config'], payload['day'], payload['result'])
        from .half_entry import seen_by_list
        seen_by_list(app, name, payload['config'], payload['result'])
        box = getattr(app, '_close_selection_dialog', None)
        if box is not None and box.isVisible() and not box._close_cancel.is_set():
            from .close_selection import apply_selection
            value = self.cache.snapshot(box._close_configs, box._close_day)
            apply_selection(app, dict(value, box=box, day=box._close_day))
