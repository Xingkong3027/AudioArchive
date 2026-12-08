"""Read-only, batched history loading; summaries live in the application profile."""
from .i18n import tr
from pathlib import Path
import hashlib
import json
import os
import time
from dataclasses import replace
from .catalog import list_sessions, session_files, metadata, SIDECARS
from .storage import SessionStore, Record, atomic_json


def basic_entry(folder):
    if folder.parent.name == 'Experiences':
        import datetime as dt
        try:
            summary = json.loads((folder / '.library-summary.json').read_text('utf-8'))
            when = dt.datetime.fromtimestamp(float(summary['last_activity']))
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            summary = {}; when = dt.datetime.fromtimestamp(folder.stat().st_mtime)
        return dict(folder=str(folder), day=when.strftime('%Y-%m-%d'), time=when.strftime('%H-%M-%S'),
                    name=summary.get('name') or folder.name, count=summary.get('count'), server_id='',
                    place_id=summary.get('place_id', ''), universe_id=summary.get('universe_id', ''),
                    status=tr('读取中'), description='', kind='experience', visits=summary.get('visits', 0),
                    restore_count=summary.get('restore_count', 0), activity=when.timestamp())
    return dict(kind='time', folder=str(folder), day=folder.parent.name,
                time=folder.name.split(' - ', 1)[0].removeprefix(folder.parent.name + '_'),
                name=folder.name.split(' - ', 1)[-1] if ' - ' in folder.name else tr('尚无体验信息'),
                count=None, server_id='', place_id='', universe_id='', status=tr('读取中'), description='')


def stamp(folder):
    values = []
    paths = [folder, folder / 'index.json', folder / 'experience.json']
    if folder.parent.name == 'Experiences':
        paths.append(folder / '.library-summary.json')
    for path in paths:
        try:
            stat = path.stat()
            values.append((stat.st_mtime_ns, stat.st_size))
        except FileNotFoundError:
            values.append(None)
    return values


def stream_history(root, emit, cancelled=lambda: False, days=7, cache_folder=None, force=False, *, experience_limit=None):
    root = Path(root)
    cache_path = (Path(cache_folder) / (hashlib.sha256(str(root.resolve()).encode()).hexdigest() + '.json')) if cache_folder else None
    cache = {}
    if cache_path and not force:
        try:
            cache = json.loads(cache_path.read_text(encoding='utf-8'))
            if not isinstance(cache, dict):
                cache = {}
        except (OSError, ValueError):
            pass
    folders = [folder for _, folder in list_sessions(root, days, experience_limit=experience_limit)]
    pending, batch, updated = [], [], {}
    last = time.monotonic()
    def publish(item, immediate=False):
        nonlocal batch, last
        batch.append(item)
        if immediate or len(batch) >= 48 or time.monotonic() - last >= .12:
            emit(batch)
            batch = []
            last = time.monotonic()
    for folder in folders:
        if cancelled():
            raise InterruptedError(tr('历史加载已停止'))
        try:
            signature = stamp(folder)
        except OSError:
            signature = []
        saved = cache.get(str(folder), {})
        if (isinstance(saved, dict) and saved.get('stamp') == json.loads(json.dumps(signature))
                and isinstance(saved.get('item'), dict) and 'size_bytes' in saved['item']):
            item = saved['item']
            updated[str(folder)] = saved
        else:
            item = dict(basic_entry(folder), fetch_error='')
            pending.append((folder, signature))
        publish(item)
    if batch:
        emit(batch)
        batch = []
    # No audio enumeration is needed before the user sees the session rows.
    for folder, signature in pending:
        if cancelled():
            raise InterruptedError(tr('历史加载已停止'))
        item = dict(basic_entry(folder), fetch_error='', size_bytes=None)
        try:
            index = json.loads((folder / 'index.json').read_text(encoding='utf-8'))
            if not isinstance(index, dict) or not isinstance(index.get('files'), list):
                raise ValueError('invalid index')
            size = sum(item['size'] for item in index['files'] if isinstance(item, dict)
                       and type(item.get('size')) is int and item['size'] >= 0)
            item.update(count=len(index['files']), size_bytes=size, session_id=index.get('session_id', ''), status=tr('未识别'))
        except (OSError, ValueError, TypeError):
            try:
                count = size = 0
                with os.scandir(folder) as entries:
                    for entry in entries:
                        if cancelled():
                            raise InterruptedError(tr('历史加载已停止'))
                        path = Path(entry.name)
                        if entry.is_file(follow_symlinks=False) and not path.name.startswith('.') and path.name.lower() not in SIDECARS and path.suffix.lower() not in ('.json', '.jsonl', '.tmp', '.part', '.log'):
                            count += 1
                            size += entry.stat(follow_symlinks=False).st_size
                item.update(count=count, size_bytes=size, status=tr('可重建索引'))
            except InterruptedError:
                raise
            except OSError:
                item.update(count=None, status=tr('无法读取'))
        try:
            info = json.loads((folder / 'experience.json').read_text(encoding='utf-8'))
            if item.get('session_id') and info.get('session_id') == item['session_id']:
                for key in ('name', 'server_id', 'place_id', 'universe_id', 'description'):
                    item[key] = str(info.get(key) or item[key])
                item['status'] = {'ready': tr('已识别'), 'error': tr('获取失败'), 'pending': tr('获取中')}.get(info.get('status'), tr('未识别'))
                item['fetch_error'] = str(info.get('error') or '')
        except (OSError, ValueError, AttributeError):
            pass
        updated[str(folder)] = dict(stamp=signature, item=item)
        publish(item)
    if batch:
        emit(batch)
    if cache_path:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache.update(updated)
            atomic_json(cache_path, cache)
        except OSError:
            pass
    return len(folders)


def stream_session(folder, emit, cancelled=lambda: False):
    """Send append-only record batches; never mutate the store seen by the GUI."""
    store = SessionStore(Path(folder)).load()
    known = {record.filename for record in store.records}
    initial = SessionStore(store.folder)
    initial.layout = dict(store.layout)
    initial.session_id, initial.created_at, initial.warning = store.session_id, store.created_at, store.warning
    emit(('start', initial))
    for offset in range(0, len(store.records), 100):
        if cancelled():
            raise InterruptedError(tr('历史加载已停止'))
        emit(('records', store.records[offset:offset + 100]))
    batch, last, missing = [], time.monotonic(), [(store.folder / r.filename, r) for r in store.records if not r.codec]
    for path in session_files(store.folder):
        if cancelled():
            raise InterruptedError(tr('历史加载已停止'))
        if path.name in known:
            continue
        try:
            stat = path.stat()
            # Show file rows without waiting for all audio metadata. Waveforms remain on demand.
            record = Record(hashlib.sha256(path.name.encode()).hexdigest(), path.name, '', stat.st_size,
                            '', '', '', 0., 0, path.suffix.lstrip('.').upper() or tr('未知'))
            batch.append(record)
            missing.append((path, record))
        except OSError:
            continue
        if len(batch) >= 100 or time.monotonic() - last >= .12:
            emit(('records', batch))
            batch, last = [], time.monotonic()
    if batch:
        emit(('records', batch))
    batch, last = [], time.monotonic()
    for path, record in missing:
        if cancelled():
            raise InterruptedError(tr('历史加载已停止'))
        try:
            info = metadata(path)
            batch.append(replace(record, original_name=record.original_name or info['original_name'], title=info['title'], codec=info.get('codec', tr('未知')),
                                 duration=info['duration'], sample_rate=info['sample_rate'], format=info['format']))
        except OSError:
            pass
        if len(batch) >= 100 or time.monotonic() - last >= .12:
            emit(('metadata', batch))
            batch, last = [], time.monotonic()
    if batch:
        emit(('metadata', batch))
    return initial.session_id
