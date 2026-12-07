"""Native and frozen checks using isolated files and no live Roblox cleanup."""
from pathlib import Path
from dataclasses import replace
import sys
import shutil
from unittest.mock import patch
from PySide6.QtWidgets import QTabWidget
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from .app import MainWindow, SettingsDialog
from .config import Settings
from .demo import create_demo
from .storage import SessionStore, file_hash, atomic_json
from .catalog import metadata, verify_session
from .customization import customize_record
from .i18n import configure_language


def check_version25(window, app, wait, root, report):
    from .widgets import FileModel
    settings = replace(create_demo(root / 'v25-data'), ui_language='zh-CN', experience_enabled=False,
                       history_days=15, auto_scroll=False)
    native = MainWindow(root / 'v25-profile', settings, autostart=False)
    dialog = None
    try:
        native.show()
        native.engine.stable_seconds = 0
        native.start_scan(); wait(lambda: not native.io_task)
        native.start_scan(); wait(lambda: not native.io_task)
        wait(lambda: len(native.model.rows) == 3 and not native.io_task)
        native.open_history(); wait(lambda: not native.history_task)
        assert native.history_dialog.days == 15
        before = len(native.history_dialog.entries)
        native.new_session(); wait(lambda: not native.io_task)
        assert len(native.history_dialog.entries) == before + 1
        native.history_dialog.close()
        native.monitor_button.setChecked(False)
        wait(lambda: not native.io_task)
        with patch.object(native.engine, 'scan', side_effect=AssertionError('paused scan')):
            native.start_scan()
            native.start_scan(log_only=True)
            assert not native.timer.isActive() and not native.experience_timer.isActive()
        assert not native.table.follow_enabled
        assert [key for key, _ in native.model.columns][1:] == ['duration', 'size', 'backed_at', 'sample_rate', 'codec', 'original_name']
        dialog = SettingsDialog(native.settings, native)
        dialog.show()
        app.processEvents()
        screen = dialog.screen().availableGeometry()
        assert min(740, screen.width() - 32) <= dialog.width() <= screen.width()
        assert dialog.height() <= screen.height()
        assert not dialog.metadata_enabled.isChecked() and dialog.residual_enabled.isChecked()
        assert not dialog.residual_auto.isChecked()
        assert all(not box.isEnabled() and not mode.isEnabled() for box, mode in dialog.tag_fields.values())
        dialog.metadata_enabled.setChecked(True)
        box, combo = dialog.tag_fields['title']
        assert box.isEnabled() and not combo.isEnabled()
        box.setChecked(True)
        assert combo.isEnabled()
        tabs = dialog.findChild(QTabWidget)
        tabs.setCurrentIndex(1)
        dialog.resize(dialog.width(), 490)
        app.processEvents()
        area = tabs.currentWidget()
        assert area.verticalScrollBar().maximum() > 0
        assert dialog.retry_limit.value() == 3 and dialog.retry_reset.currentData() == 'manual'
        for control, value in ((dialog.retry_limit, dialog.retry_limit.value), (dialog.retry_reset, dialog.retry_reset.currentData)):
            original = value()
            area.verticalScrollBar().setValue(0)
            control.setFocus()
            origin = QPointF(control.rect().center())
            wheel = QWheelEvent(origin, QPointF(control.mapToGlobal(origin.toPoint())), QPoint(),
                                QPoint(0, -120), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                Qt.ScrollPhase.NoScrollPhase, False)
            app.sendEvent(control, wheel)
            assert value() == original and area.verticalScrollBar().value() > 0
        for index, name in ((0, 'backup'), (3, 'files'), (4, 'leftovers'), (5, 'metadata')):
            tabs.setCurrentIndex(index)
            app.processEvents()
            dialog.grab().save(str(Path(report).parent / f'AudioArchive-settings-{name}.png'))
        dialog.close()
        native.residual_candidates = [dict(name='sample.ogg', transitions=3)]
        native.update_residual_button()
        native.resize(820, 600)
        app.processEvents()
        assert native.residual_button.isVisible()
        assert native.size().width() == 820 and native.size().height() == 600
        native.grab().save(str(Path(report).parent / 'AudioArchive-leftovers-compact.png'))
        # Covers should populate directly in visible history rows without clicking them.
        window.open_history()
        wait(lambda: not window.history_task)
        picker = window.history_dialog
        picker.search.clear()
        picker.cover_cache.clear()
        picker.cover_timer.start()
        wait(lambda: any(picker.model.item(row, 1).icon().isNull() is False for row in range(picker.model.rowCount())))
        picker.grab().save(str(Path(report).parent / 'AudioArchive-history-thumbnails.png'))
        picker.close()
        # A late experience update must preserve waveform and clipboard identity.
        wait(lambda: not native.cover_task and not native.list_wave_task and not native.wave_task)
        assets = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets'
        source = root / 'late-title.ogg'
        shutil.copyfile(assets / 'test-tone.ogg', source)
        store = SessionStore.create(native.engine.root)
        record, _ = store.copy_source(source, dict(metadata(source), _policy=dict(mode='number_game_title', fields={'title': 'replace'})))
        native.engine.store = store
        native.display_store(store)
        old_key = native.model.cover_key(native.model.rows[0])
        wait(lambda: not native.cover_task and not native.list_wave_task)
        native.model.waveforms[old_key] = (.2, .8, .5)
        native.table.selectRow(0)
        native.copy_selected()
        native.current_path = str(store.folder / record.filename)
        atomic_json(store.folder / 'experience.json', dict(version=1, session_id=store.session_id, name='Later Game', status='ready'))
        native.engine.customizations.add(store)
        native.files_mutating = True
        native.run_io(lambda cancel: native.engine.customizations.run(native.engine, cancel),
                      lambda result: (native.apply_file_changes(result[0]), native.display_store(store)))
        wait(lambda: not native.io_task)
        updated = store.records[0]
        assert Path(native.current_path).name == updated.filename and 'Later Game' in updated.filename
        assert Path(native.copied_paths[0]).is_file() and Path(native.copied_paths[0]).name == updated.filename
        assert native.model.waveforms[native.model.cover_key(native.model.rows[0])] == (.2, .8, .5)
        # Exercise the bundled MP3, Vorbis and Opus tag writers, using valid media.
        assets = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets'
        for ext in ('mp3', 'ogg', 'opus'):
            source = root / ('v25-source.' + ext)
            shutil.copyfile(assets / ('test-tone.' + ext), source)
            digest = file_hash(source)
            store = SessionStore.create(root / 'tag-test')
            record, _ = store.copy_source(source, dict(metadata(source), _policy=dict(mode='number_game_title', fields={'title': 'replace', 'cover': 'replace'})))
            from PySide6.QtGui import QImage, QColor
            cover = QImage(512, 512, QImage.Format.Format_RGB32)
            cover.fill(QColor('#65bea4'))
            cover.save(str(store.folder / 'experience.png'))
            customize_record(store, record, dict(name='测试体验', status='ready'))
            assert verify_session(store.folder) == (1, [])
            assert metadata(store.folder / store.records[0].filename)['title'] == '测试体验'
            assert file_hash(source) == digest
            assert not store.copy_source(source, metadata(source))[1]
    finally:
        if dialog:
            dialog.close()
        native.close()
        wait(lambda: not native.isVisible())
        configure_language(window.settings.ui_language)
    return ['quiet pause timers and source/log scans', 'history range and immediate new-session visibility',
            'history thumbnails without clicking', 'auto-scroll setting', 'codec column order',
            'compact settings tabs and dependent tag controls', 'residual badge at 820x600',
            'frozen MP3/Vorbis/Opus tag write and readback', 'source hash preserved after tags',
            'modified backup integrity and source deduplication', 'late tags preserve waveform, playback path and file clipboard']
