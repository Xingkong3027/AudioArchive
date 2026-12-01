import datetime as dt
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import json
import shutil
import time
from backupstudio.storage import SessionStore, file_hash, audio_filename, atomic_json, copy_export
from backupstudio.catalog import BackupEngine, metadata, browse_session, rebuild_index, list_sessions, verify_session
from backupstudio.demo import create_demo
from backupstudio.config import Settings


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.settings = create_demo(self.root)
        self.source = Path(self.settings.source)
        self.engine = BackupEngine(self.source, Path(self.settings.backup_root), stable_seconds=0)
        self.scan_time = time.monotonic() + 10

    def tearDown(self):
        self.tmp.cleanup()

    def backed(self):
        self.engine.scan()
        return self.engine.scan()["store"]

    def advance_scan(self, enabled=True):
        self.scan_time += 2
        with patch("backupstudio.catalog.time.monotonic", return_value=self.scan_time):
            return self.engine.scan(enabled)

    def test_paused_partial_loss_and_more_new_files_switch_before_copy(self):
        old = self.backed()
        self.advance_scan(False)
        (self.source / old.records[0].original_name).unlink()
        for name in ("new-one", "new-two"):
            shutil.copyfile(old.folder / old.records[0].filename, self.source / name)
        self.advance_scan(False)
        self.advance_scan(False)
        self.assertEqual(len(list_sessions(self.engine.root)), 1, "Pause must not create folders")
        self.assertIsNone(self.engine.pending_removal)
        self.assertFalse(self.engine.session_change_pending)
        self.assertIs(self.advance_scan()["store"], old)
        self.assertEqual(len(old.records), 3)
        new = self.advance_scan()["store"]
        self.assertNotEqual(new.folder, old.folder)
        self.assertEqual({r.original_name for r in new.records}, {p.name for p in self.source.iterdir()})
        self.assertEqual(len(SessionStore(old.folder).load().records), 3)

    def test_resume_confirmation_never_copies_new_files_to_old_session(self):
        old = self.backed()
        shutil.copyfile(old.folder / old.records[0].filename, self.source / "new-audio")
        self.advance_scan(False)  # New audio becomes stable while backup is paused.
        (self.source / old.records[0].original_name).unlink()
        self.advance_scan(False)  # First observation of the loss.
        self.assertEqual(len(old.records), 3)
        self.assertIs(self.advance_scan()["store"], old)
        self.assertNotEqual(self.advance_scan()["store"].folder, old.folder)
        self.assertEqual(len(SessionStore(old.folder).load().records), 3)

    def test_first_loss_observation_blocks_ready_files_until_confirmed(self):
        old = self.backed()
        shutil.copyfile(old.folder / old.records[0].filename, self.source / "new-audio")
        self.advance_scan(False)
        (self.source / old.records[0].original_name).unlink()
        self.advance_scan()
        self.assertEqual(len(old.records), 3, "A ready file leaked into the old session during confirmation")
        new = self.advance_scan()["store"]
        self.assertNotEqual(new.folder, old.folder)
        self.assertTrue(any(r.original_name == "new-audio" for r in new.records))

    def test_paused_transient_loss_does_not_split_session(self):
        old = self.backed()
        path = self.source / old.records[0].original_name
        hidden = self.root / "hidden"
        path.rename(hidden)
        self.advance_scan(False)
        hidden.rename(path)
        self.advance_scan(False)
        self.assertEqual(self.advance_scan()["store"].folder, old.folder)
        self.assertEqual(len(list_sessions(self.engine.root)), 1)

    def test_paused_missing_directory_is_remembered_after_recreation(self):
        old = self.backed()
        for path in self.source.iterdir():
            path.unlink()
        self.source.rmdir()
        self.assertFalse(self.advance_scan(False)["waiting"], "Quiet pause retains the last snapshot without directory reads")
        self.advance_scan(False)
        self.source.mkdir()
        shutil.copyfile(old.folder / old.records[0].filename, self.source / "after-recreation")
        self.advance_scan(False)
        self.assertIs(self.advance_scan()["store"], old)
        new = self.advance_scan()["store"]
        self.assertNotEqual(new.folder, old.folder)
        self.assertEqual(len(old.records), 3)

    def test_disabled_auto_session_keeps_existing_session_after_pause(self):
        old = self.backed()
        self.engine.auto_session = False
        (self.source / old.records[0].original_name).unlink()
        shutil.copyfile(old.folder / old.records[0].filename, self.source / "new-audio")
        self.advance_scan(False)
        self.advance_scan(False)
        self.assertIs(self.advance_scan()["store"], old)
        self.advance_scan()  # Resume observes first; the next scan confirms stability.
        self.assertEqual(len(old.records), 4)

    def test_different_missing_file_restarts_confirmation(self):
        old = self.backed()
        first, second = [self.source / r.original_name for r in old.records[:2]]
        hidden = self.root / "hidden"
        first.rename(hidden)
        self.advance_scan()
        hidden.rename(first)
        second.unlink()
        self.advance_scan()
        self.assertIs(self.engine.store, old)
        self.assertNotEqual(self.advance_scan()["store"].folder, old.folder)

    def test_wait_stable_then_backup_unchanged_bytes(self):
        self.assertIsNone(self.engine.scan()["store"])
        store = self.engine.scan()["store"]
        self.assertEqual(len(store.records), 3)
        for record in store.records:
            self.assertEqual(file_hash(self.source / record.original_name), file_hash(store.folder / record.filename))
            self.assertTrue(record.filename.endswith(".wav"))
        self.assertEqual(len(self.engine.scan()["store"].records), 3)

    def test_changed_same_name_creates_new_version(self):
        store = self.backed()
        path = self.source / store.records[0].original_name
        data = bytearray(path.read_bytes())
        data[-2:] = b"\x00\x00"
        path.write_bytes(data)
        self.engine.scan()
        self.engine.scan()
        self.assertEqual(len(store.records), 4)

    def test_same_content_changed_timestamp_deduplicates(self):
        store = self.backed()
        path = self.source / store.records[0].original_name
        path.touch()
        self.engine.scan()
        self.engine.scan()
        self.assertEqual(len(store.records), 3)

    def test_short_session_names_and_collisions(self):
        moment = dt.datetime(2025, 4, 1, 21, 10, 51)
        one = SessionStore.create(self.root / "sessions", moment)
        two = SessionStore.create(self.root / "sessions", moment)
        self.assertEqual(one.folder.relative_to(self.root / "sessions").as_posix(), "2025-04-01/21-10-51")
        self.assertEqual(two.folder.name, "21-10-51_02")

    def test_file_disappearance_starts_session_only_after_confirmation(self):
        original = self.backed()
        removed = self.source / original.records[0].original_name
        removed.unlink()
        now = time.monotonic() + 1
        with patch("backupstudio.catalog.time.monotonic", return_value=now):
            first = self.engine.scan()
        self.assertIs(first["store"], original)
        with patch("backupstudio.catalog.time.monotonic", return_value=now + 2):
            second = self.engine.scan()
        self.assertNotEqual(second["store"].folder, original.folder)
        self.assertEqual(len(second["store"].records), 2)
        self.assertEqual(len(SessionStore(original.folder).load().records), 3)

    def test_transient_disappearance_keeps_session(self):
        original = self.backed()
        path = self.source / original.records[0].original_name
        hidden = self.root / "temporarily-hidden"
        path.rename(hidden)
        self.engine.scan()
        hidden.rename(path)
        self.engine.scan()
        self.assertIs(self.engine.store, original)
        self.assertIsNone(self.engine.pending_removal)

    def test_empty_cache_waits_for_next_audio_before_new_folder(self):
        original = self.backed()
        for path in self.source.iterdir():
            path.unlink()
        with patch("backupstudio.catalog.time.monotonic", return_value=100):
            self.engine.scan()
        with patch("backupstudio.catalog.time.monotonic", return_value=102):
            result = self.engine.scan()
        self.assertIsNone(result["store"])
        self.assertEqual(len(list_sessions(self.engine.root)), 1)
        shutil.copyfile(original.folder / original.records[0].filename, self.source / "returned")
        self.engine.scan()
        new = self.engine.scan()["store"]
        self.assertNotEqual(new.folder, original.folder)
        self.assertEqual(len(new.records), 1)

    def test_audio_naming_preserves_timestamp_precision_and_title(self):
        name = audio_filename("曲名:测试?", ".ogg", 1743541851123456700)
        self.assertRegex(name, r"^\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}_1234567 - 曲名_测试_\.ogg$")
        self.assertTrue(audio_filename("音" * 500, ".flac").endswith(".flac"))

    def test_index_failure_recovers_without_recopy(self):
        store = SessionStore.create(self.root / "recover")
        source = next(self.source.iterdir())
        real_atomic = atomic_json
        def fail(path, value):
            if path.name == "index.json":
                raise OSError("simulated interrupted index write")
            return real_atomic(path, value)
        with patch("backupstudio.storage.atomic_json", side_effect=fail):
            with self.assertRaises(OSError):
                store.copy_source(source, metadata(source))
        restored = SessionStore(store.folder).load()
        self.assertEqual(restored.recover(), 1)
        self.assertEqual(len(restored.records), 1)
        self.assertFalse(list(store.folder.glob(".pending-*.json")))
        self.assertEqual(file_hash(source), restored.records[0].sha256)

    def test_corrupt_index_can_use_previous_and_rebuild(self):
        store = self.backed()
        store.save()
        store.path.write_text("{broken", encoding="utf-8")
        loaded = SessionStore(store.folder).load()
        self.assertTrue(loaded.warning)
        rebuilt = rebuild_index(store.folder)
        self.assertEqual(len(rebuilt.records), 3)
        self.assertEqual(verify_session(store.folder), (3, []))

    def test_legacy_labels_migrate_without_audio_write(self):
        from mutagen.wave import WAVE
        from mutagen.id3 import TXXX
        folder = self.root / "legacy" / "2025-04-01" / "2025-04-01_21-10-51"
        folder.mkdir(parents=True)
        target = folder / "legacy.wav"
        shutil.copyfile(next(self.source.iterdir()), target)
        audio = WAVE(target)
        audio.add_tags()
        audio.tags.add(TXXX(encoding=3, desc="ORIGINAL_FILENAME", text="original-cache-name"))
        audio.save()
        before = file_hash(target)
        self.assertFalse((folder / "index.json").exists())
        read_only = browse_session(folder)
        self.assertEqual(read_only.records[0].original_name, "original-cache-name")
        self.assertFalse((folder / "index.json").exists())
        rebuilt = rebuild_index(folder)
        self.assertEqual(rebuilt.records[0].original_name, "original-cache-name")
        self.assertEqual(file_hash(target), before)
        self.assertEqual(len(list_sessions(self.root / "legacy")), 1)

    def test_history_browsing_does_not_redirect_live_backup(self):
        live = self.backed()
        historical = SessionStore.create(self.root / "history", dt.datetime(2025, 1, 1))
        browse_session(historical.folder)
        shutil.copyfile(next(self.source.iterdir()), self.source / "new-cache-name")
        self.engine.scan()
        self.engine.scan()
        self.assertEqual(len(live.records), 4)
        self.assertEqual(len(SessionStore(historical.folder).load().records), 0)

    def test_index_path_traversal_rejected(self):
        folder = self.root / "bad"
        folder.mkdir()
        atomic_json(folder / "index.json", {"version": 1, "files": [{"id": "bad", "filename": "../escape.wav"}]})
        with self.assertRaises(ValueError):
            SessionStore(folder).load()

    def test_export_collision_does_not_overwrite(self):
        source = next(self.source.iterdir())
        dest = self.root / "export"
        first = copy_export([source], dest)[0]
        second = copy_export([source], dest)[0]
        self.assertNotEqual(first, second)
        self.assertEqual(file_hash(first), file_hash(source))

    def test_source_root_overlap_rejected(self):
        with self.assertRaises(ValueError):
            BackupEngine(self.source, self.source / "backup")
        with self.assertRaises(ValueError):
            BackupEngine(self.source, self.source.parent)

    def test_pause_and_missing_source(self):
        self.engine.scan(False)
        self.assertIsNone(self.engine.scan(False)["store"])
        self.assertIsNone(self.engine.scan(True)["store"])
        self.assertEqual(len(self.engine.scan(True)["store"].records), 3)
        missing = BackupEngine(self.root / "missing", self.root / "dest")
        self.assertTrue(missing.scan()["waiting"])

    def test_failed_or_cancelled_copy_not_marked_complete(self):
        store = SessionStore.create(self.root / "cancel")
        path = next(self.source.iterdir())
        with self.assertRaises(InterruptedError):
            store.copy_source(path, metadata(path), cancelled=lambda: True)
        self.assertEqual(store.records, [])
        self.assertFalse(list(store.folder.glob("*.part")))

    def test_integrity_detects_missing_and_changed_files(self):
        store = self.backed()
        (store.folder / store.records[0].filename).unlink()
        path = store.folder / store.records[1].filename
        path.write_bytes(path.read_bytes() + b"changed")
        count, issues = verify_session(store.folder)
        self.assertEqual(count, 1)
        self.assertEqual(len(issues), 2)

    def test_concurrent_player_and_list_waveform_cache(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        import numpy as np
        from backupstudio.audio import waveform
        barrier = Barrier(2)
        real_save = np.savez_compressed
        def save(*args, **kwargs):
            return real_save(*args, **kwargs)
        path = next(self.source.iterdir())
        cache = self.root / "concurrent-cache"
        with patch("numpy.savez_compressed", side_effect=save), ThreadPoolExecutor(max_workers=2) as pool:
            def load():
                barrier.wait(timeout=10)
                return waveform(path, cache, include_cover=False)
            futures = [pool.submit(load) for _ in range(2)]
            results = [future.result(timeout=15) for future in futures]
        np.testing.assert_array_equal(results[0][0], results[1][0])
        np.testing.assert_array_equal(waveform(path, cache)[0], results[0][0])
        self.assertEqual(len(list(cache.glob("*.npz"))), 1)


if __name__ == "__main__":
    unittest.main()
