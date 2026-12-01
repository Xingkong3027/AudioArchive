from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
import json
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from backupstudio.cache import AudioCache
from backupstudio.catalog import metadata, verify_session, rebuild_index
from backupstudio.deletion import delete_audio
from backupstudio.exporting import export_bundle
from backupstudio.manual_naming import manual_filename, manual_plan
from backupstudio.naming import naming_plan
from backupstudio.renaming import rename_batch
from backupstudio.storage import SessionStore, file_hash

# Initialize the GUI application before playback tests create a QCoreApplication.
# QPixmap-based model tests require QGuiApplication, even without visible windows.
QT_APP = QApplication.instance() or QApplication([])


class Version210Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.source = self.root / 'input.ogg'
        shutil.copyfile(Path(__file__).resolve().parents[1] / 'assets/test-tone.ogg', self.source)
        self.store = SessionStore.create(self.root / 'archives')
        self.record, _ = self.store.copy_source(self.source, dict(metadata(self.source), _policy={'mode': 'number_title'}))
        self.cache = AudioCache(self.root / 'cache')

    def tearDown(self):
        self.tmp.cleanup()

    def rename(self, text='我的声音 🙂'):
        result = rename_batch(self.store, [self.record.id], manual_plan(self.store, self.record, text))
        self.assertFalse(result['warnings']); self.record = self.store.records[0]
        return result

    def test_manual_rename_preserves_audio_id_first_time_and_index(self):
        before = replace(self.record); content = (self.store.folder / before.filename).read_bytes()
        self.rename()
        loaded = SessionStore(self.store.folder).load().records[0]
        self.assertTrue(loaded.manual_name); self.assertTrue(loaded.manual_named_at)
        self.assertEqual(loaded.filename, '我的声音 🙂.ogg')
        self.assertEqual(loaded.id, before.id)
        self.assertEqual((loaded.backed_at, loaded.name_stamp, loaded.source_sha256, loaded.sequence),
                         (before.backed_at, before.name_stamp, before.source_sha256, before.sequence))
        self.assertEqual((self.store.folder / loaded.filename).read_bytes(), content)
        self.assertEqual(verify_session(self.store.folder), (1, []))

    def test_preserve_defaults_and_explicit_replacement_clear_manual_marker(self):
        self.rename()
        plan = naming_plan(self.store, self.store.records, 'number_title', {})
        self.assertEqual(plan[self.record.id].filename, self.record.filename)
        rename_batch(self.store, [self.record.id], plan)
        self.assertTrue(self.store.records[0].manual_name)
        plan = naming_plan(self.store, self.store.records, 'number_title', {}, preserve_manual=False)
        rename_batch(self.store, [self.record.id], plan)
        self.assertFalse(self.store.records[0].manual_name)
        self.assertEqual(self.store.records[0].manual_named_at, '')

    def test_detailed_export_retains_manual_default_and_option_off(self):
        self.rename(); dest = self.root / 'export'; dest.mkdir()
        options = dict(json=True, rename=True, rename_mode='number_title')
        kept = SessionStore(export_bundle(self.store, self.store.records, dest, options)['folder']).load()
        self.assertEqual(kept.records[0].filename, self.record.filename)
        self.assertTrue(kept.records[0].manual_name)
        changed = SessionStore(export_bundle(self.store, self.store.records, dest, dict(options, preserve_manual=False))['folder']).load()
        self.assertFalse(changed.records[0].manual_name)
        self.assertNotEqual(changed.records[0].filename, self.record.filename)

    def test_manual_name_reserved_for_other_export_names(self):
        second = replace(self.record, id='second', sequence=2, filename='else.ogg', manual_name=True)
        normal = replace(self.record, sequence=1, options={'mode': 'number_title'})
        wanted = naming_plan(self.store, [normal], 'number_title', {})[normal.id].filename
        second.filename = wanted
        self.store.records = [normal, second]
        plan = naming_plan(self.store, [normal, second], 'number_title', {})
        self.assertEqual(plan['second'].filename, wanted)
        self.assertNotEqual(plan[normal.id].filename, wanted)

    def test_invalid_names_and_collision_are_rejected(self):
        for name in ('', 'CON', 'nul.ext', 'LPT1', 'COM²', '../a', 'a\\b', 'bad:name', 'trailing.', ' space', 'a'*256):
            with self.subTest(name=name), self.assertRaises(ValueError): manual_filename(name, '.ogg')
        (self.store.folder / 'taken.ogg').write_bytes(b'foreign')
        with self.assertRaises(ValueError): manual_plan(self.store, self.record, 'taken')
        self.assertEqual((self.store.folder / 'taken.ogg').read_bytes(), b'foreign')

    def test_same_filename_can_be_marked_manual_without_rewriting_bytes(self):
        old = self.record.filename; self.rename(Path(old).stem)
        self.assertEqual(self.record.filename, old); self.assertTrue(self.record.manual_name)

    def test_rebuild_keeps_manual_marker_and_date(self):
        self.rename(); old = replace(self.record)
        rebuild_index(self.store.folder)
        current = SessionStore(self.store.folder).load().records[0]
        self.assertEqual((current.manual_name, current.manual_named_at, current.name_stamp), (True, old.manual_named_at, old.name_stamp))

    def test_legacy_timestamp_is_preserved_before_manual_filename_changes(self):
        old = self.store.folder / self.record.filename
        self.record.filename = '2026-10-07_12-51-32_3111760.ogg'; old.rename(self.store.folder / self.record.filename)
        self.record.name_stamp = ''; self.record.backed_at = ''; self.store.save()
        self.rename('custom')
        self.assertEqual(self.record.name_stamp, '2026-10-07_12-51-32_3111760')

    def test_delete_renumber_preserves_manual_name_and_internal_sequence(self):
        first = self.record
        second, _ = self.store.copy_source(self.source, dict(metadata(self.source), _policy={'mode': 'number_title'}), source_name='second')
        rename_batch(self.store, [second.id], manual_plan(self.store, second, 'manual'))
        delete_audio(self.store, [first.id], renumber=True)
        self.assertEqual(self.store.records[0].sequence, 1)
        self.assertEqual(self.store.records[0].filename, 'manual.ogg')
        self.assertTrue(self.store.records[0].manual_name)

    def test_unknown_legacy_date_is_not_replaced_with_current_session_time(self):
        old = self.store.folder / self.record.filename
        self.record.filename = 'legacy.ogg'; old.rename(self.store.folder / self.record.filename)
        self.record.name_stamp = ''; self.record.backed_at = ''; self.store.save()
        self.rename('renamed legacy')
        self.assertEqual(self.record.name_stamp, ''); self.assertEqual(self.record.backed_at, '')

    def test_cancelled_capture_wait_exits_before_owner_releases_lock(self):
        owner, release, cancelled = Event(), Event(), Event()
        def hold():
            with self.cache.capture_lock(self.source):
                owner.set(); release.wait(3)
        pool = ThreadPoolExecutor(2)
        try:
            lock_owner = pool.submit(hold); self.assertTrue(owner.wait(1))
            waiter = pool.submit(self.cache.acquire, self.source, cancelled.is_set)
            time.sleep(.08); cancelled.set()
            with self.assertRaises(InterruptedError): waiter.result(timeout=.7)
        finally:
            release.set(); pool.shutdown(wait=True)

    def test_slow_blob_validation_does_not_block_unrelated_pins_or_releases(self):
        slow = self.cache.acquire(self.source); slow.release()
        other = self.root / 'other'; other.write_bytes(b'other blob')
        fast = self.cache.acquire(other)
        # Avoid stripe collision in this intentional slow-read fixture.
        while self.cache.blob_lock(slow.digest) is self.cache.blob_lock(fast.digest):
            fast.release(); other.write_bytes(other.read_bytes() + b'x'); fast = self.cache.acquire(other)
        self.cache.verified.pop(slow.digest)
        entered, release = Event(), Event()
        real_hash = file_hash
        def slow_hash(path, stop=lambda: False):
            if Path(path) == slow.path:
                entered.set(); release.wait(3)
            return real_hash(path, stop)
        pool = ThreadPoolExecutor(3)
        try:
            with patch('backupstudio.cache.file_hash', slow_hash):
                pending = pool.submit(self.cache.pin, slow.path); self.assertTrue(entered.wait(1))
                pool.submit(fast.release).result(timeout=.7)
                ready = pool.submit(self.cache.pin, fast.path).result(timeout=.7); ready.release()
                release.set(); pending.result(timeout=1).release()
        finally:
            release.set(); pool.shutdown(wait=True)

    def test_prune_skips_validation_in_progress_and_keeps_pending_backups(self):
        lease = self.cache.acquire(self.source); lease.release()
        entered, release = Event(), Event(); self.cache.verified.clear()
        real_hash = file_hash
        def slow_hash(path, stop=lambda: False):
            entered.set(); release.wait(3); return real_hash(path, stop)
        pool = ThreadPoolExecutor(2)
        try:
            with patch('backupstudio.cache.file_hash', slow_hash):
                pending = pool.submit(self.cache.pin, lease.path); self.assertTrue(entered.wait(1))
                pool.submit(self.cache.prune, True).result(timeout=.7)
                self.assertTrue(lease.path.exists())
                release.set(); pending.result(timeout=1).release()
        finally:
            release.set(); pool.shutdown(wait=True)

    def test_cancelled_blob_validation_wait_exits_promptly(self):
        lease = self.cache.acquire(self.source)
        entered, release, stop = Event(), Event(), Event()
        def hold():
            with self.cache.blob_lock(lease.digest): entered.set(); release.wait(3)
        pool = ThreadPoolExecutor(2)
        try:
            pool.submit(hold); self.assertTrue(entered.wait(1))
            pending = pool.submit(self.cache.pin, lease.path, stop.is_set)
            time.sleep(.08); stop.set()
            with self.assertRaises(InterruptedError): pending.result(timeout=.7)
        finally:
            release.set(); pool.shutdown(wait=True); lease.release()

    def test_new_failed_outbox_is_protected_during_an_already_running_prune(self):
        lease = self.cache.acquire(self.source)
        scanned, proceed = Event(), Event()
        real_stat = Path.stat
        def pause_stat(path, *args, **kwargs):
            from threading import current_thread
            if path == lease.path and current_thread().name.startswith('prune') and not scanned.is_set():
                scanned.set(); proceed.wait(3)
            return real_stat(path, *args, **kwargs)
        pool = ThreadPoolExecutor(1, thread_name_prefix='prune')
        try:
            with patch.object(Path, 'stat', pause_stat):
                pending = pool.submit(self.cache.prune, True); self.assertTrue(scanned.wait(1))
                with patch.object(self.store, 'copy_source', side_effect=OSError('disk unavailable')):
                    with self.assertRaises(OSError):
                        self.cache.commit_backup(self.store, lease, metadata(self.source), self.root / 'archives')
                lease.release(); proceed.set(); pending.result(timeout=1)
            self.assertTrue(lease.path.exists()); self.assertTrue(list(self.cache.outbox.glob('*.json')))
            self.cache.recover_backups(self.root / 'archives')
            self.assertFalse(self.cache.pending_refs)
        finally:
            proceed.set(); pool.shutdown(wait=True); lease.release()

    def test_wave_date_sort_and_streamed_row_notifications(self):
        from PySide6.QtCore import Qt
        from backupstudio.widgets import FileModel, FileFilter, record_date
        model = FileModel()
        rows = [dict(path='a', name='zzz', backed_at='2026-10-07T12:51:32.311176+08:00'),
                dict(path='b', name='aaa', name_stamp='2026-10-08_12-51-32_3111760')]
        model.append_rows(rows)
        column = next(i for i, (key, _) in enumerate(model.columns) if key == 'backed_at')
        self.assertEqual(model.index(0, column).data(), '2026-10-07\n12-51-32')
        self.assertEqual(model.index(0, column).data(Qt.ItemDataRole.ToolTipRole), '2026-10-07_12-51-32_311176')
        proxy = FileFilter(None); proxy.setSourceModel(model); proxy.sort(column)
        self.assertEqual(proxy.index(0, 0).data(), 'zzz')
        self.assertEqual(record_date(rows[1]), '2026-10-08_12-51-32_311176')
        changes = []; model.dataChanged.connect(lambda first, last, roles: changes.append((first.row(), roles)))
        model.set_waveform(model.cover_key(rows[1]), (.1, .5))
        self.assertEqual(changes[0][0], 1)

    def test_watchdog_logs_stall_and_never_cancels_durable_writer(self):
        from backupstudio.diagnostics import inspect_tasks
        class FakeTask:
            started_at = heartbeat_at = 0
            def isRunning(self): return True
            def isInterruptionRequested(self): return False
            def requestInterruption(self): self.cancelled = True
        writer, reader = FakeTask(), FakeTask()
        window = SimpleNamespace(io_task=writer, wave_task=reader, io_queue=[], files_mutating=True,
            scan_renaming=False, browse_token=3, notify_error=lambda _: None)
        with self.assertLogs(level='WARNING') as logs: inspect_tasks(window, now=180)
        self.assertFalse(getattr(writer, 'cancelled', False)); self.assertTrue(reader.cancelled)
        self.assertTrue(any('browse_token=3' in line for line in logs.output))
