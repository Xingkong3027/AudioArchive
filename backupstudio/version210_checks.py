"""Isolated UI regressions for cancellation, history switching and manual names."""
from dataclasses import replace
from pathlib import Path
import sys
import time
from threading import Event
from unittest.mock import patch
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog
from .app import MainWindow, Task
from .config import Settings
from .catalog import metadata, verify_session
from .storage import SessionStore
from .manual_naming import ManualRenameDialog, manual_plan
from .metadata_ui import DetailedExportDialog, HistoryRenameDialog
from .diagnostics import inspect_tasks
from .i18n import configure_language, tr


def check_version210(app, wait, root, report):
    import miniaudio
    asset = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets/test-tone.ogg'
    source = root / 'v210-source'; source.mkdir()
    settings = Settings(str(source), str(root / 'v210-archives'), backup_auto_start=False,
                        experience_enabled=False, api_info=False, api_cover=False, volume=0,
                        list_waveforms=True, memory_playback=True)
    stores = [SessionStore.create(Path(settings.backup_root)) for _ in range(3)]
    for i, store in enumerate(stores):
        for n in range(3):
            record, _ = store.copy_source(asset, dict(metadata(asset), _policy={'mode': 'number_title'}), source_name=f'source-{i}-{n}')
            record.name_stamp = f'2026-10-07_12-51-{30+n:02d}_3111760'
        store.save()
    window = MainWindow(root / 'v210-profile', settings, autostart=False)
    window.player._device_factory = lambda: miniaudio.PlaybackDevice(nchannels=2, sample_rate=44100, backends=[miniaudio.Backend.NULL])
    checks = []
    try:
        window.engine.store = stores[0]; window.live_folder = stores[0].folder
        window.show(); window.display_store(stores[0])
        wait(lambda: len(window.model.waveforms) == 3 and not window.list_wave_task and not window.cover_task)
        window.table.selectRow(0); selected = window.proxy_row(0)['id']
        path = window.proxy_row(0)['path']; window.play_path(path)
        wait(lambda: window.player.state in ('playing', 'error') and not window.wave_task and not window.play_prepare_task)
        assert window.player.state == 'playing'
        window.player.toggle(); wait(lambda: window.player.state == 'paused')
        def rename(dialog):
            dialog.name.setText('My chosen sound 中文'); return QDialog.DialogCode.Accepted
        with patch.object(ManualRenameDialog, 'exec', rename): window.rename_selected_manual()
        wait(lambda: not getattr(window, 'library_busy', False) and not window.io_task)
        record = next(r for r in stores[0].records if r.id == selected)
        assert record.manual_name and record.filename == 'My chosen sound 中文.ogg'
        assert window.current_path == str(stores[0].folder / record.filename)
        assert window.player.state == 'paused' and window.current_cache_path
        assert any(r['manual_name'] and r['name'] == record.filename for r in window.model.rows)
        assert verify_session(stores[0].folder) == (3, [])
        checks.append('single live audio manual rename updates JSON, current paths and UI while cached playback stays paused')
        date_column = [k for k, _ in window.model.columns].index('backed_at')
        window.table.sortByColumn(date_column, Qt.SortOrder.AscendingOrder)
        assert window.proxy_row(0)['name_stamp'].startswith('2026-10-07_12-51-30')
        assert window.model.index(0, date_column).data().count('\n') == 1
        assert window.table.verticalHeader().defaultSectionSize() == 36
        assert window.table.rowHeight(0) == 36 and window.source_table.verticalHeader().defaultSectionSize() == 36
        assert window.model.index(0, date_column).data(Qt.ItemDataRole.ToolTipRole).endswith('_311176')
        assert not window.table.isColumnHidden(date_column)
        checks.append('two-line date keeps original 36px rows, full microsecond tooltip and sortable timestamps')
        unknown = replace(record, filename='legacy-no-date.ogg', name_stamp='', backed_at='')
        planned = manual_plan(stores[0], unknown, 'manual legacy')[unknown.id]
        assert planned.name_stamp == '' and planned.backed_at == ''
        checks.append('manual rename preserves an unknown legacy backup date instead of inventing the current time')
        window.settings.memory_playback = False; window.memory_timer.stop()
        if window.memory_task: window.memory_task.requestInterruption()
        wait(lambda: not window.memory_task and not window.cover_task and not window.list_wave_task)
        window.model.covers.clear(); window.model.waveforms.clear()
        outage = OSError('temporary disk outage')
        with (patch.object(window.audio_cache, 'acquire', side_effect=outage),
              patch.object(window.audio_cache, 'acquire_audio', side_effect=outage)):
            window.load_visible_covers(); window.load_list_waveform()
            wait(lambda: not window.cover_task and not window.list_wave_task)
            assert not window.model.covers and not window.model.waveforms
            assert window.preview_retry
        for key in window.preview_retry: window.preview_retry[key] = time.monotonic() - 1
        window.schedule_covers()
        wait(lambda: len(window.model.covers) == 3 and len(window.model.waveforms) == 3)
        checks.append('temporary disk failures retry cover/wave loading instead of caching permanent empty previews')
        window.wave.clear(tr('波形加载已停止 · 点击音频可重试'))
        window.play_pause()
        wait(lambda: len(window.wave.peaks) > 0 and not window.wave_task)
        assert window.current_path == str(stores[0].folder / record.filename)
        checks.append('play button retries an interrupted player waveform using its pinned snapshot')
        for language in ('zh-CN', 'en'):
            configure_language(language)
            detailed = DetailedExportDialog(settings, 3, str(root), window)
            assert detailed.naming.preserve_manual.isChecked() and not detailed.naming.preserve_manual.isEnabled()
            detailed.naming.enabled.setChecked(True)
            assert detailed.naming.preserve_manual.isEnabled() and detailed.options()['preserve_manual']
            dialog = HistoryRenameDialog(settings, stores[0], {}, window)
            assert dialog.preserve_manual.isChecked()
            assert tr('保留手动命名') in dialog.preview.text()
            dialog.preserve_manual.setChecked(False)
            assert tr('保留手动命名') not in dialog.preview.text()
            detailed.deleteLater(); dialog.deleteLater()
        configure_language(settings.ui_language)
        checks.append('Chinese and English batch rename/export dialogs default to preserving manual names and update previews')

        # Quick choices are coalesced; canceled history readers still acknowledge
        # every queued progress batch so the semaphore cannot deadlock.
        for n in range(60):
            window.select_session(stores[1+n % 2].folder)
            app.processEvents()
        final = stores[2]
        window.select_session(final.folder)
        wait(lambda: not window.browse_task and window.view_store and window.view_store.session_id == final.session_id)
        wait(lambda: len(window.model.waveforms) == 3 and not window.cover_task and not window.list_wave_task)
        assert all(Path(r['path']).parent == final.folder for r in window.model.rows)
        checks.append('60 rapid history choices finish on the latest session with waveforms and covers loaded')

        # Force a reader to wait on another capture, cancel it by choosing a new
        # session, and prove the UI/writer barrier drains before its owner exits.
        entered, release = Event(), Event()
        wait_path = Path(window.model.rows[0]['path'])
        def hold(stop):
            with window.audio_cache.capture_lock(wait_path):
                entered.set()
                while not release.wait(.01) and not stop(): pass
        owner = Task(hold, window); owner.start(); wait(entered.is_set)
        try:
            window.model.covers.clear(); window.load_visible_covers()
            assert window.cover_task
            window.select_session(stores[1].folder)
            wait(lambda: not window.browse_task and window.view_store and window.view_store.session_id == stores[1].session_id)
            wait(lambda: window.cover_task is None)
            assert not release.is_set()
        finally:
            release.set(); wait(lambda: not owner.isRunning()); owner.deleteLater()
        checks.append('session change cancels a reader blocked on a file cache without waiting for the cache owner')

        # Diagnostics are observable without waiting overnight. This reader is
        # cooperative but intentionally does not report a heartbeat.
        stalled = Task(lambda stop: _stalled(stop), window)
        window.wave_task = stalled
        def completed():
            if window.wave_task is stalled: window.wave_task = None
            stalled.deleteLater()
        stalled.finished.connect(completed); stalled.start()
        wait(lambda: stalled.isRunning() and stalled.python_thread_id is not None)
        stalled.started_at = stalled.heartbeat_at = time.monotonic() - 180
        inspect_tasks(window)
        wait(lambda: window.wave_task is None)
        checks.append('stalled reader diagnostic logs worker stack and cooperatively drains its task')
        window.select_session(None)
        wait(lambda: not window.browse_task and window.view_store.session_id == stores[0].session_id)
        window.resize(820, 600); app.processEvents()
        window.grab().save(str(report.with_name(report.stem + '-v210-minimum.png')))
        window.resize(1520, 860); app.processEvents()
        codec = [k for k, _ in window.model.columns].index('codec')
        assert window.table.columnWidth(codec) <= 80
        window.grab().save(str(report.with_name(report.stem + '-v210-wide.png')))
        checks.append('820x600 and wide layout render with compact codec and date cells')
    finally:
        window.close(); wait(lambda: (not window.player._thread or not window.player._thread.is_alive()) and not window.isVisible())
        window.deleteLater(); app.processEvents()
    return checks


def _stalled(stop):
    # Use QThread cancellation directly to simulate blocked native work that did
    # not return through the normal per-block heartbeat callback.
    from PySide6.QtCore import QThread
    while not QThread.currentThread().isInterruptionRequested(): time.sleep(.01)
