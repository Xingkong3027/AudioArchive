"""Validated history deletion and disk accounting, called on a worker."""
from pathlib import Path
import json
import os
import shutil
import uuid

from .catalog import list_sessions
from .i18n import tr
from .storage import atomic_json


def is_link(path):
    return path.is_symlink() or path.is_junction()


def storage_usage(root, cancelled):
    root = Path(root).resolve()
    volume = root
    while not volume.exists() and volume.parent != volume:
        volume = volume.parent
    usage = shutil.disk_usage(volume)
    bytes_used = 0
    stack = [root] if root.is_dir() else []
    seen = set()
    while stack:
        if cancelled():
            raise InterruptedError()
        try:
            listing = os.scandir(stack.pop())
        except FileNotFoundError:
            continue
        with listing:
            for entry in listing:
                if cancelled():
                    raise InterruptedError()
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if not Path(entry.path).is_junction():
                        stack.append(entry.path)
                elif entry.is_file(follow_symlinks=False):
                    try:
                        stat = entry.stat(follow_symlinks=False)
                        identity = stat.st_dev, stat.st_ino
                        if stat.st_ino and stat.st_nlink > 1:
                            if identity in seen:
                                continue
                            seen.add(identity)
                        bytes_used += stat.st_size
                    except FileNotFoundError:
                        continue  # A backup or temporary file was renamed during the walk.
    backup = min(bytes_used, usage.used)
    return backup, usage.used - backup, usage.free


def retire_session(root, folder, session_id, cancelled):
    root, folder = Path(root).resolve(), Path(folder).absolute()
    if root not in folder.parents or folder.parent.parent != root or any(is_link(path) for path in (folder, folder.parent)):
        raise ValueError(tr('会话目录的位置不安全，已取消删除。'))
    if not any(candidate == folder for _, candidate in list_sessions(root)):
        raise ValueError(tr('找不到已选会话，请刷新历史列表。'))
    if session_id:
        with (folder / 'index.json').open(encoding='utf-8') as handle:
            if json.load(handle).get('session_id') != session_id:
                raise ValueError(tr('会话已变更，请刷新后重试。'))
    if cancelled():
        raise InterruptedError()
    retired = folder.with_name('.deleted-' + uuid.uuid4().hex)
    if retired.resolve().parent != folder.parent.resolve():
        raise ValueError(tr('会话目录的位置不安全，已取消删除。'))
    folder.rename(retired)
    return retired


def purge_session(retired):
    try:
        shutil.rmtree(retired)
        return ''
    except OSError as exc:
        return tr('会话已从列表移出，部分文件仍在 {0}。删除失败：{1}', retired, exc)


def shared_deletion_ids(data, key, mode):
    experience = data['experiences'].get(key)
    if not experience:
        raise ValueError(tr('找不到已选会话，请刷新历史列表。'))
    if mode == 'art':
        return set()
    ids = set(experience['links'])
    if mode == 'exclusive':
        shared = {digest for other, info in data['experiences'].items() if other != key for digest in info['links']}
        return ids - shared
    if mode == 'all':
        return ids
    raise ValueError('Invalid shared deletion mode')


def remove_shared_references(data, ids):
    for digest in ids:
        data['audio'].pop(digest, None)
    for experience in data['experiences'].values():
        for digest in ids.intersection(experience['links']):
            experience['links'].pop(digest, None)
        for playlist in experience['playlists'].values():
            playlist['members'] = [digest for digest in playlist['members'] if digest not in ids]
    for playlist in data['playlists'].values():
        playlist['members'] = [digest for digest in playlist['members'] if digest not in ids]
    for visit in data['visits'].values():
        for field in ('audio', 'observations'):
            values = visit.get(field, {})
            for digest in ids.intersection(values):
                values.pop(digest, None)


def delete_shared_experience(library, key, mode, cancelled, *, active_key=''):
    folder = library.experience_folder(key)
    paths, warnings = [], []
    journal = None

    def after_commit():
        for path in paths:
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                warnings.append(tr('索引已更新，无法清理文件 {0}：{1}', path, exc))
        if journal and not warnings:
            try:
                journal.unlink(missing_ok=True)
            except OSError as exc:
                warnings.append(str(exc))

    with library.transaction(after_commit) as data:
        ids = shared_deletion_ids(data, key, mode)
        if active_key and (key == active_key or (mode == 'all' and ids.intersection(
                data['experiences'].get(active_key, {}).get('links', {})))):
            raise ValueError(tr('删除会影响正在备份的会话。请先暂停备份。'))
        if cancelled():
            raise InterruptedError()
        if mode == 'art':
            data['experiences'][key]['playlists'].clear()
            paths = [folder / name for name in ('experience.png', 'folder.ico', 'desktop.ini')]
        else:
            paths = [library.audio_path(digest, data['audio'][digest]) for digest in sorted(ids) if digest in data['audio']]
        if any(is_link(path) for path in paths):
            raise ValueError(tr('共享库目录或索引不能是链接。'))
        if paths and mode != 'art':
            journal = library.root / ('.history-delete-' + uuid.uuid4().hex + '.json')
            atomic_json(journal, {'files': [path.name for path in paths]})
        if mode != 'art':
            remove_shared_references(data, ids)
    return ids, warnings
