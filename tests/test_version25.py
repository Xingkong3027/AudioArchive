from pathlib import Path
from dataclasses import replace
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch
from backupstudio.catalog import BackupEngine, metadata, verify_session
from backupstudio.storage import SessionStore, file_hash, atomic_json
from backupstudio.customization import customize_record, pending, CustomizationQueue
from backupstudio.file_options import hide_auxiliary, custom_name
from backupstudio.residual import ResidualMonitor
from backupstudio.config import Settings
from backupstudio.experience import ExperienceArchive
from mutagen import File

ASSETS = Path(__file__).resolve().parents[1] / 'assets'


class Version25Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        self.dest = self.root / 'backups'

    def tearDown(self):
        self.tmp.cleanup()

    def sample(self, ext='ogg', name=None):
        path = self.source / (name or ('tone.' + ext))
        shutil.copyfile(ASSETS / ('test-tone.' + ext), path)
        return path

    def record(self, ext='ogg', fields=None, mode='date_title'):
        source = self.sample(ext)
        store = SessionStore.create(self.dest)
        info = metadata(source)
        info['_policy'] = dict(mode=mode, fields=fields or {})
        record, _ = store.copy_source(source, info)
        return source, store, record

    def test_pause_reads_neither_source_nor_logs(self):
        self.sample()
        engine = BackupEngine(self.source, self.dest, stable_seconds=0)
        settings = Settings(str(self.source), str(self.dest))
        engine.experience = ExperienceArchive(settings)
        engine.scan()
        engine.scan()
        previous = dict(engine.observed)
        with patch('backupstudio.catalog.os.scandir', side_effect=AssertionError('source read')), patch.object(engine.experience.tracker, 'poll', side_effect=AssertionError('log read')):
            for _ in range(5):
                engine.scan(False)
        self.assertEqual(engine.observed, previous)

    def test_large_resume_is_batched_and_finishes_without_second_toggle(self):
        path = self.sample()
        engine = BackupEngine(self.source, self.dest, stable_seconds=0)
        engine.scan(); engine.scan()
        old = engine.store
        engine.pause()
        path.unlink()
        for i in range(120):
            self.sample(name=f'new-{i}')
        now = time.monotonic() + 10
        engine.scan()
        self.assertIs(engine.store, old)
        results = []
        with patch('backupstudio.catalog.time.monotonic', return_value=now):
            for _ in range(10):
                results.append(engine.scan())
                if engine.store is not old and len(engine.store.records) == 120:
                    break
        self.assertTrue(any(result['more'] for result in results))
        self.assertEqual(len(engine.store.records), 120)
        self.assertEqual(len(old.records), 1)

    def test_tags_roundtrip_source_untouched_and_no_duplicate(self):
        for ext, codec in (('mp3', 'MP3'), ('ogg', 'Vorbis'), ('opus', 'Opus')):
            with self.subTest(ext=ext):
                source, store, record = self.record(ext, {'title': 'replace', 'album': 'fill', 'artist': 'fill', 'date': 'replace', 'comment': 'replace'})
                digest = file_hash(source)
                info = dict(name='游戏名称', description='体验描述', details_status='ready')
                change = customize_record(store, record, info)
                self.assertIsNotNone(change)
                updated = store.records[0]
                output = store.folder / updated.filename
                self.assertEqual(file_hash(source), digest)
                self.assertEqual(updated.source_sha256, digest)
                self.assertNotEqual(updated.sha256, digest)
                self.assertEqual(metadata(output)['codec'], codec)
                self.assertEqual(metadata(output)['title'], '游戏名称')
                self.assertEqual(verify_session(store.folder), (1, []))
                again, added = store.copy_source(source, metadata(source))
                self.assertFalse(added)
                self.assertEqual(again.id, updated.id)
                self.assertIsNone(customize_record(store, updated, dict(info, name='Later')))

    def test_fill_preserves_title_and_absent_experience_stays_pending(self):
        source, store, record = self.record('ogg', {'title': 'fill', 'album': 'replace'})
        audio = File(str(store.folder / record.filename))
        audio['title'] = ['Keep me']; audio.save()
        record.sha256 = file_hash(store.folder / record.filename)
        record.size = (store.folder / record.filename).stat().st_size
        store.save()
        self.assertIsNone(customize_record(store, record, {}))
        customize_record(store, record, dict(name='Game'))
        self.assertEqual(metadata(store.folder / store.records[0].filename)['title'], 'Keep me')
        self.assertFalse(pending(store.records[0]))

    def test_cover_roundtrip_and_idempotency(self):
        from PySide6.QtGui import QImage, QColor
        from mutagen.flac import Picture
        import base64
        for ext in ('mp3', 'ogg', 'opus'):
            source, store, record = self.record(ext, {'cover': 'replace'})
            image = QImage(512, 512, QImage.Format.Format_RGB32)
            image.fill(QColor('#65bea4'))
            image.save(str(store.folder / 'experience.png'))
            customize_record(store, record, dict(status='ready'))
            audio = File(str(store.folder / store.records[0].filename))
            if ext == 'mp3':
                covers = audio.tags.getall('APIC')
                self.assertEqual(len(covers), 1)
                self.assertEqual(covers[0].type, 3)
            else:
                covers = audio['metadata_block_picture']
                self.assertEqual(len(covers), 1)
                self.assertEqual(Picture(base64.b64decode(covers[0])).type, 3)
            self.assertIsNone(customize_record(store, store.records[0], dict(status='ready')))

    def test_number_survives_deletion_and_restart_and_grows_past_six(self):
        source, store, record = self.record(mode='number_game_title')
        self.assertTrue(record.filename.startswith('000001 -'))
        (store.folder / record.filename).unlink()
        store.records.clear(); store.save()
        store = SessionStore(store.folder).load()
        record, _ = store.copy_source(source, dict(metadata(source), _policy=dict(mode='number_title')))
        self.assertEqual(record.sequence, 2)
        self.assertTrue(record.filename.startswith('000002'))
        record.sequence = 1000000
        self.assertTrue(custom_name(record, {}).startswith('1000000'))

    def test_late_name_and_tag_title_keep_original_song_filename(self):
        source, store, record = self.record(fields={'title': 'replace'}, mode='game_number_title')
        record.original_title = 'Original Song'
        customize_record(store, record, dict(name='Game'))
        updated = store.records[0]
        self.assertIn('Game - 000001 - Original Song', updated.filename)
        self.assertEqual(updated.title, 'Game')
        self.assertFalse((store.folder / record.filename).exists())

    def test_tag_commit_failure_recovery_has_single_valid_output(self):
        source, store, record = self.record(fields={'title': 'replace'}, mode='game_number_title')
        with patch.object(store, 'save', side_effect=OSError('simulated disk failure')):
            with self.assertRaises(OSError):
                customize_record(store, record, dict(name='Game'))
        self.assertTrue(list(store.folder.glob('.customize-*.json')))
        reopened = SessionStore(store.folder).load()
        reopened.recover()
        self.assertEqual(verify_session(store.folder), (1, []))
        self.assertEqual(len(list(store.folder.glob('*.ogg'))), 1)
        self.assertFalse(list(store.folder.glob('.customize-*.json')))

    def test_external_edit_is_never_overwritten(self):
        source, store, record = self.record(fields={'title': 'replace'})
        target = store.folder / record.filename
        with target.open('ab') as stream:
            stream.write(b'EXTERNAL')
        before = target.read_bytes()
        with self.assertRaises(OSError):
            customize_record(store, record, dict(name='Game'))
        self.assertEqual(target.read_bytes(), before)

    def monitor(self):
        source, store, record = self.record()
        monitor = ResidualMonitor(self.root / 'residual.json', self.source, self.dest)
        stat = source.stat()
        signature = stat.st_size, stat.st_mtime_ns, stat.st_ino
        monitor.proof(source.name, signature, store, record)
        monitor.files[source.name]['first_seen'] -= 601
        monitor.boundary(dict(server_id='0', place_id='1'))
        for i in range(1, 4):
            monitor.boundary(dict(server_id=str(i), place_id='1'))
        return monitor, source, store, signature

    def test_residual_requires_genuine_boundaries_and_verified_backup(self):
        monitor, source, store, signature = self.monitor()
        self.assertEqual(len(monitor.candidates()), 1)
        monitor.boundary(dict(server_id='3', place_id='1'))
        monitor.boundary(None)
        self.assertEqual(monitor.files[source.name]['transitions'], 3)
        moved, _ = monitor.clean()
        self.assertEqual(moved, [source.name])
        self.assertFalse(source.exists())
        self.assertEqual(verify_session(store.folder), (1, []))
        self.assertEqual(len(list(self.dest.glob('.quarantine/*/*.json'))), 1)

    def test_residual_modified_source_or_invalid_backup_is_not_moved(self):
        monitor, source, store, signature = self.monitor()
        with source.open('ab') as stream:
            stream.write(b'new')
        self.assertEqual(monitor.clean()[0], [])
        self.assertTrue(source.exists())
        monitor.observe({source.name: (source.stat().st_size, source.stat().st_mtime_ns, source.stat().st_ino)})
        self.assertFalse(monitor.candidates())
        monitor, source, store, signature = self.monitor()
        (store.folder / store.records[0].filename).write_bytes(b'corrupted')
        self.assertEqual(monitor.clean()[0], [])
        self.assertTrue(source.exists())

    def test_hidden_sidecars_preserved_after_atomic_save(self):
        _, store, _ = self.record()
        unknown = store.folder / 'personal.png'
        unknown.write_bytes(b'keep')
        hide_auxiliary(store.folder, True)
        store.save()
        if os.name == 'nt':
            self.assertTrue(store.path.stat().st_file_attributes & 2)
            self.assertFalse(unknown.stat().st_file_attributes & 2)
        hide_auxiliary(store.folder, False)
        if os.name == 'nt':
            self.assertFalse(store.path.stat().st_file_attributes & 2)

    def test_new_preferences_persist_with_metadata_off_by_default(self):
        settings = Settings(str(self.source), str(self.dest))
        self.assertFalse(settings.metadata_enabled)
        self.assertFalse(settings.residual_auto)
        settings.history_days, settings.auto_scroll = 30, False
        settings.metadata_fields = dict(title='fill', album='replace', invalid='fill')
        settings.save(self.root)
        loaded = Settings.load(self.root, self.root)
        self.assertEqual(loaded.history_days, 30)
        self.assertFalse(loaded.auto_scroll)
        self.assertEqual(loaded.metadata_fields, dict(title='fill', album='replace'))

