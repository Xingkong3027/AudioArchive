"""Exercise both archive transfer flows with a separate settings and backup directory."""
from dataclasses import replace
from pathlib import Path
import shutil
import sys
from unittest.mock import patch

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QDialog, QFileDialog, QLineEdit

from .app import MainWindow, SettingsDialog
from .config import Settings
from .metadata_ui import DetailedExportDialog
from .storage import atomic_json, file_hash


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
            dialog.naming.mode.setCurrentIndex(dialog.naming.mode.findData('number_title'))
            dialog.tags.enabled.setChecked(True)
            dialog.tags.fields['album'][0].setChecked(True)
            dialog.show()
            app.processEvents()
            dialog.grab().save(str(report.with_name(report.stem + '-advanced-copy.png')))
            return QDialog.DialogCode.Accepted
        with patch.object(DetailedExportDialog, 'exec', copy_options):
            window.copy_selected()
            wait(lambda: not window.export_task and not window.export_pending)
        first = Path(window.copied_paths[0])
        from mutagen.oggvorbis import OggVorbis
        assert first.parent.parent == window.clipboard_exports.root
        assert first.name.startswith('000001')
        assert OggVorbis(first).get('album') == ['测试体验']
        assert file_hash(original) == original_hash and file_hash(first) != original_hash

        with patch.object(DetailedExportDialog, 'exec', side_effect=AssertionError('copy options reopened')):
            window.copy_group(group_id='')
            wait(lambda: not window.export_task and not window.export_pending)
        assert Path(window.copied_paths[0]) != first and first.exists()

        def export_options(dialog):
            dialog.destination.setText(str(destination))
            dialog.preferences.skip.setChecked(True)
            dialog.keep_png.setChecked(False)
            return QDialog.DialogCode.Accepted
        with patch.object(DetailedExportDialog, 'exec', export_options):
            window.export_detailed()
            wait(lambda: not window.export_task and not window.export_pending)
        with patch.object(DetailedExportDialog, 'exec', side_effect=AssertionError('export options reopened')), patch.object(
                QFileDialog, 'getExistingDirectory', side_effect=AssertionError('saved destination was ignored')):
            window.export_detailed(True)
            wait(lambda: not window.export_task and not window.export_pending)
        exports = list(destination.iterdir())
        assert len(exports) == 2 and all((folder / 'index.json').is_file() and not (folder / 'experience.png').exists() for folder in exports)
        saved = Settings.load(profile, str(directory))
        assert saved.advanced_copy and saved.archive_copy_options['fields'] == {'album': 'fill'}
        assert saved.archive_export_options['skip_dialog'] and not saved.archive_export_options['fields']
    finally:
        window.close()
        wait(lambda: not window.isVisible())
    return ['experience fallback artwork can be disabled independently',
            'advanced copy changes only cached audio and remembers settings for grouped files',
            'detailed archive export remembers its own destination and sidecars']
