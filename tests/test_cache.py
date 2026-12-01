from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from backupstudio.cache import AudioCache
from backupstudio.catalog import BackupEngine, metadata
from backupstudio.demo import create_demo
from backupstudio.storage import SessionStore, file_hash
from backupstudio.audio import waveform


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.settings = create_demo(self.root / "data")
        self.source = Path(self.settings.source) / "glass_theme"
        self.cache = AudioCache(self.root / "cache", 1)

    def tearDown(self):
        self.temp.cleanup()

    def test_snapshot_is_independent_and_pinned_cache_survives_cleanup(self):
        original = self.source.read_bytes()
        lease = self.cache.acquire(self.source)
        self.source.write_bytes(b"changed")
        self.cache.prune(clear=True)
        self.assertEqual(lease.path.read_bytes(), original)
        lease.release()
        lease.release()
        self.cache.prune(clear=True)
        self.assertFalse(lease.path.exists())
        self.assertEqual(self.source.read_bytes(), b"changed")

    def test_snapshot_then_backup_preserves_original_name_mtime_and_hash(self):
        store = SessionStore.create(Path(self.settings.backup_root))
        mtime = self.source.stat().st_mtime_ns
        digest = file_hash(self.source)
        with self.cache.acquire(self.source) as lease:
            self.source.unlink()
            record, added = self.cache.commit_backup(store, lease, metadata(lease.path), self.settings.backup_root)
        self.assertTrue(added)
        self.assertEqual(record.original_name, "glass_theme")
        self.assertEqual(record.source_mtime_ns, mtime)
        self.assertEqual(file_hash(store.folder / record.filename), digest)
        self.assertFalse(list(self.cache.outbox.glob("*.json")))

    def test_failed_commit_is_recovered_after_restart_without_source(self):
        store = SessionStore.create(Path(self.settings.backup_root))
        with self.cache.acquire(self.source) as lease:
            with patch.object(store, "copy_source", side_effect=OSError("simulated archive full")):
                with self.assertRaises(OSError):
                    self.cache.commit_backup(store, lease, metadata(lease.path), self.settings.backup_root)
            snapshot = lease.path
        self.source.unlink()
        self.cache.prune(clear=True)
        self.assertTrue(snapshot.exists())
        restarted = AudioCache(self.cache.folder)
        result = restarted.recover_backups(self.settings.backup_root)
        self.assertTrue(result)
        self.assertEqual(len(SessionStore(store.folder).load().records), 1)
        self.assertFalse(list(restarted.outbox.glob("*.json")))

    def test_commit_index_failure_recovery_does_not_duplicate(self):
        store = SessionStore.create(Path(self.settings.backup_root))
        with self.cache.acquire(self.source) as lease:
            with patch.object(store, "save", side_effect=OSError("index write interrupted")):
                with self.assertRaises(OSError):
                    self.cache.commit_backup(store, lease, metadata(lease.path), self.settings.backup_root)
        self.cache.recover_backups(self.settings.backup_root)
        loaded = SessionStore(store.folder).load()
        self.assertEqual(len(loaded.records), 1)
        self.assertEqual(len(list(store.folder.glob("*.wav"))), 1)

    def test_history_changed_content_rejects_stale_index_and_cache(self):
        digest = file_hash(self.source)
        with self.cache.acquire(self.source, expected_hash=digest):
            pass
        self.source.write_bytes(b"replacement")
        with self.assertRaisesRegex(OSError, "校验不一致"):
            self.cache.acquire(self.source, expected_hash=digest)

    def test_concurrent_readers_reuse_one_blob_without_partial_files(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            leases = list(pool.map(lambda _: self.cache.acquire(self.source), range(4)))
        self.assertEqual(len({item.path for item in leases}), 1)
        self.assertEqual(len(list(self.cache.blobs.glob("*.audio"))), 1)
        self.assertFalse(list(self.cache.blobs.glob("*.part")))
        for lease in leases:
            lease.release()

    def test_cancelled_snapshot_has_no_published_audio(self):
        with self.assertRaises(InterruptedError):
            self.cache.acquire(self.source, lambda: True)
        self.assertFalse(list(self.cache.blobs.glob("*.audio")))

    def test_waveform_reused_after_blob_eviction_and_recapture(self):
        cache = self.root / "wave-cache"
        with self.cache.acquire(self.source) as lease:
            waveform(lease.path, cache, content_hash=lease.digest)
        self.assertEqual(len(list(cache.glob("*.npz"))), 1)
        self.cache.prune(clear=True)
        with self.cache.acquire(self.source) as lease:
            with patch("miniaudio.stream_file", side_effect=AssertionError("must reuse envelope")):
                peaks, duration, _ = waveform(lease.path, cache, content_hash=lease.digest)
        self.assertTrue(len(peaks))
        self.assertGreater(duration, 0)

    def test_engine_cache_failure_falls_back_to_formal_backup(self):
        engine = BackupEngine(self.settings.source, self.settings.backup_root, stable_seconds=0)
        engine.audio_cache = self.cache
        engine.scan()
        with patch.object(self.cache, "acquire", side_effect=OSError("cache disk full")):
            result = engine.scan()
        self.assertEqual(len(result["store"].records), 3)
        self.assertTrue(any("直接保存" in line for line in result["logs"]))

    def test_cached_data_corruption_never_reaches_archive(self):
        store = SessionStore.create(Path(self.settings.backup_root))
        with self.cache.acquire(self.source) as lease:
            lease.path.write_bytes(b"corrupt cache")
            with self.assertRaisesRegex(OSError, "校验不一致"):
                self.cache.commit_backup(store, lease, {"extension": ".wav"}, self.settings.backup_root)
        self.assertFalse(store.records)
        self.assertFalse(list(store.folder.glob("*.wav")))

    def test_invalid_outbox_retains_cache_without_repeated_log_spam(self):
        with self.cache.acquire(self.source) as lease:
            cached = lease.path
        (self.cache.outbox / "invalid.json").write_text("[]", encoding="utf-8")
        self.assertEqual(len(self.cache.recover_backups(self.settings.backup_root)), 1)
        self.assertEqual(self.cache.recover_backups(self.settings.backup_root), [])
        self.cache.prune(clear=True)
        self.assertTrue(cached.exists())
