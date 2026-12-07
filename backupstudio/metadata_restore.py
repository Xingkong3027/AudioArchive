"""Immutable tag snapshots and journaled metadata-only restoration.

Snapshots contain tags, not another copy of the audio stream. They are keyed by
stable record IDs, so manual names and sequence renumbering cannot break them.
"""
import base64
from dataclasses import asdict, replace
import hashlib
import json
import os
from pathlib import Path
import uuid
from mutagen import File
from mutagen.mp3 import MP3
from mutagen.oggvorbis import OggVorbis
from mutagen.oggopus import OggOpus
from .storage import atomic_json, file_hash, safe_name, timestamp
from .file_options import set_hidden
from .i18n import tr


def snapshot_path(folder, record):
    if not safe_name(record.id):
        raise ValueError(tr('元数据恢复记录无效。'))
    root = Path(folder) / '.metadata-original'
    path = root / (record.id + '.json')
    if root.is_symlink() or path.is_symlink():
        raise ValueError(tr('元数据恢复记录无效。'))
    return path


def mp3_bounds(path):
    """Bound just ID3v2 / ID3v1, preserving other audio and embedded data."""
    size = Path(path).stat().st_size
    start, end = 0, size
    with open(path, 'rb') as stream:
        header = stream.read(10)
        if header.startswith(b'ID3'):
            if len(header) != 10 or any(v & 128 for v in header[6:10]):
                raise ValueError(tr('元数据恢复记录无效。'))
            start = 10 + sum(v << shift for v, shift in zip(header[6:10], (21, 14, 7, 0)))
            if start > size:
                raise ValueError(tr('元数据恢复记录无效。'))
            # Some v2.4 writers append a footer after the declared tag data.
            if header[3] == 4 and header[5] & 16:
                stream.seek(start)
                if stream.read(3) == b'3DI':
                    start += 10
        if size >= 128:
            stream.seek(size - 128)
            if stream.read(3) == b'TAG':
                end -= 128
    if start > end:
        raise ValueError(tr('元数据恢复记录无效。'))
    return start, end


def extract_tags(path):
    audio = File(str(path))
    if isinstance(audio, MP3):
        start, end = mp3_bounds(path)
        with open(path, 'rb') as stream:
            prefix = stream.read(start)
            stream.seek(end); tail = stream.read()
        return dict(codec='MP3', prefix=base64.b64encode(prefix).decode('ascii'),
                    tail=base64.b64encode(tail).decode('ascii'))
    if isinstance(audio, (OggVorbis, OggOpus)):
        values = {}
        for key, value in audio.tags or ():
            values.setdefault(key.lower(), []).append(value)
        return dict(codec=type(audio).__name__, values=values, vendor=getattr(audio.tags, 'vendor', ''))
    return None


def payload_hash(tags):
    return hashlib.sha256(json.dumps(tags, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode('utf-8')).hexdigest()


def read_snapshot(folder, record):
    path = snapshot_path(folder, record)
    if not path.exists():
        return None
    data = json.loads(path.read_text('utf-8'))
    if (not isinstance(data, dict) or data.get('version') != 1 or data.get('record_id') != record.id
            or data.get('source_sha256') != (record.source_sha256 or record.sha256)
            or not isinstance(data.get('tags'), dict)
            or payload_hash(data['tags']) != data.get('tags_hash')):
        raise ValueError(tr('元数据恢复记录无效。'))
    return data


def capture_original(folder, record, verified_path, cancelled=lambda: False, origin='original'):
    """First snapshot wins; a corrupt existing snapshot is never overwritten."""
    saved = read_snapshot(folder, record)
    if saved is not None:
        return saved
    if cancelled():
        raise InterruptedError(tr('操作已取消'))
    tags = extract_tags(verified_path)
    if tags is None:
        return None
    data = dict(version=1, record_id=record.id, source_sha256=record.source_sha256 or record.sha256,
                created_at=timestamp(), origin=origin, tags=tags, tags_hash=payload_hash(tags))
    path = snapshot_path(folder, record)
    atomic_json(path, data)
    set_hidden(path.parent, True)
    return data


def copy_snapshot(source_folder, source_record, target_folder, target_record):
    data = read_snapshot(source_folder, source_record)
    if data is not None and read_snapshot(target_folder, target_record) is None:
        data = dict(data, record_id=target_record.id,
                    source_sha256=target_record.source_sha256 or target_record.sha256)
        path = snapshot_path(target_folder, target_record)
        atomic_json(path, data); set_hidden(path.parent, True)


def legacy_candidates(store, ids, cancelled=lambda: False):
    """Index old recovery copies once, using ID + original content identity."""
    ids = set(ids)
    selected = {r.id: r for r in store.records if r.id in ids}
    result = {}
    for folder in sorted(store.folder.glob('.metadata-before-*')):
        if cancelled():
            raise InterruptedError(tr('操作已取消'))
        if not folder.is_dir() or folder.is_symlink():
            continue
        path = folder / 'index.json'
        try:
            if path.is_symlink():
                continue
            index = json.loads(path.read_text('utf-8'))
            if index.get('session_id') != store.session_id:
                continue
            for saved in index.get('files', []):
                record = selected.get(saved.get('id'))
                if record is None or not safe_name(saved.get('filename', '')):
                    continue
                identity = saved.get('source_sha256') or saved.get('sha256')
                if identity != (record.source_sha256 or record.sha256):
                    continue
                audio = folder / saved['filename']
                if audio.is_file() and not audio.is_symlink():
                    result.setdefault(record.id, []).append((audio, saved.get('sha256', '')))
        except (ValueError, OSError, TypeError, AttributeError):
            continue
    return result


def write_tags(path, tags, cancelled, *, padding=None):
    current = File(str(path))
    if isinstance(current, MP3) and tags.get('codec') == 'MP3':
        prefix = base64.b64decode(tags['prefix'], validate=True)
        tail = base64.b64decode(tags['tail'], validate=True)
        if (prefix and not prefix.startswith(b'ID3')) or (tail and (len(tail) != 128 or not tail.startswith(b'TAG'))):
            raise ValueError(tr('元数据恢复记录无效。'))
        start, end = mp3_bounds(path)
        temporary = Path(path).with_name('.restore-tags-' + uuid.uuid4().hex + '.part')
        try:
            with open(path, 'rb') as src, temporary.open('xb') as dest:
                dest.write(prefix); src.seek(start); remaining = end - start
                while remaining:
                    if cancelled():
                        raise InterruptedError(tr('操作已取消'))
                    chunk = src.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ValueError(tr('元数据恢复记录无效。'))
                    dest.write(chunk); remaining -= len(chunk)
                dest.write(tail); dest.flush(); os.fsync(dest.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    elif isinstance(current, (OggVorbis, OggOpus)) and type(current).__name__ == tags.get('codec'):
        values = tags.get('values')
        if not isinstance(values, dict) or any(not isinstance(k, str) or not isinstance(v, list)
                or any(not isinstance(item, str) for item in v) for k, v in values.items()):
            raise ValueError(tr('元数据恢复记录无效。'))
        current.tags.clear(); current.tags.update(values)
        current.tags.vendor = tags.get('vendor', '')
        current.save(padding=None if padding is None else lambda _: padding)
    else:
        raise ValueError(tr('此音频不支持元数据还原。'))
    if extract_tags(path) != tags:
        raise ValueError(tr('元数据还原验证失败，原文件已保留。'))


def restore_batch(store, ids, backup, legacy=None, cancelled=lambda: False, audio_cache=None):
    from .exporting import copy_verified
    from .customization import recover_customizations
    from .catalog import metadata
    changes, warnings, skipped = [], [], 0
    records = {r.id: r for r in store.records}
    for rid in ids:
        if cancelled():
            # Return committed changes even when the remaining batch is cancelled.
            return dict(changes=changes, warnings=warnings, skipped=skipped, error=tr('操作已取消'))
        record = records.get(rid)
        if record is None:
            warnings.append(tr('音频记录已变化，已跳过。')); skipped += 1; continue
        source = store.folder / record.filename
        temporary = store.folder / ('.tag-' + uuid.uuid4().hex + source.suffix)
        journal = store.folder / ('.customize-' + record.id + '.json')
        try:
            data = read_snapshot(store.folder, record)
            if data is None and audio_cache and record.source_sha256:
                # Older automatic edits may still have an authenticated original
                # in the playback cache. Pin it before reading so pruning cannot
                # remove it halfway through extracting tags.
                lease = None
                try:
                    lease = audio_cache.pin(audio_cache.blobs / (record.source_sha256 + '.audio'), cancelled)
                except (OSError, ValueError):
                    pass
                if lease:
                    with lease:
                        data = capture_original(store.folder, record, lease.path, cancelled, origin='source-cache')
            if data is None and legacy and rid in legacy:
                for old, digest in legacy[rid]:
                    if digest and not old.is_symlink() and file_hash(old, cancelled) == digest:
                        data = capture_original(store.folder, record, old, cancelled, origin='legacy')
                        if data is not None:
                            break
                if data is None:
                    raise ValueError(tr('旧版元数据恢复副本校验失败。'))
            if data is None:
                warnings.append(record.filename + ': ' + tr('没有保存修改前的元数据，已跳过。'))
                skipped += 1; continue
            before = copy_verified(source, temporary, record.sha256, cancelled)
            write_tags(temporary, data['tags'], cancelled)
            details = metadata(temporary)
            if record.duration > 0 and (details['duration'] <= 0 or abs(details['duration'] - record.duration) > .1):
                raise ValueError(tr('元数据还原验证失败，原文件已保留。'))
            updated = replace(record, title=details['title'], codec=details['codec'], size=temporary.stat().st_size,
                              sha256=file_hash(temporary, cancelled), comment_state={}, customization_error='',
                              options=dict(record.options, fields={}), metadata_restored_at=timestamp(),
                              source_sha256=record.source_sha256 or before,
                              customized=[k for k in record.customized if k == 'filename'])
            # Even identical tags may require clearing pending automatic writes.
            copy_verified(source, Path(backup) / record.filename, before, cancelled)
            if file_hash(source, cancelled) != before:
                raise OSError(tr('备份内容已被外部修改，已跳过标签与改名。'))
            if cancelled():
                raise InterruptedError(tr('操作已取消'))
            with temporary.open('r+b') as out:
                os.fsync(out.fileno())
            atomic_json(journal, dict(session_id=store.session_id, old=record.filename, old_hash=before,
                                     temporary=temporary.name, record=asdict(updated)))
            recover_customizations(store)
            changes.append((str(source), str(source), updated))
        except InterruptedError:
            return dict(changes=changes, warnings=warnings, skipped=skipped, error=tr('操作已取消'))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            if journal.exists():
                return dict(changes=changes, warnings=warnings, skipped=skipped, error=str(exc))
            warnings.append(record.filename + ': ' + str(exc)); skipped += 1
        finally:
            if not journal.exists():
                temporary.unlink(missing_ok=True)
    return dict(changes=changes, warnings=warnings, skipped=skipped)
