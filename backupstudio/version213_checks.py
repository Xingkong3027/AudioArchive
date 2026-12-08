"""Regression checks for responsive cache columns and numbered playback groups."""
from pathlib import Path
import sys
from unittest.mock import patch

from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog

from .app import MainWindow
from .catalog import metadata
from .config import Settings
from .groups_ui import GroupDialog, audio_groups
from .storage import SessionStore


def check_version213(app, wait, root, report):
    asset = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets/test-tone.ogg'
    source = root / 'v213-source'
    source.mkdir()
    settings = Settings(str(source), str(root / 'v213-backups'), backup_auto_start=False,
                        experience_enabled=False, volume=0, list_waveforms=False, register_smtc=False)
    window = MainWindow(root / 'v213-profile', settings, autostart=False)
    try:
        store = SessionStore.create(window.engine.root)
        window.engine.store = store
        for i in range(4):
            store.copy_source(asset, dict(metadata(asset), _policy={'mode': 'number_title'}), source_name=f'cache-{i}')
        window.show()
        window.display_store(store)
        assert window.play_mode.findData('all') >= 0 and window.play_mode.findData('group_loop') < 0
        window.source_model.update_rows([
            dict(path=str(source / f'cache-{i}'), name=f'cache-{i}', created_ns=1_800_000_000_000_000_000 + i,
                 size=4_608, state='已备份') for i in range(20)
        ])
        window.resize(1100, 760)
        app.processEvents()
        window.splitter.setSizes([205, 830, 0])
        app.processEvents()
        table = window.source_table
        assert table.viewport().width() < 345 and table.isColumnHidden(2)
        assert table.horizontalHeader().length() <= table.viewport().width()
        assert not table.horizontalScrollBar().isVisible()
        assert table.verticalScrollBar().maximum() > 0
        assert window.source_proxy.index(0, 3).data().count('\n') == 1
        window.grab().save(str(report.with_name(report.stem + '-v213-narrow-source.png')))
        window.resize(820, 600)
        window.tabs.setCurrentWidget(window.source_panel)
        app.processEvents()
        assert not table.isColumnHidden(2) and not table.horizontalScrollBar().isVisible()
        assert table.horizontalHeader().length() <= table.viewport().width()
        window.tabs.setCurrentWidget(window.backup_panel)

        with patch.object(GroupDialog, 'exec', return_value=QDialog.DialogCode.Accepted):
            window.create_group()
            wait(lambda: not window.library_busy and not window.io_task)
        groups = audio_groups(store)
        first = next(iter(groups))
        assert groups[first]['number'] == 1 and groups[first]['name'] == '歌单 1'
        def setup(dialog, number):
            dialog.number.setValue(number)
            return QDialog.DialogCode.Accepted
        with patch.object(GroupDialog, 'exec', lambda dialog: setup(dialog, 10)):
            window.create_group()
            wait(lambda: not window.library_busy and not window.io_task)
        tenth = next(key for key, group in audio_groups(store).items() if group['number'] == 10)
        paths = [str(store.folder / r.filename) for r in store.records]
        ids = [r.id for r in store.records]
        def select_records(chosen):
            window.table.clearSelection()
            for i in range(window.proxy.rowCount()):
                if window.proxy_row(i).get('id') in chosen:
                    window.table.selectionModel().select(
                        window.proxy.index(i, 0),
                        QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
        select_records(ids[:2])
        QTest.keyClick(window.table, Qt.Key.Key_1)
        wait(lambda: not window.library_busy and not window.io_task)
        assert all(r.group_id == first for r in store.records[:2])
        select_records(ids[2:3])
        QTest.keyClick(window.table, Qt.Key.Key_0, Qt.KeyboardModifier.KeypadModifier)
        wait(lambda: not window.library_busy and not window.io_task)
        assert store.records[2].group_id == tenth
        with patch.object(GroupDialog, 'exec', lambda dialog: setup(dialog, 24)):
            window.edit_group(first)
            wait(lambda: not window.library_busy and not window.io_task)
        assert list(audio_groups(SessionStore(store.folder).load())) == [tenth, first]
        assert window.shared_playlist.itemData(1) == tenth
        window.shared_playlist.setCurrentIndex(window.shared_playlist.findData(first))

        window.play_mode.setCurrentIndex(window.play_mode.findData('group_list'))
        window.current_path = paths[1]
        assert window.history_more_button.isVisible()
        menu = window.history_more_button.menu()
        menu.aboutToShow.emit()
        visible = {action.text() for action in menu.actions() if action.isVisible()}
        assert {'批量处理', '复制所有音频', '编辑歌单', '解散歌单'} <= visible
        with patch.object(window, 'export_detailed') as detailed:
            window.playlist_export.trigger()
            detailed.assert_called_once_with(False, group_id=first)
        window.playlist_copy.trigger()
        assert set(window.copied_paths) == set(paths[:2])
        assert {Path(url.toLocalFile()) for url in app.clipboard().mimeData().urls()} == set(map(Path, paths[:2]))
        with patch.object(window, 'play_path') as play:
            window.play_finished()
            play.assert_not_called()
            window.play_neighbor(1)
            play.assert_called_once_with(paths[0])
            window.current_path = paths[0]
            play.reset_mock()
            window.play_neighbor(-1)
            play.assert_called_once_with(paths[1])
            window.play_mode.setCurrentIndex(window.play_mode.findData('group_loop'))
            window.current_path = paths[1]
            play.reset_mock()
            window.play_finished()
            play.assert_called_once_with(paths[0])
            window.play_mode.setCurrentIndex(window.play_mode.findData('all'))
            window.current_path = paths[3]
            play.reset_mock()
            window.play_finished()
            play.assert_called_once_with(paths[2])

        image = QImage(64, 64, QImage.Format.Format_RGB32)
        image.fill(QColor('#6dcaba'))
        assert image.save(str(store.folder / 'experience.png'))
        window.current_path = paths[0]
        window.schedule_covers()
        wait(lambda: bool(window.media_controls.artwork))
        assert window.media_controls.artwork.startswith(b'\x89PNG')
        window.release_player()
        assert not window.media_controls.artwork
        unclassified = [row for row in window.model.rows if not row['playlists']]
        assert unclassified and all(row.get('group_color') is None for row in unclassified)
        assert len(unclassified) == 1 and not any(row.get('group_header') for row in window.model.rows)
        window.grab().save(str(report.with_name(report.stem + '-v2131-ungrouped.png')))
        window.shared_playlist.setCurrentIndex(0)
        select_records(ids[3:])
        QTest.mouseClick(window.wave, Qt.MouseButton.LeftButton, pos=window.wave.rect().center())
        assert window.focusWidget() is window.wave
        QTest.keyClick(window.wave, Qt.Key.Key_0, Qt.KeyboardModifier.KeypadModifier)
        wait(lambda: not window.library_busy and not window.io_task)
        assert store.records[3].group_id == tenth
        select_records(ids[:1])
        QTest.keyClick(window.table, Qt.Key.Key_0, Qt.KeyboardModifier.KeypadModifier)
        wait(lambda: not window.library_busy and not window.io_task)
        reopened = SessionStore(store.folder).load()
        assert reopened.records[0].playlist_ids == [first, tenth]
        assert len(window.transfer_records(False, group_id=tenth)) == 3
        row = next(row for row in window.model.rows if row.get('id') == ids[0])
        assert row['playlists'][0][0] == tenth
        from dataclasses import replace
        window.apply_settings(replace(settings, archive_playlist_color_priority='large'))
        wait(lambda: not window.io_task)
        row = next(row for row in window.model.rows if row.get('id') == ids[0])
        assert row['playlists'][0][0] == first
        assert window.shared_playlist.currentData() == ''
        if sys.platform == 'win32':
            from winrt.runtime import ApartmentType, init_apartment, uninit_apartment
            from .media_controls import thumbnail_reference
            init_apartment(ApartmentType.SINGLE_THREADED)
            try:
                operation = thumbnail_reference(b'contained artwork').open_read_async()
                wait(lambda: int(operation.status) != 0)
                assert operation.get_results().size == len(b'contained artwork')
            finally:
                uninit_apartment()
    finally:
        window.close()
        wait(lambda: not window.isVisible())
        window.deleteLater()
    return [
        'cache columns fit narrow split and compact tabs while vertical scrolling works',
        'blank playlist defaults, top-row and keypad shortcuts, persistent numbers and multiple memberships',
        'playlist manual wrap, sequential stop and global repeat',
        'playing artwork falls back to session cover and packaged WinRT can open its thumbnail stream',
        'ungrouped items use the normal background and player focus accepts group hotkeys',
        'backup audio menu handles the current playlist and preserves playlist color priority',
    ]
