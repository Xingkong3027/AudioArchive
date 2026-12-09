from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from mutagen import File, id3
from mutagen.flac import Picture
import soundfile as sf

from backupstudio.audio_transcode import FORMATS, read_audio_tags
from backupstudio.catalog import metadata, verify_session
from backupstudio.exporting import export_bundle
from backupstudio.shared import SharedLibrary
from backupstudio.storage import SessionStore, atomic_json, file_hash


PNG = bytes.fromhex('89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de'
                    '0000000c49444154789c63606060000000040001f61738550000000049454e44ae426082')


class ConversionTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.source = self.root / 'source.mp3'
        shutil.copyfile(Path(__file__).resolve().parents[1] / 'assets/test-tone.mp3', self.source)
        audio = File(self.source)
        audio.add_tags() if audio.tags is None else audio.tags.clear()
        audio.tags.add(id3.TIT2(encoding=3, text=['旧标题']))
        audio.tags.add(id3.TALB(encoding=3, text=['旧专辑']))
        audio.tags.add(id3.TPE1(encoding=3, text=['歌手 A', '歌手 B']))
        audio.tags.add(id3.TXXX(encoding=3, desc='Probe', text=['一', 'two']))
        audio.tags.add(id3.COMM(encoding=3, lang='eng', desc='', text=['旧注释']))
        audio.tags.add(id3.APIC(encoding=3, mime='image/png', type=0, desc='', data=PNG))
        audio.save(v2_version=4)
        self.store = SessionStore.create(self.root / 'archive')
        self.record, _ = self.store.copy_source(self.source, metadata(self.source))
        atomic_json(self.store.folder / 'experience.json', {
            'version': 1, 'session_id': self.store.session_id, 'name': '新专辑',
            'description': '新注释', 'details_status': 'ready',
        })
        (self.store.folder / 'experience.png').write_bytes(PNG)
        self.output = self.root / 'output'
        self.output.mkdir()

    def options(self, target, mode='always', **fields):
        return dict(conversion_mode=mode, target_format=target, preserve_source_tags=True,
                    json=True, tags=dict(fields=fields, comment_parts=['description'], comment_language='zh-CN'))

    def test_reencode_four_formats_and_apply_second_metadata_pass(self):
        for target, (fmt, subtype, extension) in FORMATS.items():
            with self.subTest(target=target):
                issues = []
                result = export_bundle(self.store, [self.record], self.output,
                                       self.options(target, album='replace', title='fill', comment='append', cover='replace'),
                                       issues=issues)
                self.assertFalse(issues)
                output = Path(result['paths'][0])
                self.assertEqual(output.suffix, extension)
                info = sf.info(output)
                self.assertEqual((info.format, info.subtype), (fmt, subtype))
                tags = read_audio_tags(output)
                self.assertEqual(tags.fields['album'], ['新专辑'])
                self.assertEqual(tags.fields['title'], ['旧标题'])
                self.assertEqual(tags.fields['artist'], ['歌手 A', '歌手 B'])
                self.assertEqual(tags.fields['probe'], ['一', 'two'])
                self.assertEqual(tags.fields['comment'], ['旧注释\n\n体验描述：\n新注释'])
                self.assertEqual([picture.type for picture in tags.pictures], [3])
                record = SessionStore(output.parent).load().records[0]
                self.assertEqual(record.options['export_source_sha256'], self.record.sha256)
                self.assertEqual(record.sha256, file_hash(output))
                self.assertEqual((record.sample_rate, record.size), (info.samplerate, output.stat().st_size))
                self.assertEqual(verify_session(output.parent), (1, []))
        self.assertEqual(file_hash(self.store.folder / self.record.filename), self.record.sha256)

    def test_skip_matching_codec_and_fix_cover_without_reencoding(self):
        result = export_bundle(self.store, [self.record], self.output, self.options('mp3', 'different'))
        self.assertEqual(file_hash(Path(result['paths'][0])), self.record.sha256)
        result = export_bundle(self.store, [self.record], self.output, self.options('mp3', 'keep', cover='replace'))
        tags = read_audio_tags(result['paths'][0])
        self.assertEqual([picture.type for picture in tags.pictures], [3])

    def test_failed_item_does_not_publish_partial_audio_or_discard_successes(self):
        missing, _ = self.store.copy_source(self.source, metadata(self.source), source_name='missing.mp3')
        source = self.store.folder / missing.filename
        source.unlink()
        issues = []
        result = export_bundle(self.store, [missing, self.record], self.output, self.options('flac'), issues=issues)
        self.assertEqual(result['count'], 1)
        self.assertEqual(len(issues), 1)
        self.assertTrue(issues[0]['failed'])
        self.assertEqual(issues[0]['source'], str(source))
        self.assertEqual(verify_session(result['folder']), (1, []))

    def test_shared_library_conversion_keeps_original_and_uses_same_progress_contract(self):
        library = SharedLibrary(self.root / 'shared')
        identity = file_hash(self.source)
        with library.transaction() as data:
            library.ensure_audio(data, self.source, identity, self.source.name, '2026-12-09', lambda: False)
        view = library.view()
        progress, issues = [], []
        paths, warnings = library.export(view, view.records, self.output, 'hash', {}, lambda: False,
                                         options=self.options('flac'), progress=progress.append, issues=issues)
        self.assertFalse(issues or warnings)
        path = Path(paths[0])
        self.assertEqual(sf.info(path).format, 'FLAC')
        self.assertEqual(read_audio_tags(path).fields['title'], ['旧标题'])
        self.assertEqual(progress[-1], (1, 1))
        self.assertEqual(file_hash(library.audio / view.records[0].filename), identity)

