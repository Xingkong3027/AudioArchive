from dataclasses import asdict, replace
from pathlib import Path
import json
import shutil
import tempfile
import unittest
from unittest.mock import patch
from backupstudio.catalog import metadata, verify_session
from backupstudio.customization import recover_customizations, pending
from backupstudio.exporting import export_bundle
from backupstudio.naming import NAMING_MODES, naming_plan
from backupstudio.renaming import rename_batch, save_names_before
from backupstudio.storage import SessionStore, atomic_json, file_hash


class NamingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.store = SessionStore.create(self.root / 'archive')
        for index in range(3):
            path = self.root / f'input-{index}.ogg'
            shutil.copyfile(Path(__file__).resolve().parents[1] / 'assets/test-tone.ogg', path)
            data = metadata(path); data['title'] = f'原歌曲 🙂 {index}'
            self.store.copy_source(path, data)
        self.info = dict(version=1, session_id=self.store.session_id, name='Stored Game', place_id='100', status='ready', details_status='ready')
        atomic_json(self.store.folder / 'experience.json', self.info)
        self.dest = self.root / 'exports'; self.dest.mkdir()
        self.before = {r.id: (self.store.folder / r.filename).read_bytes() for r in self.store.records}

    def tearDown(self):
        self.tmp.cleanup()

    def plan(self, mode='game_number_title', info=None):
        return naming_plan(self.store, self.store.records, mode, self.info if info is None else info,
                           (p.name for p in self.store.folder.iterdir()))

    def test_all_five_modes_keep_original_title_sequence_and_extension(self):
        record = self.store.records[0]
        record.title = 'Metadata replaced title'
        for _, mode in NAMING_MODES:
            planned = self.plan(mode)[record.id]
            self.assertIn(record.original_title, planned.filename)
            self.assertTrue(planned.filename.endswith('.ogg'))
            self.assertEqual(planned.sequence, record.sequence)
            if 'number' in mode: self.assertIn('000001', planned.filename)
            if 'date' in mode: self.assertTrue(planned.filename.startswith(record.name_stamp))
            if mode not in ('date_title', 'number_title'): self.assertIn('Stored Game', planned.filename)

    def test_history_rename_keeps_audio_and_index_identity_and_is_idempotent(self):
        before = {r.id: (r.sequence, r.name_stamp, r.backed_at, r.source_sha256) for r in self.store.records}
        manifest = save_names_before(self.store)
        result = rename_batch(self.store, list(before), self.plan())
        self.assertEqual(len(result['changes']), 3)
        self.assertEqual(verify_session(self.store.folder), (3, []))
        self.assertEqual(len(json.loads(manifest.read_text('utf-8'))['files']), 3)
        for record in self.store.records:
            self.assertEqual((self.store.folder / record.filename).read_bytes(), self.before[record.id])
            self.assertEqual((record.sequence, record.name_stamp, record.backed_at, record.source_sha256), before[record.id])
            self.assertNotIn('filename', pending(record))
        index = self.store.path.read_bytes()
        again = rename_batch(self.store, list(before), self.plan())
        self.assertFalse(again['changes']); self.assertEqual(again['skipped'], 3)
        self.assertEqual(index, self.store.path.read_bytes())

    def test_back_to_date_names_and_missing_game_fallback_are_stable(self):
        rename_batch(self.store, [r.id for r in self.store.records], self.plan())
        plan = self.plan('date_title')
        self.assertTrue(all(r.filename.startswith(r.name_stamp) for r in plan.values()))
        rename_batch(self.store, list(plan), plan)
        fallback = self.plan(info={'place_id': '987'})
        self.assertTrue(all(r.filename.startswith('Place-987 - ') for r in fallback.values()))

    def test_legacy_numbers_and_timestamp_are_assigned_without_renumbering_valid_records(self):
        self.store.records[0] = replace(self.store.records[0], sequence=0, name_stamp='', backed_at='2026-10-03T08:20:44+08:00')
        self.store.records[2] = replace(self.store.records[2], sequence=2)
        plan = self.plan('number_title')
        self.assertEqual(plan[self.store.records[1].id].sequence, 2)
        self.assertEqual(len({r.sequence for r in plan.values()}), 3)
        result = rename_batch(self.store, list(plan), plan)
        self.assertFalse(result['warnings'])
        self.assertGreater(self.store.next_sequence, max(r.sequence for r in self.store.records))

    def test_collision_with_unindexed_file_never_overwrites_it(self):
        first = self.store.records[0]
        target = self.store.folder / f'Stored Game - {first.sequence:06d} - {first.original_title}.ogg'
        target.write_bytes(b'unrelated')
        plan = self.plan()
        self.assertIn('(2)', plan[first.id].filename)
        result = rename_batch(self.store, [first.id], plan)
        self.assertEqual(len(result['changes']), 1)
        self.assertEqual(target.read_bytes(), b'unrelated')

    def test_case_insensitive_collisions_in_export_get_distinct_names(self):
        self.store.records[0].original_title = 'same'
        self.store.records[1].original_title = 'SAME'
        self.store.records[1].name_stamp = self.store.records[0].name_stamp
        plan = naming_plan(self.store, self.store.records, 'date_title', self.info)
        self.assertEqual(len({r.filename.casefold() for r in plan.values()}), 3)

    def test_external_source_edit_is_skipped(self):
        record = self.store.records[0]
        path = self.store.folder / record.filename
        path.write_bytes(b'changed externally')
        result = rename_batch(self.store, [record.id], self.plan())
        self.assertEqual(result['skipped'], 1); self.assertFalse(result['changes'])
        self.assertEqual(path.read_bytes(), b'changed externally')

    def test_new_target_created_after_plan_is_not_overwritten(self):
        record = self.store.records[0]; plan = self.plan()
        target = self.store.folder / plan[record.id].filename; target.write_bytes(b'external target')
        result = rename_batch(self.store, [record.id], plan)
        self.assertFalse(result['changes']); self.assertEqual(target.read_bytes(), b'external target')

    def test_cancel_keeps_committed_changes_and_no_temporary_audio(self):
        plan = self.plan(); stop = lambda: any((self.store.folder / r.filename).exists() for r in plan.values())
        result = rename_batch(self.store, list(plan), plan, stop)
        self.assertEqual(len(result['changes']), 1)
        self.assertEqual(verify_session(self.store.folder), (3, []))
        self.assertFalse(list(self.store.folder.glob('.rename-*')))
        self.assertFalse(list(self.store.folder.glob('.customize-*.json')))

    def test_failed_index_commit_recovers_without_recopying_audio(self):
        record = self.store.records[0]; plan = self.plan()
        with patch.object(self.store, 'save', side_effect=OSError('disk error')):
            result = rename_batch(self.store, [record.id], plan)
        self.assertIn('error', result)
        reopened = SessionStore(self.store.folder).load(); reopened.recover()
        self.assertEqual(verify_session(reopened.folder), (3, []))
        updated = next(r for r in reopened.records if r.id == record.id)
        self.assertEqual(updated.filename, plan[record.id].filename)
        self.assertEqual((reopened.folder / updated.filename).read_bytes(), self.before[record.id])

    def test_journal_before_move_and_after_staging_are_recoverable(self):
        for staged in (False, True):
            record = self.store.records[int(staged)]; desired = self.plan()[record.id]
            temporary = self.store.folder / ('.rename-stage-' + record.id + '.ogg')
            atomic_json(self.store.folder / ('.customize-' + record.id + '.json'), dict(operation='rename', session_id=self.store.session_id,
                        old=record.filename, old_hash=record.sha256, temporary=temporary.name, record=asdict(desired)))
            if staged: (self.store.folder / record.filename).rename(temporary)
            reopened = SessionStore(self.store.folder).load(); reopened.recover()
            self.assertEqual(verify_session(reopened.folder), (3, []))
            self.store = reopened

    def test_recovery_rejects_same_content_target_without_deleting_original(self):
        record = self.store.records[0]; desired = self.plan()[record.id]
        target = self.store.folder / desired.filename; target.write_bytes(self.before[record.id])
        atomic_json(self.store.folder / ('.customize-' + record.id + '.json'), dict(operation='rename', session_id=self.store.session_id,
                    old=record.filename, old_hash=record.sha256, temporary='.rename-collision.ogg', record=asdict(desired)))
        with self.assertRaises(ValueError): recover_customizations(self.store)
        self.assertTrue((self.store.folder / record.filename).exists())
        self.assertEqual(target.read_bytes(), self.before[record.id])

    def test_export_renames_selected_files_with_matching_index_and_keeps_originals(self):
        index = self.store.path.read_bytes()
        record = self.store.records[2]
        result = export_bundle(self.store, [record], self.dest, dict(json=True, rename=True, rename_mode='number_game_title'))
        exported = SessionStore(result['folder']).load(); renamed = exported.records[0]
        self.assertTrue(renamed.filename.startswith('000003 - Stored Game - '))
        self.assertEqual(renamed.id, record.id)
        self.assertEqual(verify_session(exported.folder), (1, []))
        self.assertEqual((exported.folder / renamed.filename).read_bytes(), self.before[record.id])
        self.assertEqual(self.store.path.read_bytes(), index)

    def test_export_renaming_and_metadata_replacement_keep_original_song_in_filename(self):
        record = self.store.records[0]
        result = export_bundle(self.store, [record], self.dest, dict(json=True, rename=True, rename_mode='game_number_title',
                                tags=dict(fields={'title': 'replace'}, mode='date_title')))
        exported = SessionStore(result['folder']).load(); updated = exported.records[0]
        self.assertEqual(updated.title, 'Stored Game')
        self.assertIn(record.original_title, updated.filename)
        self.assertIn('filename', updated.customized)
        self.assertEqual(updated.options['mode'], 'game_number_title')
        self.assertEqual(verify_session(exported.folder), (1, []))

    def test_rejects_invalid_mode_and_unindexed_path(self):
        with self.assertRaises(ValueError): self.plan('unknown')
        with self.assertRaises(ValueError): naming_plan(self.store, [replace(self.store.records[0], filename='../escape')], 'number_title', {})

    def test_six_digit_sequence_expands_and_empty_original_title_stays_empty(self):
        record = replace(self.store.records[0], sequence=1000000, title='Replaced tag', original_title='')
        self.store.records[0] = record
        name = self.plan('number_title')[record.id].filename
        self.assertEqual(name, '1000000.ogg')

    def test_legacy_no_title_never_uses_source_basename_in_any_mode(self):
        record = replace(self.store.records[0], original_title='', title='', sequence=0, name_stamp='',
                         original_name='RBX817E7D9E4F3E4CC1A6C2542EA4450DB6', filename='2026-10-02_07-23-42_6832500.ogg')
        self.store.records[0] = record
        for _, mode in NAMING_MODES:
            updated = self.plan(mode)[record.id]
            self.assertNotIn('RBX', updated.filename)
            self.assertEqual(updated.original_title, '')
            self.assertFalse(Path(updated.filename).stem.endswith(' -'))

    def test_legacy_real_title_is_preserved_but_replaced_tag_is_not_used(self):
        record = replace(self.store.records[0], original_title='', title='Real song', sequence=0, name_stamp='', original_name='RBX123')
        self.store.records[0] = record
        self.assertIn('Real song', self.plan()[record.id].filename)
        self.store.records[0] = replace(record, title='Experience metadata', customized=['title'])
        self.assertNotIn('Experience metadata', self.plan()[record.id].filename)

    def test_source_basename_guessed_by_270_is_removed_when_title_is_empty(self):
        cache_name = 'RBX817E7D9E4F3E4CC1A6C2542EA4450DB6'
        record = replace(self.store.records[0], original_title=cache_name, original_name=cache_name + '.ogg', title='', customized=['filename'])
        self.store.records[0] = record
        self.assertEqual(self.plan()[record.id].original_title, '')
        self.store.records[0] = replace(record, title=cache_name)
        self.assertEqual(self.plan()[record.id].original_title, cache_name)
        self.store.records[0] = replace(record, original_title='Saved real title', original_name='Saved real title.ogg')
        self.assertEqual(self.plan()[record.id].original_title, 'Saved real title')

    def test_titleless_legacy_export_and_history_rename_keep_empty_title(self):
        record = self.store.records[0]
        self.store.records[0] = replace(record, title='', original_title='', sequence=0, name_stamp='', original_name='RBX123.ogg')
        result = export_bundle(self.store, [self.store.records[0]], self.dest, dict(json=True, rename=True, rename_mode='game_number_title'))
        exported = SessionStore(result['folder']).load()
        self.assertNotIn('RBX123', exported.records[0].filename)
        self.assertEqual(exported.records[0].original_title, '')
        plan = self.plan()
        result = rename_batch(self.store, [record.id], plan)
        self.assertEqual(len(result['changes']), 1)
        self.assertNotIn('RBX123', self.store.records[0].filename)
        self.assertEqual(verify_session(self.store.folder), (3, []))
