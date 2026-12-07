from __future__ import annotations
from .i18n import tr
from pathlib import Path
from dataclasses import asdict, replace
import base64
import datetime as dt
import os
import re
import shutil
import time
import uuid
from .storage import SessionStore, Record, file_hash, timestamp
from .experience import SIDECARS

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


def list_sessions(root, days=None):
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
    result.extend(list_libraries(root, days))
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
        last_log_check = time.monotonic()
        copied, more = 0, False
        scan_started = time.monotonic()
        identities = {}
        for entry in entries:
            path = Path(entry.path)
            if cancelled():
                raise InterruptedError(tr('扫描已取消'))
            if self.experience and self.experience.settings.experience_enabled and time.monotonic() - last_log_check >= .25:
                last_log_check = time.monotonic()
                revision = self.experience.revision
                try:
                    self.experience.before_scan(self, last_log_check, logs, enabled)
                    if self.experience.revision != revision:
                        break  # The next pass reassesses signatures before copying to another game.
                except (OSError, ValueError):
                    pass
            try:
                stat = entry.stat(follow_symlinks=False)
                identities[path.name] = (stat.st_size, stat.st_mtime_ns, stat.st_ino)
                signature = (stat.st_size, stat.st_mtime_ns)
                created_ns = getattr(stat, 'st_birthtime_ns', getattr(stat, 'st_ctime_ns', 0) if os.name == 'nt' else 0)
                row = dict(name=path.name, size=stat.st_size, created_ns=created_ns, path=str(path),
                           source_signature=signature)
                previous = self.observed.get(path.name)
                if previous is None or previous[0] != signature:
                    self.observed[path.name] = (signature, now)
                stable = previous is not None and previous[0] == signature and now - previous[1] >= self.stable_seconds
                committed = self.committed.get(path.name)
                already = bool(committed and committed[0] == signature and committed[1].is_file())
                excluded = self.excluded.get(path.name) == signature
                from .library import identity_key
                identity = self.experience.tracker.identity if self.experience else {}
                deny_key = (self.store.session_id if self.store else '', identity_key(identity), signature)
                denied = self.denied.get(path.name)
                if denied and denied[0] != deny_key:
                    self.denied.pop(path.name, None); denied = None
                duplicate = self.duplicate_commits.get(path.name)
                saved_state = duplicate[1] if duplicate and duplicate[0] == signature else tr('已备份')
                state = saved_state if already else tr('等待写入稳定') if not stable else tr('待备份') if enabled else tr('备份已暂停')
                if excluded:
                    state = tr('上一体验遗留缓存')
                if denied:
                    state = denied[1]
                if enabled and confirming_session and not already:
                    state = tr('等待会话确认')
                eligible = stable and stat.st_size > 0 and not already and not excluded and not denied
                budget = copied < 24 and (copied == 0 or time.monotonic() - scan_started < .35)
                if eligible and not confirming_session and not budget:
                    more = True
                if not confirming_session and eligible and budget:
                    if copied == 0:
                        scan_started = time.monotonic()
                    if self.store is None or (self.layout == 'time' and self.store.folder.parent.name != dt.datetime.now().strftime("%Y-%m-%d")):
                        self.new_session()
                        logs.append(tr('新会话：{0} / {1}', self.store.folder.parent.name, self.store.folder.name))
                    if not self.shared and self.customizations and (self.options.get('fields') or self.options.get('mode', 'date_title') != 'date_title'):
                        self.customizations.add(self.store, force=True)
                    snapshot = None
                    if self.audio_cache:
                        try:
                            snapshot = self.audio_cache.acquire(path, cancelled)
                        except InterruptedError:
                            raise
                        except OSError as exc:
                            key = ("audio-cache", str(exc))
                            if key not in self.error_signatures:
                                self.error_signatures.add(key)
                                logs.append(tr('缓存暂不可写，直接保存正式备份：{0}', exc))
                    shared_state = None
                    if self.shared:
                        if snapshot:
                            with snapshot:
                                record, added, shared_state = self.shared.ingest(snapshot.path, path.name, cancelled, digest=snapshot.digest)
                        else:
                            record, added, shared_state = self.shared.ingest(path, path.name, cancelled)
                        if record is None:
                            reason = shared_state
                            self.denied[path.name] = ((self.store.session_id, identity_key(identity), signature), reason)
                            copied += 1
                            sources.append(dict(row, state=reason))
                            continue
                    elif snapshot:
                        with snapshot:
                            from .deletion import block_reason
                            reason = block_reason(self.store, snapshot.digest, identity)
                            if reason:
                                self.denied[path.name] = ((self.store.session_id, identity_key(identity), signature), reason)
                                copied += 1
                                sources.append(dict(row, state=reason))
                                continue
                            if self.library and self.library.blocked(self.store, snapshot.digest, self.experience.tracker.identity):
                                self.excluded[path.name] = signature
                                sources.append(dict(row, state=tr('回退后暂不收录')))
                                continue
                            duplicate = self.store.content_record(snapshot.digest, cancelled) if self.library else None
                            if duplicate:
                                record, added = duplicate, False
                            else:
                                info = metadata(snapshot.path)
                                info.update(_policy=self.options, _experience=self.session_info())
                                record, added = self.audio_cache.commit_backup(self.store, snapshot, info, self.root, cancelled)
                    else:
                        from .deletion import block_reason
                        digest = file_hash(path, cancelled)
                        reason = block_reason(self.store, digest, identity)
                        if reason:
                            self.denied[path.name] = ((self.store.session_id, identity_key(identity), signature), reason)
                            copied += 1
                            sources.append(dict(row, state=reason))
                            continue
                        if self.library and self.library.blocked(self.store, digest, self.experience.tracker.identity):
                            self.excluded[path.name] = signature
                            sources.append(dict(row, state=tr('回退后暂不收录')))
                            continue
                        info = metadata(path)
                        info.update(_policy=self.options, _experience=self.session_info())
                        record, added = self.store.copy_source(path, info, cancelled)
                    if self.library:
                        self.library.observe(self.store, record, path.name, added)
                    committed = self.committed[path.name] = (signature, self.store.folder / record.filename)
                    already = True
                    if added:
                        self.duplicate_commits.pop(path.name, None)
                    else:
                        self.duplicate_commits[path.name] = (signature, shared_state or tr('已重复'))
                    copied += 1
                    if not self.shared and self.residual:
                        self.residual.proof(path.name, identities[path.name], self.store, record)
                    if not self.shared and self.options.get('hide'):
                        from .file_options import hide_auxiliary
                        hide_auxiliary(self.store.folder, True)
                    state = shared_state or tr('已备份' if added else '已重复')
                    if added:
                        logs.append(tr('已备份：{0} → {1}', path.name, record.filename))
                target = str(committed[1]) if already and not excluded and not denied else ''
                sources.append(dict(row, state=state, backup_path=target))
            except InterruptedError:
                raise
            except Exception as exc:
                sources.append({"name": path.name, "size": 0, "created_ns": 0, "state": tr('稍后重试'), "path": str(path)})
                error_key = (path.name, str(exc))
                if error_key not in self.error_signatures:
                    logs.append(f"{path.name}：{exc}")
                    self.error_signatures.add(error_key)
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

    def session_info(self):
        from .experience import read_experience
        from .library import applied_info
        return applied_info(self.store) if self.store else {}

