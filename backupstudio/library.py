"""Experience collections: stable identity, content deduplication and visit history."""
from dataclasses import replace
from pathlib import Path
import json
from math import isfinite
import os
import time
import uuid
from .storage import SessionStore, atomic_json, file_hash, timestamp
from .experience import read_experience, folder_title
from .i18n import tr
from .restore import checkpoint


def identity_key(identity):
    identity = identity or {}
    return ':'.join(str(identity.get(k, '')) for k in ('log_file', 'server_id', 'place_id'))


def applied_info(store, latest=None):
    data = dict(latest if latest is not None else read_experience(store))
    if store and store.layout.get('mode') == 'experience':
        data.update(data.get('applied_info') or {})
        data['_filename_name'] = data.get('applied_filename_name') or data.get('applied_info', {}).get('name', '')
    return data


def list_libraries(root, days=None):
    parent = Path(root) / 'Experiences'
    if not parent.is_dir() or parent.is_symlink():
        return []
    result = []
    cutoff = time.time() - int(days) * 86400 if days else 0
    for folder in parent.iterdir():
        if not folder.is_dir() or folder.is_symlink() or folder.name.startswith('.'):
            continue
        try:
            summary = json.loads((folder / '.library-summary.json').read_text('utf-8'))
            activity = float(summary['last_activity'])
            if not isfinite(activity):
                raise ValueError('Invalid library activity')
            if activity < cutoff:
                continue
            result.append((activity, folder))
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            # Interrupted summary writes never make a valid indexed library vanish.
            if (folder / 'index.json').is_file():
                try:
                    activity = folder.stat().st_mtime
                except OSError:
                    continue
                if activity >= cutoff:
                    result.append((activity, folder))
    return [(str(activity), folder) for activity, folder in sorted(result, reverse=True)]


class LibraryManager:
    def __init__(self, root, settings):
        self.root = Path(root) / 'Experiences'
        self.settings = settings
        self.stores = {}
        self.visit = None
        self.visits = {}
        self.dirty = {}
        self.last_added = {}
        self.visit_dirty = False
        self.cache_folder = None

    def find(self, key):
        stored = self.stores.get(key)
        if stored and stored.path.exists():
            return stored.load()
        if self.root.exists():
            for folder in self.root.iterdir():
                if (not folder.is_dir() or folder.is_symlink() or folder.name.startswith('.')
                        or not folder.name.startswith(key)):
                    continue
                store = SessionStore(folder).load()
                if store.layout.get('key') == key:
                    store.recover()
                    self.stores[key] = store
                    return store
        return None

    def begin(self, identity=None):
        try:
            self.finish()
        except (OSError, ValueError):
            # A failed old sidecar must never redirect a new visit to the old
            # collection. The original archive files remain available to recover.
            self.visit = None
        self.visit = dict(id=uuid.uuid4().hex, started_at=timestamp(), ended_at='',
                          identity=dict(identity or {}), audio_ids=[], aliases={})
        self.visit_dirty = True

    def finish(self):
        if self.visit:
            self.visit['ended_at'] = timestamp()
            self.visit_dirty = True
            self.flush()
            self.visit = None
        self.settle(force=True)

    def select(self, identity, archive, cancelled=lambda: False):
        identity = dict(identity or {})
        if self.visit is None:
            self.begin(identity)
        universe, place = str(identity.get('universe_id') or ''), str(identity.get('place_id') or '')
        if self.cache_folder and place.isdigit():
            from .experience_cache import ExperienceCache
            cache = ExperienceCache(self.cache_folder, self.settings.experience_cache_hours)
            if universe.isdigit():
                cache.put_place(place, universe)
            else:
                universe = cache.get_place(place)
                if universe:
                    identity['universe_id'] = universe
        key = 'U' + universe if universe.isdigit() else 'P' + place if place.isdigit() else 'Pending-' + self.visit['id']
        store = self.find(key)
        if store is None:
            self.root.mkdir(parents=True, exist_ok=True)
            folder = self.root / key
            if folder.exists():
                # Never adopt an arbitrary user directory by its name alone.
                folder = self.root / (key + ' - ' + uuid.uuid4().hex[:8])
            folder.mkdir()
            store = SessionStore(folder)
            store.layout = dict(mode='experience', key=key, universe_id=universe, place_id=place,
                                last_activity=time.time(), visits=0)
            store.save()
            self.stores[key] = store
            data = dict(version=1, session_id=store.session_id, status='pending' if place else 'unknown',
                        base_folder=key, name='', description='', server_id='', place_id=place,
                        universe_id=universe, applied_info={})
            atomic_json(folder / 'experience.json', data)
            try:
                checkpoint(store, self.settings, tr('创建体验库'), cancelled)
            except (OSError, ValueError) as exc:
                store.warning = tr('还原点暂未保存：{0}', exc)
        store.recover()
        data = read_experience(store)
        # The collection identity is immutable, visits contain the changing server.
        data.update(identity, universe_id=universe or data.get('universe_id', ''),
                    latest_visit_id=self.visit['id'])
        if place and data.get('status') == 'unknown':
            data['status'] = 'pending'
        atomic_json(store.folder / 'experience.json', data)
        self.attach(store, archive, data)
        try:
            visits = json.loads((store.folder / 'visits.json').read_text('utf-8'))
        except FileNotFoundError:
            visits = dict(version=1, session_id=store.session_id, visits=[])
        if visits.get('session_id') != store.session_id or not isinstance(visits.get('visits'), list):
            raise ValueError(tr('体验进入记录损坏，请保留目录并检查。'))
        if not any(v['id'] == self.visit['id'] for v in visits['visits']):
            visits['visits'].append(self.visit)
        self.visits[store.session_id] = store, visits
        self.visit_dirty = True
        self.flush()
        store.layout.update(last_activity=time.time(), visits=len(visits['visits']))
        store.save()
        self.summary(store)
        return store

    def attach(self, store, archive, data=None):
        data = data or read_experience(store)
        entry = archive.entries.get(store.session_id)
        if entry is None:
            archive.entries[store.session_id] = dict(store=store, data=data, inflight=False)
        else:
            # Old visit replies are rejected by a token change before any write.
            identity_keys = ('server_id', 'place_id', 'latest_visit_id')
            if any(entry['data'].get(key) != data.get(key) for key in identity_keys):
                entry.update(inflight=False, token=uuid.uuid4().hex)
            entry.update(store=store, data=data)
        archive.current_session_id = store.session_id

    def observe(self, store, record, source_name, added):
        if not self.visit:
            return
        visit = self.visit
        if record.id not in visit['audio_ids']:
            visit['audio_ids'].append(record.id)
            record.seen_count += 1
        names = visit['aliases'].setdefault(record.id, [])
        if source_name not in names and len(names) < 16:
            names.append(source_name)
        record.last_seen_at = timestamp()
        self.visit_dirty = True
        store.layout['last_activity'] = time.time()
        self.dirty[store.session_id] = store
        if added:
            self.last_added[store.session_id] = time.monotonic()

    def flush(self):
        for sid, (store, data) in list(self.visits.items()):
            if self.visit_dirty and self.visit and any(v['id'] == self.visit['id'] for v in data['visits']):
                data['visits'] = [dict(self.visit) if v['id'] == self.visit['id'] else v for v in data['visits']]
                atomic_json(store.folder / 'visits.json', data)
        for store in self.dirty.values():
            store.save(preserve_content_index=True)
            self.summary(store)
        self.dirty.clear()
        self.visit_dirty = False

    def settle(self, cancelled=lambda: False, force=False):
        self.flush()
        for sid, last in list(self.last_added.items()):
            if force or time.monotonic() - last >= 2:
                store = next((s for s in self.stores.values() if s.session_id == sid), None)
                if store:
                    try:
                        checkpoint(store, self.settings, tr('收录新音频'), cancelled)
                    except (OSError, ValueError) as exc:
                        store.warning = tr('还原点暂未保存：{0}', exc)
                self.last_added.pop(sid, None)

    def blocked(self, store, digest, identity):
        path = store.folder / '.rollback-block.json'
        try:
            data = json.loads(path.read_text('utf-8'))
            if data['identity'] != identity_key(identity):
                path.unlink()
                return False
            return digest in data['hashes']
        except FileNotFoundError:
            return False

    def summary(self, store):
        info = read_experience(store)
        atomic_json(store.folder / '.library-summary.json', dict(session_id=store.session_id,
                    last_activity=store.layout.get('last_activity', time.time()), visits=store.layout.get('visits', 0),
                    count=len(store.records), name=info.get('name', ''), universe_id=info.get('universe_id', ''),
                    place_id=info.get('place_id', ''), restore_count=len(list((store.folder / '.restore' / 'points').glob('*.json')))))

    def reconcile(self, store, engine, cancelled=lambda: False):
        """Resolve Place to Universe; merge via copy journals, never overwrite audio.

        The old folder is retained as a hidden recovery collection after a merge.
        Re-running after interruption deduplicates already committed imports.
        """
        info = read_experience(store)
        universe = str(info.get('universe_id') or '')
        if not universe.isdigit() or store.layout.get('key') == 'U' + universe:
            return store, [], []
        key = 'U' + universe
        target = self.find(key)
        old = store.folder
        if target is None or target.session_id == store.session_id:
            store.layout.update(key=key, universe_id=universe)
            store.save()
            self.stores.pop('P' + str(info.get('place_id', '')), None)
            self.stores[key] = store
            return store, [], []
        checkpoint(target, self.settings, tr('归并体验库之前'), cancelled)
        from .deletion import merge_rules, block_reason
        from .groups_ui import audio_groups, numbered_groups, playlist_ids
        merge_rules(store, target)
        source_groups = audio_groups(store)
        if source_groups:
            target_groups = audio_groups(target)
            target.layout['audio_groups'] = numbered_groups(target_groups | {
                key: group for key, group in source_groups.items() if key not in target_groups
            })
        combined_groups = audio_groups(target)
        changes = []
        mapping = {}
        for record in list(store.records):
            if block_reason(target, record.source_sha256 or record.sha256, info):
                continue
            source = store.folder / record.filename
            if not record.sha256 or file_hash(source, cancelled) != record.sha256:
                raise ValueError(tr('备份已被外部修改，未归并体验库。'))
            existing = target.content_record(record.source_sha256 or record.sha256, cancelled)
            added = existing is None
            if added:
                meta = dict(title=record.original_title, extension=source.suffix, duration=record.duration,
                            sample_rate=record.sample_rate, format=record.format, codec=record.codec,
                            _policy=record.options, _experience=applied_info(target),
                            _source_sha256=record.source_sha256 or record.sha256)
                imported, _ = target.copy_source(source, meta, cancelled, source_name=record.original_name,
                                                 expected_hash=record.sha256)
                # Formal tagged bytes may differ from the immutable source hash.
                imported.source_sha256 = record.source_sha256 or record.sha256
                imported.backed_at = record.backed_at
                imported.name_stamp = record.name_stamp
                imported.original_title = record.original_title
                imported.customized = list(record.customized)
                imported.comment_state = dict(record.comment_state)
                imported.metadata_restored_at = record.metadata_restored_at
                imported.seen_count, imported.last_seen_at = record.seen_count, record.last_seen_at
                existing = imported
            existing.playlist_ids = list(dict.fromkeys(playlist_ids(existing, combined_groups) + playlist_ids(record, source_groups)))
            existing.group_id = next(iter(existing.playlist_ids), '')
            if added:
                target.save()
            from .metadata_restore import copy_snapshot
            copy_snapshot(store.folder, record, target.folder, existing)
            if record.manual_name and not existing.manual_name:
                from .manual_naming import manual_plan
                from .renaming import rename_batch
                stem = Path(record.filename).stem
                candidate, number = stem, 2
                occupied = {p.name.casefold() for p in target.folder.iterdir() if p.name != existing.filename}
                while (candidate + Path(existing.filename).suffix).casefold() in occupied:
                    candidate = f'{stem} ({number})'; number += 1
                plan = manual_plan(target, existing, candidate)
                plan[existing.id].manual_named_at = record.manual_named_at
                renamed = rename_batch(target, [existing.id], plan, cancelled)
                if renamed.get('error') or renamed['warnings']:
                    raise ValueError(renamed.get('error') or '; '.join(renamed['warnings']))
                existing = next(r for r in target.records if r.id == existing.id)
            changes.append((str(source), str(target.folder / existing.filename), existing))
            mapping[record.id] = existing.id
        previous = read_experience(target)
        for name in ('experience.png', 'folder.ico', 'desktop.ini'):
            source = old / name
            if source.is_file() and not source.is_symlink() and not (target.folder / name).exists():
                from .experience import atomic_bytes
                atomic_bytes(target.folder / name, source.read_bytes())
        previous.update({k: v for k, v in info.items() if k not in ('session_id', 'applied_info', 'base_folder')})
        previous.update(session_id=target.session_id, decorated=False)
        atomic_json(target.folder / 'experience.json', previous)
        def visits_for(s):
            try:
                return json.loads((s.folder / 'visits.json').read_text('utf-8'))['visits']
            except FileNotFoundError:
                return []
        combined = visits_for(target)
        known = {v['id'] for v in combined}
        for v in visits_for(store):
            v = dict(v)
            v['audio_ids'] = list(dict.fromkeys(mapping.get(i, i) for i in v['audio_ids']))
            v['aliases'] = {mapping.get(i, i): names for i, names in v.get('aliases', {}).items()}
            if v['id'] not in known:
                combined.append(v); known.add(v['id'])
        atomic_json(target.folder / 'visits.json', dict(version=1, session_id=target.session_id, visits=combined))
        target.layout.update(last_activity=time.time(), visits=len(combined))
        for record in target.records:
            sightings = [v['started_at'] for v in combined if record.id in v['audio_ids']]
            record.seen_count = len(sightings)
            if sightings:
                record.last_seen_at = max(sightings)
        target.save(); self.summary(target)
        checkpoint(target, self.settings, tr('归并体验库之后'), cancelled)
        retired = old.parent / ('.merged-' + store.session_id)
        if retired.exists():
            raise ValueError(tr('体验库归并恢复目录已存在，请保留目录并检查。'))
        old.rename(retired)
        for k, v in list(self.stores.items()):
            if v.session_id == store.session_id:
                self.stores.pop(k)
        self.stores[key] = target
        self.visits.pop(store.session_id, None)
        if self.visit:
            self.visit['audio_ids'] = list(dict.fromkeys(mapping.get(i, i) for i in self.visit['audio_ids']))
            self.visit['aliases'] = {mapping.get(i, i): names for i, names in self.visit['aliases'].items()}
            self.visits[target.session_id] = target, dict(version=1, session_id=target.session_id, visits=combined)
        engine.experience.entries.pop(store.session_id, None)
        self.attach(target, engine.experience, previous)
        if engine.store and engine.store.session_id == store.session_id:
            engine.store = target
        by_path = {old_path: Path(new) for old_path, new, _ in changes}
        engine.committed = {name: (sig, by_path.get(str(path), path)) for name, (sig, path) in engine.committed.items()}
        return target, [(old, target.folder, store.session_id)], changes
