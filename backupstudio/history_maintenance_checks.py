"""Regression tests for cross-library browsing and the live deletion guard."""
from dataclasses import replace
from pathlib import Path
import sys
from unittest.mock import patch

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox, QTabWidget

from .app import MainWindow, SettingsDialog
from .catalog import metadata
from .config import Settings
from .history import HistoryDialog
from .shared import SharedLibrary
from .storage import SessionStore, file_hash


def check_history_maintenance(app, wait, root, report):
    work = root / 'history-maintenance'
    source, archive = work / 'source', work / 'backup'
    source.mkdir(parents=True)
    settings = Settings(str(source), str(archive), experience_enabled=True, api_info=False, api_cover=False,
                        backup_auto_start=False, list_waveforms=False, register_smtc=False, ui_language='zh-CN')
    window = MainWindow(work / 'profile', settings, autostart=False)
    audio = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets/test-tone.ogg'
    store = SessionStore.create(archive)
    store.copy_source(audio, metadata(audio))
    window.engine.store = store
    library = SharedLibrary(archive)
    digest = file_hash(audio)
    with library.transaction() as data:
        experience = library.experience(data, 'U112', {'place_id': '85', 'universe_id': '112'})
        when = '2026-12-08T10:10:10+08:00'
        library.ensure_audio(data, audio, digest, audio.name, when, lambda: False)
        library.link(experience, digest, when, audio.name)
    window.show()
    try:
        for mode, tab, prefix in (('time', '复制与导出', 'archive'),
                                  ('shared', '共享库复制与导出', 'shared')):
            preferences = SettingsDialog(replace(settings, backup_layout=mode), window)
            pages = preferences.findChild(QTabWidget)
            assert pages.currentIndex() == 0
            assert preferences.history_experiences.currentData() == 30
            assert not preferences._loaded_transfer
            index = next(i for i in range(pages.count()) if pages.tabText(i) == tab)
            pages.setCurrentIndex(index)
            assert set(preferences._loaded_transfer) == {f'{prefix}_copy_options'}
            pages.widget(index).widget().setCurrentIndex(1)
            assert set(preferences._loaded_transfer) == {f'{prefix}_copy_options', f'{prefix}_export_options'}
            preferences.deleteLater()
        picker = HistoryDialog(window)
        def session(day, kind):
            return dict(folder=str(work / day), day=day, time='10-10-10', kind=kind, status='', name=kind,
                        description='', count=1, size_bytes=200, place_id='', universe_id='', server_id='')
        rows = [dict(session('2026-12-08', 'time'), folder=str(work / f'session-{number}'), count=number)
                for number in range(25)]
        picker.set_entries(rows + [session('2026-12-07', 'experience')])
        assert picker.dates.count() == 2 and picker.dates.item(1).text().startswith('2026-12-08')

        def footer(dialog):
            return dialog.proxy.mapFromSource(dialog.load_all_item.index())

        picker.resize(1000, 540)
        picker.show()
        app.processEvents()
        for order in (Qt.SortOrder.AscendingOrder, Qt.SortOrder.DescendingOrder):
            picker.table.sortByColumn(2, order)
            index = footer(picker)
            assert index.row() == picker.proxy.rowCount() - 1
            assert picker.table.columnSpan(index.row(), 0) == picker.proxy.columnCount()
            assert picker.table.rowHeight(index.row()) == picker.table.rowHeight(0)
            assert index.data(Qt.ItemDataRole.TextAlignmentRole) == Qt.AlignmentFlag.AlignCenter

        picker.table.scrollToTop()
        assert not picker.table.viewport().rect().intersects(picker.table.visualRect(footer(picker)))
        picker.table.scrollToBottom()
        app.processEvents()
        index = footer(picker)
        assert picker.table.viewport().rect().contains(picker.table.visualRect(index).center())
        assert picker.matching_entry_count() == 25
        clicks = []
        picker.all_requested.connect(lambda: clicks.append(True))
        QTest.mouseClick(picker.table.viewport(), Qt.MouseButton.LeftButton, pos=picker.table.visualRect(index).center())
        assert clicks == [True] and picker.selected() is None
        picker.dates.setCurrentRow(1)
        assert not footer(picker).isValid() and picker.load_all.isEnabled()
        picker.dates.setCurrentRow(0)
        picker.kind.setCurrentIndex(picker.kind.findData('experience'))
        assert picker.dates.count() == 2 and picker.dates.item(1).text().startswith('2026-12-07')
        assert not picker.model.item(0, 1).icon().isNull()
        picker.all_days = True
        picker.apply_filter()
        assert not footer(picker).isValid() and picker.limit_for('time') == 7
        picker.set_storage((2 * 1024**3, 512 * 1024**2, 1024**4))
        assert all(unit in picker.storage_label.text() for unit in ('GB', 'MB', 'TB'))
        picker.close()
        wait(lambda: picker.cover_task is None)
        picker.deleteLater()

        window.open_history()
        wait(lambda: window.history_dialog and not window.history_dialog.loading)
        history = window.history_dialog
        wait(lambda: bool(sum(history.storage_bar.values)))
        window.history_dialog.library.setCurrentIndex(history.library.findData('shared'))
        wait(lambda: window.shared_history_dialog and not window.shared_history_dialog.loading)
        assert not history.isVisible()
        shared = window.shared_history_dialog
        for order in (Qt.SortOrder.AscendingOrder, Qt.SortOrder.DescendingOrder):
            shared.table.sortByColumn(3, order)
            assert shared.proxy.index(0, 0).data(Qt.ItemDataRole.UserRole)['kind'] == 'shared-all'
            assert footer(shared).row() == shared.proxy.rowCount() - 1
        assert shared.matching_entry_count() == shared.entry_count()
        row = next(i for i in range(shared.proxy.rowCount()) if shared.proxy.index(i, 0).data(Qt.ItemDataRole.UserRole).get('shared_scope') == ('U112', ''))
        shared.table.selectRow(row)
        assert shared.selected()['size_bytes'] == audio.stat().st_size
        shared.open_selected()
        wait(lambda: not window.io_task and window.is_shared_view())
        assert window.engine.shared is None and window.shared_history == ('U112', '')
        window.select_session(None)
        assert not window.is_shared_view()

        window.apply_settings(replace(settings, backup_layout='shared'))
        wait(lambda: not window.io_task and window.engine.shared is not None)
        assert not window.new_button.isVisible() and window.shared_diagnose_action.isVisible()
        window.open_history()
        wait(lambda: not shared.loading)
        shared.library.setCurrentIndex(shared.library.findData('archive'))
        wait(lambda: not history.loading and history.isVisible())
        chosen = next(item for item in history.entries if item['folder'] == str(store.folder))
        window.select_session(str(store.folder))
        wait(lambda: not window.browse_task and window.history_folder == store.folder and window.view_store is not None)
        assert not window.is_shared_view() and window.engine.shared is not None
        window.apply_settings(settings)
        wait(lambda: not window.io_task and window.engine.shared is None)
        window.engine.store = store
        with QSignalBlocker(window.monitor_button):
            window.monitor_button.setChecked(True)
        with patch.object(QMessageBox, 'information') as blocked:
            window.delete_history_entry(chosen)
            blocked.assert_called_once()
        assert store.folder.exists()
        with QSignalBlocker(window.monitor_button):
            window.monitor_button.setChecked(False)
        window.select_session(str(store.folder))
        wait(lambda: not window.browse_task and window.view_store and window.history_folder == store.folder)
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
            window.delete_history_entry(chosen)
            wait(lambda: not window.io_task and not window.library_busy)
        assert not store.folder.exists() and window.history_folder is None
        return ['independent date counts and default art slot', 'cross-library history is independent of recording mode',
                'disk usage and session size', 'active history deletion guard and automatic exit',
                'settings starts on Backup and loads transfer panes on demand',
                'separate history scopes, scrollable centered load-all row and adaptive storage units']
    finally:
        window.close()
        wait(lambda: not window.isVisible() and window.history_usage_task is None)
