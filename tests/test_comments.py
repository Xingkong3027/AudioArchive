from pathlib import Path
import json
import shutil
import tempfile
import unittest
from unittest.mock import patch
from mutagen import File
from mutagen.id3 import COMM
from backupstudio.comments import PARTS, compose_comment, read_comments
from backupstudio.config import Settings
from backupstudio.customization import customize_record, pending
from backupstudio.catalog import metadata, verify_session
from backupstudio.storage import SessionStore, file_hash
from backupstudio.file_options import policy
from backupstudio.i18n import configure_language


class CommentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        configure_language('zh-CN')

    def tearDown(self):
        configure_language('zh-CN')
        self.tmp.cleanup()

    def record(self, ext='ogg', mode='fill', parts=PARTS, language='en', old=None):
        source = self.root / ('source.' + ext)
        shutil.copyfile(Path(__file__).resolve().parents[1] / 'assets' / ('test-tone.' + ext), source)
        if old is not None:
            audio = File(str(source))
            if ext == 'mp3':
                if audio.tags is None:
                    audio.add_tags()
                audio.tags.add(COMM(encoding=1, lang='eng', desc='', text=[old]))
                audio.tags.add(COMM(encoding=1, lang='zho', desc='Other comment', text=['Second comment']))
            else:
                audio['comment'] = [old, 'Second comment']
            audio.save()
        store = SessionStore.create(self.root / 'backups')
        record, _ = store.copy_source(source, dict(metadata(source), _policy=dict(
            mode='date_title', fields={'comment': mode}, comment_parts=list(parts), comment_language=language)))
        return source, store, record

    def info(self):
        return dict(name='星光小镇 🌟', universe_id='200', place_id='100', server_id='old-server',
                    description=('第一行\n第二行 🙂\n' * 500) + 'THE END', details_status='ready')

    def test_full_multiline_roundtrip_all_codecs_and_languages(self):
        for ext in ('mp3', 'ogg', 'opus'):
            for language in ('zh-CN', 'en'):
                with self.subTest(ext=ext, language=language):
                    source, store, record = self.record(ext, language=language)
                    original = file_hash(source)
                    info = self.info()
                    expected, complete = compose_comment(record.options, info)
                    self.assertTrue(complete)
                    customize_record(store, record, info)
                    written = store.records[0]
                    self.assertEqual(read_comments(store.folder / written.filename), [expected])
                    self.assertIn(info['description'], expected)
                    self.assertTrue(expected.endswith('THE END'))
                    self.assertIn('Server ID: old-server' if language == 'en' else '服务器 ID：old-server', expected)
                    self.assertEqual(file_hash(source), original)
                    self.assertEqual(verify_session(store.folder), (1, []))

    def test_fill_preserves_all_existing_comments(self):
        for ext in ('mp3', 'ogg', 'opus'):
            _, store, record = self.record(ext, old='Original\nFull text')
            before = read_comments(store.folder / record.filename)
            customize_record(store, record, self.info())
            self.assertEqual(read_comments(store.folder / record.filename), before)
            self.assertFalse(pending(store.records[0]))

    def test_replace_writes_one_comment_without_duplicate_frames(self):
        for ext in ('mp3', 'ogg', 'opus'):
            _, store, record = self.record(ext, mode='replace', old='Old')
            info = self.info()
            customize_record(store, record, info)
            expected, _ = compose_comment(record.options, info)
            self.assertEqual(read_comments(store.folder / record.filename), [expected])
            self.assertIsNone(customize_record(store, store.records[0], info))

    def test_partial_ids_complete_after_restart_without_repeat_copies(self):
        for ext in ('mp3', 'ogg', 'opus'):
            _, store, record = self.record(ext)
            early = dict(universe_id='200', place_id='100', server_id='old-server')
            customize_record(store, record, early)
            self.assertIn('comment', pending(store.records[0]))
            with patch('backupstudio.customization.file_hash', side_effect=AssertionError('unchanged partial recopied')):
                self.assertIsNone(customize_record(store, store.records[0], early))
            loaded = SessionStore(store.folder).load()
            self.assertEqual(loaded.records[0].comment_state, store.records[0].comment_state)
            configure_language('zh-CN')
            info = self.info()
            customize_record(loaded, loaded.records[0], info)
            text = read_comments(loaded.folder / loaded.records[0].filename)[0]
            self.assertIn('Experience name: ', text)
            self.assertIn('Server ID: old-server', text)
            self.assertIn(info['description'], text)
            self.assertFalse(pending(loaded.records[0]))

    def test_only_ids_dont_wait_for_api(self):
        _, store, record = self.record(parts=['place_id', 'server_id'])
        customize_record(store, record, dict(place_id='100', server_id='server'))
        self.assertFalse(pending(store.records[0]))
        self.assertEqual(read_comments(store.folder / record.filename), ['Place ID: 100\nServer ID: server'])

    def test_no_selected_content_or_empty_description_does_not_erase(self):
        for parts in ([], ['description']):
            _, store, record = self.record(parts=parts, mode='replace', old='Keep')
            original = (store.folder / record.filename).read_bytes()
            customize_record(store, record, dict(details_status='ready', description=''))
            self.assertEqual((store.folder / record.filename).read_bytes(), original)
            self.assertFalse(pending(store.records[0]))

    def test_legacy_pending_records_keep_description_only(self):
        _, store, record = self.record()
        record.options.pop('comment_parts')
        info = self.info()
        customize_record(store, record, info)
        self.assertEqual(read_comments(store.folder / record.filename), [info['description']])

    def test_external_comment_edit_cannot_be_overwritten_by_completion(self):
        _, store, record = self.record()
        customize_record(store, record, dict(place_id='100'))
        record = store.records[0]
        path = store.folder / record.filename
        audio = File(str(path)); audio['comment'] = ['User edited']; audio.save()
        original = path.read_bytes()
        with self.assertRaises(OSError):
            customize_record(store, record, self.info())
        self.assertEqual(path.read_bytes(), original)
        # Even if an external tool updates the whole-file proof, comment ownership
        # prevents replacing the user's text with a later API result.
        record.sha256 = file_hash(path)
        customize_record(store, record, self.info())
        self.assertEqual(read_comments(path), ['User edited'])
        self.assertFalse(pending(store.records[0]))

    def test_failed_readback_leaves_original_file_and_comment_state(self):
        _, store, record = self.record()
        path = store.folder / record.filename
        original = path.read_bytes()
        from backupstudio.comments import comment_values
        calls = 0
        def broken(audio):
            nonlocal calls
            calls += 1
            return comment_values(audio) if calls == 1 else ['Truncated']
        with patch('backupstudio.comments.comment_values', side_effect=broken):
            with self.assertRaises(ValueError):
                customize_record(store, record, self.info())
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(record.comment_state, {})
        self.assertFalse(list(store.folder.glob('.tag-*')))

    def test_partial_comment_commit_recovers_ownership_after_index_save_failure(self):
        _, store, record = self.record()
        with patch.object(store, 'save', side_effect=OSError('simulated index save failure')):
            with self.assertRaises(OSError):
                customize_record(store, record, dict(place_id='100', server_id='old-server'))
        self.assertTrue(list(store.folder.glob('.customize-*.json')))
        loaded = SessionStore(store.folder).load()
        loaded.recover()
        self.assertTrue(loaded.records[0].comment_state.get('written_hash'))
        self.assertEqual(verify_session(loaded.folder), (1, []))
        self.assertFalse(list(store.folder.glob('.customize-*.json')))
        customize_record(loaded, loaded.records[0], self.info())
        self.assertEqual(read_comments(loaded.folder / loaded.records[0].filename),
                         [compose_comment(loaded.records[0].options, self.info())[0]])

    def test_old_preferences_migrate_and_new_preferences_persist(self):
        (self.root / 'settings.json').write_text(json.dumps(dict(metadata_enabled=True, metadata_fields={'comment': 'replace'})))
        loaded = Settings.load(self.root, self.root)
        self.assertEqual(loaded.comment_parts, ['description'])
        self.assertTrue(loaded.backup_auto_start)
        self.assertEqual(loaded.metadata_fields['comment'], 'replace')
        loaded.backup_auto_start = False
        loaded.comment_parts = ['server_id', 'name', 'invalid', 'name']
        loaded.save(self.root)
        again = Settings.load(self.root, self.root)
        self.assertFalse(again.backup_auto_start)
        self.assertEqual(again.comment_parts, ['name', 'server_id'])

    def test_policy_snapshots_actual_interface_language_and_suboptions(self):
        settings = Settings('', '', ui_language='zh-CN', comment_parts=['name'])
        configure_language('en')
        value = policy(settings)
        settings.comment_parts.append('description')
        configure_language('zh-CN')
        self.assertEqual(value['comment_parts'], ['name'])
        self.assertEqual(value['comment_language'], 'en')

    def test_nul_is_removed_and_line_endings_are_normalized(self):
        text, complete = compose_comment(dict(comment_parts=['description'], comment_language='en'),
                                         dict(description='One\r\nTwo\x00\rThree', details_status='ready'))
        self.assertTrue(complete)
        self.assertEqual(text, 'Experience description:\nOne\nTwo\nThree')
