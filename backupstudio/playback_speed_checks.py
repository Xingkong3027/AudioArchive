"""Integration coverage for preview controls and concurrent library work."""

from pathlib import Path
import sys
from threading import Event
from unittest.mock import patch

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QInputMethodEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel

from .app import MainWindow
from .catalog import metadata
from .config import Settings
from .i18n import tr
from .playback_rate import RateFrames
from .storage import SessionStore, file_hash


def check_playback_speed(app, wait, root):
    import miniaudio
    assets = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets'

    def window_for(layout):
        folder = root / ('speed-' + layout)
        window = MainWindow(folder / 'profile', Settings(
            str(folder / 'source'), str(folder / 'archive'), backup_layout=layout,
            backup_auto_start=False, api_info=False, api_cover=False, register_smtc=False,
            history_storage_auto=False, list_waveforms=False), autostart=False)
        window.player._device_factory = lambda: miniaudio.PlaybackDevice(
            nchannels=2, sample_rate=44100, buffersize_msec=50, backends=[miniaudio.Backend.NULL])
        window.show()
        return window

    def select(window, path):
        source = window.model.index(window.model.row_for_path(path), 0)
        window.table.selectRow(window.proxy.mapFromSource(source).row())

    def wheel(widget, delta, modifiers=Qt.KeyboardModifier.NoModifier):
        point = QPointF(6, 6)
        event = QWheelEvent(point, QPointF(widget.mapToGlobal(point.toPoint())), QPoint(), QPoint(0, delta),
                            Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase, False)
        app.sendEvent(widget, event)

    native = window_for('time')
    try:
        box = native.speed_box
        editor = box.lineEdit()
        prefix = editor.findChild(QLabel)
        assert editor.text() == '1.0' and prefix.text() == 'x' and native.speed_pitch.isChecked()
        native.activateWindow()
        editor.setFocus()
        app.processEvents()
        editor.selectAll()
        QTest.keyClicks(editor, '0')
        assert box.speed == 1 and editor.text() == '0' and prefix.text() == 'x'
        period = QInputMethodEvent()
        period.setCommitString('。')
        app.sendEvent(editor, period)
        QTest.keyClicks(editor, '0')
        assert box.speed == 1 and editor.text() == '0.0'
        QTest.keyClicks(editor, '1')
        assert box.speed == 1 and editor.text() == '0.01'
        QTest.keyClicks(editor, '.-a')
        assert editor.text() == '0.01'

        editor.selectAll()
        QTest.keyClicks(editor, '18')
        assert box.speed == 1200 and editor.text() == '18'
        native.stop_button.setFocus()
        app.processEvents()
        assert editor.text() == '12' and box.speed == 1200
        editor.setFocus()
        editor.selectAll()
        QTest.keyClicks(editor, '0')
        native.stop_button.setFocus()
        app.processEvents()
        assert editor.text() == '0.01' and box.speed == 1
        editor.setFocus()
        editor.selectAll()
        QTest.keyClicks(editor, '0.50')
        QTest.keyClick(editor, Qt.Key.Key_Return)
        assert editor.text() == '0.50' and box.speed == 50
        box.activated.emit(box.findData(125))
        assert editor.text() == '1.25' and box.speed == 125

        box.set_speed(10)
        wheel(editor, -120)
        assert box.speed == 1
        wheel(box, 120, Qt.KeyboardModifier.ShiftModifier)
        assert box.speed == 2
        wheel(box, 120)
        assert box.speed == 12
        QTest.mouseClick(editor, Qt.MouseButton.MiddleButton)
        assert box.speed == 100 and editor.text() == '1.0' and prefix.text() == 'x'

        store = native.engine.store = SessionStore.create(native.engine.root)
        paths = []
        for name in ('test-tone.ogg', 'test-tone.mp3'):
            file = assets / name
            record, _ = store.copy_source(file, metadata(file))
            paths.append(str(store.folder / record.filename))
        store.layout['audio_groups'] = {'a': dict(number=1, name='Favorites', color='#52a0ea')}
        store.save()
        native.display_store(store)
        native.speed_pitch.setChecked(False)
        with patch('backupstudio.playback_rate.RateFrames', side_effect=AssertionError('unity must bypass DSP')):
            native.play_path(paths[0])
            wait(lambda: native.player.state == 'playing' and native.player.position > .05)
            native.player.toggle()
            wait(lambda: native.player.state == 'paused')
        native.player.seek(.4)
        wait(lambda: abs(native.player.position - .4) < .03)
        box.set_speed(75)
        app.processEvents()
        assert native.player.state == 'paused'
        native.player.toggle()
        wait(lambda: native.player.state == 'playing' and native.player.position > .43)
        with patch('backupstudio.playback_rate.RateFrames', wraps=RateFrames) as renderer:
            editor.setFocus()
            editor.selectAll()
            QTest.keyClicks(editor, '0.5')
            assert editor.hasFocus() and editor.text() == '0.5'
            wait(lambda: renderer.called and renderer.call_args.args[2] == 50
                 and native.player.state == 'playing')
            assert native.player.position >= .4 and editor.hasFocus()
        QTest.mouseClick(box, Qt.MouseButton.MiddleButton)
        wait(lambda: native.player.state == 'playing' and not native.play_prepare_task)
        assert not native.speed_pitch.isChecked() and box.speed == 100

        save_started, allow_save = Event(), Event()
        save = store.save

        def slow_save(*args, **kwargs):
            save_started.set()
            allow_save.wait(8)
            save(*args, **kwargs)

        with patch.object(store, 'save', slow_save):
            select(native, paths[0])
            try:
                native.move_to_group('a')
                wait(save_started.is_set)
                assert not native.files_mutating
                native.play_path(paths[1])
                wait(lambda: native.current_path == paths[1] and native.player.state == 'playing'
                     and native.current_cache_path == native.player.path and native.current_cache_path)
                assert native.library_busy
            finally:
                allow_save.set()
            wait(lambda: not native.library_busy and not native.io_task)
        assert native.backup_row(paths[0])['playlists'] == [('a', 'Favorites', '#52a0ea')]
        native.shared_playlist.setCurrentIndex(native.shared_playlist.findData('a'))
        assert native.proxy.rowCount() == 1
        select(native, paths[0])
        native.move_to_group('a', remove=True)
        wait(lambda: not native.library_busy and not native.io_task)
        assert native.proxy.rowCount() == 0

        scan_started, scan_continue, scan_finished = Event(), Event(), Event()
        prepare_started, prepare_continue = Event(), Event()
        acquire = native.audio_cache.acquire_audio

        def measure(_, stopped):
            scan_started.set()
            scan_continue.wait(8)
            if stopped():
                raise InterruptedError()
            scan_finished.set()
            return (20, 30, 50)

        def prepare(path, stopped, *args):
            prepare_started.set()
            while not prepare_continue.wait(.02) and not stopped():
                pass
            return acquire(path, stopped, *args)

        with patch('backupstudio.history_maintenance_ui.storage_usage', measure):
            native.open_history()
            wait(lambda: native.history_dialog and not native.history_dialog.loading)
            dialog = native.history_dialog
            QTest.qWait(275)
            assert not scan_started.is_set()
            assert tr('点击统计空间') in dialog.storage_label.text()
            dialog.storage_label.linkActivated.emit('measure')
            wait(scan_started.is_set)
            try:
                with patch.object(native.audio_cache, 'acquire_audio', prepare):
                    native.play_path(paths[0])
                    wait(prepare_started.is_set)
                    scan_continue.set()
                    QTest.qWait(350)
                    assert not scan_finished.is_set()
                    prepare_continue.set()
                    wait(scan_finished.is_set)
                    wait(lambda: dialog.storage_bar.values == (20, 30, 50))
            finally:
                scan_continue.set()
                prepare_continue.set()
    finally:
        native.close()
        wait(lambda: not native.isVisible())

    shared = window_for('shared')
    try:
        library = shared.engine.shared
        digests = []
        with library.transaction() as data:
            for suffix in ('ogg', 'mp3'):
                file = assets / f'test-tone.{suffix}'
                digest = file_hash(file)
                library.ensure_audio(data, file, digest, file.name, '2026-12-09', lambda: False)
                digests.append(digest)
            data['playlists']['a'] = dict(number=1, name='Favorites', color='#52a0ea', members=[])
        shared.display_store(library.view())
        paths = [next(row['path'] for row in shared.model.rows if row['id'] == digest) for digest in digests]
        from .storage import atomic_json
        save_started, allow_save = Event(), Event()

        def slow_shared_save(path, value, **options):
            if path == library.index:
                save_started.set()
                allow_save.wait(8)
            atomic_json(path, value, **options)

        with patch('backupstudio.shared.atomic_json', slow_shared_save):
            select(shared, paths[0])
            try:
                shared.edit_shared_members('a')
                wait(save_started.is_set)
                shared.play_path(paths[1])
                wait(lambda: shared.player.state == 'playing' and shared.current_path == paths[1])
                assert shared.library_busy
            finally:
                allow_save.set()
            wait(lambda: not shared.library_busy and not shared.io_task)
        assert shared.backup_row(paths[0])['playlists'] == [('a', 'Favorites', '#52a0ea')]
        assert library.reload()['playlists']['a']['members'] == [digests[0]]
    finally:
        shared.close()
        wait(lambda: not shared.isVisible())

    return ['live typed speed, fixed prefix, input bounds and unity-rate bypass', 'changing speed preserves the seek position and paused state',
            'playback starts while an archive or shared playlist index is being saved',
            'history storage can be measured on demand and yields to preparing playback']

