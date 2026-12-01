"""Recoverable transformations of backup copies, with source and output hashes separated."""
from dataclasses import asdict, replace
from pathlib import Path
import json
import os
import shutil
import time
import uuid
from .storage import Record, SessionStore, atomic_json, file_hash, safe_name
from .file_options import apply_tags, custom_name, hide_auxiliary
from .comments import comment_plan
from .i18n import tr


def pending(record):
    fields = set(record.options.get('fields', {}))
    if record.options.get('mode', 'date_title') != 'date_title':
        fields.add('filename')
    return fields - set(record.customized)


def recover_customizations(store):
    for path in store.folder.glob('.customize-*.json'):
        data = json.loads(path.read_text(encoding='utf-8'))
        if data['session_id'] != store.session_id:
            raise ValueError(tr('会话身份不一致，已保留恢复文件。'))
        record = Record(**data['record'])
        if not all(safe_name(v) for v in (record.filename, data['old'], data['temporary'])):
            raise ValueError(tr('恢复记录含无效路径，已停止恢复'))
        target, temporary = store.folder / record.filename, store.folder / data['temporary']
        old = store.folder / data['old']
        rename_only = data.get('operation') == 'rename'
        if rename_only and not temporary.exists() and old.exists():
            if target != old and target.exists():
                raise ValueError(tr('目标文件已变化，未覆盖。'))
            if not old.is_file() or old.is_symlink() or file_hash(old) != data['old_hash']:
                raise ValueError(tr('原文件已变化，未删除。'))
            old.rename(temporary)
        if temporary.exists():
            if file_hash(temporary) != record.sha256:
                raise ValueError(tr('待恢复文件的校验值不匹配'))
            if target.exists() and (target != old or file_hash(target) not in (data['old_hash'], record.sha256)):
                raise ValueError(tr('目标文件已变化，未覆盖。'))
            if rename_only:
                temporary.rename(target)
            else:
                os.replace(temporary, target)
        if not target.exists() or file_hash(target) != record.sha256:
            raise ValueError(tr('待恢复的音频校验失败，请保留文件并检查'))
        for i, existing in enumerate(store.records):
            if existing.id == record.id:
                store.records[i] = record
                break
        else:
            raise ValueError(tr('索引中含无效文件记录'))
        store.next_sequence = max(store.next_sequence, record.sequence + 1)
        store.save()
        if old != target and old.exists():
            if file_hash(old) != data['old_hash']:
                raise ValueError(tr('原文件已变化，未删除。'))
            old.unlink()
        path.unlink()


def customize_record(store, record, info, cancelled=lambda: False):
    waiting = pending(record)
    if not waiting:
        return None
    fields = {key: mode for key, mode in record.options.get('fields', {}).items() if key in waiting}
    # Do not copy a file simply to wait on unavailable API data.
    available = {key: mode for key, mode in fields.items() if key == 'date' or
                 (key in ('album', 'title', 'artist') and info.get('name')) or
                 (key == 'comment' and comment_plan(record, info) is not None) or
                 (key == 'cover' and (info.get('status') == 'ready' or info.get('icon_status') == 'ready') and (store.folder / 'experience.png').is_file())}
    mode = record.options.get('mode', 'date_title')
    rename_ready = 'filename' in waiting and (mode == 'number_title' or bool(info.get('name')))
    if not available and not rename_ready:
        return None
    source = store.folder / record.filename
    before = file_hash(source, cancelled)
    if before != record.sha256:
        raise OSError(tr('备份内容已被外部修改，已跳过标签与改名。'))
    temporary = store.folder / ('.tag-' + uuid.uuid4().hex + source.suffix)
    journal = store.folder / ('.customize-' + record.id + '.json')
    try:
        # Copy in bounded blocks, allowing close/pause to interrupt before commit.
        with source.open('rb') as src, temporary.open('xb') as dest:
            while chunk := src.read(1024 * 1024):
                if cancelled():
                    raise InterruptedError(tr('操作已取消'))
                dest.write(chunk)
        cover = (store.folder / 'experience.png').read_bytes() if 'cover' in available else b''
        if available:
            # Save only the original tags, before the first automatic edit.
            from .metadata_restore import capture_original
            if file_hash(temporary, cancelled) != before:
                raise OSError(tr('备份内容已被外部修改，已跳过标签与改名。'))
            capture_original(store.folder, record, temporary, cancelled)
        tagged = replace(record, comment_state=dict(record.comment_state))
        completed, error = apply_tags(temporary, tagged, info, cover, available) if available else ([], '')
        # Read the modified file back before publishing it.
        from .catalog import metadata
        details = metadata(temporary)
        if available and record.duration > 0 and (details['duration'] <= 0 or abs(details['duration'] - record.duration) > .1):
            raise ValueError(tr('标签写入后的音频验证失败，原文件已保留。'))
        updated = replace(record, customized=record.customized + completed, customization_error=error, comment_state=tagged.comment_state,
                          title=details['title'], size=temporary.stat().st_size, sha256=file_hash(temporary, cancelled),
                          metadata_restored_at='' if available else record.metadata_restored_at)
        if rename_ready:
            updated.filename = custom_name(record, info)
            updated.customized.append('filename')
        target = store.folder / updated.filename
        n = 2
        while target.exists() and target != source:
            target = store.folder / f'{Path(updated.filename).stem} ({n}){Path(updated.filename).suffix}'
            n += 1
        updated.filename = target.name
        if file_hash(source, cancelled) != before:
            raise OSError(tr('备份内容已被外部修改，已跳过标签与改名。'))
        with temporary.open('r+b') as stream:
            os.fsync(stream.fileno())
        atomic_json(journal, dict(session_id=store.session_id, old=source.name, old_hash=before,
                                 temporary=temporary.name, record=asdict(updated)))
        recover_customizations(store)
        return str(source), str(target), updated
    finally:
        if not journal.exists():
            temporary.unlink(missing_ok=True)


class CustomizationQueue:
    def __init__(self, path, root):
        self.path, self.root = Path(path), Path(root).resolve()
        self.entries = {}
        self.retry_at = {}
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                self.entries = data
        except (ValueError, OSError):
            pass

    def save(self):
        atomic_json(self.path, self.entries)

    def add(self, store, force=False):
        if (force or any(pending(r) for r in store.records)) and self.entries.get(str(store.folder)) != store.session_id:
            self.entries[str(store.folder)] = store.session_id
            self.save()

    def relocate(self, old, new):
        if str(old) in self.entries:
            self.entries[str(new)] = self.entries.pop(str(old))
            self.save()

    def run(self, engine, cancelled=lambda: False, defer=lambda: False):
        from .experience import read_experience
        changes, logs = [], []
        for name, sid in list(self.entries.items()):
            if defer():
                return changes, logs
            folder = Path(name)
            if self.root not in folder.resolve().parents or time.monotonic() < self.retry_at.get(sid, 0):
                continue
            try:
                if not folder.exists() and folder.parent.is_dir():
                    # A crash may occur between directory decoration and queue relocation.
                    for candidate in folder.parent.iterdir():
                        if candidate.is_dir() and not candidate.is_symlink() and (candidate / 'index.json').is_file():
                            loaded = SessionStore(candidate).load()
                            if loaded.session_id == sid:
                                self.relocate(folder, candidate)
                                folder, name = candidate, str(candidate)
                                break
                store = engine.store if engine.store and engine.store.session_id == sid else SessionStore(folder).load()
                if store.session_id != sid:
                    self.retry_at[sid] = time.monotonic() + 60
                    continue  # Do not guess a moved/replaced session's identity.
                store.recover()
                from .library import applied_info
                info = applied_info(store)
                if engine.experience and info.get('place_id') and sid not in engine.experience.entries:
                    engine.experience.entries[sid] = dict(store=store, data=info, due=0, inflight=False)
                for record in list(store.records):
                    if defer():
                        return changes, logs
                    if cancelled():
                        raise InterruptedError(tr('操作已取消'))
                    if pending(record):
                        waiting = pending(record)
                        available = any(key == 'date' or (key in ('album', 'title', 'artist') and info.get('name')) or
                                        (key == 'comment' and comment_plan(record, info) is not None) or
                                        (key == 'cover' and (store.folder / 'experience.png').is_file())
                                        for key in record.options.get('fields', {}) if key in waiting)
                        available = available or ('filename' in waiting and
                                      (record.options.get('mode') == 'number_title' or info.get('name')))
                        if available and store.layout.get('mode') == 'experience':
                            from .restore import checkpoint
                            checkpoint(store, engine.experience.settings, tr('自动补充文件信息之前'), cancelled)
                        change = customize_record(store, record, info, cancelled)
                        if change:
                            changes.append(change)
                            if engine.audio_cache:
                                # This file has just been hashed and committed by us.
                                # No extra copy is needed to preview its source audio.
                                engine.audio_cache.remember(Path(change[1]), change[2].sha256)
                            for key, (signature, path) in list(engine.committed.items()):
                                if str(path) == change[0]:
                                    engine.committed[key] = signature, Path(change[1])
                            if record.options.get('hide'):
                                hide_auxiliary(store.folder, True)
                            if change[2].customization_error:
                                logs.append(change[2].customization_error)
                        if len(changes) >= 4:
                            return changes, logs
                if not any(pending(r) for r in store.records):
                    self.entries.pop(name, None)
                    self.save()
                else:
                    self.retry_at[sid] = time.monotonic() + 3
            except InterruptedError:
                raise
            except (OSError, ValueError, KeyError, TypeError) as exc:
                self.retry_at[sid] = time.monotonic() + 30
                logs.append(tr('文件处理暂未完成：{0}', exc))
        return changes, logs
