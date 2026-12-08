from pathlib import Path
import tempfile
import threading
import time
import shutil
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import numpy as np
from backupstudio.audio import waveform
from backupstudio.cache import AudioCache
from backupstudio.catalog import metadata, rebuild_index
from backupstudio.storage import SessionStore, file_hash
from backupstudio.customization import customize_record


class MetadataPreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cache = AudioCache(self.root / 'cache')
        self.source = self.root / 'tone.ogg'
        shutil.copyfile(Path(__file__).resolve().parents[1] / 'assets/test-tone.ogg', self.source)
        self.store = SessionStore.create(self.root / 'archive')
        with self.cache.acquire(self.source) as snapshot:
            self.original_hash = snapshot.digest
            self.original_blob = snapshot.path
            self.record, _ = self.store.copy_source(snapshot.path, dict(metadata(snapshot.path),
                _policy=dict(mode='date_title', fields={'title': 'replace'})))
        self.wave_cache = self.root / 'waves'

    def tearDown(self):
        self.tmp.cleanup()

    def tag(self):
        _, filename, record = customize_record(self.store, self.record, dict(name='New title'))
        self.record = record
        self.path = Path(filename)
        self.cache.remember(self.path, record.sha256)
        return record

    def test_tagged_preview_reuses_verified_source_without_copy_or_hash(self):
        record = self.tag()
        with patch('backupstudio.cache.file_hash', side_effect=AssertionError('unnecessary hash')):
            with self.cache.acquire_audio(self.path, expected_hash=record.sha256, audio_hash=record.source_sha256) as lease:
                self.assertEqual(lease.path, self.original_blob)
        self.assertFalse((self.cache.blobs / (record.sha256 + '.audio')).exists())

    def test_restart_reuses_matching_cache_without_staging_another_copy(self):
        path = self.store.folder / self.record.filename
        reopened = AudioCache(self.cache.folder)
        with patch.object(reopened, 'acquire', side_effect=AssertionError('duplicate staging write')):
            with reopened.acquire_audio(path, expected_hash=self.original_hash) as lease:
                self.assertEqual(lease.path, self.original_blob)
            path.write_bytes(b'external change')
            with self.assertRaises(OSError):
                reopened.acquire_audio(path, expected_hash=self.original_hash)
        self.assertFalse(reopened.pins)

    def test_warm_source_envelope_survives_metadata_and_original_blob_eviction(self):
        original = waveform(self.original_blob, self.wave_cache, include_cover=False,
                            content_hash=self.original_hash, audio_hash=self.original_hash)
        record = self.tag()
        self.original_blob.unlink()
        with self.cache.acquire_audio(self.path, expected_hash=record.sha256, audio_hash=record.source_sha256) as snapshot:
            with patch('miniaudio.stream_file', side_effect=AssertionError('decoded unchanged audio')):
                result = waveform(snapshot.path, self.wave_cache, include_cover=False,
                                  content_hash=snapshot.digest, audio_hash=record.source_sha256)
        np.testing.assert_array_equal(original[0], result[0])
        self.assertEqual(original[1], result[1])

    def test_legacy_wave_cache_is_adopted_without_decode(self):
        original = waveform(self.original_blob, self.wave_cache, include_cover=False, content_hash=self.original_hash)
        record = self.tag()
        with self.cache.acquire_audio(self.path, expected_hash=record.sha256, audio_hash=record.source_sha256) as snapshot:
            with patch('miniaudio.stream_file', side_effect=AssertionError('legacy envelope not reused')):
                updated = waveform(snapshot.path, self.wave_cache, include_cover=False,
                                   content_hash=snapshot.digest, audio_hash=record.source_sha256)
        np.testing.assert_array_equal(original[0], updated[0])

    def test_restart_validates_backup_before_using_original(self):
        record = self.tag()
        reopened = AudioCache(self.cache.folder)
        with reopened.acquire_audio(self.path, expected_hash=record.sha256, audio_hash=record.source_sha256) as snapshot:
            self.assertEqual(snapshot.path, self.original_blob)
        self.path.write_bytes(b'changed audio')
        with self.assertRaises(OSError):
            reopened.acquire_audio(self.path, expected_hash=record.sha256, audio_hash=record.source_sha256)
        self.assertFalse(any(reopened.pins.values()))

    def test_corrupt_original_blob_falls_back_to_valid_backup(self):
        record = self.tag()
        self.original_blob.write_bytes(b'broken original snapshot')
        with self.cache.acquire_audio(self.path, expected_hash=record.sha256, audio_hash=record.source_sha256) as snapshot:
            self.assertEqual(snapshot.digest, record.sha256)
            self.assertEqual(file_hash(snapshot.path), record.sha256)

    def test_external_rebuild_discards_unproven_source_identity(self):
        self.tag()
        from mutagen import File
        audio = File(str(self.path))
        audio['comment'] = ['An external editor changed the file']; audio.save()
        rebuilt = rebuild_index(self.store.folder)
        self.assertEqual(rebuilt.records[0].source_sha256, '')
        self.assertEqual(rebuilt.records[0].sha256, file_hash(self.path))

    def test_list_and_player_share_a_single_envelope_decode(self):
        import miniaudio
        actual = miniaudio.stream_file
        barrier = threading.Barrier(2)
        def load():
            barrier.wait()
            return waveform(self.original_blob, self.wave_cache, include_cover=False,
                            content_hash=self.original_hash, audio_hash=self.original_hash)
        with patch('miniaudio.stream_file', wraps=actual) as decode:
            with ThreadPoolExecutor(2) as executor:
                futures = [executor.submit(load) for _ in range(2)]
                results = [future.result(timeout=10) for future in futures]
        self.assertEqual(decode.call_count, 1)
        np.testing.assert_array_equal(results[0][0], results[1][0])

    def test_other_capture_does_not_block_cached_playback(self):
        import os
        blocked, release = threading.Event(), threading.Event()
        other = self.root / 'other.ogg'
        shutil.copyfile(self.source, other)
        # Ensure it is a different stripe; this is specifically a global-lock test.
        while self.cache.capture_lock(other) is self.cache.capture_lock(self.source):
            other = other.with_name('x' + other.name)
            shutil.copyfile(self.source, other)
        real_sync = os.fsync
        def slow_sync(fd):
            blocked.set()
            release.wait(5)
            return real_sync(fd)
        with ThreadPoolExecutor(2) as executor:
            with patch('backupstudio.cache.os.fsync', side_effect=slow_sync):
                capture = executor.submit(self.cache.acquire, other)
                self.assertTrue(blocked.wait(2))
                playback = executor.submit(self.cache.acquire, self.source)
                try:
                    snapshot = playback.result(timeout=1)
                    snapshot.release()
                finally:
                    release.set()
                capture.result(timeout=5).release()

    def test_waveform_without_cover_does_not_parse_artwork(self):
        with patch('backupstudio.catalog.cover_bytes', side_effect=AssertionError('artwork blocks envelope')):
            waveform(self.original_blob, self.wave_cache, include_cover=False,
                     content_hash=self.original_hash, audio_hash=self.original_hash)
            waveform(self.original_blob, self.wave_cache, include_cover=False,
                     content_hash=self.original_hash, audio_hash=self.original_hash)
