from dataclasses import asdict, replace
from pathlib import Path
import json
import shutil
import tempfile
import unittest
from unittest.mock import patch
from mutagen import File
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage, QColor
from backupstudio.catalog import metadata, verify_session
from backupstudio.comments import read_comments
from backupstudio.customization import recover_customizations
from backupstudio.exporting import export_bundle, export_quick, supplement_batch, create_metadata_backup
from backupstudio.experience import image_assets, atomic_bytes
from backupstudio.storage import SessionStore, atomic_json, file_hash
from backupstudio.config import Settings


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = SessionStore.create(self.root / 'archive')
        self.dest = self.root / 'exports'; self.dest.mkdir()
        for ext in ('mp3', 'ogg', 'opus'):
            source = self.root / ('source.' + ext)
            shutil.copyfile(Path(__file__).resolve().parents[1] / 'assets' / ('test-tone.' + ext), source)
            self.store.copy_source(source, metadata(source))
        image = QImage(128, 128, QImage.Format.Format_RGB32); image.fill(QColor('#4cc6ad'))
        buffer = QBuffer(); buffer.open(QIODevice.OpenModeFlag.WriteOnly); image.save(buffer, 'PNG')
        png, ico = image_assets(bytes(buffer.data()))
        atomic_bytes(self.store.folder / 'experience.png', png)
        atomic_bytes(self.store.folder / 'folder.ico', ico)
        self.info = dict(version=1, session_id=self.store.session_id, details_status='ready', status='ready',
                         name='Saved Game', description='First line\n完整描述 🙂', place_id='100', universe_id='200', server_id='old-server')
        atomic_json(self.store.folder / 'experience.json', self.info)
        self.before = {record.filename: (self.store.folder / record.filename).read_bytes() for record in self.store.records}
        self.index_before = self.store.path.read_bytes()

    def tearDown(self):
        self.tmp.cleanup()

    def policy(self, **fields):
        return dict(mode='date_title', fields=fields, comment_parts=['name', 'server_id', 'description'], comment_language='en')

    def options(self, **fields):
        return dict(json=True, png=True, icon=True, tags=self.policy(**fields))

    def unchanged(self):
        self.assertEqual(self.store.path.read_bytes(), self.index_before)
        for name, value in self.before.items():
            self.assertEqual((self.store.folder / name).read_bytes(), value)

    def test_selected_export_rebuilds_index_and_tags_for_all_codecs(self):
        for record in self.store.records:
            result = export_bundle(self.store, [record], self.dest, self.options(album='replace', comment='replace'))
            folder = Path(result['folder']); exported = SessionStore(folder).load()
            self.assertEqual(len(exported.records), 1)
            self.assertNotEqual(exported.session_id, self.store.session_id)
            experience = json.loads((folder / 'experience.json').read_text('utf-8'))
            self.assertEqual(experience['session_id'], exported.session_id)
            self.assertEqual(experience['server_id'], self.info['server_id'])
            self.assertEqual(exported.records[0].filename, record.filename)
            self.assertEqual(verify_session(folder), (1, []))
            self.assertEqual(File(str(folder / record.filename)).tags.get('album', [None])[0] if record.codec != 'MP3'
                             else str(File(str(folder / record.filename)).tags['TALB']), 'Saved Game')
            text = read_comments(folder / record.filename)[0]
            self.assertIn('Server ID: old-server', text)
            self.assertIn(self.info['description'], text)
            self.assertTrue((folder / 'experience.png').is_file())
            self.assertTrue((folder / 'folder.ico').is_file())
            self.assertIn('IconResource=folder.ico,0', (folder / 'desktop.ini').read_text('utf-16'))
            self.assertFalse(result['warnings'])
        self.unchanged()

    def test_audio_only_export_has_no_sidecars(self):
        result = export_bundle(self.store, self.store.records, self.dest, dict(json=False, png=False, icon=False))
        folder = Path(result['folder'])
        self.assertEqual({p.name for p in folder.iterdir()}, set(self.before))
        for name, value in self.before.items():
            self.assertEqual((folder / name).read_bytes(), value)
        self.unchanged()

    def test_json_only_export_has_matching_subset_and_unchanged_audio(self):
        record = self.store.records[1]
        result = export_bundle(self.store, [record], self.dest, dict(json=True, png=False, icon=False))
        folder = Path(result['folder'])
        self.assertEqual({p.name for p in folder.iterdir()}, {record.filename, 'index.json', 'experience.json'})
        self.assertEqual(verify_session(folder), (1, []))
        self.assertEqual((folder / record.filename).read_bytes(), self.before[record.filename])

    def test_icon_without_png_or_json_remains_portable(self):
        result = export_bundle(self.store, [self.store.records[0]], self.dest, dict(icon=True, png=False, json=False))
        names = {p.name for p in Path(result['folder']).iterdir()}
        self.assertIn('folder.ico', names); self.assertIn('desktop.ini', names)
        self.assertNotIn('experience.png', names); self.assertNotIn('index.json', names)

    def test_existing_export_folder_is_never_overwritten(self):
        first = export_bundle(self.store, self.store.records, self.dest, self.options())
        marker = Path(first['folder']) / 'keep.txt'; marker.write_text('keep')
        second = export_bundle(self.store, self.store.records, self.dest, self.options())
        self.assertNotEqual(first['folder'], second['folder'])
        self.assertEqual(marker.read_text(), 'keep')

    def test_cancelled_detailed_export_publishes_no_partial_folder(self):
        stopped = [False]
        def stop_after_first(_): stopped[0] = True
        with self.assertRaises(InterruptedError):
            export_bundle(self.store, self.store.records, self.dest, self.options(), lambda: stopped[0], stop_after_first)
        self.assertFalse(list(self.dest.iterdir()))
        self.unchanged()

    def test_external_modification_is_detected_and_not_exported(self):
        source = self.store.folder / self.store.records[0].filename
        with source.open('ab') as stream: stream.write(b'changed')
        with self.assertRaises(OSError):
            export_bundle(self.store, self.store.records, self.dest, self.options())
        self.assertFalse(list(self.dest.iterdir()))

    def test_wrong_session_details_cannot_supply_metadata_or_artwork(self):
        atomic_json(self.store.folder / 'experience.json', dict(self.info, session_id='other-session', name='Wrong Game'))
        result = export_bundle(self.store, self.store.records, self.dest, self.options(album='replace', cover='replace'))
        folder = Path(result['folder'])
        self.assertGreater(len(result['warnings']), 0)
        self.assertFalse((folder / 'experience.json').exists())
        self.assertFalse((folder / 'experience.png').exists())
        self.assertFalse((folder / 'folder.ico').exists())
        self.assertEqual(verify_session(folder), (3, []))

    def test_destinations_within_source_and_invalid_names_rejected(self):
        with self.assertRaises(ValueError):
            export_bundle(self.store, self.store.records, self.store.folder, self.options())
        with self.assertRaises(ValueError):
            export_bundle(self.store, [replace(self.store.records[0], filename='../escape.mp3')], self.dest, self.options())
        self.assertFalse(list(self.dest.iterdir()))

    def test_quick_export_only_copies_audio_and_handles_collisions(self):
        first = export_quick(self.store, self.store.records, self.dest)
        second = export_quick(self.store, self.store.records, self.dest)
        self.assertEqual(first['count'], second['count'])
        self.assertEqual(len(list(self.dest.iterdir())), 6)
        self.assertEqual(sorted(file_hash(p) for p in self.dest.iterdir()),
                         sorted([r.sha256 for r in self.store.records] * 2))
        self.unchanged()

    def test_single_quick_target_is_explicit_and_does_not_escape_root(self):
        target = self.dest / 'renamed.mp3'; target.write_bytes(b'old')
        result = export_quick(self.store, [self.store.records[0]], self.dest, target)
        self.assertEqual(result['count'], 1)
        self.assertEqual(target.read_bytes(), self.before[self.store.records[0].filename])
        with self.assertRaises(ValueError):
            export_quick(self.store, [self.store.records[0]], self.dest, self.store.folder / self.store.records[0].filename)
        self.unchanged()

    def test_history_edit_preserves_originals_and_valid_index(self):
        backup = create_metadata_backup(self.store)
        result = supplement_batch(self.store, [r.id for r in self.store.records], self.policy(album='replace', comment='replace'), backup)
        self.assertEqual(len(result['changes']), 3)
        self.assertEqual(verify_session(self.store.folder), (3, []))
        for record in self.store.records:
            self.assertEqual((backup / record.filename).read_bytes(), self.before[record.filename])
            self.assertIn('Server ID: old-server', read_comments(self.store.folder / record.filename)[0])
        self.assertEqual((backup / 'index.json').read_bytes(), self.index_before)
        self.assertFalse(list(self.store.folder.glob('.tag-*')))
        self.assertFalse(list(self.store.folder.glob('.customize-*.json')))

    def test_history_fill_keeps_existing_tags_without_backup_audio(self):
        first = create_metadata_backup(self.store)
        supplement_batch(self.store, [r.id for r in self.store.records], self.policy(comment='replace'), first)
        before = {r.filename: (self.store.folder / r.filename).read_bytes() for r in self.store.records}
        second = create_metadata_backup(self.store)
        result = supplement_batch(self.store, [r.id for r in self.store.records], self.policy(comment='fill'), second)
        self.assertFalse(result['changes']); self.assertEqual(result['skipped'], 3)
        self.assertEqual({p.name for p in second.iterdir()}, {'index.json'})
        for name, value in before.items(): self.assertEqual((self.store.folder / name).read_bytes(), value)

    def test_history_external_edit_is_skipped_without_overwrite(self):
        record = self.store.records[0]; path = self.store.folder / record.filename
        with path.open('ab') as stream: stream.write(b'External')
        before = path.read_bytes()
        result = supplement_batch(self.store, [record.id], self.policy(comment='replace'), create_metadata_backup(self.store))
        self.assertFalse(result['changes']); self.assertEqual(result['skipped'], 1)
        self.assertEqual(path.read_bytes(), before)

    def test_history_failed_commit_is_recoverable_and_original_retained(self):
        record = self.store.records[0]; backup = create_metadata_backup(self.store)
        with patch.object(self.store, 'save', side_effect=OSError('disk unavailable')):
            with self.assertRaises(OSError):
                supplement_batch(self.store, [record.id], self.policy(comment='replace'), backup)
        self.assertEqual((backup / record.filename).read_bytes(), self.before[record.filename])
        reopened = SessionStore(self.store.folder).load(); reopened.recover()
        self.assertEqual(verify_session(reopened.folder), (3, []))
        self.assertIn('Server ID: old-server', read_comments(reopened.folder / record.filename)[0])

    def test_history_cancelled_before_work_keeps_source(self):
        with self.assertRaises(InterruptedError):
            supplement_batch(self.store, [r.id for r in self.store.records], self.policy(comment='replace'), create_metadata_backup(self.store), lambda: True)
        self.unchanged()

    def test_direct_index_serialization_matches_dataclass_payload(self):
        payload = json.loads(self.store.path.read_text('utf-8'))
        self.assertEqual(payload['files'], [asdict(record) for record in self.store.records])
        self.assertEqual(SessionStore(self.store.folder).load().records, self.store.records)

    def test_new_naming_default_and_retired_history_preference(self):
        settings = Settings('', '')
        self.assertEqual(settings.filename_mode, 'game_number_title')
        self.assertFalse(hasattr(settings, 'history_metadata_button'))
        settings.save(self.root)
        data = json.loads((self.root / 'settings.json').read_text('utf-8'))
        data.update(history_metadata_button=False, filename_mode='number_title')
        atomic_json(self.root / 'settings.json', data)
        restored = Settings.load(self.root, self.root)
        self.assertEqual(restored.filename_mode, 'number_title')
        self.assertFalse(hasattr(restored, 'history_metadata_button'))
        restored.save(self.root)
        self.assertNotIn('history_metadata_button', json.loads((self.root / 'settings.json').read_text('utf-8')))
