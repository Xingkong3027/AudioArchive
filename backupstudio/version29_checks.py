"""Offline checks of the actual delete dialogs, full previews and RAM player."""
from dataclasses import replace
from pathlib import Path
import sys
import shutil
from unittest.mock import patch
from PySide6.QtCore import QItemSelectionModel
from PySide6.QtWidgets import QDialog, QTabWidget
from .app import MainWindow, SettingsDialog
from .config import Settings
from .storage import SessionStore, atomic_json
from .catalog import metadata, verify_session
from .deletion import read_rules, block_reason
from .deletion_ui import DeleteDialog, BlacklistDialog
from .metadata_ui import TagOptions
from .i18n import configure_language, tr


def check_version29(app, wait, root, report):
    import miniaudio
    source = root / 'v29-source'; source.mkdir()
    asset = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets/test-tone.ogg'
    settings = Settings(str(source), str(root / 'v29-backups'), backup_auto_start=False, api_info=False, api_cover=False,
        experience_enabled=False, list_waveforms=True, cover_loading='all', waveform_loading='all', memory_playback=True, volume=0)
    store = SessionStore.create(Path(settings.backup_root))
    first, _ = store.copy_source(asset, dict(metadata(asset), _policy=dict(mode='number_title', fields={})))
    # More than the previous 384-row cache capacity. Identical content keeps
    # fixture setup small while exercising every row, batching and retention.
    for number in range(2, 391):
        r = replace(first, id=f'row{number}', filename=f'{number:06d}.ogg', sequence=number)
        shutil.copyfile(store.folder / first.filename, store.folder / r.filename); store.records.append(r)
    store.next_sequence = 391; store.save()
    window = MainWindow(root / 'v29-profile', settings, autostart=False)
    window.player._device_factory = lambda: miniaudio.PlaybackDevice(nchannels=2, sample_rate=44100, backends=[miniaudio.Backend.NULL])
    checks = []
    try:
        window.engine.store = store; window.live_folder = store.folder
        window.show(); window.display_store(store)
        wait(lambda: len(window.model.waveforms) == 390 and len(window.model.covers) == 390)
        assert window.model.wave_limit >= 390 and window.model.cover_limit >= 390
        checks.append('full preview mode retains more than 384 waveforms and covers without reload loops')
        wait(lambda: bool(window.memory_cache.items) and not window.memory_task)
        with patch('backupstudio.memory_audio.audio_info', side_effect=AssertionError('RAM hit decoded again')):
            window.play_path(str(store.folder / store.records[1].filename))
            wait(lambda: window.player.state in ('playing', 'error'))
            assert window.player.state == 'playing'
        window.player.toggle(); wait(lambda: window.player.state == 'paused')
        with patch('miniaudio.stream_file', side_effect=AssertionError('RAM seek opened file')):
            window.player.seek(.5); wait(lambda: abs(window.player.position - .5) < .03)
            window.player.toggle(); wait(lambda: window.player.state == 'playing')
        checks.append('RAM playback hit, pause and seeking do not reopen audio decoder')
        window.table.selectRow(1)
        window.copy_selected()
        removed = window.proxy_row(1)['id']
        def confirm(dialog):
            dialog.renumber.setChecked(True); return QDialog.DialogCode.Accepted
        with patch.object(DeleteDialog, 'exec', confirm):
            window.delete_selected()
        wait(lambda: not getattr(window, 'library_busy', False) and not window.io_task)
        assert len(store.records) == 389 and all(r.id != removed for r in store.records)
        assert [r.sequence for r in store.records] == list(range(1, 390))
        assert window.current_path is None
        mime = app.clipboard().mimeData()
        assert not window.copied_paths and not (mime and mime.hasUrls())
        assert verify_session(store.folder) == (389, [])
        checks.append('live deletion stops selected playback and atomically renumbers retained files and index')
        # Use the same isolated store as a historical experience collection.
        store.layout = dict(mode='experience', key='U200'); store.save()
        window.history_folder = store.folder; window.display_store(store)
        window.table.selectRow(2)
        digest = window.proxy_row(2)['source_sha256']
        def blacklist(dialog):
            dialog.blacklist.setChecked(True); return QDialog.DialogCode.Accepted
        with patch.object(DeleteDialog, 'exec', blacklist):
            window.delete_selected()
        wait(lambda: not getattr(window, 'library_busy', False) and not window.io_task)
        assert digest in read_rules(store)['blacklist'] and block_reason(store, digest, dict(server_id='next'))
        assert any(action.text() == tr('音频黑名单') for action in window.history_more_button.menu().actions())
        def unblacklist(dialog):
            dialog.list.item(0).setSelected(True); return QDialog.DialogCode.Accepted
        with patch.object(BlacklistDialog, 'exec', unblacklist):
            window.manage_blacklist()
            wait(lambda: not window.io_task and not getattr(window, 'library_busy', False))
        assert not read_rules(store)['blacklist']
        checks.append('history deletion blacklist survives visits and can be removed from history menu')
        for language in ('zh-CN', 'en'):
            configure_language(language)
            dialog = SettingsDialog(settings, window); dialog.resize(640, 500); dialog.show()
            tabs = dialog.findChild(QTabWidget)
            performance = next(i for i in range(tabs.count()) if tabs.tabText(i) == tr('性能'))
            tabs.setCurrentIndex(performance); app.processEvents()
            assert dialog.width() <= 680 and dialog.height() <= 550
            assert dialog.memory_limit_mb.isEnabled()
            dialog.memory_playback.setChecked(False); assert not dialog.memory_limit_mb.isEnabled()
            dialog.grab().save(str(Path(report).parent / f'AudioArchive-performance-{language}.png'))
            tags = TagOptions(replace(settings, metadata_enabled=True, metadata_fields={'comment': 'append'}))
            assert tags.fields['comment'][1].currentData() == 'append'
            delete = DeleteDialog(2, True, True, window); delete.show(); app.processEvents()
            delete.grab().save(str(Path(report).parent / f'AudioArchive-delete-{language}.png'))
            delete.close(); delete.deleteLater(); dialog.close(); dialog.deleteLater(); tags.deleteLater()
        checks.append('compact bilingual performance/delete dialogs and comment append setting')
        configure_language('zh-CN'); window.player_changed(window.player.state, window.player.position, window.player.duration); window.resize(820, 600); app.processEvents()
        window.grab().save(str(Path(report).parent / 'AudioArchive-v29-820.png'))
        window.display_store(None)
        wait(lambda: not window.memory_task)
        assert not window.memory_cache.items
        checks.append('switching sessions releases RAM cache and cancels background warming')
    finally:
        configure_language('zh-CN'); window.close(); wait(lambda: not window.isVisible())
    return checks
