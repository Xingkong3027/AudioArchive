import json
import shutil
import tempfile
import unittest
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch
from mutagen import File
from mutagen.id3 import COMM
from backupstudio.storage import SessionStore, atomic_json, file_hash
from backupstudio.catalog import metadata, verify_session, BackupEngine
from backupstudio.customization import customize_record
from backupstudio.comments import read_comments
from backupstudio.config import Settings
from backupstudio.deletion import delete_audio, block_reason, read_rules, remove_blacklist, JOURNAL, merge_rules
from backupstudio.memory_audio import MemoryAudioCache
from backupstudio.restore import RestorePoints


class Version29Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name)
        self.source = self.root / 'source'; self.source.mkdir()
        self.assets = Path(__file__).resolve().parents[1] / 'assets'
        self.store = SessionStore.create(self.root / 'backups')

    def tearDown(self):
        self.temp.cleanup()

    def add(self, name='source', ext='ogg', old=False):
        path = self.source / (name + '.' + ext); shutil.copyfile(self.assets / ('test-tone.' + ext), path)
        audio = File(str(path))
        if old:
            if ext == 'mp3':
                if audio.tags is None: audio.add_tags()
                audio.tags.add(COMM(encoding=1, lang='zho', desc='User', text=['Original 中文']))
                audio.tags.add(COMM(encoding=1, lang='eng', desc='Other', text=['Second']))
            else:
                audio['comment'] = ['Original 中文', 'Second']
        if ext != 'mp3': audio['title'] = [name]
        audio.save()
        record, _ = self.store.copy_source(path, dict(metadata(path), _policy=dict(mode='number_title', fields={})))
        return record, path

    def test_append_preserves_original_comments_all_supported_codecs(self):
        for ext in ('mp3', 'ogg', 'opus'):
            with self.subTest(ext=ext):
                record, source = self.add(ext, ext, True)
                original_hash = file_hash(source)
                record.options.update(fields={'comment': 'append'}, comment_parts=['description'], comment_language='en')
                customize_record(self.store, record, dict(description='New\nFull text', details_status='ready'))
                record = next(r for r in self.store.records if r.id == record.id)
                values = read_comments(self.store.folder / record.filename)
                self.assertIn('Original 中文', '\n'.join(values)); self.assertIn('Second', '\n'.join(values))
                self.assertIn('New\nFull text', '\n'.join(values))
                self.assertEqual(file_hash(source), original_hash)

    def test_append_partial_completion_after_restart_no_duplicate(self):
        for ext in ('mp3', 'ogg', 'opus'):
            with self.subTest(ext=ext):
                record, _ = self.add('partial-' + ext, ext, True)
                record.options.update(fields={'comment': 'append'}, comment_parts=['place_id', 'description'], comment_language='en')
                customize_record(self.store, record, dict(place_id='100'))
                self.store.load()
                record = next(r for r in self.store.records if r.id == record.id)
                customize_record(self.store, record, dict(place_id='100', description='Complete', details_status='ready'))
                record = next(r for r in self.store.records if r.id == record.id)
                values = read_comments(self.store.folder / record.filename)
                self.assertEqual('\n'.join(values).count('Place ID: 100'), 1)
                self.assertIn('Original 中文', '\n'.join(values)); self.assertIn('Complete', '\n'.join(values))

    def test_explicit_append_with_reset_state_does_not_repeat_same_block(self):
        record, _ = self.add(old=True)
        record.options.update(fields={'comment': 'append'}, comment_parts=['description'])
        info = dict(description='New block', details_status='ready')
        customize_record(self.store, record, info)
        record = self.store.records[0]; record.customized = []; record.comment_state = {}
        customize_record(self.store, record, info)
        self.assertEqual('\n'.join(read_comments(self.store.folder / self.store.records[0].filename)).count('New block'), 1)

    def test_settings_append_and_performance_persist(self):
        settings = Settings(str(self.source), str(self.root / 'backups'), metadata_fields={'comment': 'append', 'title': 'append'},
            memory_playback=True, memory_limit_mb=9999, waveform_loading='all', cover_loading='all')
        settings.save(self.root)
        loaded = Settings.load(self.root, self.root)
        self.assertEqual(loaded.metadata_fields, {'comment': 'append'})
        self.assertEqual(loaded.memory_limit_mb, 4096)
        self.assertTrue(loaded.memory_playback); self.assertEqual(loaded.cover_loading, 'all')

    def test_delete_and_renumber_chain_preserves_ids_hashes_and_next_number(self):
        records = [self.add(str(n))[0] for n in range(4)]
        changes, removed = delete_audio(self.store, [records[1].id], renumber=True)
        self.assertEqual([r.sequence for r in self.store.records], [1, 2, 3]); self.assertEqual(self.store.next_sequence, 4)
        self.assertEqual([r.id for r in self.store.records], [r.id for r in (records[0], records[2], records[3])])
        self.assertEqual(len(changes), 3); self.assertEqual(len(removed), 1)
        self.assertEqual(verify_session(self.store.folder), (3, []))
        self.assertTrue(self.store.records[1].filename.startswith('000002'))
        r, _ = self.add('after'); self.assertEqual(r.sequence, 4)

    def test_delete_without_renumber_keeps_gaps(self):
        records = [self.add(str(n))[0] for n in range(3)]
        delete_audio(self.store, [records[1].id])
        self.assertEqual([r.sequence for r in self.store.records], [1, 3]); self.assertEqual(self.store.next_sequence, 4)

    def test_time_deletion_blocks_content_in_current_session_only(self):
        record, _ = self.add(); digest = record.source_sha256
        delete_audio(self.store, [record.id])
        self.assertTrue(block_reason(self.store, digest, dict(server_id='other')))
        other = SessionStore.create(self.root / 'backups')
        self.assertFalse(block_reason(other, digest, {}))

    def test_library_regular_delete_expires_after_visit_and_blacklist_does_not(self):
        record, _ = self.add(); digest = record.source_sha256
        self.store.layout = dict(mode='experience', key='U200'); self.store.save()
        identity = dict(log_file='log', server_id='one', place_id='100')
        delete_audio(self.store, [record.id], identity)
        self.assertTrue(block_reason(self.store, digest, identity))
        self.assertFalse(block_reason(self.store, digest, dict(identity, server_id='two')))
        r, _ = self.add('different')
        delete_audio(self.store, [r.id], identity, blacklist=True)
        self.assertTrue(block_reason(self.store, r.source_sha256, dict(server_id='three')))
        remove_blacklist(self.store, [r.source_sha256])
        self.assertFalse(block_reason(self.store, r.source_sha256, identity))

    def test_engine_does_not_rebackup_deleted_random_names(self):
        record, path = self.add()
        engine = BackupEngine(self.source, self.root / 'backups', auto_session=False, stable_seconds=0)
        engine.store = self.store
        delete_audio(self.store, [record.id])
        shutil.copyfile(path, self.source / 'random-cache-name')
        engine.scan(); result = engine.scan()
        self.assertEqual(len(self.store.records), 0)
        self.assertTrue(all('本次不收录' in row['state'] for row in result['sources']))

    def test_deleted_library_audio_not_reintroduced_by_pending_outbox(self):
        from backupstudio.cache import AudioCache
        record, path = self.add()
        cache = AudioCache(self.root / 'cache'); lease = cache.acquire(path)
        cache.outbox.mkdir(parents=True, exist_ok=True)
        atomic_json(cache.outbox / 'test.json', dict(version=1, root=str((self.root / 'backups').resolve()),
            folder=str(self.store.folder.resolve()), session_id=self.store.session_id, digest=lease.digest,
            original_name=path.name, mtime_ns=0, metadata=metadata(path)))
        delete_audio(self.store, [record.id]); lease.release()
        cache.recover_backups(self.root / 'backups', self.store)
        self.assertFalse(self.store.records); self.assertFalse(list(cache.outbox.iterdir()))

    def test_delete_restart_after_index_commit_failure(self):
        records = [self.add(str(n))[0] for n in range(4)]
        original = atomic_json
        def fail(path, data):
            if Path(path) == self.store.path: raise OSError('disk error')
            return original(path, data)
        with patch('backupstudio.deletion.atomic_json', side_effect=fail):
            with self.assertRaises(OSError): delete_audio(self.store, [records[1].id], renumber=True)
        self.assertTrue((self.store.folder / JOURNAL).exists())
        loaded = SessionStore(self.store.folder).load(); loaded.recover()
        self.assertEqual(len(loaded.records), 3); self.assertEqual(verify_session(loaded.folder), (3, []))
        self.assertFalse((loaded.folder / JOURNAL).exists())

    def test_external_modification_and_cancellation_leave_files_untouched(self):
        record, _ = self.add(); path = self.store.folder / record.filename
        path.write_bytes(path.read_bytes() + b'external')
        with self.assertRaises(ValueError): delete_audio(self.store, [record.id])
        self.assertTrue(path.exists()); self.assertEqual(len(self.store.records), 1)
        record.sha256 = file_hash(path)
        with self.assertRaises(InterruptedError): delete_audio(self.store, [record.id], cancelled=lambda: True)
        self.assertTrue(path.exists()); self.assertFalse((self.store.folder / JOURNAL).exists())

    def test_legacy_hashless_audio_can_be_deleted(self):
        record, _ = self.add(); record.sha256 = record.source_sha256 = ''; self.store.save()
        delete_audio(self.store, [record.id]); self.assertFalse(self.store.records)
        self.assertEqual(len(read_rules(self.store)['removed']), 1)

    def test_foreign_file_name_collision_is_preserved_during_renumber(self):
        a, _ = self.add('a'); b, _ = self.add('b')
        foreign = self.store.folder / b.filename.replace('000002', '000001'); foreign.write_bytes(b'user file')
        delete_audio(self.store, [a.id], renumber=True)
        self.assertEqual(foreign.read_bytes(), b'user file'); self.assertIn('(2)', self.store.records[0].filename)

    def test_restore_does_not_erase_persistent_blacklist(self):
        record, _ = self.add(); self.store.layout = dict(mode='experience', key='U200'); self.store.save()
        points = RestorePoints(self.store, 10); before = points.create('before')
        delete_audio(self.store, [record.id], {}, blacklist=True)
        points.restore(before)
        self.assertEqual(len(self.store.records), 1)
        self.assertIn(record.source_sha256, read_rules(self.store)['blacklist'])

    def test_place_to_universe_rule_merge(self):
        record, _ = self.add(); self.store.layout = dict(mode='experience', key='P100'); self.store.save()
        delete_audio(self.store, [record.id], {}, blacklist=True)
        target = SessionStore.create(self.root / 'backups')
        merge_rules(self.store, target)
        self.assertIn(record.source_sha256, read_rules(target)['blacklist'])
        self.assertEqual(read_rules(target)['session_id'], target.session_id)

    def test_memory_pcm_seek_no_file_access_and_retention(self):
        cache = MemoryAudioCache(64); path = self.assets / 'test-tone.ogg'
        pcm = cache.preload(path, 'tone')
        self.assertIsNotNone(pcm); self.assertAlmostEqual(pcm.duration, 1.2, places=2)
        stream = pcm.stream(22050); next(stream); values = stream.send(100)
        self.assertEqual(len(values), 200); stream.close()
        with patch('backupstudio.memory_audio.audio_info', side_effect=AssertionError('disk access')):
            self.assertIs(cache.preload(Path('missing'), 'tone'), pcm)
        cache.retain(set()); self.assertEqual(cache.bytes, 0); self.assertIsNone(cache.get('tone'))

    def test_memory_limit_and_cancel_do_not_leak_reserved_bytes(self):
        cache = MemoryAudioCache(64); cache.limit_bytes = 100
        self.assertIsNone(cache.preload(self.assets / 'test-tone.ogg', 'large'))
        self.assertEqual(cache.bytes, 0); self.assertEqual(cache.reserved, 0)

        cache.configure(64)
        with self.assertRaises(InterruptedError): cache.preload(self.assets / 'test-tone.ogg', 'cancel', lambda: True)
        self.assertEqual(cache.bytes, 0); self.assertEqual(cache.reserved, 0)

    def test_recovery_after_staging_phase_write_failure(self):
        records = [self.add(str(n))[0] for n in range(3)]
        original = atomic_json
        def fail(path, data):
            if Path(path).name == JOURNAL and data.get('phase') == 'publishing':
                raise OSError('phase write failed')
            return original(path, data)
        with patch('backupstudio.deletion.atomic_json', side_effect=fail):
            with self.assertRaises(OSError): delete_audio(self.store, [records[0].id], renumber=True)
        loaded = SessionStore(self.store.folder).load(); loaded.recover()
        self.assertEqual(verify_session(loaded.folder), (2, []))
        self.assertEqual([r.sequence for r in loaded.records], [1, 2])

    def test_unexpected_file_blocks_recovery_without_overwrite(self):
        records = [self.add(str(n))[0] for n in range(3)]
        original = atomic_json
        def fail(path, data):
            if Path(path).name == JOURNAL and data.get('phase') == 'publishing': raise OSError('phase')
            return original(path, data)
        with patch('backupstudio.deletion.atomic_json', side_effect=fail):
            with self.assertRaises(OSError): delete_audio(self.store, [records[0].id], renumber=True)
        tx = json.loads((self.store.folder / JOURNAL).read_text('utf-8'))
        target = self.store.folder / next(m['target'] for m in tx['moves'] if m['target'])
        target.write_bytes(b'foreign')
        with self.assertRaises(ValueError): self.store.recover()
        self.assertEqual(target.read_bytes(), b'foreign')

    def test_large_priority_memory_miss_keeps_other_cached_audio(self):
        cache = MemoryAudioCache(64); pcm = cache.preload(self.assets / 'test-tone.ogg', 'small')
        from backupstudio.audio import AudioInfo
        with patch('backupstudio.memory_audio.audio_info', return_value=AudioInfo(100000, 44100)):
            self.assertIsNone(cache.preload(self.assets / 'test-tone.ogg', 'too-large', priority=True))
        self.assertIs(cache.get('small'), pcm); self.assertEqual(cache.reserved, 0)

    def test_auto_comment_update_retains_append_policy_and_original(self):
        from backupstudio.library_updates import owned_fields
        record, _ = self.add(old=True)
        record.options.update(fields={'comment': 'append'}, comment_parts=['description'])
        customize_record(self.store, record, dict(description='First', details_status='ready'))
        record = self.store.records[0]
        self.assertEqual(owned_fields(self.store, record, {}), {'comment': 'append'})
        record.customized = []
        customize_record(self.store, record, dict(description='Updated', details_status='ready'))
        values = read_comments(self.store.folder / self.store.records[0].filename)
        self.assertIn('Original 中文', '\n'.join(values)); self.assertIn('Updated', '\n'.join(values))
