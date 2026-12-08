"""Offline source/frozen integration checks for experience collections."""
from dataclasses import replace
from pathlib import Path
import shutil
import sys
import time
from unittest.mock import patch
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImage, QColor
from PySide6.QtWidgets import QDialog, QTabWidget
from PySide6.QtNetwork import QNetworkProxy
from .app import MainWindow, SettingsDialog
from .config import Settings
from .storage import SessionStore, atomic_json
from .catalog import metadata, verify_session
from .experience import read_experience
from .restore import RestorePoints
from .library_ui import UpdateDialog, RestoreDialog
from .experience_network import ExperienceClient
from .i18n import configure_language


def check_version28(app, wait, root, report):
    out = Path(report).parent
    source = root / 'v28-source'; source.mkdir()
    logs = root / 'v28-logs'; logs.mkdir()
    server = 'aaaaaaaa-1111-2222-3333-444444444444'
    (logs / 'sample_Player.log').write_text(f"[FLog::Output] Joining game '{server}' place 100\n[FLog::GameJoinLoadTime] placeid:100, universeid:200,\n", 'utf-8')
    asset = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets/test-tone.ogg'
    for name in ('RBX-a', 'RBX-b'): shutil.copyfile(asset, source / name)
    settings = Settings(str(source), str(root / 'v28-backups'), backup_layout='experience', api_info=False, api_cover=False,
                        filename_mode='game_number_title', volume=0, list_waveforms=False, roblox_logs=str(logs), experience_visible=True)
    window = MainWindow(root / 'v28-profile', settings, autostart=False)
    window.experience_client.offer = lambda _: None
    window.engine.stable_seconds = 0
    try:
        configure_language('zh-CN'); window.show()
        window.start_scan(); wait(lambda: not window.io_task)
        start = time.monotonic(); wait(lambda: time.monotonic() - start > .7)
        window.start_scan(); wait(lambda: not window.io_task and len(window.model.rows) == 1)
        store = window.engine.store
        assert store.layout['key'] == 'U200' and len(store.records) == 1
        assert 'API 获取已关闭' in window.experience_text.toPlainText()
        # Restore points and menus are available even after a rollback to zero audio.
        window.history_folder = store.folder; window.display_store(store)
        assert any(a.text() == '回退版本' for a in window.history_more_button.menu().actions())
        assert window.history_more_button.isEnabled()
        window.open_history(); wait(lambda: not window.history_task)
        history = window.history_dialog
        assert history.kind.currentData() == 'experience' and history.matching_entry_count() == 1
        history.kind.setCurrentIndex(0); app.processEvents(); assert history.matching_entry_count() == 0
        history.kind.setCurrentIndex(1); app.processEvents(); assert history.matching_entry_count() == 1
        history.grab().save(str(out / 'AudioArchive-experience-history-zh-CN.png')); history.close()
        wait(lambda: not history.cover_task)
        # Disabled APIs require neither credentials nor an outgoing request.
        preferences = SettingsDialog(settings, window)
        assert preferences.backup_layout.currentData() == 'experience' and preferences.restore_count.value() == 10
        assert not preferences.api_info.isChecked() and not preferences.api_cover.isChecked()
        assert not preferences.update_auto.isChecked()
        preferences.proxy_mode.setCurrentIndex(preferences.proxy_mode.findData('manual'))
        preferences.proxy_host.setText('127.0.0.1'); preferences.proxy_port.setValue(1080)
        preferences.proxy_type.setCurrentIndex(preferences.proxy_type.findData('socks5'))
        client = ExperienceClient(); client.configure_proxy(preferences.proxy_settings())
        assert client.manager.proxy().type() == QNetworkProxy.ProxyType.Socks5Proxy
        assert client.manager.proxy().hostName() == '127.0.0.1'
        client.configure_proxy(replace(settings, proxy_mode='none'))
        assert client.manager.proxy().type() == QNetworkProxy.ProxyType.NoProxy
        client.deleteLater()
        for language in ('zh-CN', 'en'):
            preferences.close(); preferences.deleteLater(); configure_language(language)
            preferences = SettingsDialog(settings, window); preferences.show()
            tabs = preferences.findChild(QTabWidget); tabs.setCurrentIndex(1); app.processEvents()
            screen = preferences.screen().availableGeometry()
            assert preferences.width() <= screen.width() and preferences.height() <= screen.height()
            preferences.grab().save(str(out / f'AudioArchive-library-settings-{language}.png'))
        preferences.close(); preferences.deleteLater(); configure_language('zh-CN')
        # Simulate saved public details; no real API or user directories are used.
        info = read_experience(store)
        info.update(name='New Game', status='ready', applied_info=dict(name='Old Game'),
                    applied_filename_name='Old Game', folder_applied_name='Old Game', decorated=True, update_available=True)
        atomic_json(store.folder / 'experience.json', info)
        class Apply(UpdateDialog):
            def exec(self):
                self.choices['folder'].setChecked(True); self.choices['filenames'].setChecked(True)
                self.show(); app.processEvents(); self.grab().save(str(out / 'AudioArchive-apply-details-zh-CN.png'))
                self.hide(); return QDialog.DialogCode.Accepted
        with patch('backupstudio.library_ui.UpdateDialog', Apply):
            window.update_library(); wait(lambda: not getattr(window, 'library_busy', False) and not window.io_task)
        store = window.engine.store
        assert store.folder.name == 'U200 - New Game', window.last_error
        assert store.records[0].filename == 'New Game - 000001.ogg'
        assert all(path.is_file() for _, path in window.engine.committed.values())
        assert verify_session(store.folder) == (1, [])
        first = RestorePoints(store).create('before second sound', force=True)
        window.settings.restore_count = 1
        second = root / 'v28-second.ogg'; shutil.copyfile(asset, second)
        from mutagen.oggvorbis import OggVorbis
        audio = OggVorbis(second); audio['title'] = ['Second song']; audio.save()
        record, _ = store.copy_source(second, metadata(second)); store.save()
        window.display_store(store)
        class Rollback(RestoreDialog):
            def exec(self):
                for i in range(self.points.count()):
                    if self.points.itemData(i)['point_id'] == first:
                        self.points.setCurrentIndex(i); break
                self.show(); app.processEvents(); self.grab().save(str(out / 'AudioArchive-restore-zh-CN.png'))
                self.hide(); return QDialog.DialogCode.Accepted
        with patch('backupstudio.library_ui.RestoreDialog', Rollback):
            window.restore_library(); wait(lambda: not getattr(window, 'library_busy', False) and not window.io_task)
        assert len(window.engine.store.records) == len(window.model.rows) == 1, window.last_error
        assert window.engine.store.folder.name == 'U200 - New Game'
        assert len(RestorePoints(window.engine.store).list()) == 1
        assert verify_session(window.engine.store.folder) == (1, [])
        for width, height in ((1100, 760), (820, 600)):
            window.resize(width, height); app.processEvents()
            assert window.size().width() == width and window.size().height() == height
            window.grab().save(str(out / f'AudioArchive-library-{width}.png'))
        window.monitor_button.setChecked(False)
        wait(lambda: not window.io_task and not window.io_queue)
        original = window.engine.store.path.read_bytes()
        window.start_scan(); app.processEvents(); assert not window.io_task
        assert original == window.engine.store.path.read_bytes()
        assert not window.last_error, window.last_error

        # A new cache filename with the same content must show the blacklist status.
        from .deletion import RULES
        live = window.engine.store
        saved = live.records[0]
        atomic_json(live.folder / RULES, dict(version=1, session_id=live.session_id, removed={},
                                             blacklist={saved.source_sha256: dict(filename=saved.filename)}))
        renamed_cache = source / 'RBX-blacklisted-with-new-name'
        shutil.copyfile(asset, renamed_cache)
        window.engine.stable_seconds = 0
        window.engine.scan()
        result = window.engine.scan()
        blocked = next(row for row in result['sources'] if row['name'] == renamed_cache.name)
        assert blocked['state'] == '黑名单' and not blocked.get('backup_path')
        assert len(live.records) == 1 and renamed_cache.is_file()
    finally:
        window.close(); wait(lambda: not window.isVisible()); configure_language('zh-CN')
    return ['experience content dedup and one-record GUI', 'time and experience history filters',
            'compact bilingual collection preferences', 'system/no-proxy/manual SOCKS5 manager configuration',
            'serialized manual folder and audio name update with committed paths', 'history restore dialog and actual rollback',
            'experience 820x600 layout and paused source silence', 'experience source blacklist label and same-content blocking']
