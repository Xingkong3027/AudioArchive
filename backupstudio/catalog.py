from __future__ import annotations
from .i18n import tr
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import asdict, dataclass, replace
import base64
import datetime as dt
import os
import re
import shutil
import time
import uuid
from .storage import SessionStore, Record, file_hash, timestamp
from .experience import SIDECARS
from .cache import AudioCache

AUDIO_EXTENSIONS = {".wav", ".mp3", ".ogg", ".oga", ".flac", ".opus", ".aac", ".m4a", ".aif", ".aiff", ".wma"}


def metadata(path: Path):
    import filetype
    from mutagen import File
    result = {"extension": path.suffix.lower() if path.suffix.lower() in AUDIO_EXTENSIONS else "",
              "title": "", "duration": 0.0, "sample_rate": 0, "format": tr('未知'), "original_name": "", "codec": tr("未知")}
    kind = filetype.guess(str(path))
    if kind and kind.mime.startswith("audio/"):
        result["extension"] = "." + kind.extension
    result["format"] = result["extension"].lstrip(".").upper() or tr('未知')
    try:
        audio = File(str(path))
        if audio is not None:
            from .file_options import codec_name
            result["codec"] = codec_name(audio)
            result["duration"] = float(getattr(audio.info, "length", 0))
            result["sample_rate"] = int(getattr(audio.info, "sample_rate", 0))
            tags = audio.tags
            if tags:
                if hasattr(tags, "getall"):
                    title = tags.get("TIT2")
                    result["title"] = str(title) if title else ""
                    for frame in tags.getall("TXXX"):
                        if frame.desc == "ORIGINAL_FILENAME" and frame.text:
                            result["original_name"] = str(frame.text[0])
                else:
                    for field, tag in (("title", "title"), ("original_name", "ORIGINAL_FILENAME")):
                        value = tags.get(tag, [])
                        if value:
                            result[field] = str(value[0] if isinstance(value, list) else value)
    except Exception:
        pass  # The original file can still be copied even if its metadata is unreadable.
    return result


def cover_bytes(path):
    try:
        from mutagen import File
        audio = File(str(path))
        if audio is None:
            return b""
        if getattr(audio, "pictures", None):
            return audio.pictures[0].data
        tags = audio.tags
        if tags:
            if hasattr(tags, "getall"):
                apic = tags.getall("APIC")
                if apic:
                    return apic[0].data
            if "metadata_block_picture" in tags:
                from mutagen.flac import Picture
                return Picture(base64.b64decode(tags["metadata_block_picture"][0])).data
            if "coverart" in tags:
                return base64.b64decode(tags["coverart"][0])
            if "covr" in tags and tags["covr"]:
                return bytes(tags["covr"][0])
    except Exception:
        pass
    return b""


def session_files(folder):
    return sorted((p for p in Path(folder).iterdir() if p.is_file() and not p.is_symlink()
                   and p.name.lower() not in SIDECARS
                   and not p.name.startswith(".") and p.suffix.lower() not in (".json", ".tmp", ".part", ".log")), key=lambda p: p.name)


def list_sessions(root, days=None, *, experience_limit=None):
    result = []
    root = Path(root)
    if not root.exists():
        return result
    cutoff = (dt.date.today() - dt.timedelta(days=days - 1)).isoformat() if days else ''
    for day in root.iterdir():
        if day.is_dir() and not day.is_symlink() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day.name):
            if cutoff and day.name < cutoff:
                continue
            for folder in day.iterdir():
                if folder.is_dir() and not folder.is_symlink():
                    # Accept both legacy YYYY-MM-DD_HH-MM-SS and new HH-MM-SS[_02].
                    if re.fullmatch(r"(?:\d{4}-\d{2}-\d{2}_)?\d{2}-\d{2}-\d{2}(?:_\d+)?(?: - .+)?", folder.name):
                        result.append((f"{day.name}  {folder.name.removeprefix(day.name + '_').replace('-', ':', 2)}", folder))
    from .library import list_libraries
    experiences = list_libraries(root, days if experience_limit is None else None)
    result.extend(experiences[:experience_limit] if experience_limit else experiences)
    return sorted(result, key=lambda item: str(item[1]), reverse=True)


def browse_session(folder):
    folder = Path(folder)
    store = SessionStore(folder).load()
    known = {record.filename for record in store.records}
    for path in session_files(folder):
        if path.name not in known:
            info = metadata(path)
            store.records.append(Record(uuid.uuid4().hex, path.name, info["original_name"], path.stat().st_size,
                                        "", "", info["title"], info["duration"], info["sample_rate"], info["format"], codec=info["codec"]))
    return store


def rebuild_index(folder, cancelled=lambda: False):
    folder = Path(folder)
    try:
        store = SessionStore(folder).load()
    except ValueError:
        store = SessionStore(folder)
    if store.path.exists():
        shutil.copy2(store.path, folder / f".index-before-rebuild-{time.time_ns()}.json")
    store.recover()
    previous = {r.filename: r for r in store.records}
    records = []
    for path in session_files(folder):
        if cancelled():
            raise InterruptedError(tr('索引重建已取消'))
        info = metadata(path)
        old = previous.get(path.name)
        records.append(Record(old.id if old else uuid.uuid4().hex, path.name,
                              old.original_name if old and old.original_name else info["original_name"],
                              path.stat().st_size, file_hash(path, cancelled), old.backed_at if old else timestamp(),
                              info["title"], info["duration"], info["sample_rate"], info["format"], old.source_mtime_ns if old else 0))
    for record in records:
        old = previous.get(record.filename)
        record.codec = metadata(folder / record.filename)['codec']
        if old:
            for key in ('source_sha256', 'sequence', 'original_title', 'name_stamp', 'manual_name', 'manual_named_at', 'options', 'customized', 'customization_error',
                        'comment_state', 'metadata_restored_at', 'group_id', 'seen_count', 'last_seen_at'):
                setattr(record, key, getattr(old, key))
            if record.sha256 != old.sha256:
                # Rebuilding an externally edited file cannot prove audio identity.
                record.source_sha256 = '' 
    store.records = records
    store.save()
    return store


def verify_session(folder, cancelled=lambda: False):
    store = SessionStore(Path(folder)).load()
    issues, checked = [], 0
    for record in store.records:
        path = store.folder / record.filename
        if not path.is_file():
            issues.append(tr('缺失：{0}', record.filename))
        elif not record.sha256:
            issues.append(tr('没有校验记录：{0}', record.filename))
        elif file_hash(path, cancelled) != record.sha256:
            issues.append(tr('内容已变化：{0}', record.filename))
        else:
            checked += 1
    return checked, issues


@dataclass
class CaptureCandidate:
    path: Path
    row: dict
    signature: tuple


@dataclass
class CapturedAudio:
    path: Path
    digest: str
    observed_at: str
    snapshot: object = None
    cache_error: str = ''


class BackupEngine:
    """Owned by one serialized I/O worker; viewing history never changes its live store."""
    def __init__(self, source, root, auto_session=True, stable_seconds=1.0):
        self.source, self.root = Path(source), Path(root)
        src, dest = self.source.resolve(), self.root.resolve()
        if src == dest or src in dest.parents or dest in src.parents:
            raise ValueError(tr('源缓存目录与备份目录不能相同或互相包含。'))
        self.auto_session = auto_session
        self.stable_seconds = stable_seconds
        self.observed = {}
        self.committed = {}
        self.duplicate_commits = {}
        self.store = None
        self.previous_names = set()
        self.latest_names = set()
        self.pending_removal = None
        self.session_change_pending = False
        self.error_signatures = set()
        self.retry_sources = {}
        self.experience = None
        self.excluded = {}
        self.denied = {}
        self.audio_cache = None
        self.pause_observed = None
        self.options = {}
        self.customizations = None
        self.residual = None
        self.library = None
        self.shared = None
        self.layout = 'time'
        self.library_changes = []
        self.last_result = dict(sources=[], store=None, logs=[], waiting=False, session_pending=False)

    def new_session(self):
        if self.shared:
            self.store = self.shared.begin(self.experience.tracker.identity, self.experience)
        elif self.layout == 'experience':
            self.store = self.library.select(self.experience.tracker.identity, self.experience)
        else:
            self.store = SessionStore.create(self.root)
        self.committed.clear()
        self.denied.clear()
        self.previous_names = self.latest_names.copy()
        self.pending_removal = None
        self.session_change_pending = False
        if self.experience and not self.shared:
            try:
                self.experience.bind(self.store, time.monotonic())
            except (OSError, ValueError):
                pass  # A sidecar failure must not prevent preservation of the audio itself.
        return self.store

    def observe_session(self, names, now, enabled, logs):
        """Keep the pre-pause baseline; confirm losses afresh after resume."""
        self.latest_names = names
        if not enabled:
            self.pending_removal = None
            self.session_change_pending = False
            return False
        removed = self.previous_names - names
        if self.experience and self.experience.settings.experience_enabled and now - self.experience.last_log_boundary < 4:
            # Cache cleanup following a Join is the same boundary, not a second session.
            self.pending_removal = None
            self.previous_names = names
            removed = set()
        if not self.auto_session:
            self.pending_removal = None
            self.session_change_pending = False
            self.previous_names = names
        elif removed:
            continuing = self.pending_removal and self.pending_removal[1] & removed
            if not continuing:
                self.pending_removal = (now, removed)
                logs.append(tr('检测到源缓存文件缺失，正在确认；确认前暂缓写入当前会话。'))
            else:
                started = self.pending_removal[0]
                self.pending_removal = (started, continuing)
                if now - started >= max(1, self.stable_seconds):
                    if not self.session_change_pending:
                        logs.append(tr('源缓存文件持续缺失，下一批音频将进入新会话。') if enabled else
                                    tr('暂停期间源缓存文件持续缺失，已记录；恢复备份时先切换新会话。'))
                    self.session_change_pending = True
                    self.pending_removal = None
                    self.previous_names = names
        else:
            self.pending_removal = None
            self.previous_names = names
        if enabled and self.session_change_pending:
            if self.experience and self.experience.settings.experience_enabled:
                self.experience.cache_switched(now, self.committed)
            if self.library:
                self.library.begin(self.experience.tracker.identity)
            self.store = None
            self.committed.clear()
            self.session_change_pending = False
        return self.pending_removal is not None

    def pause(self):
        self.pause_observed = dict(self.observed)
        self.pending_removal = None
        self.session_change_pending = False

    def scan(self, enabled=True, cancelled=lambda: False):
        if not enabled:
            if self.pause_observed is None:
                self.pause()
            return dict(self.last_result, store=self.store, logs=[], session_pending=False, more=False)
        now = time.monotonic()
        logs, sources, entries = [], [], []
        if self.audio_cache and enabled and not self.shared:
            logs.extend(self.audio_cache.recover_backups(self.root, self.store, cancelled))
        if self.store and enabled and not self.shared:
            self.store.recover()
        log_pending = False
        if self.experience:
            try:
                log_pending = self.experience.before_scan(self, now, logs, enabled)
            except (OSError, ValueError) as exc:
                logs.append(tr('体验识别暂不可用，音频备份继续：{0}', exc))
        if enabled:
            self.pause_observed = None
        if self.store:
            if enabled and self.layout == 'time' and self.store.folder.parent.name != dt.datetime.now().strftime("%Y-%m-%d"):
                self.store = None
                self.committed.clear()
        waiting = False
        try:
            with os.scandir(self.source) as listing:
                entries = sorted((p for p in listing if p.is_file(follow_symlinks=False) and not p.is_symlink()), key=lambda p: p.name)
        except FileNotFoundError:
            waiting = True  # A removed/recreated cache directory is also an observable loss.
        except OSError as exc:
            raise OSError(tr('无法读取源缓存目录：{0}', exc)) from exc
        names = {p.name for p in entries}
        confirming_session = self.observe_session(names, now, enabled, logs)
        if enabled and self.experience and self.experience.settings.experience_enabled:
            confirming_session = confirming_session or log_pending or now < self.experience.bind_after
        self.observed = {name: value for name, value in self.observed.items() if name in names}
        self.duplicate_commits = {name: value for name, value in self.duplicate_commits.items() if name in names}
        self.excluded = {name: value for name, value in self.excluded.items() if name in names}
        self.denied = {name: value for name, value in self.denied.items() if name in names}
        self.retry_sources = {name: value for name, value in self.retry_sources.items() if name in names}
        candidates, identities = [], {}
        size = 0
        more = False
        for entry in entries:
            if cancelled():
                raise InterruptedError(tr('扫描已取消'))
            path = Path(entry.path)
            try:
                stat = entry.stat(follow_symlinks=False)
                identities[path.name] = (stat.st_size, stat.st_mtime_ns, stat.st_ino)
                row, eligible = self.source_entry(path, stat, now, confirming_session)
                sources.append(row)
                if eligible and not confirming_session:
                    if len(candidates) >= 12 or (candidates and size + stat.st_size > 64 * 1024 ** 2):
                        more = True
                    else:
                        # Windows DirEntry.stat may omit st_ino and st_dev.
                        identity_stat = path.stat(follow_symlinks=False)
                        if (identity_stat.st_size, identity_stat.st_mtime_ns) != row['source_signature']:
                            raise OSError(tr('源文件仍在变化，稍后重试'))
                        candidates.append(CaptureCandidate(path, row, AudioCache.signature(identity_stat)))
                        size += stat.st_size
            except OSError as exc:
                if sources and sources[-1]['name'] == path.name:
                    row = sources[-1]
                else:
                    row = dict(name=path.name, size=0, created_ns=0, path=str(path))
                    sources.append(row)
                self.backup_error(row, exc, logs)

        if candidates:
            interrupted = self.collect_batch(candidates, sources, identities, logs, cancelled)
            confirming_session = confirming_session or interrupted
            more = more or interrupted
        if len(self.error_signatures) > 1000:
            self.error_signatures.clear()
        if self.audio_cache and now - self.audio_cache.last_prune > 60:
            self.audio_cache.last_prune = now
            try:
                self.audio_cache.prune(cancelled=cancelled)
            except OSError:
                pass
        if self.library:
            self.library.settle(cancelled)
        if self.shared and self.store:
            self.shared.reload()
            if self.store.key != self.shared.key or self.store.revision != self.shared.stamp:
                self.store = self.shared.view(self.shared.key)
        candidates = []
        if not self.shared and self.residual:
            candidates = self.residual.observe(identities)
        reason = tr('检测到旧文件缺失 · 确认期间暂缓写入') if self.pending_removal else tr('正在同步积压日志 · 完成后自动继续') if self.experience and self.experience.tracker.backlog else tr('正在确认体验切换 · 确认后自动继续')
        self.last_result = {"pending_reason": reason, "sources": sources, "store": self.store, "logs": logs, "waiting": waiting,
                "session_pending": confirming_session or self.session_change_pending,
                "more": more, "residuals": candidates}
        return self.last_result

    def source_entry(self, path, stat, scan_time, confirming):
        from .library import identity_key
        name = path.name
        signature = stat.st_size, stat.st_mtime_ns
        created_ns = getattr(stat, 'st_birthtime_ns', getattr(stat, 'st_ctime_ns', 0) if os.name == 'nt' else 0)
        previous = self.observed.get(name)
        if previous is None or previous[0] != signature:
            self.observed[name] = (signature, scan_time)
        stable = previous is not None and previous[0] == signature and scan_time - previous[1] >= self.stable_seconds
        committed = self.committed.get(name)
        already = bool(committed and committed[0] == signature and committed[1].is_file())
        excluded = self.excluded.get(name) == signature
        identity = self.experience.tracker.identity if self.experience else {}
        deny_key = (self.store.session_id if self.store else '', identity_key(identity), signature)
        denied = self.denied.get(name)
        if denied and denied[0] != deny_key:
            self.denied.pop(name, None)
            denied = None
        duplicate = self.duplicate_commits.get(name)
        saved = duplicate[1] if duplicate and duplicate[0] == signature else tr('已备份')
        state = saved if already else tr('待备份' if stable else '等待写入稳定')
        retry = self.retry_sources.get(name)
        cooling_down = retry and retry[0] == signature and scan_time < retry[1]
        if cooling_down and not already:
            state = tr('稍后重试')
        if excluded:
            state = tr('上一体验遗留缓存')
        if denied:
            state = denied[1]
        if confirming and not already:
            state = tr('等待会话确认')
        eligible = stable and stat.st_size > 0 and not already and not excluded and not denied and not cooling_down
        target = str(committed[1]) if already and not excluded and not denied else ''
        return dict(name=name, size=stat.st_size, created_ns=created_ns, path=str(path),
                    source_signature=signature, state=state, backup_path=target), eligible

    def capture(self, candidate, cancelled):
        path, signature = candidate.path, candidate.signature
        observed_at = dt.datetime.now().astimezone().isoformat(timespec='microseconds')
        error = ''
        if self.audio_cache:
            try:
                snapshot = self.audio_cache.acquire(path, cancelled, source_signature=signature)
                return CapturedAudio(snapshot.path, snapshot.digest, observed_at, snapshot)
            except InterruptedError:
                raise
            except OSError as exc:
                error = str(exc)
        if AudioCache.signature(path.stat()) != signature:
            raise OSError(tr('源文件仍在变化，稍后重试'))
        digest = file_hash(path, cancelled)
        if AudioCache.signature(path.stat()) != signature:
            raise OSError(tr('源文件仍在变化，稍后重试'))
        return CapturedAudio(path, digest, observed_at, cache_error=error)

    def capture_batch(self, candidates, resources, logs, cancelled):
        prepared = []
        stopped = False
        # Readers build and hash pinned snapshots. Only the scan worker commits
        # anything to the archive. Consume every future even on cancellation so
        # a completed snapshot is always released.
        with ThreadPoolExecutor(max_workers=min(2, len(candidates)), thread_name_prefix='backup-read') as readers:
            futures = [readers.submit(self.capture, candidate, cancelled) for candidate in candidates]
            for candidate, future in zip(candidates, futures):
                try:
                    captured = future.result()
                except InterruptedError:
                    stopped = True
                except Exception as exc:
                    self.backup_error(candidate.row, exc, logs)
                else:
                    if captured.snapshot:
                        resources.enter_context(captured.snapshot)
                    if captured.cache_error:
                        error_key = ('audio-cache', captured.cache_error)
                        if error_key not in self.error_signatures:
                            self.error_signatures.add(error_key)
                            logs.append(tr('缓存暂不可写，直接保存正式备份：{0}', captured.cache_error))
                    prepared.append((candidate, captured))
        if stopped or cancelled():
            raise InterruptedError(tr('扫描已取消'))
        return prepared

    def collect_batch(self, candidates, sources, identities, logs, cancelled):
        with ExitStack() as resources:
            prepared = self.capture_batch(candidates, resources, logs, cancelled)
            if not prepared:
                return False
            if self.experience and self.experience.settings.experience_enabled:
                revision = self.experience.revision
                try:
                    pending = self.experience.before_scan(self, time.monotonic(), logs)
                except (OSError, ValueError) as exc:
                    logs.append(tr('体验识别暂不可用，音频备份继续：{0}', exc))
                    pending = False
                if pending or self.experience.revision != revision:
                    for row in sources:
                        if self.excluded.get(row['name']) == row.get('source_signature') and row.get('source_signature'):
                            row.update(state=tr('上一体验遗留缓存'), backup_path='')
                    for candidate, _ in prepared:
                        if self.excluded.get(candidate.path.name) != candidate.row['source_signature']:
                            candidate.row['state'] = tr('等待会话确认')
                    return True
            try:
                if self.store is None or (self.layout == 'time' and self.store.folder.parent.name != dt.datetime.now().strftime("%Y-%m-%d")):
                    self.new_session()
                    logs.append(tr('新会话：{0} / {1}', self.store.folder.parent.name, self.store.folder.name))
                if not self.shared and self.customizations and (self.options.get('fields') or self.options.get('mode', 'date_title') != 'date_title'):
                    self.customizations.add(self.store, force=True)
                if self.shared:
                    entries = [(audio.path, candidate.path.name, audio.digest, audio.observed_at)
                               for candidate, audio in prepared]
                    results = self.shared.ingest_batch(entries, cancelled)
                else:
                    results = self.commit_legacy_batch(prepared, cancelled)
            except InterruptedError:
                raise
            except (OSError, ValueError) as exc:
                for candidate, _ in prepared:
                    self.backup_error(candidate.row, exc, logs)
                return False

        for (candidate, _), outcome in zip(prepared, results):
            if isinstance(outcome, Exception):
                self.backup_error(candidate.row, outcome, logs)
            else:
                self.record_backup_result(candidate, outcome, identities, logs)
        if not self.shared and self.options.get('hide') and any(
                not isinstance(outcome, Exception) and outcome[0] for outcome in results):
            from .file_options import hide_auxiliary
            hide_auxiliary(self.store.folder, True)
        return False

    def commit_legacy_batch(self, prepared, cancelled):
        from .deletion import block_reason
        results = []
        identity = self.experience.tracker.identity if self.experience else {}
        experience = self.session_info()
        with self.store.batch_backups():
            for candidate, audio in prepared:
                if cancelled():
                    raise InterruptedError(tr('扫描已取消'))
                try:
                    blocked = block_reason(self.store, audio.digest, identity)
                    if not blocked and self.library and self.library.blocked(self.store, audio.digest, identity):
                        blocked = tr('回退后暂不收录')
                    if blocked:
                        results.append((None, False, blocked))
                        continue
                    old = self.store.content_record(audio.digest, cancelled) if self.library else None
                    if old:
                        results.append((old, False, tr('已重复')))
                        continue
                    info = metadata(audio.path)
                    info.update(_policy=self.options, _experience=experience)
                    if audio.snapshot:
                        record, added = self.audio_cache.commit_backup(
                            self.store, audio.snapshot, info, self.root, cancelled)
                    else:
                        record, added = self.store.copy_source(audio.path, info, cancelled, expected_hash=audio.digest)
                    results.append((record, added, tr('已备份' if added else '已重复')))
                except InterruptedError:
                    raise
                except (OSError, ValueError) as exc:
                    results.append(exc)
        return results

    def record_backup_result(self, candidate, outcome, identities, logs):
        from .library import identity_key
        record, added, state = outcome
        row = candidate.row
        name, signature = candidate.path.name, row['source_signature']
        self.retry_sources.pop(name, None)
        row['state'] = state
        if record is None:
            if not self.shared and state == tr('回退后暂不收录'):
                self.excluded[name] = signature
            else:
                identity = self.experience.tracker.identity if self.experience else {}
                self.denied[name] = ((self.store.session_id, identity_key(identity), signature), state)
            return
        if self.library:
            self.library.observe(self.store, record, name, added)
        target = self.store.folder / record.filename
        self.committed[name] = (signature, target)
        if added:
            self.duplicate_commits.pop(name, None)
            logs.append(tr('已备份：{0} → {1}', name, record.filename))
        else:
            self.duplicate_commits[name] = (signature, state)
        if not self.shared and self.residual:
            self.residual.proof(name, identities[name], self.store, record)
        row['backup_path'] = str(target)

    def backup_error(self, row, exc, logs):
        row['state'] = tr('稍后重试')
        if 'source_signature' in row:
            # A broken file must not occupy one of the next batch's slots.
            self.retry_sources[row['name']] = row['source_signature'], time.monotonic() + 2
        key = row['name'], str(exc)
        if key not in self.error_signatures:
            logs.append(f"{row['name']}：{exc}")
            self.error_signatures.add(key)

    def session_info(self):
        from .experience import read_experience
        from .library import applied_info
        return applied_info(self.store) if self.store else {}

