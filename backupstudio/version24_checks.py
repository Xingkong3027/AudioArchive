"""Release checks for streaming history, persisted public cache and English layout."""
from pathlib import Path
from dataclasses import replace
import datetime as dt
import time
from unittest.mock import patch
from PySide6.QtCore import QLocale
from PySide6.QtWidgets import QLabel, QPushButton
from .app import MainWindow, SettingsDialog
from .i18n import configure_language, resolve_language
from .experience_cache import ExperienceCache
from .history_loader import stream_history


def check_version24(window, app, wait, root, report):
    public_cache = ExperienceCache(root / 'public-cache', 24)
    public_cache.put_details('200', 'en-US', dict(universe_id='200', name='Example', server_id='excluded'), b'test')
    cached = ExperienceCache(public_cache.folder).get_details('200', 'en-US')
    assert cached['info']['name'] == 'Example' and 'server_id' not in cached['info']
    with patch('backupstudio.experience_cache.time.time', return_value=cached['fetched_at'] + 86401):
        assert public_cache.get_details('200', 'en-US') is None
    assert resolve_language('auto', QLocale('zh_TW')) == 'zh-CN'
    assert resolve_language('auto', QLocale('ja_JP')) == 'en'
    root_path = window.engine.root
    batches = []
    count = stream_history(root_path, batches.append, days=7, cache_folder=root / 'summary-test')
    cutoff = (dt.date.today() - dt.timedelta(days=6)).isoformat()
    assert count > 0 and all(item['day'] >= cutoff for batch in batches for item in batch)
    assert any(item['count'] is None for item in batches[0])
    english = MainWindow(root / 'english-profile', replace(window.settings, ui_language='en', experience_enabled=False), autostart=False)
    settings = None
    try:
        english.show()
        for width, height, name in ((1100, 760, 'english'), (820, 600, 'english-compact')):
            english.resize(width, height)
            app.processEvents()
            assert english.size().width() == width and english.size().height() == height
            assert english.menuBar().actions()[0].text() == 'File'
            assert english.play_button.text() == 'Play'
            english.grab().save(str(Path(report).parent / f'AudioArchive-{name}.png'))
        settings = SettingsDialog(english.settings, english)
        settings.show()
        app.processEvents()
        assert settings.windowTitle() == 'Settings' and settings.ui_language.currentData() == 'en'
        assert settings.experience_hours.value() == 24
        settings.grab().save(str(Path(report).parent / 'AudioArchive-settings-english.png'))
        settings.close()
        english.open_history()
        wait(lambda: english.history_task is None)
        dialog = english.history_dialog
        assert not dialog.all_days and all(item['day'] >= cutoff for item in dialog.entries)
        dialog.grab().save(str(Path(report).parent / 'AudioArchive-history-english.png'))
        # Delayed metadata proves that legacy rows arrive while loading is still active.
        legacy = root / 'stream-legacy'
        legacy.mkdir()
        for i in range(24):
            (legacy / f'{i:03}.wav').write_bytes(b'demo')
        from . import history_loader
        original = history_loader.metadata
        def delayed(path):
            time.sleep(.02)
            return original(path)
        with patch.object(history_loader, 'metadata', delayed):
            english.select_session(str(legacy))
            wait(lambda: len(english.model.rows) == 24)
            assert english.browse_task is not None, 'Rows were withheld until metadata completed'
            english.live_button.click()
            wait(lambda: english.browse_task is None)
            assert english.history_folder is None and not english.model.rows
        # Close with both a history request and another audio request outstanding.
        english.load_history_picker(all_days=True, force=True)
        english.select_session(str(legacy))
        english.close()
        wait(lambda: not english.isVisible())
        assert english.history_task is None and english.browse_task is None
    finally:
        if settings:
            settings.close()
        english.close()
        wait(lambda: not english.isVisible())
        configure_language(window.settings.ui_language)
    return ['persistent experience cache, expiry and identity isolation', 'seven-day history scope and early session rows',
            'automatic Chinese and English locale selection', 'English main, settings and history layouts',
            'legacy audio visible before metadata completes and switch cancels safely', 'close during independent history workers']
