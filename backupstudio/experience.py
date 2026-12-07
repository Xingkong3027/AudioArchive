"""Log identity and session sidecars. All filesystem mutations use the backup I/O queue."""
from __future__ import annotations
from .i18n import tr
import datetime as dt
import json
import os
from pathlib import Path
import re
import struct
import tempfile
import time
import uuid
from .storage import atomic_json

SIDECARS = {"experience.json", "experience.png", "folder.ico", "desktop.ini", "visits.json"}
LANGUAGES = [(tr('不修改请求语言'), ""), (tr('简体中文'), "zh-CN"), (tr('繁體中文'), "zh-TW"),
             ("English", "en-US"), (tr('日本語'), "ja-JP"), ("한국어", "ko-KR")]


def read_experience(store):
    if not store:
        return {}
    try:
        folder = getattr(store, 'experience_folder', store.folder)
        if folder is None:
            return {}
        data = json.loads((folder / "experience.json").read_text(encoding="utf-8"))
        expected = 'shared-experience:' + store.key if store.layout.get('mode') == 'shared' else store.session_id
        if data.get("version") == 1 and data.get("session_id") == expected:
            return data
    except (OSError, ValueError, AttributeError):
        pass
    return {}


def atomic_bytes(path, data):
    descriptor, temporary = tempfile.mkstemp(prefix=".experience-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def image_assets(raw):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
    from PySide6.QtGui import QImage, QImageReader
    buffer = QBuffer()
    buffer.setData(raw)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    size = reader.size()
    if not size.isValid() or size.width() != size.height() or size.width() > 2048:
        raise ValueError(tr('服务器未返回有效的方形体验图标'))
    image = reader.read()
    if image.isNull():
        raise ValueError(tr('体验图标无法解码'))
    def png(size):
        data = QByteArray()
        output = QBuffer(data)
        output.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation).save(output, "PNG"):
            raise ValueError(tr('无法生成文件夹图标'))
        return bytes(data)
    sizes = (16, 24, 32, 48, 64, 128, 256)
    frames = [png(size) for size in sizes]
    offset = 6 + 16 * len(frames)
    headers = []
    for size, frame in zip(sizes, frames):
        headers.append(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(frame), offset))
        offset += len(frame)
    return png(512), struct.pack("<HHH", 0, 1, len(frames)) + b"".join(headers + frames)


def repair_folder_icon(folder):
    """Relative icon path survives moving the entire session to another Windows PC."""
    folder = Path(folder)
    if not (folder / "folder.ico").is_file():
        raise ValueError(tr('此会话尚未保存体验图标，请先重试获取体验信息。'))
    ini = folder / "desktop.ini"
    if os.name == "nt":
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetFileAttributesW.argtypes = [ctypes.c_wchar_p]
        kernel.GetFileAttributesW.restype = ctypes.c_uint32
        kernel.SetFileAttributesW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32]
        kernel.SetFileAttributesW.restype = ctypes.c_int
        def attributes(path, add, remove=0):
            old = kernel.GetFileAttributesW(str(path))
            if old == 0xFFFFFFFF or not kernel.SetFileAttributesW(str(path), (old | add) & ~remove):
                raise ctypes.WinError(ctypes.get_last_error())
        if ini.exists():
            attributes(ini, 0, 1 | 2 | 4)
    atomic_bytes(ini, "[.ShellClassInfo]\r\nIconResource=folder.ico,0\r\nIconFile=folder.ico\r\nIconIndex=0\r\n".encode("utf-16"))
    if os.name == "nt":
        attributes(ini, 2 | 4)
        attributes(folder, 1)
        shell = ctypes.WinDLL("shell32")
        shell.SHChangeNotify.argtypes = [ctypes.c_long, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
        shell.SHChangeNotify(0x2000, 0x0005, ctypes.cast(ctypes.c_wchar_p(str(folder)), ctypes.c_void_p), None)


def folder_title(name):
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    # Keep ample room for existing long audio filenames and legacy Windows tools.
    result = ""
    for char in value:
        if len((result + char).encode("utf-16-le")) > 80:
            break
        result += char
    return result.rstrip(" .") or tr('未命名体验')


class LogTracker:
    """Bounded incremental reader; never merge identity from different Player logs."""
    def __init__(self, folder):
        self.folder = Path(folder)
        self.path = None
        self.offset = 0
        self.anchor = b""
        self.fragment = b""
        self.identity = None
        self.revision = 0
        self.backlog = False
        self.last_discovery = 0
        self.message = tr('等待 Roblox Player 日志')

    def poll(self):
        now = time.monotonic()
        if now - self.last_discovery >= 1 or self.path is None:
            self.last_discovery = now
            candidates = []
            try:
                for path in self.folder.glob("*.log"):
                    if "player" not in path.name.lower() or path.is_symlink():
                        continue
                    try:
                        candidates.append((path.stat().st_mtime_ns, str(path), path))
                    except OSError:
                        pass
            except OSError:
                pass
            newest = max(candidates)[2] if candidates else None
            if newest != self.path:
                self.path = newest
                self.offset = 0
                self.anchor = self.fragment = b""
                self.identity = None
                self.revision += 1
        if self.path is None:
            return
        try:
            stat = self.path.stat()
            # On initial discovery, don't label new backups with a days-old closed game.
            if not self.offset and time.time() - stat.st_mtime > 600:
                self.message = tr('最近的 Player 日志较旧；等待新的体验记录')
                return
            with self.path.open("rb") as handle:
                handle.seek(max(0, self.offset - len(self.anchor)))
                reset = stat.st_size < self.offset or (self.anchor and handle.read(len(self.anchor)) != self.anchor)
                if reset:
                    self.offset = 0
                    self.fragment = self.anchor = b""
                    self.identity = None
                    self.revision += 1
                limit = 8 * 1024 * 1024 if not self.offset or stat.st_size - self.offset > 2 * 1024 * 1024 else 512 * 1024
                tail_start = not self.offset and stat.st_size > limit
                start = max(0, stat.st_size - limit) if not self.offset else self.offset
                handle.seek(start)
                chunk = handle.read(limit)
                self.offset = handle.tell()
                handle.seek(max(0, self.offset - 128))
                self.anchor = handle.read(min(128, self.offset))
            self.backlog = self.offset < stat.st_size
            if tail_start:
                chunk = chunk.partition(b"\n")[2]
            lines = (self.fragment + chunk).split(b"\n")
            self.fragment = lines.pop()[-16384:]
            for line in lines:
                self.consume(line.decode("utf-8", "replace"))
            self.message = tr('日志已连接') if self.identity else tr('等待进入体验（尚无有效的服务器记录）')
        except OSError as exc:
            self.message = tr('日志暂不可读：{0}', exc)

    def consume(self, line):
        join = re.search(r"Joining game '([0-9a-fA-F-]{20,40})'\s+place\s+(\d+)", line)
        if join:
            server, place = join.groups()
            if not self.identity or (server, place) != (self.identity["server_id"], self.identity["place_id"]):
                self.revision += 1
                self.identity = {"server_id": server, "place_id": place, "universe_id": "",
                                 "log_file": self.path.name if self.path else "", "observed_at": line.split(",", 1)[0]}
        elif "leaveUGCGameInternal" in line:
            if self.identity:
                self.identity = None
                self.revision += 1
        elif "GameJoinLoadTime" in line and self.identity:
            place = re.search(r"\bplaceid\s*:\s*(\d+)", line, re.I)
            universe = re.search(r"\buniverseid\s*:\s*(\d+)", line, re.I)
            if place and universe and place[1] == self.identity["place_id"]:
                self.identity["universe_id"] = universe[1]


class ExperienceArchive:
    def __init__(self, settings):
        self.settings = settings
        self.tracker = LogTracker(settings.roblox_logs)
        self.entries = {}
        self.revision = 0
        self.last_log_boundary = -100
        self.cache_boundary = -100
        self.cache_old_signatures = {}
        self.bind_after = 0
        self.generation = uuid.uuid4().hex
        self.had_identity = False
        self.current_session_id = None

    def configure(self, settings):
        changed = (settings.api_info != self.settings.api_info or settings.api_cover != self.settings.api_cover or
                   settings.auto_update_info != self.settings.auto_update_info or
                   settings.auto_update_cover != self.settings.auto_update_cover or
                   settings.experience_language != self.settings.experience_language or
                   settings.experience_enabled != self.settings.experience_enabled or
                   settings.roblox_logs != self.settings.roblox_logs)
        if settings.roblox_logs != self.settings.roblox_logs:
            self.tracker = LogTracker(settings.roblox_logs)
            self.revision = 0
        self.settings = settings
        if changed:
            self.generation = uuid.uuid4().hex
            for entry in self.entries.values():
                entry["inflight"] = False
                entry["due"] = 0

    def before_scan(self, engine, now, logs, enabled=True):
        if not enabled or not self.settings.experience_enabled:
            return False
        self.tracker.poll()
        if not enabled:
            return False  # Observe logs, but defer the boundary and binding until resume.
        if self.revision != self.tracker.revision:
            initial = self.revision == 0
            self.revision = self.tracker.revision
            identity = self.tracker.identity
            if not engine.shared and getattr(engine, 'residual', None):
                engine.residual.boundary(identity)
            had_identity, self.had_identity = self.had_identity, bool(identity)
            recent_cache = now - self.cache_boundary < 4
            # A just-created, unbound cache session and its delayed Join record are one transition.
            pending = not engine.shared and engine.store and not read_experience(engine.store).get("server_id") and recent_cache
            new_shared_identity = bool(engine.shared and engine.store and engine.shared.key == 'Unknown' and identity)
            if (not initial or new_shared_identity) and not pending:
                if engine.library:
                    engine.library.begin(identity)
                engine.store = None
                old_committed = {name: value[0] for name, value in engine.committed.items()}
                engine.committed.clear()
                engine.excluded.update(self.cache_old_signatures if recent_cache else
                                       {name: value[0] for name, value in (engine.pause_observed if engine.pause_observed is not None else engine.observed).items()} if had_identity else old_committed)
                logs.append(tr('Roblox 体验记录已变化；新的缓存音频将进入新会话。'))
            if not initial:
                self.last_log_boundary = now
                engine.pending_removal = None
                engine.session_change_pending = False
                engine.previous_names.clear()
            self.bind_after = now + (0.6 if identity else 2)
        if engine.store:
            if engine.shared:
                engine.shared.refresh_identity(self.tracker.identity, self)
            else:
                self.bind(engine.store, now)
        return self.tracker.backlog or now < self.bind_after

    def cache_switched(self, now, committed):
        self.cache_boundary = now
        self.cache_old_signatures = {name: value[0] for name, value in committed.items()}
        self.bind_after = now + 2

    def bind(self, store, now):
        if not self.settings.experience_enabled:
            return
        if store.layout.get('mode') == 'experience':
            # A collection's latest server changes per visit, not its archive UUID.
            self.current_session_id = store.session_id
            identity = self.tracker.identity or {}
            data = read_experience(store)
            if (identity.get('universe_id') and identity.get('server_id') == data.get('server_id')
                    and identity.get('place_id') == data.get('place_id') and not data.get('universe_id')):
                data.update(universe_id=identity['universe_id'], decorated=False)
                atomic_json(store.folder / 'experience.json', data)
                if store.session_id in self.entries:
                    self.entries[store.session_id]['data'] = data
            return
        self.current_session_id = store.session_id
        for sid, previous in list(self.entries.items()):
            if sid != store.session_id and not previous.get("inflight") and (
                    previous["data"].get("decorated") or not previous["data"].get("place_id")):
                self.entries.pop(sid)
        entry = self.entries.get(store.session_id)
        if entry is None:
            data = read_experience(store)
            if not data:
                data = {"version": 1, "session_id": store.session_id, "status": "unknown",
                        "server_id": "", "place_id": "", "universe_id": "",
                        "name": "", "description": "", "base_folder": store.folder.name}
                atomic_json(store.folder / "experience.json", data)
            entry = self.entries[store.session_id] = {"store": store, "data": data, "due": 0, "inflight": False}
        else:
            entry["store"] = store
        data = entry["data"]
        identity = self.tracker.identity
        if not data.get("server_id") and identity and now >= self.bind_after:
            data.update(identity, status="pending", language=self.settings.experience_language)
            atomic_json(store.folder / "experience.json", data)
        elif (identity and identity.get('universe_id') and not data.get('universe_id')
              and (identity.get('server_id'), identity.get('place_id')) == (data.get('server_id'), data.get('place_id'))):
            data['universe_id'] = identity['universe_id']
            atomic_json(store.folder / 'experience.json', data)

    def jobs(self):
        if not self.settings.experience_enabled or not (self.settings.api_info or self.settings.api_cover):
            return []
        now = time.monotonic()
        jobs = []
        for sid, entry in self.entries.items():
            data = entry["data"]
            if not data.get("place_id") or entry["inflight"] or entry["due"] > now:
                continue
            force = entry.get('force_refresh', False)
            info_on = self.settings.api_info and (force or self.settings.auto_update_info)
            cover_on = self.settings.api_cover and (force or self.settings.auto_update_cover)
            if not force:
                if data.get('status') == 'error' and not self.settings.experience_auto_retry:
                    info_on = cover_on = False
                elif data.get('status') == 'ready':
                    info_saved = bool(data.get('name')) and data.get('details_status') != 'error'
                    cover_saved = not cover_on or (data.get('icon_status') != 'error' and
                                                   (entry['store'].folder / 'experience.png').is_file())
                    if entry['store'].layout.get('mode') in ('experience', 'shared_identity'):
                        ttl = self.settings.experience_cache_hours * 3600
                        wall_time = time.time()
                        info_saved = (info_saved and data.get('language') == self.settings.experience_language and
                                      0 <= wall_time - data.get('info_fetched_at', data.get('fetched_at', 0)) < ttl)
                        cover_saved = (cover_saved and
                                       0 <= wall_time - data.get('cover_fetched_at', data.get('fetched_at', 0)) < ttl)
                    info_on = info_on and not info_saved
                    cover_on = cover_on and not cover_saved
            resolve_only = not (info_on or cover_on) and not data.get('universe_id')
            if not (info_on or cover_on or resolve_only):
                continue
            if resolve_only and entry.get('failures') and not self.settings.experience_auto_retry:
                continue
            token = uuid.uuid4().hex
            entry.update(inflight=True, token=token)
            jobs.append({"session_id": sid, "token": token, "generation": self.generation,
                         "place_id": data["place_id"], "universe_id": data.get("universe_id", ""),
                         "server_id": data["server_id"], "visit_id": data.get('latest_visit_id'),
                         "language": self.settings.experience_language,
                         "api_info": info_on, "api_cover": cover_on, "resolve_only": resolve_only,
                         "force_refresh": entry.pop('force_refresh', False)})
        return jobs

    def apply_result(self, result):
        job = result["job"]
        entry = self.entries.get(job["session_id"])
        if not entry or job["generation"] != self.generation or entry.get("token") != job["token"]:
            return None
        entry["inflight"] = False
        store, data = entry["store"], entry["data"]
        # Re-read the on-disk identity before any write, including delayed results for old sessions.
        current = read_experience(store)
        if (current.get("server_id") != job["server_id"] or current.get("place_id") != job["place_id"]
                or current.get('latest_visit_id') != job.get('visit_id')):
            return None
        resolved = str(result.get("resolved_universe", ""))
        if resolved.isdigit() and not current.get('universe_id'):
            data["universe_id"] = resolved
        elif current.get('universe_id'):
            data['universe_id'] = current['universe_id']
            if resolved.isdigit() and resolved != data['universe_id']:
                return None
        if job.get('resolve_only'):
            if not data.get('universe_id'):
                self.defer_retry(entry, result)
                return None
            data['decorated'] = store.layout.get('mode') == 'shared_identity'
            entry.update(failures=0, due=0)
            atomic_json(store.folder / 'experience.json', data)
            return store
        info = result.get('info') or {}
        wanted_info, wanted_cover = job.get('api_info', True), job.get('api_cover', True)
        if wanted_info and info.get('name') and str(info.get('universe_id')) == data.get('universe_id'):
            data.update({key: info[key] for key in ('name', 'description', 'creator', 'root_place_id') if key in info},
                        details_status='ready', language=job['language'])
        old_applied = dict(data.get('applied_info') or {})
        import hashlib
        initial_cover = not (store.folder / 'experience.png').exists()
        errors = []
        if wanted_info and info.get('name'):
            data['info_fetched_at'] = result.get('info_fetched_at') or result.get('fetched_at') or time.time()
            data['details_status'] = 'ready'
        elif wanted_info:
            errors.append(result.get('details_error') or result.get('error') or tr('体验资料暂不可用'))
            data['details_status'] = 'error'
        if wanted_cover:
            try:
                raw = result.get('image')
                if not raw:
                    raise ValueError(result.get('cover_error') or result.get('error') or tr('体验封面暂不可用'))
                png, ico = image_assets(raw)
                if not (store.folder / 'experience.png').exists() or (store.folder / 'experience.png').read_bytes() != png:
                    atomic_bytes(store.folder / 'experience.png', png)
                if store.layout.get('mode') == 'shared_identity' or self.settings.update_icon or not (store.folder / 'folder.ico').exists():
                    atomic_bytes(store.folder / 'folder.ico', ico)
                    if store.layout.get('mode') == 'shared_identity':
                        repair_folder_icon(store.folder)
                data.update(icon_status='ready', cover_fetched_at=result.get('cover_fetched_at') or result.get('fetched_at') or time.time())
            except (OSError, ValueError, KeyError) as exc:
                errors.append(str(exc)); data['icon_status'] = 'error'
        if errors:
            data.update(status='error', error='; '.join(dict.fromkeys(errors)))
            fallback = result.get('fallback_info') or {}
            if wanted_info and not info.get('name') and fallback.get('name') and str(fallback.get('universe_id')) == data.get('universe_id'):
                data.update({key: fallback[key] for key in ('name', 'description', 'creator', 'root_place_id') if key in fallback})
                data.update(cache_hit=True, fetched_at=result.get('fetched_at', 0), stale_cache=True)
            if wanted_cover and result.get('fallback_image') and not (store.folder / 'experience.png').exists():
                try:
                    png, ico = image_assets(result['fallback_image'])
                    atomic_bytes(store.folder / 'experience.png', png)
                    atomic_bytes(store.folder / 'folder.ico', ico)
                except (OSError, ValueError):
                    pass
            self.defer_retry(entry, result)
        else:
            data.update(status='ready', error='', stale_cache=False, cache_hit=bool(result.get('cache_hit')),
                        fetched_at=result.get('fetched_at') or time.time(), updated_at=dt.datetime.now().astimezone().isoformat())
            entry.update(failures=0, due=0)
        if store.layout.get('mode') == 'experience':
            if not old_applied.get('name') and data.get('name'):
                data['applied_info'] = {k: data[k] for k in ('name', 'description', 'creator', 'root_place_id') if k in data}
                data['applied_filename_name'] = data['name']
                data['initial_apply'] = True
            if initial_cover and (store.folder / 'experience.png').exists():
                data.setdefault('applied_info', {})['cover_hash'] = hashlib.sha256((store.folder / 'experience.png').read_bytes()).hexdigest()
            cover_changed = bool(old_applied.get('cover_hash') and (store.folder / 'experience.png').exists() and
                                 old_applied['cover_hash'] != hashlib.sha256((store.folder / 'experience.png').read_bytes()).hexdigest())
            data['update_available'] = cover_changed or any(old_applied.get(k) != data.get(k) for k in ('name', 'description') if old_applied.get('name'))
        # Partial name/icon results can be decorated, independently of the other API.
        data.update(decorated=store.layout.get('mode') == 'shared_identity', decoration_error='')
        atomic_json(store.folder / "experience.json", data)
        if self.settings.hide_sidecars and store.layout.get('mode') != 'shared_identity':
            from .file_options import hide_auxiliary
            hide_auxiliary(store.folder, True)
        return store

    def defer_retry(self, entry, result):
        entry['failures'] = min(6, entry.get('failures', 0) + 1)
        delay = min(900, self.settings.experience_retry_seconds * 2 ** (entry['failures'] - 1))
        entry['due'] = time.monotonic() + max(delay, result.get('retry_after', 0))

    def retry(self, store):
        data = read_experience(store)
        if not data.get("place_id") or (not data.get("server_id") and store.layout.get("mode") not in ('experience', 'shared_identity')):
            raise ValueError(tr('此会话没有可靠的 Roblox 体验记录，不能用当前游戏的信息补写历史会话。'))
        entry = self.entries.setdefault(store.session_id, {"store": store, "data": data})
        entry.update(store=store, data=data, inflight=False, due=0, force_refresh=True, failures=0)
        data.update(status="pending", error="")
        atomic_json(store.folder / "experience.json", data)
        return self.jobs()

    def decorate(self, engine, protected):
        renames = []
        if not self.settings.experience_enabled:
            return renames
        for entry in list(self.entries.values()):
            store, data = entry["store"], entry["data"]
            if store.layout.get('mode') == 'shared_identity':
                continue
            if store.layout.get('mode') != 'experience' and data.get('status') == 'error' and self.settings.api_cover:
                continue
            if (not (data.get('name') or data.get('universe_id') or (store.folder / 'folder.ico').exists())
                    or data.get('decorated') or store.folder in protected):
                continue
            if data.get("decoration_error") and not self.settings.experience_auto_retry:
                continue
            if entry.get("decorate_due", 0) > time.monotonic():
                continue
            old = store.folder
            try:
                if read_experience(store).get("server_id") != data.get("server_id"):
                    continue
                if store.layout.get('mode') == 'experience':
                    from .library import LibraryManager
                    manager = engine.library or LibraryManager(engine.root, self.settings)
                    store, moves, changes = manager.reconcile(store, engine)
                    renames.extend(moves)
                    engine.library_changes.extend(changes)
                    old = store.folder
                    data = read_experience(store)
                    entry = self.entries[store.session_id]
                    entry['data'] = data
                    base = store.layout['key']
                    shown = data.get('name', '')
                    if not data.get('folder_applied_name'):
                        name = base + (' - ' + folder_title(shown) if shown else '')
                    else:
                        name = base + (' - ' + folder_title(data['folder_applied_name']) if data['folder_applied_name'] else '')
                else:
                    base = data.get('base_folder', old.name.split(' - ')[0])
                    if not re.fullmatch(r'(?:\d{4}-\d{2}-\d{2}_)?\d{2}-\d{2}-\d{2}(?:_\d+)?', base):
                        raise ValueError(tr('会话的原始目录名无效'))
                    if not data.get('name'):
                        if (old / 'folder.ico').exists():
                            repair_folder_icon(old)
                        data['decorated'] = True
                        atomic_json(store.folder / 'experience.json', data)
                        continue
                    name = base + ' - ' + folder_title(data['name'])
                if (old / 'folder.ico').exists():
                    repair_folder_icon(old)
                target = old.parent / name
                number = 2
                while target.exists() and target != old:
                    target = old.parent / f"{name} ({number})"
                    number += 1
                if target != old:
                    old.rename(target)
                    store.folder = target
                    if engine.store and engine.store.session_id == store.session_id:
                        engine.store.folder = target
                        engine.committed = {key: (sig, target / path.name) for key, (sig, path) in engine.committed.items()}
                    renames.append((old, target, store.session_id))
                data.update(decorated=True, decoration_error='')
                if store.layout.get('mode') == 'experience':
                    if not data.get('folder_applied_name'):
                        data['folder_applied_name'] = data.get('name', '')
                    manager.summary(store)
                atomic_json(store.folder / "experience.json", data)
                if (store.folder / 'folder.ico').exists():
                    repair_folder_icon(store.folder)
            except (OSError, ValueError) as exc:
                data["decoration_error"] = str(exc)
                entry["decorate_due"] = time.monotonic() + self.settings.experience_retry_seconds
                try:
                    atomic_json(store.folder / "experience.json", data)
                except OSError:
                    pass
        return renames
