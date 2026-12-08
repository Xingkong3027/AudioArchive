"""Content-addressed snapshots, pinned playback leases and durable backup outbox."""
from .i18n import tr
from collections import OrderedDict, Counter
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
import hashlib
import json
import os
import re
import threading
import time
import uuid
from weakref import WeakValueDictionary
from .storage import atomic_json, file_hash, SessionStore, safe_name


class Lease(AbstractContextManager):
    def __init__(self, owner, path, digest, original_name="", mtime_ns=0):
        self.owner, self.path, self.digest = owner, path, digest
        self.original_name, self.mtime_ns = original_name, mtime_ns
        self.released = False

    def release(self):
        with self.owner.lock:
            if not self.released:
                self.owner.pins[self.digest] -= 1
                if self.owner.pins[self.digest] <= 0:
                    self.owner.pins.pop(self.digest, None)
                self.released = True

    def __exit__(self, *args):
        self.release()


class AudioCache:
    def __init__(self, folder, limit_mb=2048):
        self.folder = Path(folder)
        self.blobs = self.folder / "audio"
        self.outbox = self.folder / "pending"
        self.lock = threading.RLock()
        self.pins = Counter()
        self.pending_refs = {}
        self.sources = OrderedDict()
        self.capture_locks = WeakValueDictionary()
        self.blob_locks = WeakValueDictionary()
        self.verified = {}
        self.limit_bytes = limit_mb * 1024 ** 2
        self.last_prune = 0
        self.recovery_errors = {}

    @staticmethod
    def signature(stat):
        # Python 3.14 on Windows can report different ctime meanings for stat/fstat.
        # Birth time and file ID have consistent semantics across those two calls.
        return stat.st_size, stat.st_mtime_ns, stat.st_ino, getattr(stat, "st_birthtime_ns", stat.st_ctime_ns)

    def _directories(self):
        self.blobs.mkdir(parents=True, exist_ok=True)
        self.outbox.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def waiting(self, lock, cancelled=lambda: False):
        deadline = time.monotonic() + 30
        while not lock.acquire(timeout=.05):
            if cancelled():
                raise InterruptedError(tr('缓存等待已取消'))
            if time.monotonic() >= deadline:
                raise OSError(tr('缓存繁忙，请稍后重试。'))
        try:
            if cancelled():
                raise InterruptedError(tr('缓存等待已取消'))
            yield
        finally:
            lock.release()

    def blob_lock(self, digest):
        with self.lock:
            lock = self.blob_locks.get(digest)
            if lock is None:
                lock = threading.RLock(); self.blob_locks[digest] = lock
            return lock

    def _lease(self, digest, name="", mtime_ns=0, cancelled=lambda: False):
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(tr('音频缓存校验标识无效'))
        # Never hash/read files under the cache-wide bookkeeping lock. Pin,
        # publication and eviction serialize only this blob's short operation.
        with self.waiting(self.blob_lock(digest), cancelled):
            path = self.blobs / (digest + ".audio")
            stat = path.stat()
            stamp = (stat.st_size, stat.st_mtime_ns)
            with self.lock:
                verified = self.verified.get(digest) == stamp
            if not verified:
                if file_hash(path, cancelled) != digest or (path.stat().st_size, path.stat().st_mtime_ns) != stamp:
                    raise OSError(tr('音频缓存校验失败，请清理未使用的试听缓存后重试'))
            with self.lock:
                self.verified[digest] = stamp
                self.pins[digest] += 1
            try:
                os.utime(path, ns=(time.time_ns(), stat.st_mtime_ns))
            except OSError:
                pass
            return Lease(self, path, digest, name, mtime_ns)

    def pin(self, path, cancelled=lambda: False):
        path = Path(path)
        if path.parent != self.blobs or path.suffix != ".audio":
            raise ValueError(tr('不是本程序的试听缓存文件'))
        return self._lease(path.stem, cancelled=cancelled)

    def capture_lock(self, source):
        key = str(Path(source).resolve()).casefold()
        with self.lock:
            lock = self.capture_locks.get(key)
            if lock is None:
                lock = threading.RLock(); self.capture_locks[key] = lock
            return lock

    def acquire_audio(self, source, cancelled=lambda: False, expected_hash="", audio_hash=""):
        """Reuse an existing snapshot after authenticating the archived file.

        Prefer the preserved source bytes when the backup contains modified tags.
        A matching snapshot needs no second staging write, even after restarting.
        """
        source = Path(source)
        if not expected_hash or source.parent == self.blobs:
            return self.acquire(source, cancelled, expected_hash)
        audio_hash = audio_hash or expected_hash
        try:
            original = self.pin(self.blobs / (audio_hash + '.audio'), cancelled)
        except InterruptedError:
            raise
        except (OSError, ValueError):
            return self.acquire(source, cancelled, expected_hash)
        try:
            if cancelled():
                raise InterruptedError(tr('缓存加载已取消'))
            signature = self.signature(source.stat())
            with self.lock:
                if self.sources.get(str(source)) == (signature, expected_hash):
                    return original
            with self.waiting(self.capture_lock(source), cancelled):
                if cancelled():
                    raise InterruptedError(tr('缓存加载已取消'))
                signature = self.signature(source.stat())
                with self.lock:
                    memo = self.sources.get(str(source))
                if memo != (signature, expected_hash):
                    if file_hash(source, cancelled) != expected_hash:
                        raise OSError(tr('备份音频内容与索引校验不一致，未使用旧缓存；请先检查文件或重建索引'))
                    if self.signature(source.stat()) != signature:
                        raise OSError(tr('文件仍在变化，稍后再载入缓存'))
                    with self.lock:
                        self.sources[str(source)] = (signature, expected_hash)
                        self.sources.move_to_end(str(source))
                        while len(self.sources) > 4096:
                            self.sources.popitem(last=False)
                return original
        except BaseException:
            original.release()
            raise

    def acquire(self, source, cancelled=lambda: False, expected_hash="", *, source_signature=None):
        source = Path(source)
        # A background cover capture must not lock out playback of other files.
        with self.waiting(self.capture_lock(source), cancelled):
            if source.parent == self.blobs:
                return self.pin(source, cancelled)
            if cancelled():
                raise InterruptedError(tr('缓存加载已取消'))
            self._directories()
            before = source.stat()
            signature = self.signature(before)
            if source_signature is not None and signature != source_signature:
                raise OSError(tr('文件在载入缓存前发生变化，请重试'))
            with self.lock:
                memo = self.sources.get(str(source))
            if memo and memo[0] == signature and (not expected_hash or expected_hash == memo[1]):
                try:
                    lease = self._lease(memo[1], source.name, before.st_mtime_ns, cancelled)
                    with self.lock:
                        if str(source) in self.sources:
                            self.sources.move_to_end(str(source))
                    return lease
                except FileNotFoundError:
                    pass
            temporary = self.blobs / (".capture-" + uuid.uuid4().hex + ".part")
            digest = hashlib.sha256()
            try:
                with source.open("rb") as stream, temporary.open("xb") as output:
                    opened = os.fstat(stream.fileno())
                    if self.signature(opened) != signature:
                        raise OSError(tr('文件在载入缓存前发生变化，请重试'))
                    while block := stream.read(1024 * 1024):
                        if cancelled():
                            raise InterruptedError(tr('缓存加载已取消'))
                        output.write(block)
                        digest.update(block)
                    after = os.fstat(stream.fileno())
                    output.flush()
                    os.fsync(output.fileno())
                if self.signature(after) != signature:
                    raise OSError(tr('文件仍在变化，稍后再载入缓存'))
                try:
                    if self.signature(source.stat()) != signature:
                        raise OSError(tr('源路径已被另一个文件替换，请重试'))
                except FileNotFoundError:
                    pass  # A complete stable snapshot can survive removal of the source.
                hexdigest = digest.hexdigest()
                if expected_hash and hexdigest != expected_hash:
                    raise OSError(tr('备份音频内容与索引校验不一致，未使用旧缓存；请先检查文件或重建索引'))
                with self.waiting(self.blob_lock(hexdigest), cancelled):
                    target = self.blobs / (hexdigest + ".audio")
                    # Existing files are validated before reuse; an in-use blob is never overwritten.
                    if target.exists():
                        try:
                            lease = self._lease(hexdigest, source.name, before.st_mtime_ns, cancelled)
                        except OSError:
                            with self.lock:
                                pinned = self.pins[hexdigest]
                            if pinned:
                                raise
                            os.replace(temporary, target)
                            stamp = (target.stat().st_size, target.stat().st_mtime_ns)
                            with self.lock:
                                self.verified[hexdigest] = stamp
                            lease = self._lease(hexdigest, source.name, before.st_mtime_ns, cancelled)
                    else:
                        os.replace(temporary, target)
                        stamp = (target.stat().st_size, target.stat().st_mtime_ns)
                        with self.lock:
                            self.verified[hexdigest] = stamp
                        lease = self._lease(hexdigest, source.name, before.st_mtime_ns, cancelled)
                    with self.lock:
                        self.sources[str(source)] = (signature, hexdigest)
                        self.sources.move_to_end(str(source))
                        while len(self.sources) > 4096:
                            self.sources.popitem(last=False)
                    return lease
            finally:
                temporary.unlink(missing_ok=True)

    def remember(self, path, digest):
        signature = self.signature(Path(path).stat())
        with self.lock:
            self.sources[str(path)] = (signature, digest)
            self.sources.move_to_end(str(path))
            while len(self.sources) > 4096:
                self.sources.popitem(last=False)

    def relocate(self, old, new):
        with self.lock:
            for key, value in list(self.sources.items()):
                path = Path(key)
                if path.parent == old:
                    self.sources[str(new / path.name)] = value
                    self.sources.pop(key)

    def pending_folders(self):
        result = set()
        for path in self.outbox.glob("*.json"):
            try:
                result.add(Path(json.loads(path.read_text(encoding="utf-8"))["folder"]))
            except FileNotFoundError:
                pass
        return result

    def commit_backup(self, store, snapshot, metadata, root, cancelled=lambda: False):
        """Persist the outbox before committing a snapshot to the official archive."""
        self._directories()
        pending = self.outbox / (uuid.uuid4().hex + ".json")
        data = {"version": 1, "root": str(Path(root).resolve()), "folder": str(store.folder.resolve()),
                "session_id": store.session_id, "digest": snapshot.digest, "original_name": snapshot.original_name,
                "mtime_ns": snapshot.mtime_ns, "metadata": metadata}
        atomic_json(pending, data)
        with self.lock:
            self.pending_refs[str(pending)] = snapshot.digest
        record, added = store.copy_source(snapshot.path, metadata, cancelled, source_name=snapshot.original_name,
                                         source_mtime_ns=snapshot.mtime_ns, expected_hash=snapshot.digest)
        def release_outbox():
            self.remember(store.folder / record.filename, record.sha256)
            pending.unlink(missing_ok=True)
            with self.lock:
                self.pending_refs.pop(str(pending), None)
        store.after_backup_index(release_outbox)
        return record, added

    def recover_backups(self, root, current=None, cancelled=lambda: False):
        logs = []
        if not self.outbox.exists():
            return logs
        root = Path(root).resolve()
        for pending in self.outbox.glob("*.json"):
            if cancelled():
                raise InterruptedError(tr('缓存恢复已取消'))
            try:
                data = json.loads(pending.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError(tr('待恢复缓存记录格式无效'))
                if data.get("root") != str(root):
                    continue
                folder = Path(data["folder"]).resolve()
                if root not in folder.parents or not (folder / "index.json").is_file():
                    raise ValueError(tr('待恢复会话目录已不存在或被移动；保留缓存，请检查原备份目录'))
                store = SessionStore(folder).load()
                if store.session_id != data["session_id"] or not safe_name(data["original_name"]):
                    raise ValueError(tr('待恢复缓存的会话身份不一致'))
                meta = data["metadata"]
                if not isinstance(meta, dict):
                    raise ValueError(tr('待恢复缓存元信息格式无效'))
                from .deletion import block_reason
                from .experience import read_experience
                with self.lock:
                    self.pending_refs[str(pending)] = data['digest']
                if block_reason(store, meta.get('_source_sha256') or data['digest'], read_experience(store)):
                    pending.unlink()
                    with self.lock:
                        self.pending_refs.pop(str(pending), None)
                    continue
                if not isinstance(meta, dict):
                    raise ValueError(tr('待恢复缓存元信息格式无效'))
                if not re.fullmatch(r"(?:\.[a-zA-Z0-9]{1,8})?", meta.get("extension", "")):
                    raise ValueError(tr('待恢复缓存格式无效'))
                lease = self._lease(data["digest"], cancelled=cancelled)
                with lease:
                    store.recover()
                    record, _ = store.copy_source(lease.path, meta, cancelled, source_name=data["original_name"],
                                                 source_mtime_ns=int(data["mtime_ns"]), expected_hash=lease.digest)
                    self.remember(store.folder / record.filename, record.sha256)
                pending.unlink()
                with self.lock:
                    self.pending_refs.pop(str(pending), None)
                self.recovery_errors.pop(str(pending), None)
                if current and current.session_id == store.session_id:
                    current.records = store.records
                    current.next_sequence = store.next_sequence
                logs.append(tr('已从完整缓存恢复正式备份：{0}', record.original_name))
            except InterruptedError:
                raise
            except (OSError, ValueError, KeyError, TypeError) as exc:
                message = tr('缓存待恢复（未标记备份成功）：{0}', exc)
                if self.recovery_errors.get(str(pending)) != message:
                    logs.append(message)
                    self.recovery_errors[str(pending)] = message
        return logs

    def prune(self, clear=False, cancelled=lambda: False):
        # Directory enumeration and pending manifests can be slow, especially
        # after long runs. They must not block lease release or cached playback.
        if not self.blobs.exists():
            return 0, 0
        protected = set()
        try:
            for path in self.outbox.glob("*.json"):
                if cancelled():
                    raise InterruptedError(tr('缓存等待已取消'))
                protected.add(json.loads(path.read_text(encoding="utf-8"))["digest"])
        except (OSError, ValueError, KeyError, TypeError):
            return 0, sum(path.stat().st_size for path in self.blobs.glob("*.audio"))
        files = []
        for path in self.blobs.glob("*.audio"):
            if cancelled():
                raise InterruptedError(tr('缓存等待已取消'))
            if path.is_symlink() or not re.fullmatch(r"[0-9a-f]{64}", path.stem):
                continue
            try:
                stat = path.stat()
                files.append((stat.st_atime_ns, stat.st_size, path))
            except OSError:
                pass
        total, removed = sum(size for _, size, _ in files), 0
        for _, size, path in sorted(files):
            if cancelled():
                raise InterruptedError(tr('缓存等待已取消'))
            if not clear and total <= self.limit_bytes:
                break
            lock = self.blob_lock(path.stem)
            if path.stem in protected or not lock.acquire(blocking=False):
                continue
            try:
                with self.lock:
                    pinned = self.pins[path.stem] > 0 or path.stem in self.pending_refs.values()
                if pinned:
                    continue
                # Blob lock prevents a new pin between this check and removal;
                # no disk operation holds the cache-wide bookkeeping lock.
                path.unlink()
                with self.lock:
                    self.verified.pop(path.stem, None)
                total -= size
                removed += size
            except OSError:
                pass
            finally:
                lock.release()
        for path in self.blobs.glob(".capture-*.part"):
            if cancelled():
                raise InterruptedError(tr('缓存等待已取消'))
            try:
                if time.time() - path.stat().st_mtime > 86400:
                    path.unlink()
            except OSError:
                pass
        return removed, total
