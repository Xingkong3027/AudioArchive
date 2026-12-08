from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import struct
import unittest
import wave

from backupstudio.audio import PlaybackFrames
from backupstudio.history_loader import stream_history
from backupstudio.history_maintenance import delete_shared_experience, purge_session, retire_session, storage_usage
from backupstudio.shared import SharedLibrary
from backupstudio.shared_diagnostics import inspect_library, repair_library
from backupstudio.storage import SessionStore, atomic_json, file_hash


def tone(path, value):
    with wave.open(str(path), 'wb') as wav:
        wav.setparams((2, 2, 44100, 0, 'NONE', 'not compressed'))
        wav.writeframes(struct.pack('<hhhhhh', value, value, value + 1, value + 1, value + 2, value + 2))
    return path


class HistoryMaintenanceTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.stop = lambda: False

    def library(self):
        library = SharedLibrary(self.root)
        first, second = (tone(self.root / f'{n}.wav', n) for n in (100, 200))
        first_hash, second_hash = file_hash(first), file_hash(second)
        with library.transaction() as data:
            a = library.experience(data, 'U10', {})
            b = library.experience(data, 'U20', {})
            for path, digest in ((first, first_hash), (second, second_hash)):
                library.ensure_audio(data, path, digest, path.name, '2026-12-08', self.stop)
                library.link(a, digest, '2026-12-08', path.name)
            library.link(b, second_hash, '2026-12-08', second.name)
            a['playlists']['favorites'] = dict(number=1, name='Favorites', color='#abcdef', members=[first_hash, second_hash])
        return library, first_hash, second_hash

    def test_date_and_experience_limits_are_independent(self):
        recent = datetime.now().astimezone()
        older = recent - timedelta(days=60)
        for when in (recent, older):
            (self.root / when.date().isoformat() / '10-00-00').mkdir(parents=True)
        for key, when in (('U20', recent), ('U99', older)):
            folder = self.root / 'Experiences' / key
            folder.mkdir(parents=True)
            atomic_json(folder / '.library-summary.json', {'last_activity': when.timestamp()})
        collected = []
        stream_history(self.root, collected.extend, days=7, experience_limit=1)
        self.assertEqual({Path(row['folder']).parent.name for row in collected if row['kind'] == 'time'},
                         {recent.date().isoformat()})
        self.assertEqual({Path(row['folder']).name for row in collected if row['kind'] == 'experience'}, {'U20'})
        collected.clear()
        stream_history(self.root, collected.extend, days=7, experience_limit=0)
        self.assertIn('U99', {Path(row['folder']).name for row in collected})

        library, first, second = self.library()
        with library.transaction() as data:
            for key, digest, when in (('U10', first, recent), ('U20', second, older)):
                visit = dict(key=key, audio={digest: when.isoformat()}, started_at=when.isoformat())
                data['visits'][key] = visit
        rows = library.history_entries(7, experience_limit=1)
        self.assertEqual({row['shared_scope'] for row in rows}, {('', ''), ('U10', ''), ('U10', 'U10')})
        rows = library.history_entries(0, experience_limit=1)
        self.assertIn(('U20', 'U20'), {row['shared_scope'] for row in rows})
        self.assertNotIn(('U20', ''), {row['shared_scope'] for row in rows})
        rows = library.history_entries(7)
        self.assertIn(('U20', ''), {row['shared_scope'] for row in rows})
        self.assertNotIn(('U20', 'U20'), {row['shared_scope'] for row in rows})

    def test_decoder_fills_across_loop_boundary_without_padding(self):
        path = tone(self.root / 'short.wav', 1024)
        player = PlaybackFrames(path, None, 44100)
        try:
            reference = player.fill(3, False)
            self.assertEqual(len(reference), 12)
            player.seek(2)
            self.assertEqual(player.fill(8, True), reference[8:] + reference * 2 + reference[:4])
            self.assertEqual(player.position, 1)
        finally:
            player.close()

    def test_shared_deletion_modes_and_active_conflict(self):
        library, exclusive, common = self.library()
        folder = library.experience_folder('U10')
        folder.mkdir(parents=True)
        (folder / 'experience.png').write_bytes(b'cover')
        delete_shared_experience(library, 'U10', 'art', self.stop)
        self.assertFalse((folder / 'experience.png').exists())
        self.assertFalse(library.reload()['experiences']['U10']['playlists'])
        self.assertEqual(len(library.reload()['audio']), 2)
        with self.assertRaises(ValueError):
            delete_shared_experience(library, 'U10', 'all', self.stop, active_key='U20')
        delete_shared_experience(library, 'U10', 'exclusive', self.stop)
        self.assertFalse((library.audio / (exclusive + '.wav')).exists())
        self.assertIn(common, library.reload()['experiences']['U10']['links'])
        self.assertIn(common, library.reload()['experiences']['U20']['links'])
        delete_shared_experience(library, 'U10', 'all', self.stop)
        self.assertFalse((library.audio / (common + '.wav')).exists())
        self.assertFalse(library.reload()['experiences']['U20']['links'])

    def test_repair_recovers_verified_orphan_but_not_changed_bytes(self):
        library, first, _ = self.library()
        with library.transaction() as data:
            data['audio'].pop(first)
        invalid = library.audio / ('f' * 64 + '.wav')
        invalid.write_bytes(b'bad file')
        report = inspect_library(library, self.stop, lambda _: None)
        self.assertEqual(set(report['recoverable']), {first})
        self.assertEqual(repair_library(library, self.stop, lambda _: None), 1)
        self.assertTrue(invalid.exists())
        self.assertIn(first, library.reload()['audio'])
        self.assertIn(first, library.reload()['experiences']['U10']['links'])
        self.assertEqual(len(list(library.root.glob('.index-before-diagnostics-*.json'))), 1)

    def test_session_retirement_validates_identity_and_root(self):
        store = SessionStore.create(self.root)
        original = self.root / 'not-a-session'
        original.mkdir()
        with self.assertRaises(ValueError):
            retire_session(self.root, original, None, self.stop)
        with self.assertRaises(ValueError):
            retire_session(self.root, store.folder, 'different-id', self.stop)
        usage = storage_usage(self.root, self.stop)
        self.assertGreater(usage[0], 0)
        removed = retire_session(self.root, store.folder, store.session_id, self.stop)
        self.assertFalse(store.folder.exists())
        self.assertEqual(purge_session(removed), '')
        self.assertFalse(removed.exists())
