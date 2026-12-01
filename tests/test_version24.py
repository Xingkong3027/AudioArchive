from pathlib import Path
import datetime as dt
import json
import time
import tempfile
import unittest
from unittest.mock import patch
from backupstudio.experience_cache import ExperienceCache
from backupstudio.history_loader import stream_history, stream_session
from backupstudio.storage import SessionStore
from backupstudio.config import Settings
from backupstudio.i18n import resolve_language, configure_language, tr
from PySide6.QtCore import QLocale, QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImage, QColor
from PySide6.QtWidgets import QApplication


class Version24Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cache = ExperienceCache(self.root / 'cache', 24)
        self.info = dict(universe_id='200', name='Example', description='Text', server_id='never-cache-this')
        configure_language('zh-CN')

    def tearDown(self):
        configure_language('zh-CN')
        self.tmp.cleanup()

    def test_cache_survives_restart_and_does_not_store_session_identity(self):
        self.cache.put_place('100', '200')
        self.cache.put_details('200', 'en-US', self.info, b'image')
        reopened = ExperienceCache(self.cache.folder)
        self.assertEqual(reopened.get_place('100'), '200')
        result = reopened.get_details('200', 'en-US')
        self.assertEqual(result['image'], b'image')
        self.assertNotIn('server_id', result['info'])

    def test_expiry_uses_fetch_time_not_last_read_and_separates_language(self):
        with patch('backupstudio.experience_cache.time.time', return_value=1000):
            self.cache.put_details('200', 'zh-CN', self.info)
        with patch('backupstudio.experience_cache.time.time', return_value=2000):
            self.assertEqual(self.cache.get_details('200', 'zh-CN')['fetched_at'], 1000)
            self.assertIsNone(self.cache.get_details('200', 'en-US'))
        with patch('backupstudio.experience_cache.time.time', return_value=87401):
            self.assertIsNone(self.cache.get_details('200', 'zh-CN'))

    def test_corrupt_cache_is_a_miss(self):
        self.cache.folder.mkdir()
        key = self.cache.key('details', '200', '')
        (self.cache.folder / (key + '.json')).write_text('[]')
        self.assertIsNone(self.cache.get_details('200', ''))

    def test_cache_write_failure_does_not_discard_public_data(self):
        with patch('backupstudio.experience_cache.atomic_json', side_effect=OSError('disk full')):
            self.cache.put_details('200', '', self.info)
        self.assertEqual(self.cache.get_details('200', '')['info']['name'], 'Example')

    def test_auto_language_includes_traditional_chinese(self):
        for locale in ('zh_CN', 'zh_TW', 'zh_HK'):
            self.assertEqual(resolve_language('auto', QLocale(locale)), 'zh-CN')
        for locale in ('en_US', 'ja_JP', 'de_DE'):
            self.assertEqual(resolve_language('auto', QLocale(locale)), 'en')
        self.assertEqual(resolve_language('en', QLocale('zh_CN')), 'en')

    def test_language_and_cache_settings_persist_and_clamp(self):
        settings = Settings.defaults(self.root)
        settings.ui_language, settings.experience_cache_hours = 'en', 10000
        settings.save(self.root)
        result = Settings.load(self.root, self.root)
        self.assertEqual((result.ui_language, result.experience_cache_hours), ('en', 720))
        configure_language('en')
        self.assertEqual(tr('设置'), 'Settings')
        self.assertEqual(tr('{0} 个缓存文件', 3), '3 source files')

    def test_history_recent_range_and_skeletons_before_statistics(self):
        for offset in (0, 6, 7, 30):
            day = dt.datetime.combine(dt.date.today() - dt.timedelta(days=offset), dt.time(12))
            store = SessionStore.create(self.root / 'backups', day)
            store.path.unlink()
            (store.folder / 'sound.wav').write_bytes(b'demo')
        batches = []
        stream_history(self.root / 'backups', lambda batch: batches.append(batch), days=7)
        self.assertEqual(len(batches[0]), 2)
        self.assertTrue(all(item['count'] is None for item in batches[0]))
        self.assertTrue(all(item['count'] == 1 for item in batches[-1]))
        all_batches = []
        stream_history(self.root / 'backups', all_batches.append, days=None)
        self.assertEqual(len(all_batches[0]), 4)

    def test_warm_history_skips_old_audio_enumeration_and_refresh_invalidates(self):
        store = SessionStore.create(self.root / 'backups')
        store.path.unlink()
        (store.folder / 'one.wav').write_bytes(b'a')
        cache = self.root / 'summaries'
        stream_history(self.root / 'backups', lambda _: None, cache_folder=cache)
        import os
        original = os.scandir
        def scan(path):
            if Path(path) == store.folder:
                raise AssertionError('must use summary')
            return original(path)
        with patch('backupstudio.history_loader.os.scandir', side_effect=scan):
            stream_history(self.root / 'backups', lambda _: None, cache_folder=cache)
        batches = []
        (store.folder / 'two.wav').write_bytes(b'b')
        stream_history(self.root / 'backups', batches.append, cache_folder=cache, force=True)
        self.assertEqual(batches[-1][0]['count'], 2)

    def test_cancel_history_keeps_original_files_untouched(self):
        store = SessionStore.create(self.root / 'backups')
        before = store.path.read_bytes()
        with self.assertRaises(InterruptedError):
            stream_history(self.root / 'backups', lambda _: None, lambda: True)
        self.assertEqual(store.path.read_bytes(), before)

    def test_legacy_audio_rows_arrive_before_metadata_without_writing_index(self):
        folder = self.root / 'legacy'
        folder.mkdir()
        for i in range(105):
            (folder / f'{i:03}.wav').write_bytes(b'test')
        batches = []
        def metadata(path):
            self.assertTrue(any(kind == 'records' for kind, _ in batches))
            return dict(original_name='original', title='Title', duration=2., sample_rate=44100, format='WAV')
        with patch('backupstudio.history_loader.metadata', side_effect=metadata):
            stream_session(folder, batches.append)
        first = next(data for kind, data in batches if kind == 'records')
        self.assertEqual(first[0].title, '')  # Worker must not mutate already-emitted objects.
        self.assertEqual(sum(len(data) for kind, data in batches if kind == 'metadata'), 105)
        self.assertFalse((folder / 'index.json').exists())

    def client(self, delay=False):
        from backupstudio.experience_network import ExperienceClient
        image = QImage(32, 32, QImage.Format.Format_RGB32)
        image.fill(QColor('#398b7d'))
        raw = QByteArray()
        buffer = QBuffer(raw)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, 'PNG')
        class Client(ExperienceClient):
            def __init__(self, folder):
                super().__init__(cache_folder=folder)
                self.calls, self.pending = [], []
                self.fail_icon = False
            def get(self, context, url, callback, binary=False, on_error=None):
                self.calls.append(url)
                def invoke():
                    if binary:
                        callback(bytes(raw))
                    elif '/places/' in url:
                        callback({'universeId': 200})
                    elif '/games/icons?' in url:
                        if self.fail_icon:
                            on_error('icon failed') if on_error else self.finish(context, error='icon failed')
                        else:
                            callback({'data': [{'targetId': 200, 'state': 'Completed', 'imageUrl': 'https://test.rbxcdn.com/a.png'}]})
                    else:
                        callback({'data': [{'id': 200, 'name': 'Example', 'description': 'Text'}]})
                if delay:
                    self.pending.append(invoke)
                else:
                    invoke()
        return Client(self.root / 'network-cache')

    def job(self, token, **values):
        return dict(token=token, place_id='100', universe_id='200', language='', **values)

    def test_network_cache_survives_client_restart_and_force_refresh_bypasses(self):
        first = self.client()
        first.offer([self.job('one')])
        self.assertEqual(len(first.calls), 3)
        second = self.client()
        results = []
        second.completed.connect(results.append)
        second.offer([self.job('two')])
        self.assertEqual(second.calls, [])
        self.assertTrue(results[0]['cache_hit'])
        second.offer([self.job('three', force_refresh=True)])
        self.assertEqual(len(second.calls), 3)

    def test_same_universe_concurrent_requests_coalesce_with_distinct_tokens(self):
        client = self.client(delay=True)
        results = []
        client.completed.connect(results.append)
        client.offer([self.job('one'), self.job('two')])
        while client.pending:
            client.pending.pop(0)()
        self.assertEqual(len(client.calls), 3)
        self.assertEqual({result['job']['token'] for result in results}, {'one', 'two'})

    def test_icon_retry_reuses_partial_details(self):
        client = self.client()
        client.fail_icon = True
        results = []
        client.completed.connect(results.append)
        client.offer([self.job('one')])
        self.assertEqual(results[0]['info']['name'], 'Example')
        client.fail_icon = False
        client.calls.clear()
        client.offer([self.job('two')])
        self.assertEqual(len(client.calls), 2)
        self.assertTrue(results[-1].get('image'))

    def test_failed_refresh_preserves_old_cache_timestamp_and_provides_fallback(self):
        client = self.client()
        results = []
        client.completed.connect(results.append)
        client.offer([self.job('first')])
        old = client.disk_cache.get_cover('200')
        client.fail_icon = True
        client.offer([self.job('refresh', force_refresh=True)])
        self.assertEqual(results[-1]['error'], 'icon failed')
        self.assertEqual(results[-1]['fallback_info']['name'], 'Example')
        self.assertEqual(client.disk_cache.get_cover('200')['fetched_at'], old['fetched_at'])
        self.assertGreaterEqual(client.disk_cache.get_info('200', '')['fetched_at'], old['fetched_at'])

    def test_info_only_cache_does_not_wait_for_artwork(self):
        client = self.client(); results = []; client.completed.connect(results.append)
        client.offer([self.job('one', api_info=True, api_cover=False)])
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(results[0]['info']['name'], 'Example')
        self.assertFalse(results[0]['image'])
        client.calls.clear(); client.offer([self.job('two', api_info=True, api_cover=False)])
        self.assertEqual(client.calls, [])

    def test_cover_only_cache_reused_across_request_languages(self):
        client = self.client(); results = []; client.completed.connect(results.append)
        client.offer([self.job('one', api_info=False, api_cover=True)])
        self.assertEqual(len(client.calls), 2)
        self.assertFalse(results[0]['info']); self.assertTrue(results[0]['image'])
        client.calls.clear(); client.offer([dict(self.job('two', api_info=False, api_cover=True), language='zh-CN')])
        self.assertEqual(client.calls, [])

    def test_both_api_switches_off_makes_no_universe_request(self):
        client = self.client(); results = []; client.completed.connect(results.append)
        client.offer([dict(self.job('one', api_info=False, api_cover=False), universe_id='')])
        self.assertEqual(client.calls, [])
        self.assertTrue(results[0]['disabled'])

    def test_expired_info_does_not_refetch_fresh_cover(self):
        client = self.client(); client.offer([self.job('one')])
        info = client.disk_cache.get_info('200', '')
        client.disk_cache.put_info('200', '', info['info'], fetched_at=time.time() - 25 * 3600)
        client.calls.clear(); client.offer([self.job('two')])
        self.assertEqual(len(client.calls), 1)
        self.assertIn('games.roblox.com', client.calls[0])
