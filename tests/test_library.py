import hashlib
import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch
from backupstudio.config import Settings
from backupstudio.catalog import BackupEngine, metadata, list_sessions, verify_session
from backupstudio.storage import SessionStore, atomic_json, file_hash
from backupstudio.experience import ExperienceArchive, read_experience
from backupstudio.library import LibraryManager, identity_key, applied_info
from backupstudio.restore import RestorePoints
from backupstudio.cache import AudioCache
from backupstudio.residual import ResidualMonitor
from backupstudio.library_updates import apply_updates
from test_experience import join, icon_bytes, SERVER_A, SERVER_B


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.source = self.base / 'source'; self.source.mkdir()
        self.root = self.base / 'backups'
        self.logs = self.base / 'logs'; self.logs.mkdir()
        self.log = self.logs / 'test_Player.log'; self.log.write_text(join(), 'utf-8')
        self.settings = Settings(str(self.source), str(self.root), backup_layout='experience', api_info=False, api_cover=False,
                                 roblox_logs=str(self.logs), filename_mode='number_title', list_waveforms=False)
        self.engine = BackupEngine(self.source, self.root, stable_seconds=0)
        self.engine.layout = 'experience'
        self.engine.experience = ExperienceArchive(self.settings)
        self.library = self.engine.library = LibraryManager(self.root, self.settings)
        self.engine.audio_cache = AudioCache(self.base / 'cache')
        self.engine.options = dict(mode='number_title', fields={})
        self.t = time.monotonic() + 10
        self.asset = Path(__file__).resolve().parents[1] / 'assets/test-tone.ogg'

    def tearDown(self):
        self.temp.cleanup()

    def scan(self, seconds=2, enabled=True):
        self.t += seconds
        with patch('time.monotonic', return_value=self.t):
            return self.engine.scan(enabled)

    def add(self, name='RBX-first', different=False):
        path = self.source / name
        shutil.copyfile(self.asset, path)
        if different:
            from mutagen.oggvorbis import OggVorbis
            audio = OggVorbis(path); audio['title'] = [name]; audio.save()
        return path

    def backed(self):
        self.scan(); return self.scan()['store']

    def new_visit(self, universe='200', place='100'):
        for p in self.source.iterdir():
            p.unlink()
        with self.log.open('a', encoding='utf-8') as out:
            out.write(join(SERVER_B, place, universe))
        self.add('RBX-new-random')
        self.scan(); return self.scan()['store']

    def test_random_names_dedup_whole_file_and_keep_aliases(self):
        self.add('RBX-one'); self.add('RBX-two')
        store = self.backed()
        self.assertEqual(len(store.records), 1)
        self.assertEqual(store.records[0].sequence, 1)
        self.assertEqual(store.next_sequence, 2)
        self.assertEqual(file_hash(store.folder / store.records[0].filename), file_hash(self.asset))
        visits = json.loads((store.folder / 'visits.json').read_text('utf-8'))['visits']
        self.assertEqual(set(visits[0]['aliases'][store.records[0].id]), {'RBX-one', 'RBX-two'})
        self.assertEqual(store.records[0].seen_count, 1)

    def test_reenter_same_universe_updates_visit_without_new_copy(self):
        self.add(); old = self.backed(); backed_at = old.records[0].backed_at
        new = self.new_visit()
        self.assertEqual(new.session_id, old.session_id)
        self.assertEqual(len(new.records), 1)
        self.assertEqual(new.records[0].backed_at, backed_at)
        self.assertEqual(new.records[0].seen_count, 2)
        self.assertEqual(len(json.loads((new.folder / 'visits.json').read_text('utf-8'))['visits']), 2)

    def test_different_place_same_universe_combines_library(self):
        self.add(); old = self.backed()
        new = self.new_visit(place='101')
        self.assertEqual(old.session_id, new.session_id)
        self.assertEqual(read_experience(new)['place_id'], '101')

    def test_same_sound_different_universe_separate_provenance(self):
        self.add(); old = self.backed()
        new = self.new_visit(universe='201', place='101')
        self.assertNotEqual(old.session_id, new.session_id)
        self.assertEqual(len(list_sessions(self.root)), 2)

    def test_same_name_new_contents_adds_new_sound(self):
        self.add(); store = self.backed()
        self.add(different=True); self.scan(); self.scan()
        self.assertEqual(len(store.records), 2)

    def test_missing_or_corrupt_formal_duplicate_is_repaired(self):
        self.add(); store = self.backed()
        (store.folder / store.records[0].filename).write_bytes(b'corrupt')
        self.add('RBX-another'); self.scan(); self.scan()
        self.assertEqual(len(store.records), 2)
        self.assertEqual(file_hash(store.folder / store.records[-1].filename), file_hash(self.asset))

    def test_pause_never_scans_logs_or_source_or_visits(self):
        self.add(); store = self.backed(); original = store.path.read_bytes()
        with patch('os.scandir', side_effect=AssertionError('source access')), patch.object(self.engine.experience.tracker, 'poll', side_effect=AssertionError('log access')):
            self.scan(enabled=False)
        self.assertEqual(store.path.read_bytes(), original)

    def test_log_universe_late_resolves_without_api(self):
        self.log.write_text(join().splitlines()[0] + '\n', 'utf-8')
        self.add(); store = self.backed()
        self.assertEqual(store.layout['key'], 'P100')
        with self.log.open('a', encoding='utf-8') as out:
            out.write('[FLog::GameJoinLoadTime] placeid:100, universeid:200,\n')
        self.scan()
        self.engine.experience.decorate(self.engine, set())
        self.assertEqual(store.layout['key'], 'U200')
        self.assertEqual(store.folder.name, 'U200')
        self.assertEqual(self.engine.experience.jobs(), [])

    def test_place_merge_dedups_existing_universe_and_preserves_visits(self):
        self.add(); target = self.backed()
        for p in self.source.iterdir(): p.unlink()
        with self.log.open('a', encoding='utf-8') as out: out.write(join(SERVER_B, '101').splitlines()[0] + '\n')
        self.add('RBX-P'); self.scan(); pending = self.scan()['store']
        self.assertEqual(pending.layout['key'], 'P101')
        old = pending.folder
        info = read_experience(pending); info.update(universe_id='200', decorated=False)
        atomic_json(pending.folder / 'experience.json', info)
        self.engine.experience.entries[pending.session_id]['data'] = info
        self.engine.experience.decorate(self.engine, set())
        merged = self.engine.store
        self.assertEqual(merged.session_id, target.session_id)
        self.assertEqual(len(merged.records), 1)
        self.assertEqual(merged.layout['visits'], 2)
        self.assertFalse(old.exists())
        self.assertTrue((old.parent / ('.merged-' + pending.session_id)).exists())
        self.assertEqual(verify_session(merged.folder), (1, []))

    def test_api_failure_still_preserves_id_and_audio(self):
        self.engine.experience.settings = replace(self.settings, api_info=True, api_cover=True)
        self.add(); store = self.backed()
        job = self.engine.experience.jobs()[0]
        self.engine.experience.apply_result(dict(job=job, error='offline', resolved_universe='200'))
        self.assertEqual(read_experience(store)['universe_id'], '200')
        self.assertEqual(len(store.records), 1)

    def test_revisit_updates_ids_while_automatic_details_and_cover_are_frozen(self):
        archive = self.engine.experience
        online = replace(self.settings, api_info=True, api_cover=True)
        archive.configure(online)
        self.add()
        store = self.backed()
        archive.apply_result(dict(job=archive.jobs()[0], info=dict(name='Saved', universe_id='200'), image=icon_bytes()))
        before = read_experience(store)
        png = store.folder / 'experience.png'
        cover = png.read_bytes()
        with patch('time.time', return_value=time.time() + 48 * 3600):
            pending = archive.jobs()[0]
        archive.configure(replace(online, auto_update_info=False, auto_update_cover=False))
        self.assertIsNone(archive.apply_result(dict(job=pending, info=dict(name='Late', universe_id='200'))))
        store = self.new_visit()
        current = read_experience(store)
        self.assertNotEqual(current['server_id'], before['server_id'])
        self.assertEqual(current['universe_id'], before['universe_id'])
        self.assertEqual(current['name'], before['name'])
        self.assertEqual((store.folder / png.name).read_bytes(), cover)
        with patch('time.time', return_value=time.time() + 48 * 3600):
            self.assertEqual(archive.jobs(), [])
            archive.configure(replace(online, auto_update_info=True, auto_update_cover=False))
            info_only = archive.jobs()[0]
            self.assertTrue(info_only['api_info'])
            self.assertFalse(info_only['api_cover'])
            archive.apply_result(dict(job=info_only, info=dict(name='Updated', universe_id='200')))
            archive.configure(replace(online, auto_update_info=False, auto_update_cover=True))
            cover_only = archive.jobs()[0]
            self.assertFalse(cover_only['api_info'])
            self.assertTrue(cover_only['api_cover'])
            archive.apply_result(dict(job=cover_only, info=dict(name='Unexpected', universe_id='200'), image=icon_bytes()))
        self.assertEqual(read_experience(store)['name'], 'Updated')
        archive.configure(replace(online, auto_update_info=False, auto_update_cover=False))
        manual = archive.retry(store)[0]
        self.assertTrue(manual['force_refresh'] and manual['api_info'] and manual['api_cover'])

    def test_missing_universe_can_resolve_without_refreshing_metadata(self):
        archive = self.engine.experience
        archive.configure(replace(self.settings, api_info=True, api_cover=True,
                                  auto_update_info=False, auto_update_cover=False))
        self.log.write_text(join().splitlines()[0] + '\n', 'utf-8')
        self.add()
        store = self.backed()
        saved = archive.entries[store.session_id]['data']
        saved['name'] = 'Saved before the Universe ID was known'
        (store.folder / 'experience.png').write_bytes(icon_bytes())
        atomic_json(store.folder / 'experience.json', saved)
        job = archive.jobs()[0]
        self.assertTrue(job['resolve_only'])
        self.assertFalse(job['api_info'] or job['api_cover'])
        archive.apply_result(dict(job=job, resolved_universe='200'))
        data = read_experience(store)
        self.assertEqual(data['universe_id'], '200')
        self.assertEqual(data['name'], saved['name'])
        self.assertFalse(data.get('fetched_at'))
        self.assertEqual(archive.jobs(), [])

    def test_api_switches_and_expiry_are_independent(self):
        self.engine.experience.settings = replace(self.settings, api_info=True, api_cover=False)
        self.add(); store = self.backed(); archive = self.engine.experience
        job = archive.jobs()[0]
        now = time.time()
        archive.apply_result(dict(job=job, info=dict(universe_id='200', name='First', description='Text'), info_fetched_at=now))
        self.assertEqual(read_experience(store)['status'], 'ready')
        self.assertEqual(archive.jobs(), [])
        with patch('time.time', return_value=now + 24 * 3600 + 1):
            self.assertEqual(len(archive.jobs()), 1)

    def test_name_refresh_does_not_rename_existing_folder_by_default(self):
        self.engine.experience.settings = replace(self.settings, api_info=True, api_cover=False)
        self.add(); store = self.backed(); archive = self.engine.experience
        archive.apply_result(dict(job=archive.jobs()[0], info=dict(universe_id='200', name='First')))
        archive.decorate(self.engine, set()); old = store.folder
        archive.apply_result(dict(job=archive.retry(store)[0], info=dict(universe_id='200', name='Second')))
        archive.decorate(self.engine, set())
        self.assertEqual(store.folder, old)
        self.assertEqual(applied_info(store)['name'], 'First')
        self.assertTrue(read_experience(store)['update_available'])

    def test_manual_folder_and_filename_updates_leave_original_title(self):
        self.add(); store = self.backed()
        record = store.records[0]; record.options['mode'] = 'game_number_title'; store.save()
        data = read_experience(store); data.update(name='Second', applied_info=dict(name='First'))
        atomic_json(store.folder / 'experience.json', data)
        result = apply_updates(store, self.engine, dict(folder=True, filenames=True))
        self.assertIn('Second', store.folder.name)
        self.assertEqual(store.records[0].filename, 'Second - 000001.ogg')
        self.assertEqual(store.records[0].original_title, '')
        self.assertEqual(verify_session(store.folder), (1, []))

    def test_restore_audio_metadata_and_index_then_prevent_immediate_readd(self):
        self.add(); store = self.backed(); points = RestorePoints(store, 10)
        first = points.create('first')
        original = (store.folder / store.records[0].filename).read_bytes()
        self.add('new', different=True); self.scan(); self.scan()
        self.assertEqual(len(store.records), 2)
        identity = self.engine.experience.tracker.identity
        points.restore(first, identity_key(identity))
        self.assertEqual(len(store.records), 1)
        self.assertEqual((store.folder / store.records[0].filename).read_bytes(), original)
        self.engine.committed.clear(); self.engine.excluded.clear()
        self.scan(); self.scan()
        self.assertEqual(len(store.records), 1)
        self.assertTrue((store.folder / '.rollback-block.json').exists())
        self.assertGreaterEqual(len(points.list()), 2)

    def test_retention_one_does_not_delete_rollback_target_mid_commit(self):
        self.add(); store = self.backed(); points = RestorePoints(store, 1)
        first = points.create('first')
        self.add('new', different=True); self.scan(); self.scan()
        points.restore(first, 'visit')
        self.assertEqual(len(store.records), 1)
        self.assertEqual(verify_session(store.folder), (1, []))

    def test_restore_preserves_unindexed_user_file_and_rejects_collision(self):
        self.add(); store = self.backed(); points = RestorePoints(store)
        first = points.create('first')
        user = store.folder / 'user.txt'; user.write_text('keep', 'utf-8')
        self.add('new', different=True); self.scan(); self.scan()
        points.restore(first)
        self.assertEqual(user.read_text('utf-8'), 'keep')

    def test_corrupt_object_and_external_audio_edit_rejected_before_changes(self):
        self.add(); store = self.backed(); points = RestorePoints(store)
        first = points.create('first'); old_index = store.path.read_bytes()
        (store.folder / store.records[0].filename).write_bytes(b'external')
        with self.assertRaisesRegex(ValueError, '外部修改'):
            points.restore(first)
        self.assertEqual(store.path.read_bytes(), old_index)

    def test_incremental_snapshots_share_unchanged_audio_bytes(self):
        self.add(); store = self.backed(); points = RestorePoints(store)
        a = points.create('a', force=True); b = points.create('b', force=True)
        name = store.records[0].filename
        self.assertEqual(points.manifest(a)['files'][name]['hash'], points.manifest(b)['files'][name]['hash'])
        self.assertEqual(len([p for p in points.objects.iterdir() if p.name == store.records[0].sha256]), 1)

    def test_residual_shared_content_with_new_file_does_not_inherit_lifetime(self):
        self.add('old'); store = self.backed()
        monitor = ResidualMonitor(self.base / 'residual.json', self.source, self.root)
        stat = (self.source / 'old').stat()
        monitor.proof('old', (stat.st_size, stat.st_mtime_ns, stat.st_ino), store, store.records[0])
        monitor.files['old'].update(first_seen=time.time() - 1000, transitions=3)
        (self.source / 'old').unlink(); self.add('new')
        monitor.observe({'new': tuple(getattr((self.source / 'new').stat(), k) for k in ('st_size', 'st_mtime_ns', 'st_ino'))})
        stat = (self.source / 'new').stat(); monitor.proof('new', (stat.st_size, stat.st_mtime_ns, stat.st_ino), store, store.records[0])
        self.assertEqual(monitor.candidates(), [])

    def test_settings_roundtrip_and_invalid_mode_validation(self):
        self.settings.save(self.base / 'profile')
        loaded = Settings.load(self.base / 'profile', self.base)
        self.assertEqual((loaded.backup_layout, loaded.restore_count), ('experience', 10))
        replace(self.settings, experience_enabled=False, restore_count=999).save(self.base / 'profile')
        loaded = Settings.load(self.base / 'profile', self.base)
        self.assertEqual((loaded.backup_layout, loaded.restore_count), ('time', 100))

    def test_unchanged_scan_does_not_write_library_sidecars(self):
        self.add(); store = self.backed()
        before = {p.name: p.stat().st_mtime_ns for p in store.folder.iterdir() if p.is_file()}
        self.scan(); self.scan()
        after = {p.name: p.stat().st_mtime_ns for p in store.folder.iterdir() if p.is_file()}
        self.assertEqual(before, after)

    def test_restore_interrupted_after_commit_journal_recovers_on_restart(self):
        self.add(); store = self.backed(); points = RestorePoints(store)
        point = points.create('first')
        self.add('new', different=True); self.scan(); self.scan()
        original = __import__('os').replace
        count = [0]
        def fail(source, target):
            if str(Path(source).name).startswith('.restore-'):
                count[0] += 1
                if count[0] == 2:
                    raise OSError('simulated interrupted rollback')
            return original(source, target)
        with patch('os.replace', fail), self.assertRaises(OSError):
            points.restore(point, 'visit')
        self.assertTrue((points.root / 'transaction.json').exists())
        restarted = SessionStore(store.folder).load(); restarted.recover()
        self.assertEqual(len(restarted.records), 1)
        self.assertEqual(verify_session(restarted.folder), (1, []))
        self.assertFalse((points.root / 'transaction.json').exists())

    def test_merge_interrupted_after_copy_commit_retries_without_duplicates(self):
        self.add(); target = self.backed()
        pending = SessionStore(self.root / 'Experiences/P101'); pending.folder.mkdir()
        pending.layout = dict(mode='experience', key='P101', visits=1, last_activity=time.time())
        pending.save()
        self.add('merge-new', different=True)
        record, _ = pending.copy_source(self.source / 'merge-new', metadata(self.source / 'merge-new'))
        # Model a tagged formal copy whose source hash differs from its output hash.
        record.source_sha256 = 'f' * 64; pending.save()
        atomic_json(pending.folder / 'experience.json', dict(version=1, session_id=pending.session_id,
                    name='Example', universe_id='200', place_id='101', server_id=SERVER_B))
        original = target.copy_source
        def fail_after_copy(*args, **kwargs):
            result = original(*args, **kwargs)
            raise OSError('simulated merge interruption')
        with patch.object(self.library, 'find', return_value=target), patch.object(target, 'copy_source', fail_after_copy), self.assertRaises(OSError):
            self.library.reconcile(pending, self.engine)
        self.assertEqual(len(target.records), 2)
        self.assertEqual(target.records[-1].source_sha256, 'f' * 64)
        with patch.object(self.library, 'find', return_value=target):
            merged, _, _ = self.library.reconcile(pending, self.engine)
        self.assertEqual(len(merged.records), 2)
        self.assertEqual(verify_session(merged.folder), (2, []))

    def test_place_merge_preserves_manual_filename_marker_and_original_date(self):
        from backupstudio.manual_naming import manual_plan
        from backupstudio.renaming import rename_batch
        self.add(); target = self.backed()
        pending = SessionStore(self.root / 'Experiences/P101'); pending.folder.mkdir()
        pending.layout = dict(mode='experience', key='P101', visits=1, last_activity=time.time()); pending.save()
        self.add('merge-new', different=True)
        record, _ = pending.copy_source(self.source / 'merge-new', metadata(self.source / 'merge-new'))
        old_stamp = record.name_stamp
        result = rename_batch(pending, [record.id], manual_plan(pending, record, 'chosen 中文'))
        self.assertFalse(result['warnings'])
        atomic_json(pending.folder / 'experience.json', dict(version=1, session_id=pending.session_id,
                    name='Example', universe_id='200', place_id='101', server_id=SERVER_B))
        with patch.object(self.library, 'find', return_value=target):
            merged, _, _ = self.library.reconcile(pending, self.engine)
        imported = next(r for r in merged.records if r.manual_name)
        self.assertEqual(imported.filename, 'chosen 中文.ogg'); self.assertEqual(imported.name_stamp, old_stamp)
        self.assertTrue(imported.manual_named_at); self.assertEqual(verify_session(merged.folder), (2, []))

    def test_proxy_password_saved_encrypted_and_recovered(self):
        settings = replace(self.settings, proxy_mode='manual', proxy_host='127.0.0.1', proxy_password='sample private password')
        settings.save(self.base / 'profile')
        raw = (self.base / 'profile/settings.json').read_text('utf-8')
        if __import__('os').name == 'nt':
            self.assertNotIn(settings.proxy_password, raw)
        self.assertEqual(Settings.load(self.base / 'profile', self.base).proxy_password, settings.proxy_password)

    def test_library_history_recent_limit_uses_last_activity(self):
        self.add(); store = self.backed()
        store.layout['last_activity'] = time.time() - 40 * 86400; self.library.summary(store)
        self.assertEqual(list_sessions(self.root, 7), [])
        store.layout['last_activity'] = time.time(); self.library.summary(store)
        self.assertEqual(len(list_sessions(self.root, 7)), 1)

    def test_tagged_backup_still_dedups_against_original_source(self):
        self.add(); store = self.backed(); record = store.records[0]
        digest = record.source_sha256
        from backupstudio.customization import customize_record
        record.options['fields'] = {'album': 'replace'}
        change = customize_record(store, record, dict(name='First'))
        self.assertIsNotNone(change)
        self.assertNotEqual(store.records[0].sha256, digest)
        self.add('RBX-new'); self.scan(); self.scan()
        self.assertEqual(len(store.records), 1)
        self.assertEqual(store.records[0].source_sha256, digest)

    def test_automatic_metadata_update_replaces_only_program_owned_fields(self):
        self.add(); store = self.backed(); record = store.records[0]
        from backupstudio.customization import customize_record
        from mutagen.oggvorbis import OggVorbis
        record.options['fields'] = {'album': 'fill'}
        customize_record(store, record, dict(name='First'))
        info = read_experience(store); info.update(name='Second', applied_info=dict(name='First'))
        atomic_json(store.folder / 'experience.json', info)
        apply_updates(store, self.engine, dict(metadata=True), automatic=True)
        self.assertEqual(OggVorbis(store.folder / store.records[0].filename)['album'], ['Second'])
        record = store.records[0]
        audio = OggVorbis(store.folder / record.filename); audio['album'] = ['User album']; audio.save()
        record.sha256 = file_hash(store.folder / record.filename); record.size = (store.folder / record.filename).stat().st_size; store.save()
        info = read_experience(store); info.update(name='Third'); atomic_json(store.folder / 'experience.json', info)
        apply_updates(store, self.engine, dict(metadata=True), automatic=True)
        self.assertEqual(OggVorbis(store.folder / record.filename)['album'], ['User album'])

    def test_many_files_resume_in_bounded_batches_without_confirmation_stall(self):
        self.engine.pause()
        for i in range(120):
            self.add(f'RBX-{i:03}')
        for _ in range(12):
            result = self.scan()
            if len(self.engine.committed) == 120:
                break
        self.assertEqual(len(self.engine.committed), 120)
        self.assertFalse(result['session_pending'])
        self.assertEqual(len(self.engine.store.records), 1)

    def test_restore_also_restores_folder_name_without_changing_universe_identity(self):
        self.add(); store = self.backed(); points = RestorePoints(store)
        first = points.create('before rename')
        old_name = store.folder.name
        info = read_experience(store); info.update(name='Changed'); atomic_json(store.folder / 'experience.json', info)
        apply_updates(store, self.engine, dict(folder=True))
        self.assertNotEqual(store.folder.name, old_name)
        points = RestorePoints(store)
        points.restore(first)
        self.assertEqual(store.folder.name, old_name)
        self.assertEqual(store.layout['key'], 'U200')
        self.assertEqual(read_experience(store)['universe_id'], '200')

    def test_invalid_new_snapshot_never_prunes_previous_valid_point(self):
        self.add(); store = self.backed(); points = RestorePoints(store, 1)
        previous = points.create('valid')
        (store.folder / store.records[0].filename).write_bytes(b'externally changed')
        with self.assertRaises(ValueError):
            points.create('invalid')
        self.assertEqual([p['point_id'] for p in points.list()], [previous])

    def test_rebuild_preserves_library_sightings_and_comment_ownership(self):
        self.add(); store = self.backed()
        store.records[0].comment_state = dict(written_hash='saved ownership')
        store.save()
        from backupstudio.catalog import rebuild_index
        result = rebuild_index(store.folder)
        self.assertEqual(result.layout['key'], 'U200')
        self.assertEqual(result.records[0].seen_count, store.records[0].seen_count)
        self.assertEqual(result.records[0].last_seen_at, store.records[0].last_seen_at)
        self.assertEqual(result.records[0].comment_state, store.records[0].comment_state)


if __name__ == '__main__':
    unittest.main()
