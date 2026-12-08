"""Isolated GUI regressions, invoked only by --self-test."""
from dataclasses import replace
from pathlib import Path


def check_lists(window, app, wait, root):
    import numpy as np
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest
    from shutil import copyfile
    from .widgets import PATH_ROLE
    from .storage import SessionStore
    from .config import Settings

    original = window.view_store
    keys = [window.model.cover_key(row) for row in window.model.rows]
    wait(lambda: all(window.model.waveforms.get(key) for key in keys))
    assert window.current_path is None and window.player._thread is None, "List previews started playback"
    assert all(len(window.model.waveforms[key]) <= 256 for key in keys)
    app.processEvents()
    enabled = window.table.viewport().grab().toImage()
    assert not hasattr(window, "list_wave_checkbox"), "The duplicate list switch still exists"
    window.list_wave_action.trigger()
    app.processEvents()
    disabled = window.table.viewport().grab().toImage()
    assert enabled.size() == disabled.size()
    before = np.frombuffer(enabled.constBits(), dtype=np.uint8)
    after = np.frombuffer(disabled.constBits(), dtype=np.uint8)
    assert np.count_nonzero(before != after) > 100, "Background waveform was not painted"
    assert not Settings.load(window.profile, window.documents).list_waveforms
    assert not window.list_delegate.enabled
    wait(lambda: window.list_wave_task is None)

    # An active preview must stop when switched off, without caching a failure.
    from threading import Event, Lock
    import time
    from . import app as app_module
    for key in keys:
        window.model.waveforms.pop(key)
    entered = Event()
    counter_lock = Lock()
    started = []
    original_waveform = app_module.waveform
    def slow_preview(path, cache, cancelled, include_cover=True, **_kwargs):
        with counter_lock:
            started.append(path)
            if len(started) == 2:
                entered.set()
        while not cancelled():
            time.sleep(.005)
        raise InterruptedError("test cancellation")
    try:
        app_module.waveform = slow_preview
        window.list_wave_action.trigger()
        wait(entered.is_set)
        assert len(started) == 2, "More than two preview decoders ran at once"
        window.list_wave_action.trigger()
        wait(lambda: window.list_wave_task is None)
        assert all(key not in window.model.waveforms for key in keys)
        assert not window.list_wave_timer.isActive()
    finally:
        app_module.waveform = original_waveform

    # Use in-memory records in a synthetic session; never write to a real backup.
    fixture = SessionStore(root / "scroll-fixture")
    def append_until(count):
        while len(fixture.records) < count:
            i = len(fixture.records)
            fixture.records.append(replace(original.records[0], id=str(i), filename=f"{i:04d}.wav"))
        window.display_store(fixture)

    window.display_store(None)
    app.processEvents()
    append_until(2)
    app.processEvents()
    bar = window.table.verticalScrollBar()
    assert bar.maximum() == 0, "Small fixture unexpectedly scrolls"
    append_until(35)
    app.processEvents()
    assert bar.maximum() > 0 and bar.value() == bar.maximum(), "First scrollbar did not follow the tail"
    append_until(40)
    app.processEvents()
    assert bar.value() == bar.maximum(), "Bottom position did not follow appended rows"
    bar.setValue(bar.maximum() // 3 + 5)
    visible = window.visible_audio_rows()
    prefetched = window.visible_audio_rows(margin=8)
    assert prefetched[:len(visible)] == visible and len(prefetched) > len(visible)
    assert visible[0] != prefetched[-1]
    top = window.table.rowAt(0)
    anchor = window.proxy.index(top, 0).data(PATH_ROLE)
    offset = window.table.rowViewportPosition(top)
    append_until(46)
    app.processEvents()
    assert window.proxy.index(window.table.rowAt(0), 0).data(PATH_ROLE) == anchor
    assert window.table.rowViewportPosition(window.table.rowAt(0)) == offset
    assert bar.value() < bar.maximum(), "Reading older rows was interrupted"

    window.table.sortByColumn(0, Qt.SortOrder.DescendingOrder)
    app.processEvents()
    bar.setValue(bar.maximum() // 2)
    anchor = window.proxy.index(window.table.rowAt(0), 0).data(PATH_ROLE)
    append_until(50)  # New rows now sort above the visible reader's anchor.
    app.processEvents()
    assert window.proxy.index(window.table.rowAt(0), 0).data(PATH_ROLE) == anchor

    window.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
    window.table.scrollToBottom()
    fixture.folder.mkdir()
    copyfile(original.folder / original.records[0].filename, fixture.folder / '0050.wav')
    artwork = QImage(24, 24, QImage.Format.Format_RGB32)
    artwork.fill(0xff3abe84)
    assert artwork.save(str(fixture.folder / 'experience.png'))
    append_until(51)
    tail = window.backup_row(fixture.folder / '0050.wav')
    tail_key = window.model.cover_key(tail)
    await_bottom = window.table.verticalScrollBar()
    assert await_bottom.value() == await_bottom.maximum()
    wait(lambda: window.model.covers.get(tail_key) is not None)
    tail_index = window.table.anchor_index(tail['path'])
    assert tail_index.isValid() and window.table.visualRect(tail_index).intersects(window.table.viewport().rect())
    notifications = []
    def changed(first, last, roles):
        notifications.append((first.row(), last.row(), roles))
    window.model.dataChanged.connect(changed)
    window.model.set_covers([(tail_key, artwork)])
    window.model.dataChanged.disconnect(changed)
    source_row = window.model.row_for_path(tail['path'])
    assert notifications == [(source_row, source_row, [Qt.ItemDataRole.DecorationRole])]

    window.table.scrollToBottom()
    append_until(55)
    QTest.keyClick(window.table, Qt.Key.Key_Home, Qt.KeyboardModifier.ControlModifier)
    app.processEvents()
    assert bar.value() == 0, "Deferred follow overrode keyboard navigation"
    window.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
    window.display_store(original)
    app.processEvents()
    window.list_wave_action.trigger()
    assert Settings.load(window.profile, window.documents).list_waveforms
    assert window.list_wave_action.isChecked()
    wait(lambda: all(window.model.waveforms.get(key) for key in keys) and window.list_wave_task is None)
    window.table.clearSelection()
    window.table.scrollToTop()
    app.processEvents()
    return ["list waveforms before playback", "View menu waveform toggle and persistence", "bounded parallel list preview decoding", "active list preview cancellation", "no scrollbar to tail follow",
            "tail follow on append", "preserve reading anchor", "sorted insertion anchor", "user navigation overrides deferred follow",
            "offscreen preview margin and targeted cover refresh while following the tail"]
