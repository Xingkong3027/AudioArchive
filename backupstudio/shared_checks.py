"""Exercise the shared library from a real scan through the PySide6 UI."""
from datetime import datetime
from pathlib import Path
import shutil
import sys
import time
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QLineEdit, QTabWidget

from .app import MainWindow, SettingsDialog
from .config import Settings
from .experience import atomic_bytes
from .groups_ui import GroupDialog
from .shared_transfer_ui import SharedTransferPreferences
from .shared import SharedLibrary
from .storage import atomic_json, file_hash


def check_shared(app, wait, root, report):
    assets = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets'
    source, output, logs = [root / ('shared-' + name) for name in ('source', 'backup', 'logs')]
    source.mkdir()
    logs.mkdir()
    profile = root / 'shared-profile'
    settings = Settings(str(source), str(output), roblox_logs=str(logs), backup_layout='shared',
                        backup_auto_start=False, experience_enabled=True, list_waveforms=False,
                        api_info=False, api_cover=False, register_smtc=False, ui_language='zh-CN')
    window = MainWindow(profile, settings, autostart=False)
    window.show()
    window.resize(820, 600)
    app.processEvents()
    dialog = SettingsDialog(settings, window)
    assert dialog.shared_appearance.count() == 3 and not dialog.shared_appearance.isHidden()
    library = window.engine.shared
    log = logs / 'ExamplePlayer.log'
    try:
        asset = assets / 'test-tone.ogg'
        digest = file_hash(asset)
        original = output / 'All' / 'Audio' / (digest + '.ogg')
        def scan():
            result = window.engine.scan()
            window.scan_done(result)
        def join(server, place, universe):
            with log.open('a', encoding='utf-8') as handle:
                when = datetime.now().astimezone().isoformat()
                handle.write(f"{when},1,2,3 Joining game '{server}' place {place}\n")
                if universe:
                    handle.write(f"{when},1,2,3 GameJoinLoadTime placeid:{place} universeid:{universe}\n")
        def ready():
            scan()
            before = time.monotonic()
            wait(lambda: time.monotonic() - before >= .68)
            scan()
        window.engine.stable_seconds = 0
        join('01234567-1111-1111-1111-111111111111', 1, 10)
        shutil.copy2(asset, source / 'cache-A')
        ready()
        assert library.key == 'U10' and file_hash(original) == digest
        first_visit = library.visit
        first = library.view('U10')
        first_date = first.records[0].backed_at

        join('01234567-2222-2222-2222-222222222222', 2, None)
        shutil.copy2(asset, source / 'cache-B')
        ready()
        assert library.key == 'P2' and library.visit != first_visit
        assert [r.original_name for r in library.view('P2').records] == ['cache-B']
        assert any(r['state'] == '上一体验遗留缓存' for r in window.source_model.rows)
        with log.open('a', encoding='utf-8') as handle:
            handle.write('GameJoinLoadTime placeid:2 universeid:20\n')
        scan()
        assert library.key == 'U20' and 'P2' not in library.reload()['experiences']
        assert len(list(library.audio.glob('*.ogg'))) == 1
        from .audio_details import assigned_experiences, read_audio_details
        assert len(assigned_experiences(library, None, None, digest, lambda: False)) == 2
        assert any(r['state'] == '重复(全局)' for r in window.source_model.rows)
        shutil.copy2(asset, source / 'cache-C')
        scan()
        scan()
        assert any(r['state'] == '重复(体验)' for r in window.source_model.rows)
        assert any(label == '实际文件 SHA-256' and value == digest
                   for label, value in read_audio_details(original, None, lambda: False)[0])
        assert library.view('U20').records[0].backed_at > first_date

        for key, name, color in [('U10', 'First place', '#de4e53'), ('U20', 'Last place', '#528ff0')]:
            identity = library.identity_store(key)
            atomic_json(identity.folder / 'experience.json',
                        dict(version=1, session_id=identity.session_id, name=name,
                             universe_id=key[1:], place_id=key[-2], status='ready', decorated=True))
            art = QImage(40, 40, QImage.Format.Format_RGB32)
            from PySide6.QtGui import QColor
            art.fill(QColor(color))
            assert art.save(str(identity.folder / 'experience.png'))
        window.open_history()
        wait(lambda: not window.io_task and bool(window.shared_history_dialog.entries))
        picker = window.shared_history_dialog
        assert picker.proxy.index(0, 0).data(Qt.ItemDataRole.UserRole)['shared_scope'] == ('', '')
        wait(lambda: any(picker.model.item(row, 1).icon().isNull() is False for row in range(picker.model.rowCount())))
        picker.grab().save(str(report.with_name(report.stem + '-shared-history.png')))
        picker.table.selectRow(0)
        picker.open_selected()
        wait(lambda: not window.io_task and window.shared_history == ('', ''))
        assert window.view_store.records[0].backed_at == first_date
        assert window.view_store.display_names[digest] == original.name
        assert not window.view_store.cover_paths
        window.show_audio_information(str(original))
        wait(lambda: not window.io_task and bool(window.comment_dialogs))
        details = window.comment_dialogs[-1]
        tabs = details.findChild(QTabWidget)
        assert tabs.count() == 3
        tabs.setCurrentIndex(2)
        details.grab().save(str(report.with_name(report.stem + '-audio-details.png')))
        details.close()
        for appearance, name, key in [('first', 'First place', 'U10'), ('last', 'Last place', 'U20')]:
            library.appearance = settings.shared_appearance = appearance
            window.refresh_shared_view()
            wait(lambda: not window.io_task and not window.cover_task)
            assert window.view_store.display_names[digest].startswith(name + ' - 000001')
            assert window.view_store.cover_paths[digest][0].parent.name == key
            wait(lambda: window.model.cover_key(window.model.rows[0]) in window.model.covers)
            assert window.model.covers[window.model.cover_key(window.model.rows[0])] is not None
        assert window.view_store.records[0].backed_at == first_date

        with patch.object(GroupDialog, 'exec', return_value=QDialog.DialogCode.Accepted):
            window.edit_shared_playlist()
            wait(lambda: not window.io_task and not window.library_busy)
            window.edit_shared_playlist()
            wait(lambda: not window.io_task and not window.library_busy)
        ids = list(window.view_store.playlists)
        for number in (Qt.Key.Key_1, Qt.Key.Key_2):
            window.table.selectRow(0)
            window.table.setFocus()
            QTest.keyClick(window.table, number)
            wait(lambda: not window.io_task and not window.library_busy)
        assert all(window.view_store.playlists[p]['members'] == [digest] for p in ids)
        window.shared_playlist.setCurrentIndex(window.shared_playlist.findData(ids[0]))
        assert window.proxy.rowCount() == 1 and window.play_mode.findData('group_loop') >= 0
        window.table.selectRow(0)

        def export_choices(dialog):
            prefs = dialog.findChild(SharedTransferPreferences)
            assert not prefs.findChildren(QLineEdit)
            prefs.skip.setChecked(True)
            tags = prefs.tags
            tags.enabled.setChecked(True)
            tags.fields['album'][0].setChecked(True)
            return QDialog.DialogCode.Accepted

        with patch.object(QDialog, 'exec', export_choices):
            window.shared_transfer(False, True)
            wait(lambda: not window.export_task and bool(window.copied_paths))
        saved = Settings.load(profile, str(root))
        assert saved.shared_copy_options['skip_dialog']
        assert saved.shared_copy_options['fields'] == {'album': 'fill'}
        assert not saved.shared_export_options['skip_dialog']
        first_copy = window.copied_paths
        with patch.object(QDialog, 'exec', side_effect=AssertionError('copy dialog reopened')):
            window.shared_transfer(False, True)
            wait(lambda: not window.export_task and window.copied_paths != first_copy)
        copied = Path(window.copied_paths[0])
        from mutagen.oggvorbis import OggVorbis
        assert copied.is_file() and copied.parent.parent.name == 'clipboard-exports'
        assert OggVorbis(copied).get('album') == ['Last place']
        assert file_hash(copied) != digest and file_hash(original) == digest
        export_dir = root / 'shared-export'
        export_dir.mkdir()
        first = SharedLibrary(output, 'first').view()
        paths, warnings = library.export(first, first.records, export_dir, 'hash', {'fields': {'album': 'replace'}}, lambda: False)
        assert not warnings and Path(paths[0]).name == original.name and OggVorbis(paths[0]).get('album') == ['First place']
        assert file_hash(original) == digest
        ui_export = root / 'saved-export'
        ui_export.mkdir()
        def edit_export(dialog):
            options = dialog.shared_export_preferences
            options.skip.setChecked(True)
            options.directory.setText(str(ui_export))
            options.names.setCurrentIndex(options.names.findData('original'))
            assert dialog.shared_copy_preferences.skip.isChecked()
            return QDialog.DialogCode.Accepted
        with patch.object(SettingsDialog, 'exec', edit_export):
            window.open_settings()
            wait(lambda: not window.io_task)
        assert Settings.load(profile, str(root)).shared_export_options['directory'] == str(ui_export)
        window.table.selectRow(0)
        with patch.object(QDialog, 'exec', side_effect=AssertionError('export options reopened')), patch.object(
            QFileDialog, 'getExistingDirectory', side_effect=AssertionError('saved export folder was ignored')
        ):
            window.shared_transfer(False, False)
            wait(lambda: not window.export_task)
        exported = list(ui_export.glob('*/cache-A.ogg'))
        assert len(exported) == 1 and file_hash(exported[0]) == digest
        window.refresh_button.click()
        wait(lambda: not window.io_task)
        assert window.shared_history == ('', '') and window.shared_playlist.currentData() == ids[0]
        window.grab().save(str(report.with_name(report.stem + '-shared-820.png')))

        window.shared_history = ('U20', '')
        window.refresh_shared_view()
        wait(lambda: not window.io_task)
        assert window.view_store.records[0].backed_at > first_date
        assert len(window.view_store.global_playlists) == 2
        library.remove('U20', [digest], blacklist=True)
        assert original.exists() and library.view('U10').records and not library.view('U20').records
        assert library.ingest(asset, 'same.ogg', lambda: False) == (None, False, '黑名单(体验)')
        library.remove('', [digest], globally=True, blacklist=True)
        assert not original.exists() and not library.view().records
        assert list((library.root / 'Quarantine').glob(f'*{digest}.ogg'))
        assert digest in library.reload()['blacklist']
        assert library.ingest(asset, 'same.ogg', lambda: False) == (None, False, '黑名单(全局)')
        keys = ["shared SHA-256 dedup across log boundaries", "Place-to-Universe merge",
                "first and latest presentation and timestamp", "shared history routing",
                "multi-membership numeric playlist", "shared copy and export with metadata isolation", "shared history refresh",
                "scoped unlink, global removal and blacklists", "shared compact layout"]
        keys += check_shared_migration(root, window)
        return keys + ['separate shared transfer options retained across uses and settings'] + ["audio metadata, actual hashes and experience details", "four scoped source states", "shared history shows experience cover icons"]
    finally:
        dialog.close()
        window.close()
        wait(lambda: not window.isVisible())


def check_shared_migration(root, window=None):
    from mutagen.mp3 import MP3
    from mutagen.id3 import TALB
    from mutagen.oggvorbis import OggVorbis
    from .catalog import metadata
    from .metadata_restore import capture_original
    from .shared_import import import_libraries
    from .storage import SessionStore

    assets = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets'
    legacy = root / 'migration-source'
    exp = SessionStore(legacy / 'Experiences' / 'Fixture')
    exp.folder.mkdir(parents=True)
    exp.layout.update(mode='experience', universe_id='42', place_id='24')
    originals = {}
    for index, title in enumerate(('tag-snapshot', 'encoder-tags', 'unknown-title')):
        original = root / f'{title}.ogg'
        shutil.copy2(assets / 'test-tone.ogg', original)
        tags = OggVorbis(original)
        tags.tags.clear()
        tags['encoder'] = [f'Fixture {index}']
        if title == 'tag-snapshot':
            tags['title'] = ['Original title']
        if title == 'unknown-title':
            tags['title'] = ['Missing original title']
        tags.save(padding=lambda _: 0)
        record, added = exp.copy_source(original, metadata(original))
        assert added
        archived = exp.folder / record.filename
        if title == 'tag-snapshot':
            capture_original(exp.folder, record, original)
        tags = OggVorbis(archived)
        if title != 'encoder-tags':
            tags['title'] = ['New title']
        tags['album'] = ['Derived album' * 6000 if title == 'tag-snapshot' else 'Derived album']
        tags.save(padding=lambda _: 2500)
        record.sha256 = file_hash(archived)
        assert record.sha256 != record.source_sha256
        originals[title] = (record.source_sha256, archived, record.sha256)

    timed = SessionStore.create(legacy)
    mp3 = assets / 'test-tone.mp3'
    old_record, added = timed.copy_source(mp3, metadata(mp3))
    assert added
    record, added = exp.copy_source(mp3, metadata(mp3))
    assert added
    archived = exp.folder / record.filename
    audio = MP3(archived)
    if audio.tags is None:
        audio.add_tags()
    audio.tags.add(TALB(encoding=3, text=['A different album']))
    audio.save()
    record.sha256 = file_hash(archived)
    originals['time'] = (record.source_sha256, archived, record.sha256)
    exp.save()
    index_hash = file_hash(exp.path)

    library = SharedLibrary(root / 'migration-destination')
    progress = []
    counts = import_libraries(library, legacy, progress=progress.append)
    assert counts['imported'] == 3 and counts['skipped'] == 1 and counts['methods'] == {
        'snapshot': 1, 'recognized': 1, 'time': 1}, counts
    assert progress[0] == (0, 0, '') and progress[-1] == (4, 4, '')
    failure = counts['failures'][0]
    assert failure['reason'] == 'missing_original_tags'
    assert failure['path'] == str(originals['unknown-title'][1])
    assert failure['source_sha256'] == originals['unknown-title'][0]
    assert failure['current_sha256'] == originals['unknown-title'][2]
    if window is not None:
        from .metadata_ui import JobDialog
        from .shared_import_report import ImportFailuresDialog
        from PySide6.QtWidgets import QMessageBox
        with patch.object(QFileDialog, 'getExistingDirectory', return_value=str(legacy)), patch.object(
            QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes
        ):
            window.import_shared()
            deadline = time.monotonic() + 15
            while window.io_task and time.monotonic() < deadline:
                QApplication.processEvents()
                time.sleep(.01)
        assert not window.io_task and window.shared_import_report_path(window.engine.shared).is_file()
        jobs = window.findChildren(JobDialog)
        next(job for job in jobs if job.isVisible()).close()
        window.show_last_shared_failures()
        while (window.io_task or not window.comment_dialogs) and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(.01)
        dialog = window.comment_dialogs[-1]
        assert isinstance(dialog, ImportFailuresDialog) and dialog.model.rowCount() == 1
        dialog.copy_rows(dialog.model.rows)
        copied = QApplication.clipboard().text()
        assert all(value in copied for value in (failure['path'], failure['source_sha256'], '缺少可验证的原始标签'))
        dialog.close()
    assert all(file_hash(archived) == changed for _, archived, changed in originals.values())
    assert file_hash(exp.path) == index_hash
    assert all(file_hash(library.audio / record.filename) == record.id for record in library.view().records)
    second = import_libraries(library, legacy)
    assert second['imported'] == 0 and second['merged'] == 3
    other = SessionStore(legacy / 'Experiences' / 'Other fixture')
    other.folder.mkdir()
    other.layout.update(mode='experience', universe_id='43', place_id='25')
    unknown_title = root / 'unknown-title.ogg'
    record, added = other.copy_source(unknown_title, metadata(unknown_title))
    assert added
    capture_original(other.folder, record, unknown_title)
    changed = other.folder / record.filename
    tags = OggVorbis(changed)
    tags['title'] = ['Different title']
    tags.save()
    record.sha256 = file_hash(changed)
    other.save()
    with patch('backupstudio.shared_import.discover', return_value=[exp, other]):
        third = import_libraries(library, legacy)
    assert third['imported'] == 1 and third['skipped'] == 0, third
    assert record.source_sha256 in library.reload()['experiences']['U42']['links']
    assert record.source_sha256 in library.reload()['experiences']['U43']['links']
    return ["exact Ogg tag recovery and timestamp archive recovery", "unverifiable originals safely skipped",
            "migration progress and idempotency", "late originals link both migrated experiences", "persistent and copyable migration failures"]
