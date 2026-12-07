"""Verified export copies and explicit, recoverable history metadata edits."""
from dataclasses import asdict, replace
from pathlib import Path
import datetime as dt
import hashlib
import os
import shutil
import tempfile
import time
import uuid
from .storage import SessionStore, atomic_json, file_hash, safe_name
from .catalog import metadata
from .experience import read_experience, repair_folder_icon
from .file_options import apply_tags, set_hidden
from .comments import comment_plan
from .customization import recover_customizations
from .i18n import tr
from .naming import naming_plan
from .clipboard_cache import batch_name


def copy_verified(source, target, expected='', cancelled=lambda: False):
    source, target = Path(source), Path(target)
    if source.is_symlink() or not source.is_file():
        raise OSError(tr('音频文件不存在或是链接：{0}', source.name))
    before = source.stat()
    digest = hashlib.sha256()
    with source.open('rb') as src, target.open('xb') as dest:
        while block := src.read(1024 * 1024):
            if cancelled():
                raise InterruptedError(tr('导出已取消，已完成的文件保留'))
            dest.write(block); digest.update(block)
        dest.flush(); os.fsync(dest.fileno())
    after = source.stat()
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
        raise OSError(tr('源文件仍在变化，稍后重试'))
    value = digest.hexdigest()
    if expected and value != expected:
        raise OSError(tr('备份内容已被外部修改，已跳过标签与改名。'))
    shutil.copystat(source, target)
    return value


def tag_copy(path, record, info, cover, policy, cancelled=lambda: False):
    requested = policy.get('fields', {})
    draft = replace(record, options=policy, customized=[], comment_state={})
    available = {key: mode for key, mode in requested.items() if
        (key == 'date' and draft.backed_at) or
        (key in ('album', 'title', 'artist') and info.get('name')) or
        (key == 'comment' and comment_plan(draft, info) is not None) or
        (key == 'cover' and cover)}
    done, error = apply_tags(path, draft, info, cover, available) if available else ([], '')
    details = metadata(path)
    if record.duration > 0 and (details['duration'] <= 0 or abs(details['duration'] - record.duration) > .1):
        raise ValueError(tr('标签写入后的音频验证失败，原文件已保留。'))
    warnings = []
    if error:
        warnings.append(error)
    missing = set(requested) - set(available)
    if missing:
        warnings.append(tr('缺少会话资料，已跳过字段：{0}', ', '.join(sorted(missing))))
    return replace(draft, title=details['title'], codec=details['codec'], size=Path(path).stat().st_size,
                   customized=done, sha256=file_hash(Path(path), cancelled)), warnings


def session_cover(store):
    path = store.folder / 'experience.png'
    return path.read_bytes() if path.is_file() and not path.is_symlink() and read_experience(store) else b''


def export_bundle(store, records, destination, options, cancelled=lambda: False, progress=lambda _: None, *, clipboard=False):
    root, source_folder = Path(destination).resolve(), store.folder.resolve()
    if root == source_folder or source_folder in root.parents:
        raise ValueError(tr('请选择备份会话目录之外的另存为位置。'))
    if not root.is_dir():
        raise ValueError(tr('另存为目录不存在，请先选择有效目录。'))
    if not records:
        raise ValueError(tr('请先选择要另存为的音频。'))
    info, cover = read_experience(store), b''
    policy = options.get('tags') or {}
    rename_mode = options.get('rename_mode') if options.get('rename') else None
    planned = naming_plan(store, records, rename_mode, info, preserve_manual=options.get('preserve_manual', True)) if options.get('rename') else {}
    if 'cover' in policy.get('fields', {}):
        cover = session_cover(store)
    warnings, exported_records = [], []
    last_progress = 0
    name = f'{store.folder.parent.name}_{store.folder.name}'
    with tempfile.TemporaryDirectory(prefix='.audio-export-', dir=root) as work:
        staged = Path(work) / 'bundle'; staged.mkdir()
        for i, record in enumerate(records):
            if cancelled():
                raise InterruptedError(tr('另存为已取消，原备份保持原样。'))
            output_name = planned[record.id].filename if planned else record.filename
            if not safe_name(record.filename) or not safe_name(output_name) or (staged / output_name).exists():
                raise ValueError(tr('导出记录含无效或重复文件名。'))
            copied = staged / output_name
            original_hash = copy_verified(store.folder / record.filename, copied, record.sha256, cancelled)
            updated = replace(planned.get(record.id, record), size=copied.stat().st_size, sha256=original_hash)
            if options.get('json'):
                from .metadata_restore import copy_snapshot, capture_original
                copy_snapshot(store.folder, record, staged, updated)
                if policy.get('fields'):
                    capture_original(staged, updated, copied, cancelled)
            if policy.get('fields'):
                updated, notices = tag_copy(copied, updated, info, cover, policy, cancelled)
                updated.source_sha256 = record.source_sha256 or original_hash
                warnings.extend(record.filename + ': ' + notice for notice in notices)
            if planned and not (options.get('preserve_manual', True) and record.manual_name):
                updated.options = dict(updated.options, mode=rename_mode)
                updated.customized = list(dict.fromkeys(updated.customized + ['filename']))
            exported_records.append(updated)
            if i + 1 == len(records) or time.monotonic() - last_progress >= .1:
                progress((i + 1, len(records)))
                last_progress = time.monotonic()
        if options.get('json'):
            exported = SessionStore(staged)
            exported.records = exported_records
            from .groups_ui import audio_groups, playlist_ids
            groups = audio_groups(store)
            group_ids = {key for record in exported_records for key in playlist_ids(record, groups)}
            if group_ids:
                exported.layout['audio_groups'] = {key: group for key, group in groups.items() if key in group_ids}
            # An exported copy is a separate session. Reusing the source ID would
            # couple later API retries/cache/UI updates to the original live folder.
            exported.created_at, exported.note = store.created_at, store.note
            exported.next_sequence = max(store.next_sequence, max((r.sequence for r in exported_records), default=0) + 1)
            exported.save()
            if info:
                atomic_json(staged / 'experience.json', dict(info, session_id=exported.session_id,
                            original_session_id=store.session_id, decorated=True))
        if options.get('png'):
            image = store.folder / 'experience.png'
            if image.is_file() and not image.is_symlink() and info:
                shutil.copy2(image, staged / image.name)
            else:
                warnings.append(tr('此会话没有可保留的 PNG 体验封面。'))
        if options.get('icon'):
            icon = store.folder / 'folder.ico'
            if icon.is_file() and not icon.is_symlink() and info:
                shutil.copy2(icon, staged / icon.name)
                repair_folder_icon(staged)
            else:
                warnings.append(tr('此会话没有可保留的文件夹图标。'))
        if cancelled():
            raise InterruptedError(tr('另存为已取消，原备份保持原样。'))
        target, number = root / (batch_name() if clipboard else name), 2
        while True:
            if target.exists():
                target = root / (batch_name() if clipboard else f'{name}_{number:02d}'); number += 1
                continue
            try:
                if clipboard:
                    os.utime(staged, None)
                staged.rename(target)
                break
            except FileExistsError:
                continue
    if (target / 'folder.ico').exists():
        # The staging directory already has portable INI/attributes. Notify Shell.
        try:
            repair_folder_icon(target)
        except OSError as exc:
            warnings.append(str(exc))
    return dict(folder=str(target), count=len(exported_records), warnings=warnings,
                paths=[str(target / record.filename) for record in exported_records])


def create_metadata_backup(store):
    folder = store.folder / ('.metadata-before-' + dt.datetime.now().strftime('%Y%m%d_%H%M%S') + '-' + uuid.uuid4().hex[:8])
    folder.mkdir()
    set_hidden(folder, True)
    if store.path.is_file():
        shutil.copy2(store.path, folder / 'index.json')
    return folder


def supplement_batch(store, ids, policy, backup, cancelled=lambda: False):
    info = read_experience(store)
    cover = session_cover(store) if 'cover' in policy.get('fields', {}) else b''
    changes, warnings, skipped = [], [], 0
    by_id = {record.id: record for record in store.records}
    for rid in ids:
        if cancelled():
            raise InterruptedError(tr('操作已取消'))
        record = by_id.get(rid)
        if record is None:
            warnings.append(tr('音频记录已变化，已跳过。')); skipped += 1; continue
        source = store.folder / record.filename
        temporary = store.folder / ('.tag-' + uuid.uuid4().hex + source.suffix)
        journal = store.folder / ('.customize-' + record.id + '.json')
        try:
            original_hash = copy_verified(source, temporary, record.sha256, cancelled)
            from .metadata_restore import capture_original
            capture_original(store.folder, record, temporary, cancelled)
            updated, notices = tag_copy(temporary, record, info, cover, policy, cancelled)
            warnings.extend(record.filename + ': ' + notice for notice in notices)
            if updated.sha256 == original_hash:
                skipped += 1; continue
            if cancelled():
                raise InterruptedError(tr('操作已取消'))
            # Preserve the formal original, with its actual content verified.
            copy_verified(source, Path(backup) / record.filename, original_hash, cancelled)
            if file_hash(source, cancelled) != original_hash:
                raise OSError(tr('备份内容已被外部修改，已跳过标签与改名。'))
            updated = replace(updated, options=record.options,
                customized=list(dict.fromkeys(record.customized + list(policy.get('fields', {})))),
                source_sha256=record.source_sha256 or original_hash, metadata_restored_at='')
            with temporary.open('r+b') as stream:
                os.fsync(stream.fileno())
            atomic_json(journal, dict(session_id=store.session_id, old=record.filename, old_hash=original_hash,
                                     temporary=temporary.name, record=asdict(updated)))
            recover_customizations(store)
            changes.append((str(source), str(source), updated))
        except InterruptedError:
            raise
        except (OSError, ValueError) as exc:
            if journal.exists():
                raise  # Never proceed past an unresolved durable commit.
            warnings.append(record.filename + ': ' + str(exc)); skipped += 1
        finally:
            if not journal.exists():
                temporary.unlink(missing_ok=True)
    return dict(changes=changes, warnings=warnings, skipped=skipped)


def export_quick(store, records, destination, single_target=None, cancelled=lambda: False, progress=lambda _: None):
    root = Path(destination).resolve()
    source_folder = store.folder.resolve()
    if root == source_folder or source_folder in root.parents:
        raise ValueError(tr('请选择备份会话目录之外的另存为位置。'))
    if not root.is_dir():
        raise ValueError(tr('另存为目录不存在，请先选择有效目录。'))
    if single_target and (len(records) != 1 or Path(single_target).resolve().parent != root):
        raise ValueError(tr('导出记录含无效或重复文件名。'))
    copied, last_progress = [], 0
    for i, record in enumerate(records):
        if cancelled():
            raise InterruptedError(tr('导出已取消，已完成的文件保留'))
        target = Path(single_target) if single_target else root / record.filename
        number = 2
        if not single_target:
            while target.exists():
                target = root / f'{Path(record.filename).stem} ({number}){Path(record.filename).suffix}'; number += 1
        fd, temporary = tempfile.mkstemp(prefix='.export-', suffix='.part', dir=root)
        os.close(fd); Path(temporary).unlink()
        try:
            copy_verified(store.folder / record.filename, Path(temporary), record.sha256, cancelled)
            if single_target:
                os.replace(temporary, target)
            else:
                # Windows rename refuses replacing an existing file, including a
                # collision created by another process after the name was chosen.
                while True:
                    try:
                        Path(temporary).rename(target); break
                    except FileExistsError:
                        target = root / f'{Path(record.filename).stem} ({number}){Path(record.filename).suffix}'; number += 1
            copied.append(str(target))
        finally:
            Path(temporary).unlink(missing_ok=True)
        if i + 1 == len(records) or time.monotonic() - last_progress >= .1:
            progress((i + 1, len(records))); last_progress = time.monotonic()
    return dict(folder=str(root), count=len(copied), warnings=[])
