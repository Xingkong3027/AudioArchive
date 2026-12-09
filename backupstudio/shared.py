"""Content-addressed audio and transactional JSON catalogue for shared mode."""
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

from PySide6.QtCore import QLockFile

from .catalog import metadata
from .audio_transcode import audio_suffix
from .exporting import (TRANSFER_ERRORS, add_transfer_issue, available_delivery_name,
                       copy_verified, stage_delivery)
from .file_options import clean_component
from .i18n import tr
from .storage import Record, SessionStore, atomic_json, file_hash, safe_name


def now():
    return datetime.now().astimezone().isoformat(timespec='microseconds')


def instant(value):
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        return float('inf')


def sequence_by_first_seen(links):
    """Assign the existing number slots in chronological order."""
    values = [link.get('sequence') for link in links.values()]
    if all(type(value) is int and value > 0 for value in values) and len(set(values)) == len(links):
        slots = sorted(values)
    else:
        slots = range(1, len(links) + 1)

    def key(digest):
        link = links[digest]
        number = link.get('sequence')
        return instant(link.get('first')), number if type(number) is int and number > 0 else len(links) + 1, digest

    return dict(zip(sorted(links, key=key), slots))


def digest_ok(value):
    return isinstance(value, str) and bool(re.fullmatch('[0-9a-f]{64}', value))


def experience_key(identity):
    for field, prefix in (('universe_id', 'U'), ('place_id', 'P')):
        value = str(identity.get(field) or '')
        if re.fullmatch('[0-9]{1,24}', value):
            return prefix + value
    return 'Unknown'


class SharedView(SessionStore):
    def __init__(self, library, key='', visit=''):
        super().__init__(library.audio)
        self.layout = dict(mode='shared')
        self.key, self.visit_id = key, visit
        self.session_id = f'shared:{key}:{visit}'
        self.scope_name = tr('所有音频')
        self.display_names = {}
        self.name_order = {}
        self.cover_paths = {}
        self.record_info = {}
        self.global_playlists = {}
        self.visit_identity = {}
        self.blacklists = ({}, {})
        self.playlists = {}
        self.experience_folder = library.experience_folder(key) if key else None

    def save(self):
        raise RuntimeError('Edit shared audio through its catalogue')


class SharedLibrary:
    def __init__(self, root, appearance='hash'):
        self.root = Path(root) / 'All'
        self.audio = self.root / 'Audio'
        self.index = self.root / 'index.json'
        self.appearance = appearance
        self.visit = self.key = ''
        self.identity = {}
        self.blocked_visit = set()
        self.started_at = ''
        self.data = None
        self.stamp = None
        self.verified = {}
        self.pending_files = []

    def experience_folder(self, key):
        if not re.fullmatch(r'(?:[UP][0-9]{1,24}|Unknown)', key):
            raise ValueError('Invalid experience key')
        folder = self.root / 'Experiences' / key
        if any(path.is_symlink() or path.is_junction() for path in (self.root, folder.parent, folder)):
            raise ValueError(tr('共享库目录或索引不能是链接。'))
        return folder

    def reload(self):
        try:
            stat = self.index.stat()
            signature = stat.st_mtime_ns, stat.st_size, stat.st_ino
        except FileNotFoundError:
            signature = None
        if self.data is None or self.stamp != signature:
            if signature is None:
                data = dict(version=1, kind='audio-archive-shared', audio={}, experiences={}, visits={},
                            playlists={}, blacklist={})
            else:
                data = json.loads(self.index.read_text('utf-8'))
                if data.get('version') != 1 or data.get('kind') != 'audio-archive-shared':
                    raise ValueError(tr('共享库索引格式不受支持。'))
                if not all(isinstance(data.get(key), dict) for key in
                           ('audio', 'experiences', 'visits', 'playlists', 'blacklist')):
                    raise ValueError(tr('共享库索引格式不受支持。'))
            self.data, self.stamp = data, signature
        return self.data

    @contextmanager
    def transaction(self, after_commit=None):
        self.root.mkdir(parents=True, exist_ok=True)
        if any(path.is_symlink() or path.is_junction() for path in (self.root, self.audio, self.index)):
            raise ValueError(tr('共享库目录或索引不能是链接。'))
        lock = QLockFile(str(self.root / 'index.lock'))
        lock.setStaleLockTime(0)
        if not lock.tryLock(2500):
            raise OSError(tr('共享库正在被另一个进程修改。'))
        committed = False
        try:
            yield self.reload()
            atomic_json(self.index, self.data, compact=True)
            committed = True
            stat = self.index.stat()
            self.stamp = stat.st_mtime_ns, stat.st_size, stat.st_ino
            if after_commit:
                after_commit()
        except BaseException:
            if self.pending_files and not committed:
                self.discard_pending_files()
            self.data = None
            raise
        finally:
            self.pending_files.clear()
            lock.unlock()

    def discard_pending_files(self):
        # A failure after atomic replacement can still leave committed entries.
        self.data = None
        try:
            indexed = self.reload()['audio']
        except (OSError, ValueError):
            return
        for path in self.pending_files:
            if path.stem not in indexed:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass

    def experience(self, data, key, identity=None):
        entry = data['experiences'].setdefault(key, dict(identity={}, links={}, playlists={},
                                                        blacklist={}, next_sequence=1))
        if identity:
            entry['identity'].update({k: str(identity[k]) for k in
                                      ('universe_id', 'place_id', 'server_id', 'log_file', 'observed_at')
                                      if identity.get(k)})
        return entry

    def identify(self, identity):
        identity = dict(identity or {})
        if not identity.get('universe_id') and identity.get('place_id'):
            place = str(identity['place_id'])
            known = {exp['identity'].get('universe_id') for exp in self.reload()['experiences'].values()
                     if exp['identity'].get('place_id') == place and exp['identity'].get('universe_id')}
            if len(known) == 1:
                identity['universe_id'] = known.pop()
        return identity

    def begin(self, identity, archive):
        identity = self.identify(identity)
        key = experience_key(identity)
        self.visit, self.key, self.identity = uuid.uuid4().hex, key, identity
        self.started_at = identity.get('observed_at') or now()
        self.blocked_visit.clear()
        if key.startswith('U') and self.identity.get('place_id'):
            old_key = 'P' + str(self.identity['place_id'])
            if old_key in self.reload()['experiences']:
                self.key = old_key
                self.refresh_identity(identity, archive)
        self.attach(archive)
        return self.view(self.key)

    def identity_store(self, key):
        store = SessionStore(self.experience_folder(key))
        store.layout = {'mode': 'shared_identity'}
        store.session_id = 'shared-experience:' + key
        return store

    def attach(self, archive):
        if not self.key:
            return
        store = self.identity_store(self.key)
        folder = store.folder
        folder.mkdir(parents=True, exist_ok=True)
        from .experience import read_experience
        info = read_experience(store) or dict(version=1, session_id=store.session_id, status='pending',
                                              server_id='', place_id='', universe_id='')
        identity = {k: v for k, v in self.identity.items() if v}
        if any(info.get(k) != v for k, v in identity.items()) or info.get('latest_visit_id') != self.visit:
            info.update(identity, latest_visit_id=self.visit, decorated=True)
            atomic_json(folder / 'experience.json', info)
        entry = archive.entries.get(store.session_id)
        if not entry or entry['data'].get('latest_visit_id') != self.visit:
            archive.entries[store.session_id] = dict(store=store, data=info, inflight=False)
        archive.current_session_id = store.session_id

    def refresh_identity(self, identity, archive):
        if not self.key or not identity:
            return
        identity = self.identify(identity)
        if not identity.get('universe_id') and self.key.startswith('P'):
            entry = archive.entries.get('shared-experience:' + self.key, {})
            resolved = entry.get('data', {}).get('universe_id')
            if resolved:
                identity['universe_id'] = resolved
        key = experience_key(identity)
        if key == self.key:
            return
        if not (self.key.startswith('P') and key.startswith('U')
                and str(identity.get('place_id')) == self.key[1:]):
            return
        old_key = self.key
        with self.transaction() as data:
            old = data['experiences'].pop(old_key, None)
            target = self.experience(data, key, identity)
            if old:
                from .groups_ui import numbered_groups
                for digest, previous in old['links'].items():
                    link = self.link(target, digest, previous.get('first', ''), previous.get('original_name', ''))
                    if instant(previous.get('last')) != float('inf'):
                        self.link(target, digest, previous['last'], previous.get('original_name', ''))
                    if previous.get('alias'):
                        link.setdefault('alias', previous['alias'])
                target['playlists'] = numbered_groups(target['playlists'] | old['playlists'])
                target['blacklist'].update(old['blacklist'])
                for visit in data['visits'].values():
                    if visit['key'] == old_key:
                        visit['key'] = key
                        visit['identity']['universe_id'] = identity['universe_id']
        source = self.identity_store(old_key)
        target = self.identity_store(key)
        try:
            from .experience import atomic_bytes, read_experience, repair_folder_icon
            info = read_experience(source)
            if info and not target.folder.is_symlink() and not target.folder.is_junction():
                target.folder.mkdir(parents=True, exist_ok=True)
                for asset in ('experience.png', 'folder.ico', 'desktop.ini'):
                    before, after = source.folder / asset, target.folder / asset
                    if before.is_file() and not after.exists() and before.stat().st_size <= 8 * 1024 * 1024:
                        atomic_bytes(after, before.read_bytes())
                if (target.folder / 'folder.ico').exists():
                    repair_folder_icon(target.folder)
                if not (target.folder / 'experience.json').exists():
                    atomic_json(target.folder / 'experience.json', info | identity | {'session_id': target.session_id})
        except OSError:
            pass
        self.key, self.identity = key, identity
        self.blocked_visit = {(key if k == old_key else k, digest) for k, digest in self.blocked_visit}
        archive.entries.pop('shared-experience:' + old_key, None)
        self.attach(archive)

    def audio_path(self, digest, record):
        name = record['filename']
        if not digest_ok(digest) or not safe_name(name) or Path(name).stem != digest:
            raise ValueError(tr('共享库索引格式不受支持。'))
        return self.audio / name

    def matches(self, path, digest, cancelled):
        try:
            stat = path.stat()
            if path.is_symlink() or not path.is_file():
                return False
            sig = (stat.st_size, stat.st_mtime_ns, stat.st_ino)
            if self.verified.get((path, digest)) == sig:
                return True
            if file_hash(path, cancelled) != digest:
                return False
            after = path.stat()
            if sig != (after.st_size, after.st_mtime_ns, after.st_ino):
                return False
            if len(self.verified) >= 8192:
                self.verified.clear()
            self.verified[path, digest] = sig
            return True
        except InterruptedError:
            raise
        except OSError:
            return False

    def ensure_audio(self, data, path, digest, original_name, when, cancelled, extension=''):
        current = data['audio'].get(digest)
        if current:
            target = self.audio_path(digest, current)
            if target.exists() and not self.matches(target, digest, cancelled):
                raise OSError(tr('共享库文件校验失败：{0}', target.name))
            if target.is_file():
                if when and instant(when) < instant(current['backed_at']):
                    current['backed_at'] = when
                return current, False
        info = metadata(path)
        suffix = info['extension'] or extension
        if not re.fullmatch(r'\.[a-z0-9]{1,10}', suffix):
            suffix = '.audio'
        target = self.audio / (current['filename'] if current else digest + suffix)
        self.audio.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            temporary = self.audio / ('.' + uuid.uuid4().hex + '.part')
            try:
                copy_verified(path, temporary, digest, cancelled)
                size = temporary.stat().st_size
                os.replace(temporary, target)
                self.pending_files.append(target)
            finally:
                if temporary.exists():
                    temporary.unlink()
        else:
            if not self.matches(target, digest, cancelled):
                raise OSError(tr('共享库文件校验失败：{0}', target.name))
            size = target.stat().st_size
        if current:
            return current, False
        record = Record(digest, target.name, original_name, size, digest, when,
                        info['title'], info['duration'], info['sample_rate'], info['format'],
                        source_sha256=digest, codec=info['codec'], original_title=info['title'])
        data['audio'][digest] = current = asdict(record)
        return current, True

    def link(self, exp, digest, when, original_name):
        if digest not in exp['links']:
            exp['links'][digest] = dict(sequence=exp['next_sequence'], first=when, last=when,
                                        original_name=original_name)
            exp['next_sequence'] += 1
        link = exp['links'][digest]
        if when and instant(when) < instant(link.get('first')):
            link['first'] = when
        if when and (not link.get('last') or instant(when) > instant(link['last'])):
            link['last'] = when
        return link

    def ingest(self, path, original_name, cancelled, *, digest=None):
        digest = digest or file_hash(path, cancelled)
        if not digest_ok(digest):
            raise ValueError('Invalid source SHA-256')
        result, = self.ingest_batch(((path, original_name, digest, now()),), cancelled)
        if isinstance(result, Exception):
            raise result
        return result

    def ingest_batch(self, entries, cancelled):
        if not entries:
            return []
        data = self.reload()
        blocked = [self.block_status(data, digest) for _, _, digest, _ in entries]
        if all(blocked):
            return [(None, False, status) for status in blocked]

        results = []
        with self.transaction() as data:
            for path, original_name, digest, when in entries:
                if cancelled():
                    raise InterruptedError(tr('操作已取消'))
                reason = self.block_status(data, digest)
                if reason:
                    results.append((None, False, reason))
                    continue
                exp = self.experience(data, self.key, self.identity)
                local = digest in exp['links']
                try:
                    record, added = self.ensure_audio(data, path, digest, original_name, when, cancelled)
                except InterruptedError:
                    raise
                except (OSError, ValueError) as exc:
                    results.append(exc)
                    continue
                visit = data['visits'].setdefault(self.visit, dict(key=self.key, started_at=self.started_at or when,
                                                                  identity=self.identity, audio={}))
                visit['audio'].setdefault(digest, when)
                visit.setdefault('observations', {}).setdefault(digest, []).append({'at': when, 'source': original_name})
                self.link(exp, digest, when, original_name)
                status = '已备份' if added else '重复(体验)' if local else '重复(全局)'
                results.append((Record(**record), added, tr(status)))
            if cancelled():
                raise InterruptedError(tr('操作已取消'))
        return results

    def block_status(self, data, digest):
        if digest in data['blacklist']:
            return tr('黑名单(全局)')
        if digest in data['experiences'].get(self.key, {}).get('blacklist', {}):
            return tr('黑名单(体验)')
        if (self.key, digest) in self.blocked_visit or ('', digest) in self.blocked_visit:
            return tr('已删除 · 本次不收录')
        return ''

    def info(self, key, exp):
        from .experience import read_experience
        view = SessionStore(self.experience_folder(key))
        view.session_id = 'shared-experience:' + key
        return exp['identity'] | read_experience(view)

    def view(self, key='', visit_id=''):
        data = self.reload()
        visit = data['visits'].get(visit_id, {})
        if visit and visit['key'] != key:
            key = visit['key']
        view = SharedView(self, key, visit_id)
        view.revision = self.stamp
        exp = data['experiences'].get(key)
        selected = exp['links'] if exp else ({} if key else data['audio'])
        if visit_id:
            selected = {digest: selected[digest] for digest in visit.get('audio', {}) if digest in selected}
            view.visit_identity = dict.fromkeys(('server_id', 'place_id', 'universe_id'), '') | visit.get('identity', {})
        playlists = exp['playlists'] if exp else data['playlists'] if not key else {}
        view.playlists = {pid: p | {'members': list(p['members'])} for pid, p in playlists.items()}
        if key:
            visible = selected.keys()
            view.global_playlists = {pid: p | {'members': [r for r in p['members'] if r in visible]}
                                     for pid, p in data['playlists'].items()}
        view.blacklists = dict(data['blacklist']), dict(exp['blacklist']) if exp else {}
        if exp:
            view.scope_name = self.info(key, exp).get('name') or (tr('未识别体验') if key == 'Unknown' else key)
            if visit and visit.get('started_at'):
                view.scope_name += f" · {visit['started_at'][:19].replace('T', ' ')}" 
        sources = defaultdict(list)
        experiences, sequences, art = {}, {}, {}
        if not key and self.appearance != 'hash':
            for other, entry in data['experiences'].items():
                for digest, link in entry['links'].items():
                    sources[digest].append((other, link))
        for digest in selected:
            entry = data['audio'].get(digest)
            if not entry:
                continue
            self.audio_path(digest, entry)
            record = Record(**entry)
            context_key, link = key, selected[digest] if key else {}
            if not key and sources[digest] and self.appearance != 'hash':
                choose = min if self.appearance == 'first' else max
                stamp = 'first' if self.appearance == 'first' else 'last'
                candidates = [item for item in sources[digest] if instant(item[1].get(stamp)) != float('inf')]
                if candidates:
                    context_key, link = choose(candidates, key=lambda item: instant(item[1].get(stamp)))
            if context_key:
                if context_key not in experiences:
                    experience = data['experiences'][context_key]
                    experiences[context_key] = self.info(context_key, experience)
                    sequences[context_key] = sequence_by_first_seen(experience['links'])
                    cover = self.experience_folder(context_key) / 'experience.png'
                    try:
                        art[context_key] = (cover, cover.stat().st_mtime_ns)
                    except OSError:
                        art[context_key] = (cover, 0)
                info = experiences[context_key]
                sequence = sequences[context_key][digest]
                if key and visit:
                    info = info | view.visit_identity
                view.record_info[digest] = info
                view.cover_paths[digest] = art[context_key]
                label = clean_component(info.get('name') or context_key, 48)
                parts = [label, f"{sequence:06d}", clean_component(record.original_title, 70)]
                shown = ' - '.join(part for part in parts if part) + Path(record.filename).suffix
            else:
                sequence, label = 0, ''
                shown = record.filename
            if key:
                record = replace(record, options=dict(record.options), original_name=link.get('original_name') or record.original_name,
                                 backed_at=visit.get('audio', {}).get(digest, '') if visit_id else link.get('first', ''),
                                 sequence=sequence)
            alias = link.get('alias') if key else entry.get('options', {}).get('shared_alias')
            view.display_names[digest] = alias or shown
            view.name_order[digest] = (label.casefold(), context_key, sequence, (alias or shown).casefold(), digest)
            view.records.append(record)
        return view

    def history_entries(self, days=0, *, experience_limit=0):
        data = self.reload()
        experiences = data['experiences']
        latest = {}
        counts = defaultdict(int)
        visible_visits = []
        cutoff = (datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
                  - timedelta(days=max(0, days - 1))).timestamp()

        def timestamp(value):
            value = instant(value)
            return value if value != float('inf') else float('-inf')

        for visit_id, visit in data['visits'].items():
            key = visit['key']
            if key not in experiences or not visit['audio']:
                continue
            stamp = visit.get('ended_at') or visit['started_at']
            if timestamp(stamp) > timestamp(latest.get(key)):
                latest[key] = stamp
            if not visit.get('imported'):
                counts[key] += 1
            when = visit['started_at']
            if not days or timestamp(when) >= cutoff:
                visible_visits.append((visit_id, visit))

        keys = [key for key, exp in experiences.items() if exp['links']]
        for key in keys:
            if key not in latest:
                stamps = (link.get('last') or link.get('first') or '' for link in experiences[key]['links'].values())
                latest[key] = max(stamps, key=timestamp, default='')
        keys.sort(key=lambda key: (timestamp(latest[key]), key), reverse=True)
        if experience_limit:
            keys = keys[:experience_limit]
        needed = set(keys).union(visit['key'] for _, visit in visible_visits)
        info = {key: self.info(key, experiences[key]) for key in needed}
        covers = {key: str(self.experience_folder(key)) for key in needed}

        def size_of(ids):
            return sum(data['audio'][digest].get('size', 0) for digest in ids if digest in data['audio'])
        rows = [dict(folder=str(self.root), cover_folder='', day='', time='', name=tr('所有音频'), size_bytes=size_of(data['audio']),
                     count=len(data['audio']), status=tr('共享库'), description='', kind='shared-all',
                     place_id='', universe_id='', server_id='', shared_scope=('', ''))]

        def summary(key, when, ids, visit_id='', identity=None, estimated=False):
            details = info[key]
            folder = covers[key]
            scope = identity if identity is not None else details
            status = '获取失败' if details.get('error') else '备份日期' if estimated else '已识别' if details.get('name') else '未识别'
            return dict(folder=f'{folder}#{visit_id}' if visit_id else folder, cover_folder=folder,
                        day=when[:10], time=when[11:19], count=len(ids), size_bytes=size_of(ids),
                        name=details.get('name') or (tr('未识别体验') if key == 'Unknown' else key),
                        status=tr(status), fetch_error=str(details.get('error') or ''),
                        description=details.get('description', ''), kind='time' if visit_id else 'experience',
                        visits=counts[key], shared_scope=(key, visit_id),
                        **{k: scope.get(k, '') for k in ('place_id', 'universe_id', 'server_id')})

        for key in keys:
            rows.append(summary(key, latest[key], experiences[key]['links']))
        for visit_id, visit in visible_visits:
            rows.append(summary(visit['key'], visit['started_at'], visit['audio'], visit_id,
                                visit.get('identity', {}), visit.get('imported', False)))
        return rows

    def verify(self, view, cancelled):
        count, issues = 0, []
        for record in view.records:
            path = self.audio_path(record.id, asdict(record))
            if self.matches(path, record.id, cancelled):
                count += 1
            else:
                issues.append(str(path))
        return count, issues

    def remove(self, key, ids, *, globally=False, blacklist=False, cancelled=lambda: False):
        holding, blocked = [], set()
        def dispose():
            for path in holding:
                try:
                    path.unlink()
                except OSError:
                    pass
        with self.transaction(dispose) as data:
            entries = list(data['experiences'].items()) if globally else [(key, data['experiences'][key])]
            for digest in ids:
                record = data['audio'].get(digest)
                if not record:
                    continue
                if globally:
                    path = self.audio_path(digest, record)
                    quarantine = self.root / 'Quarantine'
                    quarantine.mkdir(exist_ok=True)
                    if quarantine.is_symlink() or quarantine.is_junction():
                        raise ValueError(tr('共享库目录或索引不能是链接。'))
                    # Safeguard the immutable file before committing the index.
                    if path.exists():
                        dest = quarantine / (uuid.uuid4().hex[:8] + '-' + path.name)
                        copy_verified(path, dest, digest, cancelled)
                        self.pending_files.append(dest)
                        holding.append(path)
                    del data['audio'][digest]
                    for playlist in data['playlists'].values():
                        playlist['members'] = [i for i in playlist['members'] if i != digest]
                    if blacklist:
                        data['blacklist'][digest] = record['original_title'] or record['filename']
                for exp_key, exp in entries:
                    exp['links'].pop(digest, None)
                    for playlist in exp['playlists'].values():
                        playlist['members'] = [i for i in playlist['members'] if i != digest]
                    if blacklist and not globally:
                        exp['blacklist'][digest] = record['original_title'] or record['filename']
                    blocked.add((exp_key, digest))
                if globally:
                    blocked.add(('', digest))
                affected = {k for k, _ in entries}
                for visit in data['visits'].values():
                    if visit['key'] in affected:
                        visit['audio'].pop(digest, None)
                        visit.get('observations', {}).pop(digest, None)
        self.blocked_visit.update(blocked)

    def export(self, view, records, destination, names, tags, cancelled, *, options=None,
               progress=lambda _: None, issues=None):
        from .clipboard_cache import batch_name
        from .manual_naming import manual_filename
        destination = Path(destination).resolve()
        if destination == self.root.resolve() or self.root.resolve() in destination.parents:
            raise ValueError(tr('请选择共享库以外的目标目录。'))
        folder = destination / batch_name()
        options = dict(options or {}, tags=tags)
        used, warnings, paths = set(), [], []
        with tempfile.TemporaryDirectory(prefix='.audio-export-', dir=destination) as staging:
            staged = Path(staging) / 'files'
            staged.mkdir()
            for index, record in enumerate(records):
                if cancelled():
                    raise InterruptedError(tr('操作已取消'))
                source = self.audio_path(record.id, asdict(record))
                name = {'display': view.display_names.get(record.id, source.name), 'hash': source.name,
                        'original': record.original_name or source.name}[names]
                stem = clean_component(Path(name).stem if names != 'original' else Path(name).name.removesuffix(source.suffix), 110)
                suffix = audio_suffix(source, options)
                try:
                    name = manual_filename(stem, suffix)
                except ValueError:
                    name = record.id + suffix
                name = available_delivery_name(name, used)
                output = staged / name

                def file_progress(fraction):
                    progress((index, len(records), source.name, fraction))

                if issues is not None:
                    file_progress(0)
                try:
                    cover, revision = view.cover_paths.get(record.id, (None, 0))
                    cover_bytes = (cover.read_bytes() if revision and 'cover' in tags.get('fields', {})
                                   and cover.is_file() and cover.stat().st_size <= 8 * 1024 * 1024 else b'')
                    _, notices = stage_delivery(
                        source, output, replace(record, sha256=record.id), options,
                        view.record_info.get(record.id, {}), cover_bytes, cancelled,
                        progress=file_progress,
                    )
                    warnings.extend(notices)
                    for notice in notices:
                        add_transfer_issue(issues, source, name, notice)
                    paths.append(str(folder / name))
                except InterruptedError:
                    raise
                except TRANSFER_ERRORS as exc:
                    if issues is None:
                        raise
                    output.unlink(missing_ok=True)
                    warnings.append(str(exc))
                    add_transfer_issue(issues, source, name, exc, failed=True)
                progress((index + 1, len(records)))
            if cancelled():
                raise InterruptedError(tr('操作已取消'))
            if paths:
                os.utime(staged, None)
                staged.rename(folder)
        return paths, warnings
