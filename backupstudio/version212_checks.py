"""Regression for duplicate links, persistent groups and packaged media controls."""
from pathlib import Path
import shutil
import sys
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QMessageBox

from .app import MainWindow, SettingsDialog
from .config import Settings
from .deletion_ui import BlacklistDialog
from .groups_ui import GroupDialog, audio_groups
from .storage import SessionStore


def check_version212(app, wait, root, report):
    asset = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets/test-tone.ogg'
    source = root / 'v212-source'
    source.mkdir()
    settings = Settings(str(source), str(root / 'v212-backups'), backup_auto_start=False,
                        experience_enabled=False, volume=0, list_waveforms=False)
    window = MainWindow(root / 'v212-profile', settings, autostart=False)
    try:
        store = SessionStore.create(window.engine.root)
        store.layout.update(mode='experience')
        store.save()
        window.engine.store = store
        window.engine.layout = 'experience'
        window.engine.stable_seconds = 0
        # Deduplication in copy_source also works when the cache layer is absent.
        first = source / 'z-first.ogg'
        shutil.copyfile(asset, first)
        window.engine.scan(True)
        window.engine.scan(True)
        original_name = store.records[0].original_name
        second = source / 'a-alias.ogg'
        shutil.copyfile(asset, second)
        window.engine.scan(True)
        window.scan_done(window.engine.scan(True))
        result = window.engine.scan(True)
        assert len(store.records) == 1
        assert {row['name']: row['state'] for row in result['sources']} == {first.name: '已备份', second.name: '已重复'}
        assert window.source_proxy.sortColumn() == 3
        assert window.source_proxy.index(0, 0).data() == first.name
        assert window.source_proxy.index(1, 0).data() == second.name
        assert window.source_model.columns[3] == ('created_ns', '创建时间')
        window.resize(1520, 860)
        window.show()
        app.processEvents()
        window.source_clicked(window.source_proxy.index(1, 0))
        assert window.selected_paths() == [str(store.folder / store.records[0].filename)]
        window.source_table.clearSelection()
        window.source_table.setCurrentIndex(window.source_proxy.index(1, 0))
        window.locate_source(window.proxy_row(0))
        assert window.source_table.currentIndex().data() == second.name
        assert original_name == first.name

        def create(dialog):
            dialog.name.setText('留存音效')
            dialog.color.setNamedColor('#a168ea')
            return QDialog.DialogCode.Accepted
        with patch.object(GroupDialog, 'exec', create):
            window.create_group()
            wait(lambda: not window.library_busy and not window.io_task)
        group = next(iter(audio_groups(window.view_store)))
        assert not store.records[0].group_id
        window.source_clicked(window.source_proxy.index(1, 0))
        window.move_to_group(group)
        wait(lambda: not window.library_busy and not window.io_task)
        path = str(store.folder / store.records[0].filename)
        for sort_order in (Qt.SortOrder.AscendingOrder, Qt.SortOrder.DescendingOrder):
            window.table.sortByColumn(3, sort_order)
            assert window.proxy_row(0)['group_header']
            assert window.proxy_row(0)['group_id'] == group and window.proxy_row(1)['path'] == path
        header = window.proxy.index(0, 0)
        QTest.mouseClick(window.table.viewport(), Qt.MouseButton.LeftButton,
                         pos=window.table.visualRect(header).center())
        assert window.proxy.rowCount() == 2
        assert len(window.transfer_records(False, group_id=group)) == 1
        window.source_clicked(window.source_proxy.index(1, 0))
        assert not window.proxy.group_collapsed(group) and window.selected_paths() == [path]
        window.grab().save(str(report.with_name(report.stem + '-v212-groups.png')))

        window.select_session(store.folder)
        wait(lambda: not window.browse_task and window.view_store and window.history_folder == store.folder)
        assert len(window.transfer_records(False, group_id=group)) == 1
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
            window.dissolve_group(group)
            wait(lambda: not window.library_busy and not window.io_task)
        reopened = SessionStore(store.folder).load()
        assert not audio_groups(reopened) and not reopened.records[0].group_id and Path(path).is_file()

        BlacklistDialog({'1' * 64: {'filename': '同名音频'}, '2' * 64: {'filename': '同名音频'}}, window)
        dialog = window.findChild(BlacklistDialog)
        assert '1' * 64 in dialog.list.item(0).text() and '2' * 64 in dialog.list.item(1).text()
        dialog.deleteLater()
        dialog = SettingsDialog(settings, window)
        assert dialog.register_smtc.isChecked()
        dialog.deleteLater()
        if sys.platform == 'win32':
            from winrt.windows.media import SystemMediaTransportControlsButton as Button
            from winrt.windows.media.interop import get_for_window
            assert callable(get_for_window)
            media = window.media_controls
            with patch.object(window, 'play_neighbor') as neighbor, patch.object(window.player, 'command') as command:
                media.controls = object()
                try:
                    media.handle_button(Button.PAUSE)
                    command.assert_called_once_with('pause')
                    media.handle_button(Button.NEXT)
                    neighbor.assert_called_once_with(1)
                    settings.register_smtc = False
                    media.handle_button(Button.PREVIOUS)
                    neighbor.assert_called_once_with(1)
                finally:
                    media.controls = None
    finally:
        window.close()
        wait(lambda: not window.isVisible())
        window.deleteLater()
    return [
        'source creation order and persistent duplicate status with exact bidirectional links',
        'groups sort, collapse, locate from source, persist for history and dissolve without deleting',
        'blacklist shows both same-name hashes and bundled SMTC routes optional media buttons',
    ]
