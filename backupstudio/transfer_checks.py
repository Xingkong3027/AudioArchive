"""Exercise both archive transfer flows with a separate settings and backup directory."""
from dataclasses import replace
from pathlib import Path
import shutil
import sys
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QFileDialog, QLineEdit, QPushButton, QTabWidget

from .app import MainWindow, SettingsDialog
from .config import Settings
from .metadata_ui import DetailedExportDialog
from .storage import atomic_json, file_hash
from .i18n import tr
from .shared_transfer_ui import SharedTransferPreferences
from .transfer_progress import TransferIssuesDialog


def check_disabled_fields(app, settings, parent, report):
    def check_row(control, active):
        label = control.parentWidget().layout().labelForField(control)
        assert label is not None
        assert control.isEnabled() == label.isEnabled() == active, label.text()
        control.ensurePolished()
        label.ensurePolished()
        text = control.palette().color(QPalette.ColorRole.Text).lightness()
        caption = label.palette().color(QPalette.ColorRole.WindowText).lightness()
        assert (text > 160) == (caption > 160) == active, (label.text(), text, caption, active)

    settings = replace(settings, advanced_copy=False, archive_copy_options={}, archive_export_options={},
                       shared_copy_options={}, shared_export_options={}, memory_playback=False,
                       experience_auto_retry=False, restore_enabled=False)
    dialog = SettingsDialog(settings, parent)
    copy = dialog.archive_copy_preferences
    # Show the settings page containing the advanced-copy switch.
    pages = next(tabs for tabs in dialog.findChildren(QTabWidget) if tabs.count() > 2)
    pages.setCurrentIndex(next(i for i in range(pages.count()) if pages.widget(i).isAncestorOf(copy)))
    dialog.show()
    try:
        app.processEvents()
        conversion = copy.conversion
        for field in (conversion.mode, conversion.target, copy.naming.mode):
            check_row(field, False)
        assert not copy.findChild(QTabWidget).tabBar().isEnabled()
        QTest.mouseClick(conversion.mode, Qt.MouseButton.LeftButton, pos=conversion.mode.rect().center())
        assert not conversion.mode.view().isVisible()
        dialog.grab().save(str(report.with_name(report.stem + '-disabled-copy-settings.png')))
        QTest.mouseClick(dialog.advanced_copy, Qt.MouseButton.LeftButton, pos=QPoint(8, dialog.advanced_copy.height() // 2))
        check_row(conversion.mode, True)
        QTest.mouseClick(conversion.mode, Qt.MouseButton.LeftButton, pos=conversion.mode.rect().center())
        assert conversion.mode.view().isVisible()
        conversion.mode.hidePopup()
        for options in (copy, dialog.archive_export_preferences, SharedTransferPreferences(settings, True, parent=dialog),
                        SharedTransferPreferences(settings, False, parent=dialog)):
            choices = options.conversion
            check_row(choices.target, False)
            choices.mode.setCurrentIndex(choices.mode.findData('different'))
            check_row(choices.target, True)
            choices.mode.setCurrentIndex(choices.mode.findData('keep'))
            check_row(choices.target, False)
        copy.naming.enabled.setChecked(True)
        check_row(copy.naming.mode, True)
        dialog.advanced_copy.setChecked(False)
        check_row(copy.naming.mode, False)
        dialog.advanced_copy.setChecked(True)
        check_row(copy.naming.mode, True)
        copy.tags.enabled.setChecked(True)
        box, mode = copy.tags.fields['album']
        assert box.isEnabled() and not mode.isEnabled()
        disabled_text = mode.palette().color(QPalette.ColorRole.Text)
        box.setChecked(True)
        assert mode.isEnabled() and mode.palette().color(QPalette.ColorRole.Text).lightness() > disabled_text.lightness()
        for toggle, fields in ((dialog.auto_retry, (dialog.retry_seconds, dialog.retry_limit, dialog.retry_reset)),
                               (dialog.restore_enabled, (dialog.restore_count,)),
                               (dialog.memory_playback, (dialog.memory_limit_mb,))):
            for enabled in (False, True, False):
                toggle.setChecked(enabled)
                for field in fields:
                    check_row(field, enabled)
    finally:
        dialog.close()


def check_transfers(app, wait, root, report):
    directory = root / 'archive-transfer'
    source, archive, destination, profile = (directory / name for name in ('source', 'archive', 'output', 'profile'))
    source.mkdir(parents=True)
    destination.mkdir()
    assets = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets'
    shutil.copyfile(assets / 'test-tone.ogg', source / '有空格 音频')
    settings = Settings(str(source), str(archive), backup_auto_start=False, experience_enabled=False,
                        list_waveforms=False, register_smtc=False, ui_language='zh-CN')
    window = MainWindow(profile, settings, autostart=False)
    window.show()
    try:
        check_disabled_fields(app, settings, window, report)
        engine = window.engine
        engine.stable_seconds = 0
        engine.scan()
        store = engine.scan()['store']
        record = store.records[0]
        original = store.folder / record.filename
        original_hash = file_hash(original)
        atomic_json(store.folder / 'experience.json', {'version': 1, 'name': '测试体验', 'session_id': store.session_id})
        icon = QImage(12, 12, QImage.Format.Format_RGB32)
        icon.fill(0xff42b971)
        assert icon.save(str(store.folder / 'experience.png'))
        window.display_store(store)
        window.table.selectRow(0)
        app.processEvents()
        key = window.model.cover_key(window.model.rows[0])
        wait(lambda: window.model.covers.get(key) is not None)
        window.apply_settings(replace(settings, experience_cover_fallback=False))
        wait(lambda: not window.io_task and key in window.model.covers and window.model.covers[key] is None)
        window.table.selectRow(0)
        window.copy_selected()
        assert window.copied_paths == (str(original),)
        assert app.clipboard().mimeData().text() == f'"{original}"'

        def enable_copy(dialog):
            assert not dialog.advanced_copy.isChecked()
            dialog.advanced_copy.setChecked(True)
            return QDialog.DialogCode.Accepted
        with patch.object(SettingsDialog, 'exec', enable_copy):
            window.open_settings()
            wait(lambda: not window.io_task)
        window.table.selectRow(0)

        def copy_options(dialog):
            assert not dialog.findChildren(QLineEdit)
            dialog.preferences.skip.setChecked(True)
            dialog.naming.enabled.setChecked(True)
            choices = dialog.preferences.conversion
            choices.mode.setCurrentIndex(choices.mode.findData('always'))
            choices.target.setCurrentIndex(choices.target.findData('flac'))
            dialog.naming.mode.setCurrentIndex(dialog.naming.mode.findData('number_title'))
            dialog.tags.enabled.setChecked(True)
            dialog.tags.fields['album'][0].setChecked(True)
            dialog.show()
            app.processEvents()
            dialog.grab().save(str(report.with_name(report.stem + '-advanced-copy.png')))
            return QDialog.DialogCode.Accepted
        with patch.object(DetailedExportDialog, 'exec', copy_options):
            window.copy_selected()
            assert window.export_progress and window.export_progress.isVisible()
            wait(lambda: not window.export_task and not window.export_pending)
        assert window.export_progress is None and not window.findChildren(TransferIssuesDialog)
        first = Path(window.copied_paths[0])
        from mutagen.flac import FLAC
        assert first.parent.parent == window.clipboard_exports.root
        assert first.name.startswith('000001')
        assert first.suffix == '.flac' and FLAC(first).get('album') == ['测试体验']
        assert file_hash(original) == original_hash and file_hash(first) != original_hash

        with patch.object(DetailedExportDialog, 'exec', side_effect=AssertionError('copy options reopened')):
            window.copy_group(group_id='')
            wait(lambda: not window.export_task and not window.export_pending)
        assert Path(window.copied_paths[0]) != first and first.exists()

        def export_options(dialog):
            dialog.destination.setText(str(destination))
            dialog.preferences.skip.setChecked(True)
            dialog.keep_png.setChecked(False)
            dialog.keep_icon.setChecked(False)
            choices = dialog.preferences.conversion
            choices.mode.setCurrentIndex(choices.mode.findData('different'))
            choices.target.setCurrentIndex(choices.target.findData('mp3'))
            return QDialog.DialogCode.Accepted
        with patch.object(DetailedExportDialog, 'exec', export_options):
            window.export_detailed()
            wait(lambda: not window.export_task and not window.export_pending)
        with patch.object(DetailedExportDialog, 'exec', side_effect=AssertionError('export options reopened')), patch.object(
                QFileDialog, 'getExistingDirectory', side_effect=AssertionError('saved destination was ignored')):
            window.export_detailed(True)
            wait(lambda: not window.export_task and not window.export_pending)
        exports = list(destination.iterdir())
        assert len(exports) == 2 and all((folder / 'index.json').is_file()
                                         and not (folder / 'experience.png').exists()
                                         and len(list(folder.glob('*.mp3'))) == 1 for folder in exports)
        assert not window.findChildren(TransferIssuesDialog)
        saved = Settings.load(profile, str(directory))
        assert saved.advanced_copy and saved.archive_copy_options['fields'] == {'album': 'fill'}
        assert saved.archive_export_options['skip_dialog'] and not saved.archive_export_options['fields']
        assert saved.archive_copy_options['target_format'] == 'flac'
        assert saved.archive_export_options['conversion_mode'] == 'different'

        # The original is in this test's private archive. Simulate a replaced file
        # and check that the progress window closes and the problem is exportable.
        original.write_bytes(b'changed while exporting')
        window.export_detailed(True)
        assert window.export_progress and window.export_progress.isVisible()
        wait(lambda: not window.export_task and not window.export_pending)
        assert window.export_progress is None and len(list(destination.iterdir())) == 2
        details = window.findChild(TransferIssuesDialog)
        assert details and details.isVisible() and str(original) in details.text
        log_path = directory / 'transfer-report.txt'
        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(log_path), '')):
            next(button for button in details.findChildren(QPushButton) if button.text() == tr('导出明细…')).click()
        assert str(original) in log_path.read_text('utf-8-sig')
        details.close()
    finally:
        window.close()
        wait(lambda: not window.isVisible())
    return ['experience fallback artwork can be disabled independently',
            'disabled settings use muted input and label colors and recover independently of the advanced-copy switch',
            'advanced copy changes only cached audio and remembers settings for grouped files',
            'detailed archive export remembers its own destination and sidecars',
            'conversion progress closes automatically and only transfer issues open an exportable report']
