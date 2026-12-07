"""Read-only discovery of legacy originals and idempotent shared-library import."""
from collections import Counter, defaultdict
from contextlib import contextmanager
import hashlib
from io import BytesIO
import time
import json
from pathlib import Path
import shutil
import tempfile

from .i18n import tr
from .experience import atomic_bytes, image_assets, read_experience, repair_folder_icon
from .groups_ui import audio_groups, next_group_number, playlist_ids
from .metadata_restore import legacy_candidates, read_snapshot, write_tags
from .shared import digest_ok, experience_key, sequence_by_first_seen
from .ogg_recovery import vorbis_candidates
from .storage import SessionStore, atomic_json, safe_name


def check_cancelled(cancelled):
    if cancelled():
        raise InterruptedError(tr('操作已取消'))


def discover(root, cancelled):
    stores = []
    for folder in (Path(root) / 'Experiences').glob('*'):
        check_cancelled(cancelled)
        if folder.name.startswith('.') or (folder.is_symlink() or folder.is_junction()) or not (folder / 'index.json').is_file():
            continue
        try:
            store = SessionStore(folder).load()
        except (OSError, ValueError):
            continue
        if store.layout.get('mode') == 'experience':
            stores.append(store)
    return stores


MAX_RESTORE_MEMORY = 24 * 1024 * 1024


def original_candidates(root, stores, wanted, cancelled):
    """Index available originals once, including the separate time archives."""
    paths = defaultdict(list)
    if not wanted:
        return paths
    for store in stores:
        check_cancelled(cancelled)
        for record in store.records:
            if record.sha256 in wanted:
                paths[record.sha256].append((store.folder / record.filename, 'experience'))
        objects = store.folder / '.restore' / 'objects'
        if objects.is_dir() and not objects.is_symlink() and not objects.is_junction():
            for path in objects.iterdir():
                if path.name in wanted:
                    paths[path.name].append((path, 'checkpoint'))
    for index in Path(root).glob('20??-??-??/*/index.json'):
        check_cancelled(cancelled)
        try:
            if index.is_symlink() or any(p.is_junction() or p.is_symlink() for p in (index.parent, index.parent.parent)):
                continue
            raw = json.loads(index.read_bytes())
            for item in raw.get('files', ()):
                digest = item.get('sha256')
                name = item.get('filename', '')
                if digest in wanted and safe_name(name):
                    paths[digest].append((index.parent / name, 'time'))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return paths


def restore_bytes(current, record, snapshot, temporary, cancelled):
    """Rebuild the exact bitstream. A SHA-256 match is required for all trials."""
    from mutagen import File, MutagenError
    from mutagen.oggvorbis import OggVorbis
    from mutagen.oggopus import OggOpus
    digest = record.source_sha256
    try:
        check_cancelled(cancelled)
        tags = snapshot['tags'] if snapshot else None
        if current.suffix.lower() in ('.ogg', '.oga', '.opus') and current.stat().st_size <= MAX_RESTORE_MEMORY:
            raw = current.read_bytes()
            if hashlib.sha256(raw).hexdigest() != record.sha256:
                return False
            sample = File(BytesIO(raw))
            if not isinstance(sample, (OggVorbis, OggOpus)) or sample.tags is None:
                return False
            if tags is not None and tags.get('codec') != type(sample).__name__:
                return False
            vendor = tags.get('vendor', '') if tags is not None else sample.tags.vendor
            if tags is not None:
                values = [(k, item) for k, items in tags['values'].items() for item in items]
                expected = Counter((k.casefold(), v) for k, v in values)
                observed = [(k, v) for k, v in sample.tags if (k.casefold(), v) in expected]
                recipes = []
                if Counter((k.casefold(), v) for k, v in observed) == expected:
                    recipes.append((observed, 0))
                # Keep the current relative field order, restoring the original
                # values for fields which the old backup replaced.
                by_key = {k.casefold(): items for k, items in tags['values'].items()}
                ordered_keys = dict.fromkeys(k.casefold() for k, _ in sample.tags)
                preserved = [(k, v) for k in dict.fromkeys((*ordered_keys, *by_key)) for v in by_key.get(k, ())]
                recipes.append((preserved, 0))
                recipes.extend(((values, 0), ([(k.upper(), v) for k, v in values], 0), (values, None)))
            else:
                # Old label edits leave encoder and other technical fields intact.
                # Accept a candidate solely when the original file hash confirms it.
                editable = {'title', 'album', 'artist', 'date', 'comment', 'description',
                            'metadata_block_picture', 'coverart', 'coverartmime'}
                untouched = [(k, v) for k, v in sample.tags if k.casefold() not in editable]
                encoder = [(k, v) for k, v in untouched if k.casefold() == 'encoder']
                recipes = [(untouched, 0), (encoder, 0), ([], 0)]
            recipes = list(dict.fromkeys((tuple(values), padding) for values, padding in recipes))
            if isinstance(sample, OggVorbis):
                for rebuilt in vorbis_candidates(raw, sample.tags, vendor, recipes, cancelled):
                    if hashlib.sha256(rebuilt).hexdigest() == digest:
                        temporary.write_bytes(rebuilt)
                        return True
                return False
            for values, padding in recipes:
                check_cancelled(cancelled)
                stream = BytesIO(raw)
                audio = type(sample)(stream)
                list.clear(audio.tags)
                audio.tags.extend(values)
                audio.tags.vendor = vendor
                audio.save(stream, padding=(None if padding is None else lambda _: padding))
                with stream.getbuffer() as rebuilt:
                    if hashlib.sha256(rebuilt).hexdigest() == digest:
                        temporary.write_bytes(rebuilt)
                        return True
            return False
        check_cancelled(cancelled)
        if tags is None:
            if current.suffix.lower() != '.mp3':
                return False
            tags = {'codec': 'MP3', 'prefix': '', 'tail': ''}
        shutil.copyfile(current, temporary)
        for padding in ((0, None) if tags.get('codec') in ('OggVorbis', 'OggOpus') else (None,)):
            check_cancelled(cancelled)
            if padding is None and tags.get('codec') in ('OggVorbis', 'OggOpus'):
                shutil.copyfile(current, temporary)
            write_tags(temporary, tags, cancelled, padding=padding)
            if verify_hash(temporary, digest, cancelled):
                return True
    except InterruptedError:
        raise
    except (OSError, ValueError, KeyError, TypeError, MutagenError):
        pass
    return False


def verify_hash(path, digest, cancelled):
    from .storage import file_hash
    return file_hash(path, cancelled) == digest


@contextmanager
def find_original(library, data, store, record, candidates, recovery, cache, temporary, cancelled, failures):
    digest = record.source_sha256
    if not digest_ok(digest):
        yield None, 'missing_hash'
        return
    current = store.folder / record.filename
    archived = data['audio'].get(digest)
    if archived:
        existing = library.audio_path(digest, archived)
        if library.matches(existing, digest, cancelled):
            yield existing, 'existing'
            return
    possible = [(current, 'experience')] if record.sha256 == digest else []
    possible.extend(candidates.get(digest, ()))
    possible.extend((path, 'checkpoint') for path, sha in recovery.get(record.id, ()) if sha == digest)
    for candidate, origin in possible:
        key = (candidate, digest)
        if key in failures:
            continue
        if library.matches(candidate, digest, cancelled):
            yield candidate, origin
            return
        failures.add(key)
    if cache:
        blob = cache.blobs / (digest + '.audio')
        if blob.is_file():
            try:
                lease = cache.pin(blob, cancelled)
            except InterruptedError:
                raise
            except (OSError, ValueError):
                lease = None
            if lease:
                with lease:
                    if library.matches(lease.path, digest, cancelled):
                        yield lease.path, 'cache'
                        return
    if record.sha256 != digest and library.matches(current, record.sha256, cancelled):
        try:
            snapshot = read_snapshot(store.folder, record)
        except (OSError, ValueError, TypeError):
            snapshot = None
        reconstructed = temporary / ('original' + current.suffix.lower())
        if restore_bytes(current, record, snapshot, reconstructed, cancelled):
            yield reconstructed, 'snapshot' if snapshot else 'recognized'
            return
        yield None, 'snapshot_mismatch' if snapshot else 'missing_original_tags'
        return
    yield None, 'archive_unverified'


def import_libraries(library, source_root, cache=None, cancelled=lambda: False, progress=lambda _: None):
    with tempfile.TemporaryDirectory(prefix='audio-original-') as folder:
        return import_catalogs(library, source_root, cache, cancelled, progress, Path(folder))


def import_catalogs(library, source_root, cache, cancelled, progress, temporary):
    progress((0, 0, ''))
    stores = discover(source_root, cancelled)
    counts = dict(imported=0, merged=0, skipped=0, blocked=0, failures=[], cover_warnings=0, methods={}, reasons={})
    wanted = {r.source_sha256 for s in stores for r in s.records if digest_ok(r.source_sha256)}
    candidates = original_candidates(source_root, stores, wanted - library.reload()['audio'].keys(), cancelled)
    total = sum(len(store.records) for store in stores)
    processed, last_update = 0, 0.0
    failures = set()
    remaining = defaultdict(list)
    def process(store, records, *, retry_links=False):
        nonlocal processed, last_update
        check_cancelled(cancelled)
        info = read_experience(store)
        identity = {k: info.get(k) or store.layout.get(k, '') for k in ('universe_id', 'place_id', 'server_id')}
        key = experience_key(identity)
        recovery = {} if retry_links else legacy_candidates(store, [r.id for r in records], cancelled)
        old_groups = audio_groups(store)
        name = info.get('name') or store.folder.name
        mapped = {}
        with library.transaction() as data:
            exp = library.experience(data, key)
            for field, value in identity.items():
                if value and not exp['identity'].get(field):
                    exp['identity'][field] = value
            for record in records:
                check_cancelled(cancelled)
                stamp = time.monotonic()
                if not retry_links and stamp - last_update >= .14:
                    progress((processed, total, name))
                    last_update = stamp
                if not retry_links:
                    processed += 1
                digest = record.source_sha256
                if digest in data['blacklist'] or digest in exp['blacklist']:
                    counts['blocked'] += 1
                    continue
                with find_original(library, data, store, record, candidates, recovery, cache, temporary,
                                   cancelled, failures) as (source, method):
                    if source is None:
                        remaining[store].append((record, method))
                        continue
                    _, new = library.ensure_audio(data, source, digest, record.original_name,
                                                  record.backed_at, cancelled, Path(record.filename).suffix.lower())
                    counts['methods'][method] = counts['methods'].get(method, 0) + 1
                link = library.link(exp, digest, record.backed_at, record.original_name)
                if record.manual_name:
                    link.setdefault('alias', record.filename)
                mapped[record.id] = digest
                counts['imported' if new else 'merged'] += 1
                for group_id in playlist_ids(record, old_groups):
                    playlist_key = hashlib.sha256(f'{store.session_id}:{group_id}'.encode()).hexdigest()
                    if playlist_key not in exp['playlists']:
                        old = old_groups[group_id]
                        number = old['number']
                        if any(p['number'] == number for p in exp['playlists'].values()):
                            number = next_group_number(exp['playlists'])
                        exp['playlists'][playlist_key] = dict(name=old['name'], color=old['color'],
                                                              number=number, members=[])
                    members = exp['playlists'][playlist_key]['members']
                    if digest not in members:
                        members.append(digest)
            try:
                old_visits = json.loads((store.folder / 'visits.json').read_text('utf-8'))
                visits = old_visits['visits'] if old_visits['session_id'] == store.session_id else []
            except (ValueError, KeyError, OSError):
                visits = []
            # The old visit record stores membership only. Record the original
            # first backup time on a separate event; leave subsequent unknown
            # discovery times empty instead of borrowing the visit start time.
            for old in visits:
                visit_key = hashlib.sha256(f"{store.session_id}:{old['id']}".encode()).hexdigest()
                audio = {mapped[i]: '' for i in old.get('audio_ids', ()) if i in mapped}
                if audio:
                    visit = data['visits'].setdefault(visit_key, dict(key=key, started_at=old.get('started_at', ''),
                                ended_at=old.get('ended_at', ''), identity=old.get('identity', {}), audio={}))
                    visit['audio'].update(audio)
            if mapped:
                sequence = sequence_by_first_seen(exp['links'])
                for digest, serial in sequence.items():
                    exp['links'][digest]['sequence'] = serial
                exp['next_sequence'] = max(exp['next_sequence'], max(sequence.values(), default=0) + 1)
            for r in records:
                if r.id in mapped and r.backed_at:
                    first_key = hashlib.sha256(f'{store.session_id}:legacy:{r.backed_at[:10]}'.encode()).hexdigest()
                    visit = data['visits'].setdefault(first_key, dict(key=key, started_at=r.backed_at,
                                identity={}, audio={}, imported=True))
                    visit['audio'].setdefault(mapped[r.id], r.backed_at)
        if mapped:
            folder = library.experience_folder(key)
            sidecar = folder / 'experience.json'
            if not sidecar.exists():
                keep = {k: info[k] for k in ('name', 'description', 'creator', 'language', 'info_fetched_at',
                         'cover_fetched_at', 'fetched_at', 'details_status', 'icon_status') if k in info}
                atomic_json(sidecar, identity | keep | dict(version=1, session_id='shared-experience:' + key,
                                                             status=info.get('status', 'pending'), decorated=True))
            cover = store.folder / 'experience.png'
            if cover.is_file() and not cover.is_symlink() and not (folder / cover.name).exists():
                try:
                    if cover.stat().st_size > 8 * 1024 * 1024:
                        raise ValueError('Experience cover is too large')
                    png, ico = image_assets(cover.read_bytes())
                    atomic_bytes(folder / 'folder.ico', ico)
                    repair_folder_icon(folder)
                    atomic_bytes(folder / cover.name, png)
                except (OSError, ValueError):
                    counts['cover_warnings'] += 1

    for store in stores:
        process(store, store.records)
    found = library.reload()['audio']
    if any(r.source_sha256 in found for records in remaining.values() for r, _ in records):
        progress((total, total, tr('正在补齐跨体验关联…')))
        for store in list(remaining):
            retry, pending = [], []
            for record, reason in remaining[store]:
                if record.source_sha256 in found:
                    retry.append(record)
                else:
                    pending.append((record, reason))
            remaining[store] = pending
            if retry:
                process(store, retry, retry_links=True)
    for store, records in remaining.items():
        counts['skipped'] += len(records)
        for record, reason in records:
            counts['reasons'][reason] = counts['reasons'].get(reason, 0) + 1
            counts['failures'].append(dict(filename=record.filename, folder=str(store.folder),
                                           path=str(store.folder / record.filename), reason=reason,
                                           original_name=record.original_name, source_sha256=record.source_sha256,
                                           current_sha256=record.sha256))
    progress((total, total, ''))
    return counts
