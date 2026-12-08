"""Offline native/frozen checks for naming menus, exports, recovery and timestamps."""
from dataclasses import asdict, replace
from pathlib import Path
import shutil
import sys
import time
import wave
from unittest.mock import patch
import miniaudio
from PySide6.QtWidgets import QDialog, QTabWidget, QApplication
from .app import MainWindow, SettingsDialog
from .config import Settings
from .catalog import metadata, verify_session
from .storage import SessionStore, atomic_json
from .metadata_ui import DetailedExportDialog, HistoryRenameDialog
from .naming import naming_plan
from .renaming import rename_batch
from .i18n import configure_language


def check_version27(app, wait, root, report):
    outputs = Path(report).parent
    source = root / 'v27-source'; source.mkdir()
    settings = Settings(str(source), str(root / 'v27-backups'), experience_enabled=False,
                        list_waveforms=False, scan_ms=500, volume=0, roblox_logs=str(root / 'v27-logs'))
    native = MainWindow(root / 'v27-profile', settings, autostart=False)
    native.player._device_factory = lambda: miniaudio.PlaybackDevice(nchannels=2, sample_rate=44100,
        buffersize_msec=40, backends=[miniaudio.Backend.NULL])
    assets = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets'
    configure_language('zh-CN')
    try:
        native.show(); native.engine.stable_seconds = 0
        store = native.engine.store = SessionStore.create(native.engine.root)
        inputs = root / 'v27-inputs'; inputs.mkdir()
        for index in range(8):
            path = inputs / (f'song-{index}.wav' if index == 0 else f'song-{index}.ogg')
            if index == 0:
                # A long muted fixture must not naturally end during disk commits.
                with wave.open(str(path), 'wb') as audio:
                    audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(44100)
                    audio.writeframes(b'\0\0' * (44100 * 40))
            else:
                shutil.copyfile(assets / 'test-tone.ogg', path)
            details = metadata(path); details['title'] = f'Original Song {index}'
            record, _ = store.copy_source(path, details)
            record.backed_at = f'2026-10-03T08:20:{37+index:02d}+08:00'
        store.save()
        info = dict(version=1, session_id=store.session_id, status='ready', details_status='ready',
                    name='Saved Game', place_id='100', universe_id='200', server_id='saved-server')
        atomic_json(store.folder / 'experience.json', info)
        native.display_store(store); app.processEvents()
        assert native.history_more_button.isVisible()
        assert not any(action.isVisible() for action in native.legacy_more)
        assert '2026-10-03_' in native.last_backup_label.text()
        preferences = SettingsDialog(native.settings, native)
        assert not hasattr(preferences, 'history_metadata_button')
        assert settings.filename_mode == 'game_number_title'
        preferences.close(); preferences.deleteLater()
        native.history_folder = store.folder; native.display_store(store); app.processEvents()
        assert native.history_more_button.isVisible()
        assert [a.text() for a in native.legacy_more if a.isVisible()] == ['补充元数据', '还原元数据', '重命名所有文件']
        old = store.records[0].filename; record_id = store.records[0].id
        selected_row = next(i for i in range(native.proxy.rowCount()) if native.proxy_row(i)['id'] == record_id)
        native.table.setFocus(); native.table.selectRow(selected_row); native.copy_selected()
        assert native.copied_paths == (str(store.folder / old),)
        native.play_path(str(store.folder / old))
        wait(lambda: native.player.state == 'playing' and not native.play_prepare_task and not native.wave_task)
        wait(lambda: not native.cover_task and not native.list_wave_task)
        cache_path = Path(native.current_cache_path)
        keys_before = [native.model.cover_key(row) for row in native.model.rows]
        native.model.set_waveform(keys_before[0], [.25, .7, .2])
        original_numbers = {r.id: r.sequence for r in store.records}
        class RenameDialog(HistoryRenameDialog):
            def exec(self):
                self.mode.setCurrentIndex(self.mode.findData('game_number_title'))
                self.show(); app.processEvents()
                self.grab().save(str(outputs / 'AudioArchive-history-rename-zh-CN.png'))
                self.hide(); return QDialog.DialogCode.Accepted
        calls = [0]
        def slow_batch(*args, **kwargs):
            result = rename_batch(*args, **kwargs); calls[0] += 1
            if calls[0] == 1:
                shutil.copyfile(assets / 'test-tone.ogg', source / 'incoming.ogg')
            time.sleep(.35)
            return result
        with patch('backupstudio.transfer_ui.HistoryRenameDialog', RenameDialog), patch('backupstudio.transfer_ui.rename_batch', slow_batch):
            native.rename_history()
            wait(lambda: not native.metadata_job and not native.io_task, seconds=25)
        assert calls[0] == 2 and len(store.records) == 9
        assert len(native.model.rows) == 9, 'Active history omitted a newly backed-up audio file'
        assert verify_session(store.folder) == (9, [])
        renamed = next(r for r in store.records if r.id == record_id)
        assert renamed.filename.startswith('Saved Game - 000001 - Original Song 0')
        assert native.current_path == str(store.folder / renamed.filename)
        assert [Path(url.toLocalFile()) for url in QApplication.clipboard().mimeData().urls()] == [Path(native.current_path)]
        assert cache_path.exists() and native.player.state == 'playing', (cache_path.exists(), native.player.state)
        assert native.model.waveforms[keys_before[0]] == [.25, .7, .2]
        assert all(r.sequence == original_numbers[r.id] for r in store.records if r.id in original_numbers)
        assert list(store.folder.glob('.names-before-*.json'))
        assert native.history_more_button.isEnabled()
        previous_names = []
        for mode in ('number_title', 'date_title', 'game_number_title'):
            current = next(r for r in store.records if r.id == record_id)
            previous_names.append(str(store.folder / current.filename))
            plan = naming_plan(store, [current], mode, info, (p.name for p in store.folder.iterdir()))
            changes = rename_batch(store, [record_id], plan)['changes']
            native.apply_file_changes(changes)
        renamed = next(r for r in store.records if r.id == record_id)
        assert all(native.resolve_transfer_path(old_path) == Path(native.current_path) for old_path in previous_names)
        assert native.current_path == str(store.folder / renamed.filename)
        native.resize(820, 600); app.processEvents()
        native.grab().save(str(outputs / 'AudioArchive-history-actions-zh-CN.png'))
        # Detailed export uses its own naming choice, leaving history unchanged.
        native.table.clearSelection()
        row = next(i for i in range(native.proxy.rowCount()) if native.proxy_row(i)['id'] == record_id)
        native.table.selectRow(row)
        destination = root / 'v27-export'; destination.mkdir()
        class ExportDialog(DetailedExportDialog):
            def exec(self):
                assert not self.naming.enabled.isChecked() and not self.naming.mode.isEnabled()
                self.naming.enabled.setChecked(True)
                assert self.naming.mode.isEnabled()
                self.naming.mode.setCurrentIndex(self.naming.mode.findData('number_game_title'))
                self.destination.setText(str(destination))
                self.show(); app.processEvents()
                self.grab().save(str(outputs / 'AudioArchive-export-naming-zh-CN.png'))
                self.hide(); return QDialog.DialogCode.Accepted
        name_before = renamed.filename
        with patch('backupstudio.transfer_ui.DetailedExportDialog', ExportDialog):
            native.export_detailed(False)
        wait(lambda: not native.export_task and not native.export_pending and not native.io_task)
        exported = next(p for p in destination.iterdir() if p.is_dir())
        loaded = SessionStore(exported).load()
        assert len(loaded.records) == 1 and loaded.records[0].filename.startswith('000001 - Saved Game - Original Song 0')
        assert verify_session(exported) == (1, []) and renamed.filename == name_before
        # Simulate termination before a move; selecting history must recover via
        # the writer before its streaming reader starts.
        native.monitor_button.setChecked(False)
        record = next(r for r in store.records if r.id == record_id)
        desired = naming_plan(store, [record], 'date_title', info, (p.name for p in store.folder.iterdir()))[record.id]
        atomic_json(store.folder / ('.customize-' + record.id + '.json'), dict(operation='rename', session_id=store.session_id,
                    old=record.filename, old_hash=record.sha256, temporary='.rename-interrupted.ogg', record=asdict(desired)))
        native.select_session(str(store.folder))
        wait(lambda: not native.browse_task and not native.io_task and len(native.model.rows) == 9
                     and not list(store.folder.glob('.customize-*.json')))
        assert verify_session(store.folder) == (9, [])
        assert not list(store.folder.glob('.customize-*.json'))
        assert native.current_path == str(store.folder / desired.filename)
        # Streaming timestamps update before loading completes; malformed legacy
        # times display a truthful placeholder.
        legacy = SessionStore(root / 'v27-legacy')
        legacy.records = [next(r for r in store.records if r.id == record_id)]
        saved_time = legacy.records[0].backed_at
        legacy.records[0].backed_at = ''
        native.display_store(legacy); app.processEvents()
        assert native.last_backup_label.text() == '最后备份时间：未记录'
        legacy.records[0].backed_at = saved_time
        native.update_backup_time(legacy, legacy.records)
        assert '最后备份：' in native.last_backup_label.text()
        titleless = SessionStore(root / 'v271-titleless')
        titleless.records = [replace(store.records[0], original_title='', title='', sequence=0, name_stamp='',
                            filename='2026-10-02_07-23-42_6832500.ogg', original_name='RBX817E7D9E4F3E4CC1A6C2542EA4450DB6')]
        dialog = HistoryRenameDialog(settings, titleless, info, native)
        dialog.show(); app.processEvents()
        assert 'RBX' not in dialog.preview.text()
        assert '→ Saved Game - 000001.ogg' in dialog.preview.text()
        dialog.grab().save(str(outputs / 'AudioArchive-titleless-legacy-rename.png'))
        dialog.close(); dialog.deleteLater()
        configure_language('en')
        dialog = DetailedExportDialog(settings, 9, str(destination), native)
        assert dialog.naming.enabled.text() == 'Rename all exported audio'
        assert dialog.naming.mode.count() == 5
        dialog.naming.enabled.setChecked(True); dialog.show(); app.processEvents()
        dialog.grab().save(str(outputs / 'AudioArchive-export-naming-en.png'))
        assert dialog.width() <= 660 and dialog.height() <= 530
        dialog.close(); dialog.deleteLater(); configure_language('zh-CN')
    finally:
        native.close(); wait(lambda: not native.isVisible())
        configure_language('zh-CN')
    return ['history ellipsis menu replaces metadata visibility setting', 'default naming and detailed rename switch enablement',
            'history rename preserves playback/cache/sequence and concurrent source additions', 'selected export naming updates only its own index',
            'opening history recovers an interrupted filename commit', 'latest backup time and unknown legacy time display',
            'Chinese/English filename dialogs fit a small window', 'legacy titleless rename preview never substitutes an RBX cache name']
