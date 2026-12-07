from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import time
import unittest
from unittest.mock import patch
import wave

from backupstudio.cache import AudioCache
from backupstudio.catalog import BackupEngine
from backupstudio.config import Settings
from backupstudio.experience import ExperienceArchive
from backupstudio.shared import SharedLibrary
from backupstudio.storage import SessionStore, atomic_json, file_hash


class BackupBatchTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        self.engine = BackupEngine(self.source, self.root / 'backup', stable_seconds=0)
        self.engine.audio_cache = AudioCache(self.root / 'cache')
        self.logs = self.root / 'logs'
        self.logs.mkdir()

    def sample(self, name, value):
        path = self.source / name
        with wave.open(str(path), 'wb') as output:
            output.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
            output.writeframes(value.to_bytes(2, 'little') * 1000)
        return path

    def join(self, place, universe):
        when = datetime.now().astimezone().isoformat()
        server = f'12345678-1234-1234-1234-{place:012d}'
        with (self.logs / 'BatchPlayer.log').open('a', encoding='utf-8') as output:
            output.write(f"{when},1,2,3 Joining game '{server}' place {place}\n")
            output.write(f'{when},1,2,3 GameJoinLoadTime placeid:{place} universeid:{universe}\n')

    def shared(self):
        engine = self.engine
        engine.layout = 'shared'
        engine.shared = SharedLibrary(engine.root)
        engine.experience = ExperienceArchive(Settings(str(self.source), str(engine.root),
                                                       roblox_logs=str(self.logs), experience_enabled=True,
                                                       api_info=False, api_cover=False))
        self.join(11, 111)
        engine.scan()
        engine.experience.bind_after = 0
        engine.new_session()
        return engine.shared

    def test_parallel_reads_write_one_time_index(self):
        engine = self.engine
        expected = {file_hash(self.sample('A', 1)), file_hash(self.sample('B', 2))}
        engine.scan()
        store = engine.new_session()
        barrier = Barrier(2, timeout=5)
        acquire = engine.audio_cache.acquire

        def concurrent_acquire(*args, **kwargs):
            barrier.wait()
            return acquire(*args, **kwargs)

        with patch.object(engine.audio_cache, 'acquire', side_effect=concurrent_acquire), \
                patch('backupstudio.storage.atomic_json', wraps=atomic_json) as save:
            result = engine.scan()
        self.assertEqual(sum(call.args[0] == store.path for call in save.call_args_list), 1)
        self.assertEqual({record.sha256 for record in SessionStore(store.folder).load().records}, expected)
        self.assertTrue(all(row['backup_path'] for row in result['sources']))
        self.assertFalse(any(engine.audio_cache.pins.values()))

    def test_failed_time_index_keeps_recovery_journals(self):
        engine = self.engine
        self.sample('A', 1)
        self.sample('B', 2)
        engine.scan()
        store = engine.new_session()

        def fail_index(path, data, **kwargs):
            if path == store.path:
                raise OSError('test disk write failure')
            return atomic_json(path, data, **kwargs)

        with patch('backupstudio.storage.atomic_json', side_effect=fail_index):
            result = engine.scan()
        self.assertFalse(any(row['backup_path'] for row in result['sources']))
        self.assertEqual(len(list(engine.audio_cache.outbox.glob('*.json'))), 2)
        restarted = BackupEngine(self.source, engine.root, stable_seconds=0)
        restarted.audio_cache = AudioCache(engine.audio_cache.folder)
        restarted.scan()
        self.assertEqual(len(SessionStore(store.folder).load().records), 2)
        self.assertFalse(list(engine.audio_cache.outbox.glob('*.json')))

    def test_shared_duplicates_use_one_index_write(self):
        engine = self.engine
        library = self.shared()
        digest = file_hash(self.sample('A', 1))
        self.sample('B', 1)
        self.sample('C', 2)
        engine.scan()
        with patch('backupstudio.shared.atomic_json', wraps=atomic_json) as save:
            result = engine.scan()
        self.assertEqual(sum(call.args[0] == library.index for call in save.call_args_list), 1)
        data = SharedLibrary(engine.root).reload()
        self.assertEqual(len(data['audio']), 2)
        self.assertEqual(len(data['visits'][library.visit]['observations'][digest]), 2)
        self.assertEqual(result['sources'][0]['backup_path'], result['sources'][1]['backup_path'])

    def test_failed_shared_index_retries_without_leftover_files(self):
        engine = self.engine
        library = self.shared()
        self.sample('A', 1)
        self.sample('B', 2)
        engine.scan()
        with patch('backupstudio.shared.atomic_json', side_effect=OSError('test disk write failure')):
            result = engine.scan()
        self.assertFalse(any(row['backup_path'] for row in result['sources']))
        self.assertFalse(library.reload()['audio'])
        self.assertFalse(list(library.audio.iterdir()))
        self.assertFalse(any(engine.audio_cache.pins.values()))
        with patch('backupstudio.catalog.time.monotonic', return_value=time.monotonic() + 3):
            engine.scan()
        self.assertEqual(len(library.reload()['audio']), 2)

    def test_failed_sources_do_not_starve_later_batches(self):
        engine = self.engine
        for i in range(12):
            self.sample(f'A{i:02}', i)
        good = self.sample('Z', 99)
        engine.scan()
        capture = engine.capture

        def capture_good(candidate, cancelled):
            if candidate.path != good:
                raise PermissionError('test unreadable cache entry')
            return capture(candidate, cancelled)

        with patch.object(engine, 'capture', side_effect=capture_good):
            self.assertTrue(engine.scan()['more'])
            engine.scan()
        self.assertEqual([record.original_name for record in engine.store.records], ['Z'])

    def test_shared_cancel_during_commit_rolls_back_whole_batch(self):
        engine = self.engine
        library = self.shared()
        self.sample('A', 1)
        self.sample('B', 2)
        engine.scan()
        ensure_audio = library.ensure_audio
        stopped = False

        def stop_after_first(*args):
            nonlocal stopped
            result = ensure_audio(*args)
            stopped = True
            return result

        with patch.object(library, 'ensure_audio', side_effect=stop_after_first):
            with self.assertRaises(InterruptedError):
                engine.scan(cancelled=lambda: stopped)
        self.assertFalse(library.reload()['audio'])
        self.assertFalse(list(library.audio.iterdir()))
        self.assertFalse(any(engine.audio_cache.pins.values()))

    def test_switch_during_capture_rechecks_experience(self):
        engine = self.engine
        library = self.shared()
        self.sample('A', 1)
        engine.scan()
        capture = engine.capture

        def switch_after_capture(*args):
            result = capture(*args)
            self.join(22, 222)
            return result

        with patch.object(engine, 'capture', side_effect=switch_after_capture):
            result = engine.scan()
        self.assertTrue(result['session_pending'])
        self.assertFalse(library.reload()['audio'])
        self.assertFalse(any(engine.audio_cache.pins.values()))
        digest = file_hash(self.sample('B', 2))
        engine.experience.bind_after = 0
        engine.scan()
        engine.scan()
        self.assertEqual(library.key, 'U222')
        self.assertEqual(set(library.reload()['audio']), {digest})
