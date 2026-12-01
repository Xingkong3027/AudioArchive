"""Immutable, incremental archive snapshots and recoverable local rollback.

Only indexed archive audio and our sidecars are touched. Roblox's source cache
and unindexed/user files are never part of a rollback transaction.
"""
from dataclasses import asdict
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import time
import uuid
from .storage import SessionStore, atomic_json, file_hash, safe_name, timestamp
from .i18n import tr

SIDECARS = ('experience.json', 'experience.png', 'folder.ico', 'desktop.ini', 'visits.json')


def read_json(path):
    return json.loads(Path(path).read_text('utf-8'))


class RestorePoints:
    def __init__(self, store, limit=10):
        self.store = store
        self.root = store.folder / '.restore'
        self.objects = self.root / 'objects'
        self.points = self.root / 'points'
        self.limit = max(1, min(100, int(limit)))

    def list(self):
        result = []
        for path in self.points.glob('*.json'):
            try:
                item = read_json(path)
                if item.get('session_id') == self.store.session_id and item.get('version') == 1:
                    result.append(dict(item, point_id=path.stem))
            except (ValueError, OSError, AttributeError):
                pass
        return sorted(result, key=lambda p: p['created_at'], reverse=True)

    def put(self, source, cancelled):
        source = Path(source)
        if source.is_symlink() or not source.is_file():
            raise ValueError(tr('文件已变化，无法建立还原点：{0}', source.name))
        before = source.stat()
        temp = self.objects / ('.object-' + uuid.uuid4().hex)
        digest = hashlib.sha256()
        try:
            with source.open('rb') as src, temp.open('xb') as out:
                while chunk := src.read(1024 * 1024):
                    if cancelled():
                        raise InterruptedError(tr('操作已取消'))
                    digest.update(chunk); out.write(chunk)
                out.flush(); os.fsync(out.fileno())
            after = source.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError(tr('文件已变化，无法建立还原点：{0}', source.name))
            key = digest.hexdigest()
            target = self.objects / key
            if target.exists():
                if target.is_symlink() or file_hash(target, cancelled) != key:
                    raise ValueError(tr('还原点对象损坏，请保留文件并检查。'))
            else:
                os.replace(temp, target)
            return dict(hash=key, size=after.st_size, signature=[after.st_size, after.st_mtime_ns])
        finally:
            temp.unlink(missing_ok=True)

    def create(self, reason, cancelled=lambda: False, force=False, prune=True):
        self.objects.mkdir(parents=True, exist_ok=True)
        self.points.mkdir(parents=True, exist_ok=True)
        previous = self.list()
        old = previous[0]['files'] if previous else {}
        files = {}
        names = [r.filename for r in self.store.records] + ['index.json']
        names += [name for name in SIDECARS if (self.store.folder / name).exists()]
        for name in names:
            if cancelled():
                raise InterruptedError(tr('操作已取消'))
            if not safe_name(name):
                raise ValueError(tr('还原点含无效路径'))
            source = self.store.folder / name
            stat = source.stat()
            saved = old.get(name, {})
            # Reuse a previously captured immutable version when the physical
            # archive file has not changed. Tags/renames invalidate this signature.
            if (not source.is_symlink() and saved.get('signature') == [stat.st_size, stat.st_mtime_ns]
                    and self.object_path(saved['hash']).is_file()):
                files[name] = saved
            else:
                files[name] = self.put(source, cancelled)
        fingerprint = hashlib.sha256(json.dumps({k: v['hash'] for k, v in files.items()}, sort_keys=True).encode()).hexdigest()
        for record in self.store.records:
            if not record.sha256 or files[record.filename]['hash'] != record.sha256:
                raise ValueError(tr('备份已被外部修改，请先检查完整性；未执行回退。'))
        if previous and previous[0].get('fingerprint') == fingerprint and not force:
            return previous[0]['point_id']
        point_id = f'{time.time_ns()}-{uuid.uuid4().hex[:8]}'
        manifest = dict(version=1, session_id=self.store.session_id, created_at=timestamp(), reason=reason,
                        count=len(self.store.records), folder_name=self.store.folder.name,
                        fingerprint=fingerprint, files=files)
        atomic_json(self.points / (point_id + '.json'), manifest)
        # Never prune before the new manifest is committed successfully.
        if prune:
            self.prune()
        return point_id

    def object_path(self, key):
        if not isinstance(key, str) or not re.fullmatch('[0-9a-f]{64}', key):
            raise ValueError(tr('还原点含无效对象'))
        path = self.objects / key
        if path.is_symlink():
            raise ValueError(tr('还原点含无效对象'))
        return path

    def prune(self):
        if (self.root / 'transaction.json').exists():
            return
        points = self.list()
        if len(points) != len(list(self.points.glob('*.json'))):
            return  # Preserve objects referenced by an unreadable manifest.
        for item in points[self.limit:]:
            (self.points / (item['point_id'] + '.json')).unlink()
        refs = {v['hash'] for item in points[:self.limit] for v in item['files'].values()}
        for path in self.objects.iterdir():
            if path.is_file() and not path.is_symlink() and re.fullmatch('[0-9a-f]{64}', path.name) and path.name not in refs:
                path.unlink()

    def manifest(self, point_id):
        if not safe_name(point_id):
            raise ValueError(tr('还原点无效'))
        data = read_json(self.points / (point_id + '.json'))
        if data.get('version') != 1 or data.get('session_id') != self.store.session_id:
            raise ValueError(tr('还原点身份不一致'))
        if not isinstance(data.get('files'), dict) or 'index.json' not in data['files']:
            raise ValueError(tr('还原点索引缺失'))
        for name, item in data['files'].items():
            if not safe_name(name) or name.startswith('.'):
                raise ValueError(tr('还原点含无效路径'))
            self.object_path(item['hash'])
        index = read_json(self.object_path(data['files']['index.json']['hash']))
        if index.get('version') != 1 or index.get('session_id') != self.store.session_id:
            raise ValueError(tr('还原点身份不一致'))
        allowed = {r['filename'] for r in index['files']} | set(SIDECARS) | {'index.json'}
        if set(data['files']) - allowed:
            raise ValueError(tr('还原点含无效路径'))
        for r in index['files']:
            if not safe_name(r['filename']) or r['filename'] not in data['files'] or data['files'][r['filename']]['hash'] != r['sha256']:
                raise ValueError(tr('还原点索引与音频不一致'))
        return data

    def preview(self, point_id):
        data = self.manifest(point_id)
        old = {r.filename: r.sha256 for r in self.store.records}
        indexed = read_json(self.object_path(data['files']['index.json']['hash']))
        target = {r['filename']: r['sha256'] for r in indexed['files']}
        return dict(added=len(target.keys() - old.keys()), removed=len(old.keys() - target.keys()),
                    changed=sum(old[n] != target[n] for n in old.keys() & target.keys()), point=data)

    def restore(self, point_id, identity='', cancelled=lambda: False):
        data = self.manifest(point_id)
        # Validate every captured byte before changing any archive file.
        for name, item in data['files'].items():
            if file_hash(self.object_path(item['hash']), cancelled) != item['hash']:
                raise ValueError(tr('还原点对象损坏，请保留文件并检查。'))
        target_index = read_json(self.object_path(data['files']['index.json']['hash']))
        if target_index.get('session_id') != self.store.session_id:
            raise ValueError(tr('还原点身份不一致'))
        folder_name = data.get('folder_name', self.store.folder.name)
        key = self.store.layout.get('key', '')
        if key and folder_name != key and not folder_name.startswith(key + ' - '):
            folder_name = key + (' - ' + folder_name.split(' - ', 1)[1] if ' - ' in folder_name else '')
        if not safe_name(folder_name):
            raise ValueError(tr('还原点含无效路径'))
        folder_target = self.store.folder.parent / folder_name
        if folder_target != self.store.folder and folder_target.exists():
            raise ValueError(tr('目标目录已存在，未覆盖。'))
        for record in self.store.records:
            path = self.store.folder / record.filename
            if not path.is_file() or path.is_symlink() or file_hash(path, cancelled) != record.sha256:
                raise ValueError(tr('备份已被外部修改，请先检查完整性；未执行回退。'))
        # Pin the chosen target until the rollback journal is committed. A
        # retention limit of one must not delete the target's immutable objects.
        before = self.create(tr('回退之前'), cancelled, force=True, prune=False)
        target_names = {r['filename'] for r in target_index['files']}
        for name in target_names:
            path = self.store.folder / name
            if path.exists() and name not in {r.filename for r in self.store.records}:
                raise ValueError(tr('目标名称被其他文件占用，未执行回退。'))
        removed_hashes = [(r.source_sha256 or r.sha256) for r in self.store.records
                          if r.id not in {r['id'] for r in target_index['files']}]
        transaction = dict(version=1, session_id=self.store.session_id, point=data, before=before,
                           names=[r.filename for r in self.store.records] + list(SIDECARS) + ['index.json'],
                           block_hashes=removed_hashes, block_identity=identity, created_at=timestamp())
        transaction['catalog_identity'] = {k: self.store.layout.get(k) for k in ('mode', 'key', 'universe_id')}
        transaction['folder_name'] = folder_name
        atomic_json(self.root / 'transaction.json', transaction)
        # Once journaled, complete rather than honour cancellation mid-commit.
        self.recover()
        self.store.load()
        self.prune()
        return before

    def recover(self):
        path = self.root / 'transaction.json'
        if not path.exists():
            return False
        tx = read_json(path)
        if tx.get('session_id') != self.store.session_id:
            raise ValueError(tr('还原点身份不一致'))
        data = tx['point']
        # Validate again on crash recovery; no partial/corrupt object is applied.
        for item in data['files'].values():
            if file_hash(self.object_path(item['hash'])) != item['hash']:
                raise ValueError(tr('还原点对象损坏，请保留文件并检查。'))
        holding = self.root / ('replaced-' + hashlib.sha256(tx['created_at'].encode()).hexdigest()[:16])
        holding.mkdir(exist_ok=True)
        for name in tx['names']:
            if not safe_name(name):
                raise ValueError(tr('还原点含无效路径'))
            source = self.store.folder / name
            if source.exists() and name not in data['files']:
                if source.is_symlink():
                    raise ValueError(tr('还原点含无效路径'))
                destination = holding / name
                if destination.exists():
                    if file_hash(destination) != file_hash(source):
                        raise ValueError(tr('回退恢复文件发生冲突，请保留目录并检查。'))
                    source.unlink()
                else:
                    source.rename(destination)
        # Write the index last; the journal protects the interval before commit.
        for name in sorted(data['files'], key=lambda n: n == 'index.json'):
            item = data['files'][name]
            target = self.store.folder / name
            if target.is_symlink():
                raise ValueError(tr('还原点含无效路径'))
            temporary = self.store.folder / ('.restore-' + uuid.uuid4().hex + '.part')
            try:
                shutil.copyfile(self.object_path(item['hash']), temporary)
                with temporary.open('r+b') as out:
                    os.fsync(out.fileno())
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
        # A rollback predating Place->Universe resolution still belongs to this
        # same collection; never turn its stable Universe identity back into Place.
        index = read_json(self.store.path)
        index.setdefault('layout', {}).update(tx.get('catalog_identity', {}))
        atomic_json(self.store.path, index)
        info_path = self.store.folder / 'experience.json'
        if info_path.exists():
            info = read_json(info_path)
            universe = tx.get('catalog_identity', {}).get('universe_id')
            if universe:
                info['universe_id'] = universe
            atomic_json(info_path, info)
        atomic_json(self.store.folder / '.rollback-block.json', dict(identity=tx['block_identity'], hashes=tx['block_hashes']))
        desired = tx.get('folder_name', self.store.folder.name)
        if not safe_name(desired):
            raise ValueError(tr('还原点含无效路径'))
        target = self.store.folder.parent / desired
        if target != self.store.folder:
            if target.exists():
                raise ValueError(tr('目标目录已存在，未覆盖。'))
            self.store.folder.rename(target)
            self.store.folder = target
            self.root, self.objects, self.points = target / '.restore', target / '.restore/objects', target / '.restore/points'
            path = self.root / 'transaction.json'
        self.store.load()
        # Do not let the ordinary index fallback resurrect the pre-rollback state.
        atomic_json(self.store.folder / '.index-backup.json', read_json(self.store.path))
        path.unlink()
        holding = self.root / holding.name
        for saved in holding.iterdir():
            if not saved.is_file() or saved.is_symlink():
                raise ValueError(tr('回退恢复文件发生冲突，请保留目录并检查。'))
            saved.unlink()
        holding.rmdir()
        return True


def checkpoint(store, settings, reason, cancelled=lambda: False):
    if store and store.layout.get('mode') == 'experience' and settings.restore_enabled:
        return RestorePoints(store, settings.restore_count).create(reason, cancelled)
    return None
