from __future__ import annotations
from .i18n import tr

from dataclasses import dataclass, asdict, fields, field
from pathlib import Path
from contextlib import contextmanager
import datetime as dt
import hashlib
import json
import os
import shutil
import tempfile
import time
import uuid


def timestamp():
    return dt.datetime.now().astimezone().isoformat(timespec="milliseconds")


def atomic_json(path: Path, value, *, compact=False):
    hidden = bool(path.exists() and getattr(path.stat(), 'st_file_attributes', 0) & 2)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=f".{path.name}-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=None if compact else 2,
                      separators=(',', ':') if compact else None)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        if hidden:
            from .file_options import set_hidden
            set_hidden(path, True)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def file_hash(path: Path, cancelled=lambda: False):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            if cancelled():
                raise InterruptedError(tr('操作已取消'))
            result.update(block)
    return result.hexdigest()


def safe_name(value: str):
    return bool(value) and value not in (".", "..") and Path(value).name == value and not any(c in value for c in "/\\:")


def audio_filename(title: str, extension: str, now_ns=None):
    ns = time.time_ns() if now_ns is None else now_ns
    stamp = dt.datetime.fromtimestamp(ns / 1e9).strftime("%Y-%m-%d_%H-%M-%S")
    stamp += f"_{(ns % 1000000000) // 100:07d}"
    clean = "".join("_" if c in '\\/:*?"<>|' or ord(c) < 32 else c for c in str(title)).strip(" .")
    # Preserve the original timestamp/title naming convention, and always retain the extension.
    clean = clean.encode("utf-8")[:150].decode("utf-8", errors="ignore").rstrip(" .")
    return stamp + (f" - {clean}" if clean else "") + extension


@dataclass
class Record:
    id: str
    filename: str
    original_name: str = ""
    size: int = 0
    sha256: str = ""
    backed_at: str = ""
    title: str = ""
    duration: float = 0
    sample_rate: int = 0
    format: str = ""
    source_mtime_ns: int = 0
    source_sha256: str = ''
    codec: str = ''
    sequence: int = 0
    original_title: str = ''
    name_stamp: str = ''
    manual_name: bool = False
    manual_named_at: str = ''
    options: dict = field(default_factory=dict)
    customized: list = field(default_factory=list)
    customization_error: str = ''
    comment_state: dict = field(default_factory=dict)
    metadata_restored_at: str = ''
    group_id: str = ''
    playlist_ids: list[str] = field(default_factory=list)
    seen_count: int = 0
    last_seen_at: str = ''


class SessionStore:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.session_id = uuid.uuid4().hex
        self.created_at = timestamp()
        self.note = ""
        self.records: list[Record] = []
        self.warning = ""
        self.next_sequence = 1
        self.layout = {}
        self._content_map = {}
        self._content_version = None
        self._content_verified = {}
        self._backup_batch = None

    @property
    def path(self):
        return self.folder / "index.json"

    @classmethod
    def create(cls, root: Path, now=None):
        now = now or dt.datetime.now()
        day = Path(root) / now.strftime("%Y-%m-%d")
        day.mkdir(parents=True, exist_ok=True)
        name = now.strftime("%H-%M-%S")
        for i in range(1, 10000):
            folder = day / (name if i == 1 else f"{name}_{i:02d}")
            try:
                folder.mkdir()
                store = cls(folder)
                store.save()
                return store
            except FileExistsError:
                continue
        raise OSError(tr('同一时间的会话过多，请稍后重试。'))

    def load(self):
        if not self.path.exists():
            return self
        error = None
        for candidate in (self.path, self.folder / ".index-backup.json"):
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
                if data.get("version") != 1 or not isinstance(data.get("files"), list):
                    raise ValueError(tr('不支持的索引版本或结构'))
                allowed = {f.name for f in fields(Record)}
                records = []
                seen = set()
                for item in data["files"]:
                    if not isinstance(item, dict) or not safe_name(item.get("filename", "")) or not isinstance(item.get("id"), str):
                        raise ValueError(tr('索引中含无效文件记录'))
                    record = Record(**{k: v for k, v in item.items() if k in allowed})
                    if not isinstance(record.group_id, str):
                        record.group_id = ''
                    record.playlist_ids = list(dict.fromkeys(key for key in record.playlist_ids if isinstance(key, str) and key)) if isinstance(record.playlist_ids, list) else []
                    if record.filename in seen:
                        raise ValueError(tr('索引中存在重复文件名'))
                    if not isinstance(record.size, int) or not isinstance(record.duration, (int, float)) or not isinstance(record.sample_rate, int):
                        raise ValueError(tr('索引中的数值无效'))
                    seen.add(record.filename)
                    records.append(record)
                self.records = records
                self.layout = data.get('layout', {}) if isinstance(data.get('layout', {}), dict) else {}
                self._content_version = None
                self._content_verified.clear()
                self.session_id = data.get("session_id", self.session_id)
                self.created_at = data.get("created_at", self.created_at)
                self.note = str(data.get("note", ""))
                self.next_sequence = max(int(data.get('next_sequence', 1)), max((r.sequence for r in records), default=0) + 1)
                if candidate != self.path:
                    self.warning = tr('主索引损坏，已读取上一次有效索引；建议执行索引重建。')
                return self
            except (OSError, ValueError, TypeError, KeyError) as exc:
                error = exc
        raise ValueError(tr('无法读取 {0}：{1}。可使用「重建索引」恢复，原音频不会修改。', self.path, error))

    def save(self, *, preserve_content_index=False):
        if not preserve_content_index:
            self._content_version = None
        # Keep one valid previous index, but never replace it with a corrupt main index.
        if self.path.exists():
            try:
                previous = json.loads(self.path.read_text(encoding="utf-8"))
                if previous.get("version") == 1:
                    atomic_json(self.folder / ".index-backup.json", previous)
            except (ValueError, OSError):
                pass
        atomic_json(self.path, {"version": 1, "session_id": self.session_id,
                    "created_at": self.created_at, "note": self.note, "next_sequence": self.next_sequence, "layout": self.layout,
                    "files": [vars(record) for record in self.records]})

    def content_candidates(self, digest):
        version = (id(self.records), len(self.records))
        if version != self._content_version:
            self._content_map = {}
            for r in self.records:
                self._content_map.setdefault(r.source_sha256 or r.sha256, []).append(r)
            self._content_version = version
        return self._content_map.get(digest, ())

    def content_record(self, digest, cancelled=lambda: False):
        for record in self.content_candidates(digest):
            path = self.folder / record.filename
            if not record.sha256 or not path.is_file() or path.is_symlink():
                continue
            stat = path.stat()
            signature = (stat.st_size, stat.st_mtime_ns, stat.st_ino, record.sha256)
            if self._content_verified.get(record.id) != signature:
                if file_hash(path, cancelled) != record.sha256:
                    continue
                self._content_verified[record.id] = signature
            return record
        return None

    @contextmanager
    def batch_backups(self):
        """Save the index once. Existing recovery journals protect each published file."""
        journals, callbacks = [], []
        self._backup_batch = journals, callbacks
        count, sequence = len(self.records), self.next_sequence
        try:
            yield
        finally:
            self._backup_batch = None
            if journals:
                try:
                    self.save(preserve_content_index=True)
                except OSError:
                    # Reload the durable view before the next recovery pass. The
                    # file journals and pinned cache outbox remain until that pass.
                    try:
                        self.load()
                    except (OSError, ValueError):
                        del self.records[count:]
                        self.next_sequence = sequence
                        self._content_version = None
                    raise
                for journal in journals:
                    try:
                        journal.unlink(missing_ok=True)
                    except OSError:
                        pass
            for callback in callbacks:
                try:
                    callback()
                except OSError:
                    pass  # The durable outbox can finalize this on the next scan.

    def after_backup_index(self, callback):
        if self._backup_batch is None:
            callback()
        else:
            self._backup_batch[1].append(callback)

    def append_backup_record(self, record, target):
        previous = (id(self.records), len(self.records))
        self.records.append(record)
        # Name, ID, and source digest are fixed at publication. Other mutations
        # still invalidate the lookup through save() or replacement of the list.
        if previous == self._content_version:
            self._content_map.setdefault(record.source_sha256 or record.sha256, []).append(record)
            self._content_version = id(self.records), len(self.records)
        try:
            stat = target.stat()
            self._content_verified[record.id] = (stat.st_size, stat.st_mtime_ns, stat.st_ino, record.sha256)
        except OSError:
            pass

    def recover(self):
        from .deletion import recover_deletion
        if recover_deletion(self):
            self.load()
        from .restore import RestorePoints
        RestorePoints(self).recover()
        from .customization import recover_customizations
        recover_customizations(self)
        recovered = 0
        for journal in self.folder.glob(".pending-*.json"):
            data = json.loads(journal.read_text(encoding="utf-8"))
            record = Record(**data["record"])
            temp_name = data["temporary"]
            if not safe_name(record.filename) or not safe_name(temp_name):
                raise ValueError(tr('恢复记录含无效路径，已停止恢复'))
            target, temporary = self.folder / record.filename, self.folder / temp_name
            existing = next((r for r in self.records if r.id == record.id), None)
            if not target.exists() and temporary.exists():
                if file_hash(temporary) != record.sha256:
                    raise ValueError(tr('待恢复文件的校验值不匹配'))
                os.replace(temporary, target)
            if target.exists():
                if file_hash(target) != record.sha256:
                    raise ValueError(tr('待恢复的音频校验失败，请保留文件并检查'))
                if existing is None:
                    self.records.append(record)
                self.next_sequence = max(self.next_sequence, record.sequence + 1)
                self.save()
                journal.unlink()
                recovered += 1
            elif existing is None:
                journal.unlink()  # No data was committed; a later scan can retry the source.
        return recovered

    def copy_source(self, source: Path, metadata: dict, cancelled=lambda: False, *, source_name=None,
                    source_mtime_ns=None, expected_hash=""):
        if self.layout.get('mode') == 'experience' and expected_hash:
            duplicate = self.content_record(metadata.get('_source_sha256') or expected_hash, cancelled)
            if duplicate:
                return duplicate, False
        before = source.stat()
        original_name = source_name if source_name is not None else source.name
        name = audio_filename(metadata.get("title", ""), metadata.get("extension", ""))
        target = self.folder / name
        suffix = 2
        while target.exists():
            target = self.folder / f"{Path(name).stem} ({suffix}){Path(name).suffix}"
            suffix += 1
        token = uuid.uuid4().hex
        temporary = self.folder / f".copy-{token}.part"
        journal = self.folder / f".pending-{token}.json"
        digest = hashlib.sha256()
        try:
            with source.open("rb") as src, temporary.open("xb") as dest:
                while block := src.read(1024 * 1024):
                    if cancelled():
                        raise InterruptedError(tr('操作已取消'))
                    dest.write(block)
                    digest.update(block)
                dest.flush()
                os.fsync(dest.fileno())
            after = source.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise OSError(tr('源文件仍在变化，稍后重试'))
            hexdigest = digest.hexdigest()
            if expected_hash and hexdigest != expected_hash:
                raise OSError(tr('缓存内容校验不一致，未提交正式备份'))
            duplicate = next((r for r in self.content_candidates(hexdigest)
                              if r.original_name == original_name and (self.folder / r.filename).is_file()), None)
            if self.layout.get('mode') == 'experience':
                duplicate = self.content_record(metadata.get('_source_sha256') or hexdigest, cancelled)
            if duplicate:
                return duplicate, False
            record = Record(token, target.name, original_name, after.st_size, hexdigest, timestamp(),
                            str(metadata.get("title", "")), metadata.get("duration", 0),
                            metadata.get("sample_rate", 0), metadata.get("format", tr('未知')),
                            after.st_mtime_ns if source_mtime_ns is None else source_mtime_ns)
            record.source_sha256, record.codec = metadata.get('_source_sha256') or hexdigest, metadata.get('codec', '')
            record.sequence, record.original_title = self.next_sequence, str(metadata.get('title', ''))
            record.name_stamp = audio_filename('', '').removesuffix(' - ')
            record.options = dict(metadata.get('_policy') or {})
            self.next_sequence += 1
            if record.options.get('mode', 'date_title') != 'date_title':
                from .file_options import custom_name
                record.filename = custom_name(record, metadata.get('_experience') or {})
                target = self.folder / record.filename
                suffix = 2
                while target.exists():
                    stem = custom_name(record, metadata.get('_experience') or {})
                    target = self.folder / f'{Path(stem).stem} ({suffix}){Path(stem).suffix}'
                    suffix += 1
                record.filename = target.name
                if record.options.get('mode') == 'number_title' or (metadata.get('_experience') or {}).get('name'):
                    record.customized.append('filename')
            atomic_json(journal, {"temporary": temporary.name, "record": asdict(record)})
            os.replace(temporary, target)
            self.append_backup_record(record, target)
            if self._backup_batch is None:
                self.save(preserve_content_index=True)
                journal.unlink()
            else:
                self._backup_batch[0].append(journal)
            return record, True
        finally:
            # Once journaled, leave recoverable state on failure.
            if temporary.exists() and not journal.exists():
                temporary.unlink()


def copy_export(paths, destination: Path, cancelled=lambda: False):
    destination.mkdir(parents=True, exist_ok=True)
    copied = []
    for source in paths:
        if cancelled():
            raise InterruptedError(tr('导出已取消，已完成的文件保留'))
        source = Path(source)
        target = destination / source.name
        i = 2
        while target.exists():
            target = destination / f"{source.stem} ({i}){source.suffix}"
            i += 1
        fd, temp = tempfile.mkstemp(prefix=".export-", suffix=".part", dir=destination)
        os.close(fd)
        try:
            with source.open("rb") as src, open(temp, "wb") as dest:
                while block := src.read(1024 * 1024):
                    if cancelled():
                        raise InterruptedError(tr('导出已取消，已完成的文件保留'))
                    dest.write(block)
            shutil.copystat(source, temp)
            os.replace(temp, target)
            copied.append(target)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
    return copied
