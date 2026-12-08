"""Offline native/frozen coverage of transfer controllers and painting lifecycle."""
from dataclasses import replace
from pathlib import Path
import shutil
import sys
import threading
import time
from unittest.mock import patch
import miniaudio
from PySide6.QtCore import QObject, QEvent, Qt
from PySide6.QtWidgets import QDialog, QTabWidget, QWidget
from .app import MainWindow, SettingsDialog
from .config import Settings
from .catalog import metadata, verify_session
from .storage import SessionStore, atomic_json
from .comments import read_comments
from .metadata_ui import DetailedExportDialog, HistoryMetadataDialog
from .widgets import FileModel, FileFilter
from .i18n import configure_language


class PaintCounter(QObject):
    def __init__(self):
        super().__init__(); self.count = 0
    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Paint:
            self.count += 1
        return False


def check_version26(app, wait, root, report):
    from PySide6.QtGui import QImage, QColor
    from PySide6.QtCore import QBuffer, QIODevice
    from .experience import image_assets, atomic_bytes
    from . import exporting
    sources = root / 'v26-source'; sources.mkdir()
    logs = root / 'v26-logs'; logs.mkdir()
    settings = Settings(str(sources), str(root / 'v26-backups'), experience_enabled=False,
                        list_waveforms=False, scan_ms=500, volume=0, roblox_logs=str(logs))
    native = MainWindow(root / 'v26-profile', settings, autostart=False)
    native.player._device_factory = lambda: miniaudio.PlaybackDevice(nchannels=2, sample_rate=44100,
        buffersize_msec=40, backends=[miniaudio.Backend.NULL])
    release = threading.Event()
    try:
        native.show(); native.engine.stable_seconds = 0
        assets = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets'
        store = native.engine.store = SessionStore.create(native.engine.root)
        inputs = root / 'v26-inputs'; inputs.mkdir()
        for i in range(8):
            source = inputs / f'tone-{i}.ogg'; shutil.copyfile(assets / 'test-tone.ogg', source)
            store.copy_source(source, metadata(source))
        image = QImage(128, 128, QImage.Format.Format_RGB32); image.fill(QColor('#44bcaa'))
        buffer = QBuffer(); buffer.open(QIODevice.OpenModeFlag.WriteOnly); image.save(buffer, 'PNG')
        png, ico = image_assets(bytes(buffer.data()))
        info = dict(version=1, session_id=store.session_id, name='Saved History Game', description='完整第一行\nSecond line 🙂',
                    place_id='100', universe_id='200', server_id='old-server', details_status='ready', status='ready', base_folder=store.folder.name)
        atomic_json(store.folder / 'experience.json', info)
        atomic_bytes(store.folder / 'experience.png', png); atomic_bytes(store.folder / 'folder.ico', ico)
        native.display_store(store); app.processEvents()
        assert native.history_more_button.isVisible()
        assert not any(action.isVisible() for action in native.legacy_more)
        menus = [action.text() for action in native.menuBar().actions()[0].menu().actions()]
        assert '快速另存为全部音频' in menus and '另存为全部音频(详细)' in menus
        assert not any('导出整个会话' in text for text in menus)
        native.table.selectRow(0)
        chosen_id = native.proxy_row(0)['id']
        destination = root / 'v26-export'; destination.mkdir()
        class ExportDialog(DetailedExportDialog):
            def exec(self):
                self.destination.setText(str(destination))
                self.tags.enabled.setChecked(True)
                self.tags.fields['comment'][0].setChecked(True)
                self.tags.fields['comment'][1].setCurrentIndex(1)
                for box in self.tags.comment_boxes.values(): box.setChecked(True)
                self.show(); self.findChild(QTabWidget).setCurrentIndex(1); app.processEvents()
                self.grab().save(str(Path(report).parent / 'AudioArchive-detailed-export-zh-CN.png'))
                self.hide(); return QDialog.DialogCode.Accepted
        with patch('backupstudio.transfer_ui.DetailedExportDialog', ExportDialog):
            native.export_detailed(False)
        wait(lambda: not native.export_task and not native.export_pending and not native.io_task)
        exported = next(path for path in destination.iterdir() if path.is_dir())
        loaded = SessionStore(exported).load()
        assert len(loaded.records) == 1 and loaded.records[0].id == chosen_id
        assert verify_session(exported) == (1, [])
        assert '服务器 ID：old-server' in read_comments(exported / loaded.records[0].filename)[0]
        assert loaded.session_id != store.session_id
        # Older exports can share an internal ID. Directory checks still prevent
        # resolving one of those copies to the live store.
        legacy_copy = root / 'v26-legacy-same-id'; legacy_copy.mkdir()
        legacy_index = __import__('json').loads((exported / 'index.json').read_text('utf-8'))
        legacy_index['session_id'] = store.session_id
        atomic_json(legacy_copy / 'index.json', legacy_index)
        resolved = native.resolve_transfer_store(legacy_copy, store.session_id, loaded.records)
        assert resolved.folder == legacy_copy and resolved is not native.engine.store
        # Quick export stays independent while real source backup progresses.
        quick = root / 'v26-quick'; quick.mkdir()
        entered = threading.Event()
        actual_quick = exporting.export_quick
        def delayed_quick(*args, **kwargs):
            entered.set()
            while not release.wait(.01):
                if args[4](): raise InterruptedError('cancelled')
            return actual_quick(*args, **kwargs)
        with patch('backupstudio.transfer_ui.export_quick', delayed_quick), patch('backupstudio.transfer_ui.QFileDialog.getExistingDirectory', return_value=str(quick)):
            native.export_files(True); wait(entered.is_set)
            shutil.copyfile(assets / 'test-tone.ogg', sources / 'incoming.ogg')
            for _ in range(2):
                native.start_scan(); wait(lambda: not native.io_task)
            assert len(native.engine.store.records) == 9 and native.export_task is not None
            release.set(); wait(lambda: not native.export_task)
        assert len(list(quick.iterdir())) == 8, 'New audio slipped into the captured export selection'
        # History edit operates in bounded commits and retains later source additions.
        native.history_folder = store.folder; native.display_store(store); app.processEvents()
        assert native.history_more_button.isVisible()
        class HistoryDialog(HistoryMetadataDialog):
            def exec(self):
                for key in ('album', 'comment'):
                    self.tags.fields[key][0].setChecked(True)
                    self.tags.fields[key][1].setCurrentIndex(1)
                for box in self.tags.comment_boxes.values(): box.setChecked(True)
                return QDialog.DialogCode.Accepted
        actual_batch = exporting.supplement_batch
        calls = [0]
        def slow_batch(*args, **kwargs):
            result = actual_batch(*args, **kwargs); calls[0] += 1
            if calls[0] == 1:
                shutil.copyfile(assets / 'test-tone.ogg', sources / 'incoming-during-tags.ogg')
            time.sleep(.35)
            return result
        with patch('backupstudio.transfer_ui.HistoryMetadataDialog', HistoryDialog), patch('backupstudio.transfer_ui.supplement_batch', slow_batch):
            native.supplement_history()
            wait(lambda: native.metadata_job is None and not native.io_task, seconds=25)
        assert calls[0] == 3
        assert len(native.engine.store.records) == 10, 'History commits dropped a concurrent incoming backup'
        assert verify_session(store.folder) == (10, [])
        backups = list(store.folder.glob('.metadata-before-*'))
        assert len(backups) == 1 and len(list(backups[0].glob('*.ogg'))) == 9
        assert all('Saved History Game' in read_comments(store.folder / record.filename)[0]
                   for record in store.records if record.original_name != 'incoming-during-tags.ogg')
        native.history_folder = None; native.display_store(store); app.processEvents()
        assert native.history_more_button.isVisible()
        assert not any(action.isVisible() for action in native.legacy_more)
        # Experience completion plus resize must leave painting active throughout.
        native.settings.experience_enabled = native.engine.experience.settings.experience_enabled = True
        archive = native.engine.experience
        archive.tracker.identity = dict(place_id='100', universe_id='200', server_id='old-server')
        atomic_json(store.folder / 'experience.json', dict(info, status='pending', decorated=False))
        archive.bind(store, time.monotonic())
        job = archive.jobs()[0]
        native.experience_result(dict(job=job, info=dict(name='Fetched Game', description='Full description', universe_id='200'), image=png))
        wait(lambda: not native.io_task)
        native.play_path(str(store.folder / store.records[0].filename))
        wait(lambda: native.player.state == 'playing' and not native.play_prepare_task and not native.wave_task)
        wait(lambda: not native.cover_task and not native.list_wave_task)
        entered.clear(); release.clear()
        actual_decorate = archive.decorate
        def delayed_decorate(*args):
            entered.set(); release.wait(5)
            return actual_decorate(*args)
        counter = PaintCounter(); native.table.viewport().installEventFilter(counter)
        with patch.object(archive, 'decorate', delayed_decorate):
            native.start_scan(); wait(entered.is_set)
            native.resize(820, 600); app.processEvents()
            before = counter.count; native.table.viewport().repaint(); app.processEvents()
            assert native.updatesEnabled() and native.table.updatesEnabled() and counter.count > before
            assert native.player.state == 'playing'
            release.set(); wait(lambda: not native.io_task)
        assert native.table.isEnabled() and native.table.updatesEnabled()
        assert all(widget.updatesEnabled() for widget in native.findChildren(QWidget))
        native.resize(1100, 760); app.processEvents()
        assert native.table.viewport().updatesEnabled() and native.player.state == 'playing'
        native.grab().save(str(Path(report).parent / 'AudioArchive-experience-repaint.png'))
        # Exceptions also restore painting/enabled state, without clicking Refresh.
        archive.entries[store.session_id]['data']['decorated'] = False
        with patch.object(archive, 'decorate', side_effect=OSError('simulated icon failure')):
            native.start_scan(); wait(lambda: not native.io_task)
        assert native.centralWidget().isEnabled() and native.menuBar().isEnabled() and native.table.updatesEnabled()
        # Incremental changes preserve dynamic filtering/sorting and do not emit
        # an unnecessary full-table data change on ordinary appends.
        model = FileModel(parent=native); proxy = FileFilter(native); proxy.setSourceModel(model)
        events = []; model.dataChanged.connect(lambda first, last, roles: events.append((first.row(), last.row())))
        rows = [dict(name=f'Song {i}', title='', original_name='', path=str(i), size=i, format='OGG') for i in range(100)]
        model.update_rows(rows)
        proxy.apply('needle', 'OGG'); assert proxy.rowCount() == 0
        appended = rows + [dict(name='needle', path='100', size=100, format='OGG')]
        events.clear(); model.update_rows(appended)
        assert not events and proxy.rowCount() == 1
        changed = [dict(row) for row in appended]; changed[2]['name'] = 'needle second'
        model.update_rows(changed)
        assert events == [(2, 2)] and proxy.rowCount() == 2
        with patch.object(proxy, 'beginFilterChange', side_effect=AssertionError('unchanged filter recalculated')):
            proxy.apply('needle', 'OGG')
        # English export choices use the same widget and stay compact.
        configure_language('en')
        dialog = DetailedExportDialog(native.settings, 10, str(destination), native)
        dialog.show(); app.processEvents()
        assert dialog.keep_json.text() == 'Keep JSON (only the exported audio)'
        assert dialog.width() <= 660 and dialog.height() <= 530
        dialog.grab().save(str(Path(report).parent / 'AudioArchive-detailed-export-en.png'))
        dialog.close(); dialog.deleteLater(); configure_language('zh-CN')
        # Closing the app during the independent copy cancels/waits for its worker.
        entered.clear(); release.clear()
        with patch('backupstudio.transfer_ui.export_quick', delayed_quick), patch('backupstudio.transfer_ui.QFileDialog.getExistingDirectory', return_value=str(quick)):
            native.export_files(True); wait(entered.is_set)
            native.close(); wait(lambda: not native.isVisible())
        assert native.export_task is None and native.metadata_job is None and not any(native.audio_cache.pins.values())
    finally:
        release.set(); native.close(); wait(lambda: not native.isVisible())
        configure_language('zh-CN')
    return ['quick/detailed menus replace whole-session export', 'selected detailed export has matching JSON and metadata',
            'same-ID export history resolves its own folder', 'quick export runs beside source backup with fixed selection',
            'bounded history edits preserve originals and concurrent source additions', 'history metadata button visibility',
            'experience result/rename/resize keeps painting and playback active', 'failed decoration restores UI without Refresh',
            'incremental row changes keep dynamic search and avoid full-table updates', 'Chinese/English detailed export fits small window',
            'close during independent export cancels and waits for worker']
