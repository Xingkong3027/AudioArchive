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
from .experience_retry import failure_for, requested_fields, retry_allowed, save_outcomes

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
    from .image_io import image_codec_lock
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
    from PySide6.QtGui import QImage, QImageReader
    buffer = QBuffer()
    buffer.setData(raw)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    with image_codec_lock:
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
        scaled = image.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                              Qt.TransformationMode.SmoothTransformation)
        with image_codec_lock:
            if not scaled.save(output, "PNG"):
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
            entry = self.entries[store.session_id] = {"store": store, "data": data, "inflight": False}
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

    def jobs(self, only=None):
        rules = self.settings
        if not rules.experience_enabled or not (rules.api_info or rules.api_cover):
            return []
        now = time.time()
        jobs = []
        for sid, entry in self.entries.items():
            if (only is not None and sid != only) or entry['inflight']:
                continue
            data = entry['data']
            if not data.get('place_id'):
                continue
            manual = entry.get('force_refresh', False)
            current = sid == self.current_session_id
            if manual:
                fields = {field for field, enabled in (('info', rules.api_info), ('cover', rules.api_cover)) if enabled}
            else:
                fields = requested_fields(rules, data, entry['store'].folder, now, refresh=current)
                fields = {field for field in fields if retry_allowed(rules, data, field, now, reset_allowed=current)}
            if not fields:
                continue
            force = manual or any(failure_for(data, field).get('manual') for field in fields)
            token = uuid.uuid4().hex
            entry.update(inflight=True, token=token)
            entry.pop('force_refresh', None)
            jobs.append(dict(session_id=sid, token=token, generation=self.generation,
                             place_id=data['place_id'], universe_id=data.get('universe_id', ''),
                             server_id=data.get('server_id', ''), visit_id=data.get('latest_visit_id'),
                             language=rules.experience_language, api_info='info' in fields, api_cover='cover' in fields,
                             resolve_only='universe' in fields, force_refresh=force))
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
        outcomes = {}
        resolved = str(result.get('resolved_universe') or '')
        if current.get('universe_id'):
            data['universe_id'] = current['universe_id']
            if resolved.isdigit() and resolved != data['universe_id']:
                result = dict(error=tr('API 返回的 Universe ID 与会话记录不一致'))
        elif resolved.isdigit():
            data['universe_id'] = resolved
        if data.get('universe_id'):
            outcomes['universe'] = ''
        elif job.get('resolve_only'):
            outcomes['universe'] = result.get('error') or tr('暂时无法根据 Place ID 获取 Universe ID')
        if job.get('resolve_only'):
            data['decorated'] = store.layout.get('mode') == 'shared_identity'
            save_outcomes(self.settings, data, outcomes, result.get('retry_after', 0),
                          reset_allowed=store.session_id == self.current_session_id)
            atomic_json(store.folder / 'experience.json', data)
            return store

        info = result.get('info') or {}
        wanted_info, wanted_cover = job.get('api_info', True), job.get('api_cover', True)
        valid_info = bool(info.get('name') and str(info.get('universe_id')) == data.get('universe_id'))
        old_applied = dict(data.get('applied_info') or {})
        import hashlib
        initial_cover = not (store.folder / 'experience.png').exists()
        if wanted_info:
            if valid_info:
                data.update({key: info[key] for key in ('name', 'description', 'creator', 'root_place_id') if key in info},
                            details_status='ready', language=job['language'])
                data['info_fetched_at'] = result.get('info_fetched_at') or result.get('fetched_at') or time.time()
                outcomes['info'] = ''
            else:
                outcomes['info'] = (result.get('details_error') or result.get('error') or
                                    tr('API 返回的体验信息为空或与会话 ID 不匹配'))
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
                outcomes['cover'] = ''
            except (OSError, ValueError, KeyError) as exc:
                outcomes['cover'] = str(exc)
                data['icon_status'] = 'error'
        save_outcomes(self.settings, data, outcomes, result.get('retry_after', 0), manual=job.get('force_refresh', False),
                      reset_allowed=store.session_id == self.current_session_id)
        if any(outcomes.values()):
            fallback = result.get('fallback_info') or {}
            if wanted_info and not valid_info and fallback.get('name') and str(fallback.get('universe_id')) == data.get('universe_id'):
                data.update({key: fallback[key] for key in ('name', 'description', 'creator', 'root_place_id') if key in fallback})
                data.update(cache_hit=True, fetched_at=result.get('fetched_at', 0), stale_cache=True)
            if wanted_cover and result.get('fallback_image') and not (store.folder / 'experience.png').exists():
                try:
                    png, ico = image_assets(result['fallback_image'])
                    atomic_bytes(store.folder / 'experience.png', png)
                    atomic_bytes(store.folder / 'folder.ico', ico)
                except (OSError, ValueError):
                    pass
        else:
            data.update(stale_cache=False, cache_hit=bool(result.get('cache_hit')),
                        fetched_at=result.get('fetched_at') or time.time(), updated_at=dt.datetime.now().astimezone().isoformat())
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

    def retry(self, store):
        data = read_experience(store)
        if not data.get("place_id") or (not data.get("server_id") and store.layout.get("mode") not in ('experience', 'shared_identity')):
            raise ValueError(tr('此会话没有可靠的 Roblox 体验记录，不能用当前游戏的信息补写历史会话。'))
        entry = self.entries.setdefault(store.session_id, {"store": store, "data": data})
        entry.update(store=store, data=data, inflight=False, force_refresh=True)
        data.update(status="pending", error="", fetch_failures={})
        atomic_json(store.folder / "experience.json", data)
        return self.jobs(only=store.session_id)

    def decoration_ready(self, entry, protected):
        store, data = entry['store'], entry['data']
        mode = store.layout.get('mode', 'time')
        if mode == 'shared_identity' or (mode != 'experience' and data.get('status') == 'error' and self.settings.api_cover):
            return False
        return (not data.get('decorated') and store.folder not in protected
                and (data.get('name') or data.get('universe_id') or (store.folder / 'folder.ico').exists())
                and (not data.get('decoration_error') or self.settings.experience_auto_retry)
                and entry.get('decorate_due', 0) <= time.monotonic())

    def decorate(self, engine, protected):
        renames = []
        if not self.settings.experience_enabled:
            return renames
        for entry in list(self.entries.values()):
            store, data = entry["store"], entry["data"]
            if not self.decoration_ready(entry, protected):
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
