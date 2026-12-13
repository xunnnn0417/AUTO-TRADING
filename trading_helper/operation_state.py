"""One readiness rule for the three views; no trading side effects."""
from PySide6.QtCore import Qt


def busy(app, *, sync=True):
    """sync=False: ignore the full sync (it never locks 兩邊平倉)."""
    return bool(any(getattr(app, key, False) for key in (
        '_active_tasks', '_parameter_write_active', '_parameter_write_pending',
        '_trade_settings_busy', '_update_in_progress', '_fill_waiting_for_sheet',
        '_balance_read_running'))
        # A 方向 waiting for the read is part of that read: it never locks 平倉.
        or (sync and getattr(app, '_pending_direction', None) is not None)
        or (sync and getattr(getattr(app, '_sheet_balance_sync_manager', None), 'active', False))
        or getattr(app, '_next_sl_busy', lambda: False)())


_WRITES = ('_parameter_write_active', '_parameter_write_pending', '_trade_settings_busy',
           '_update_in_progress', '_fill_waiting_for_sheet')


def only_reading(app):
    """Busy only with a sheet read and/or the automatic sync's read-only
    balance read (or a 方向 already waiting for it): a 方向 picked now is kept
    and written once the read is done. Never during a fill, write or close."""
    if not busy(app) or any(getattr(app, key, False) for key in _WRITES):
        return False
    if getattr(app, '_next_sl_busy', lambda: False)():
        return False
    tasks = getattr(app, '_active_tasks', 0)
    if tasks and (tasks != 1 or getattr(app, '_active_task_name', '') != '讀取中'):
        return False
    return getattr(getattr(app, '_sheet_balance_sync_manager', None), 'phase', None) != 'write'


def refresh(app):
    """Preserve each control's own constraints when temporarily locking it."""
    locked = busy(app)
    widgets = [*getattr(app, 'action_buttons', {}).values(),
               *getattr(app, 'parameter_locked_buttons', ()),
               *getattr(app, 'parameter_inputs', {}).values(),
               *getattr(app, 'balance_prefix_buttons', {}).values()]
    widgets += [getattr(app, key, None) for key in (
        'parameter_update_button', 'preview_sl_tp_button', 'close_both_button',
        'read_balance_button', 'day_start_button', 'profile_combo', 'stage_selector', 'product_selector',
        'internal_direction_input', 'internal_platform', 'external_platform',
        '_sync_sl_tp_button', 'auto_entry_on_fill_both', 'auto_sync_sl_tp_after_entry',
        'auto_adjust_repeat_sl', 'rest_close_checkbox', 'rest_close_settings_button',
        'open_platforms_button', 'profile_manage_button')]
    widgets += list(getattr(app,'trade_rule_checkboxes',{}).values())
    readonly = getattr(app,'daily_pnl_history_button',None)
    saved = app.__dict__.setdefault('_operation_enabled', {})
    widgets = [w for w in dict.fromkeys(widgets) if w is not None and w is not readonly]
    # Inline buttons inherit their edit's disabled state. Capture the whole
    # form before disabling any parent, so those buttons can be restored.
    enabled = {w:not w.testAttribute(Qt.WA_ForceDisabled) for w in widgets}
    close_locked = busy(app, sync=False)
    closers = {getattr(app, 'close_both_button', None)}
    # 讀取中也能先選方向（讀完再寫，相同就不寫）。
    readers = {getattr(app, 'internal_direction_input', None)} if locked and only_reading(app) else set()
    for widget in widgets:
        if (widget in closers and locked and not close_locked) or widget in readers:
            if widget in saved:
                widget.setEnabled(saved.pop(widget) or enabled[widget])
            continue                      # 兩邊平倉 is never locked by a sync
        if locked:
            if widget not in saved:
                saved[widget] = enabled[widget]
            elif enabled[widget]:
                saved[widget] = True
            widget.setEnabled(False)
        elif widget in saved:
            widget.setEnabled(saved.pop(widget) or enabled[widget])
    return locked
