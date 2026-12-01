from dataclasses import asdict, replace
import base64
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import miniaudio
from mutagen import File
from mutagen.id3 import TIT2, TALB, TPE1, COMM, APIC, TXXX, TDRC
from backupstudio.catalog import metadata, verify_session, rebuild_index
from backupstudio.storage import SessionStore, atomic_json, file_hash
from backupstudio.customization import customize_record, pending, recover_customizations
from backupstudio.exporting import create_metadata_backup, supplement_batch, export_bundle
from backupstudio.metadata_restore import (capture_original, extract_tags, read_snapshot,
    snapshot_path, restore_batch, legacy_candidates, mp3_bounds)
from backupstudio.cache import AudioCache
from backupstudio.renaming import rename_batch


class MetadataRestoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.store = SessionStore.create(self.root / 'archive')
        self.info = dict(name='体验名称', description='完整简介\nsecond line', server_id='server', place_id='1', universe_id='2')
        atomic_json(self.store.folder / 'experience.json', dict(self.info, session_id=self.store.session_id))
        (self.store.folder/'experience.png').write_bytes(base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aZusAAAAASUVORK5CYII='))

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, ext='ogg', tagged=True):
        path = self.root / ('source-' + str(len(self.store.records)) + '.' + ext)
        shutil.copyfile(Path(__file__).resolve().parents[1] / 'assets' / ('test-tone.' + ext), path)
        if tagged:
            audio = File(str(path))
            if ext == 'mp3':
                audio.tags.add(TIT2(encoding=3, text=['原歌名']))
                audio.tags.add(TALB(encoding=3, text=['Original album']))
                audio.tags.add(TPE1(encoding=3, text=['Original artist']))
                audio.tags.add(TDRC(encoding=3, text=['2020-01-01']))
                audio.tags.add(COMM(encoding=3, lang='eng', desc='old', text=['原注释\n完整描述 🙂']))
                audio.tags.add(TXXX(encoding=3, desc='PRIVATE', text=['Keep me']))
                audio.tags.add(APIC(encoding=3, mime='image/png', type=3, desc='old cover', data=b'original-picture'))
                audio.save(v2_version=4, v1=2)
            else:
                audio.tags.update(dict(title=['原歌名'], album=['Original album'], artist=['Original artist'],
                    date=['2020-01-01'], comment=['原注释\n完整描述 🙂', 'second comment'], private=['Keep me']))
                from mutagen.flac import Picture
                image=Picture(); image.type=3; image.mime='image/png'; image.data=b'original-picture'
                audio.tags['metadata_block_picture']=[base64.b64encode(image.write()).decode('ascii')]
                audio.save()
        record, _ = self.store.copy_source(path, dict(metadata(path), _policy=dict(mode='number_title', fields={})))
        return record, path

    def policy(self):
        return dict(fields=dict(album='replace', title='replace', artist='replace', date='replace', comment='append',cover='replace'),
                    comment_parts=['name', 'description'], comment_language='en')

    def supplement(self, records):
        return supplement_batch(self.store, [r.id for r in records], self.policy(), create_metadata_backup(self.store))

    def restore(self, records, **kwargs):
        return restore_batch(self.store, [r.id for r in records], create_metadata_backup(self.store), **kwargs)

    def audio_content(self, path, ext):
        if ext != 'opus':
            # miniaudio's file API does not accept all Unicode Windows paths.
            return bytes(miniaudio.decode(path.read_bytes()).samples)
        # Opus is not decoded by miniaudio: compare the original encoded audio
        # packets, excluding the comment packet that mutagen is allowed to edit.
        data=path.read_bytes(); pos=0; packet=bytearray(); packets=[]
        while pos<len(data):
            self.assertEqual(data[pos:pos+4],b'OggS')
            count=data[pos+26]; sizes=data[pos+27:pos+27+count]
            offset=pos+27+count
            for length in sizes:
                packet.extend(data[offset:offset+length]); offset+=length
                if length<255:
                    if not packet.startswith(b'OpusTags'): packets.append(bytes(packet))
                    packet.clear()
            pos=offset
        return packets

    def test_roundtrip_original_tags_and_decoded_audio_for_all_supported_codecs(self):
        for ext in ('mp3', 'ogg', 'opus'):
            with self.subTest(ext=ext):
                record, original = self.add(ext)
                tags = extract_tags(original)
                samples = self.audio_content(original,ext)
                name, backed, stamp, sequence = record.filename, record.backed_at, record.name_stamp, record.sequence
                result=self.supplement([record]); self.assertEqual(len(result['changes']),1)
                changed=self.store.records[-1]; self.assertNotEqual(extract_tags(self.store.folder/name),tags)
                result=self.restore([changed]); self.assertEqual(len(result['changes']),1, result)
                updated=self.store.records[-1]
                self.assertEqual(extract_tags(self.store.folder/name), tags)
                self.assertEqual(self.audio_content(self.store.folder/name,ext),samples)
                self.assertEqual((updated.filename,updated.backed_at,updated.name_stamp,updated.sequence),(name,backed,stamp,sequence))
                self.assertEqual(updated.options['fields'],{}); self.assertTrue(updated.metadata_restored_at)
                self.assertEqual(updated.source_sha256,record.source_sha256)
                self.assertEqual(verify_session(self.store.folder),(len(self.store.records),[]))

    def test_immutable_baseline_across_repeated_edits_and_manual_rename(self):
        record, original=self.add(); original_tags=extract_tags(original)
        self.supplement([record]); snapshot=snapshot_path(self.store.folder,record).read_bytes()
        current=self.store.records[0]
        renamed=replace(current,filename='My chosen name.ogg',manual_name=True,manual_named_at='manual-time')
        rename_batch(self.store,[current.id],{current.id:renamed})
        self.supplement([self.store.records[0]])
        self.assertEqual(snapshot_path(self.store.folder,record).read_bytes(),snapshot)
        result=self.restore([self.store.records[0]])
        self.assertEqual(len(result['changes']),1)
        self.assertEqual(extract_tags(self.store.folder/'My chosen name.ogg'),original_tags)
        self.assertTrue(self.store.records[0].manual_name)
        self.assertEqual(self.store.records[0].manual_named_at,'manual-time')

    def test_automatic_tags_capture_original_and_restoration_stops_rewrite(self):
        record, original=self.add()
        record.options['fields']={'title':'replace'}; self.store.save()
        customize_record(self.store,record,self.info)
        self.assertIsNotNone(read_snapshot(self.store.folder,self.store.records[0]))
        self.restore([self.store.records[0]])
        restored=self.store.records[0]
        self.assertFalse(pending(restored))
        self.assertIsNone(customize_record(self.store,restored,dict(name='Changed game')))
        self.assertEqual(extract_tags(self.store.folder/restored.filename),extract_tags(original))

    def test_no_tags_restores_absence_instead_of_invented_values(self):
        record,path=self.add('mp3',False)
        from mutagen.id3 import delete
        delete(str(path)); record=self.store.records[0]
        # Recreate this backup from the actually untagged source.
        (self.store.folder/record.filename).write_bytes(path.read_bytes())
        record.sha256=record.source_sha256=file_hash(path); self.store.save()
        self.supplement([record]); self.restore([self.store.records[0]])
        self.assertIsNone(File(str(self.store.folder/record.filename)).tags)

    def test_multi_select_skips_missing_and_leaves_other_audio_untouched(self):
        first,_=self.add(); second,_=self.add(); third,_=self.add()
        self.supplement([first]); untouched=(self.store.folder/third.filename).read_bytes()
        result=self.restore([self.store.records[0],second])
        self.assertEqual(len(result['changes']),1); self.assertEqual(result['skipped'],1)
        self.assertIn('没有保存',result['warnings'][0])
        self.assertEqual((self.store.folder/third.filename).read_bytes(),untouched)

    def test_corrupt_snapshot_and_external_edits_never_overwrite_current_audio(self):
        record,_=self.add(); self.supplement([record]); record=self.store.records[0]
        file=self.store.folder/record.filename; original=file.read_bytes()
        path=snapshot_path(self.store.folder,record); data=json.loads(path.read_text('utf-8'))
        data['tags']['vendor']='corrupt'; atomic_json(path,data)
        result=self.restore([record]); self.assertEqual(result['skipped'],1); self.assertEqual(file.read_bytes(),original)
        path.unlink(); capture_original(self.store.folder,record,file)
        file.write_bytes(b'external change')
        result=self.restore([record]); self.assertEqual(result['skipped'],1); self.assertEqual(file.read_bytes(),b'external change')

    def test_old_recovery_copy_survives_rename_and_is_verified(self):
        record,original=self.add(); tags=extract_tags(original)
        self.supplement([record]); snapshot_path(self.store.folder,record).unlink()
        current=self.store.records[0]; new=replace(current,filename='Legacy renamed.ogg')
        rename_batch(self.store,[current.id],{current.id:new})
        legacy=legacy_candidates(self.store,[record.id])
        result=self.restore([self.store.records[0]],legacy=legacy)
        self.assertEqual(len(result['changes']),1,result)
        self.assertEqual(extract_tags(self.store.folder/new.filename),tags)
        self.assertEqual(read_snapshot(self.store.folder,self.store.records[0])['origin'],'legacy')

    def test_old_original_cache_is_pinned_and_authenticated(self):
        record,original=self.add(); cache=AudioCache(self.root/'cache')
        with cache.acquire(original): pass
        self.supplement([record]); snapshot_path(self.store.folder,record).unlink()
        result=self.restore([self.store.records[0]],audio_cache=cache)
        self.assertEqual(len(result['changes']),1,result); self.assertFalse(cache.pins)
        self.assertEqual(read_snapshot(self.store.folder,self.store.records[0])['origin'],'source-cache')

    def test_cancel_after_first_commit_reports_the_committed_change(self):
        first,_=self.add(); second,_=self.add(); self.supplement([first,second])
        backup=create_metadata_backup(self.store)
        actual=recover_customizations; stop=[False]
        def commit(store):
            actual(store); stop[0]=True
        with patch('backupstudio.customization.recover_customizations',commit):
            result=restore_batch(self.store,[first.id,second.id],backup,cancelled=lambda:stop[0])
        self.assertEqual(len(result['changes']),1); self.assertTrue(result.get('error'))
        self.assertTrue(self.store.records[0].metadata_restored_at); self.assertFalse(self.store.records[1].metadata_restored_at)
        self.assertEqual(verify_session(self.store.folder),(2,[]))

    def test_durable_restore_journal_finishes_after_interruption(self):
        record,original=self.add(); self.supplement([record]); current=self.store.records[0]
        with patch('backupstudio.customization.recover_customizations',side_effect=OSError('simulated interruption')):
            result=self.restore([current])
        self.assertIn('simulated',result['error']); self.assertTrue(list(self.store.folder.glob('.customize-*')))
        reopened=SessionStore(self.store.folder).load(); reopened.recover()
        self.assertEqual(extract_tags(reopened.folder/reopened.records[0].filename),extract_tags(original))
        self.assertTrue(reopened.records[0].metadata_restored_at)
        self.assertEqual(verify_session(reopened.folder),(1,[]))

    def test_json_export_keeps_portable_original_tags(self):
        record,original=self.add(); self.supplement([record]); current=self.store.records[0]
        destination=self.root/'exports'; destination.mkdir()
        before=(self.store.folder/current.filename).read_bytes()
        result=export_bundle(self.store,[current],destination,dict(json=True,tags=self.policy(),rename=True,rename_mode='number_title'))
        exported=SessionStore(Path(result['folder'])).load()
        restored=restore_batch(exported,[current.id],create_metadata_backup(exported))
        self.assertEqual(len(restored['changes']),1,restored)
        self.assertEqual(extract_tags(exported.folder/exported.records[0].filename),extract_tags(original))
        self.assertEqual((self.store.folder/current.filename).read_bytes(),before)

    def test_rebuild_keeps_restore_marker_and_disabled_automatic_tags(self):
        record,_=self.add(); self.supplement([record]); self.restore([self.store.records[0]])
        stamp=self.store.records[0].metadata_restored_at
        restored=rebuild_index(self.store.folder)
        self.assertEqual(restored.records[0].metadata_restored_at,stamp)
        self.assertEqual(restored.records[0].options['fields'],{})
        self.assertIsNotNone(read_snapshot(restored.folder,restored.records[0]))

    def test_corrupt_original_cache_is_not_used_as_recovery(self):
        record,original=self.add(); cache=AudioCache(self.root/'cache')
        with cache.acquire(original) as lease: blob=lease.path
        self.supplement([record]); snapshot_path(self.store.folder,record).unlink()
        current=self.store.records[0]; before=(self.store.folder/current.filename).read_bytes()
        blob.write_bytes(b'corrupt cached audio')
        result=self.restore([current],audio_cache=cache)
        self.assertEqual(result['skipped'],1); self.assertFalse(cache.pins)
        self.assertEqual((self.store.folder/current.filename).read_bytes(),before)


if __name__=='__main__':
    unittest.main()
