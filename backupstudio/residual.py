"""Conservative, persistent evidence of unchanged audio across real Roblox joins."""
from pathlib import Path
import json
import time
import shutil
from .storage import atomic_json, file_hash, SessionStore, safe_name
from .i18n import tr


class ResidualMonitor:
    def __init__(self, path, source, root, enabled=True):
        self.path, self.source, self.root = Path(path), Path(source).resolve(), Path(root).resolve()
        self.enabled = enabled
        self.files, self.identity = {}, ''
        self.dirty = False
        self.last_save = 0
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if data.get('source') == str(self.source) and data.get('root') == str(self.root):
                self.files, self.identity = data['files'], data.get('identity', '')
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def save(self):
        atomic_json(self.path, dict(source=str(self.source), root=str(self.root), files=self.files, identity=self.identity))
        self.dirty = False
        self.last_save = time.monotonic()

    def boundary(self, identity):
        if not self.enabled or not identity:
            return
        key = identity.get('log_file', '') + ':' + identity.get('server_id', '') + ':' + identity.get('place_id', '')
        if self.identity and key != self.identity:
            for name, value in list(self.files.items()):
                try:
                    source = self.source / name
                    stat = source.stat()
                    same = not source.is_symlink() and [stat.st_size, stat.st_mtime_ns, stat.st_ino] == value['signature']
                except OSError:
                    same = False
                if same:
                    value['transitions'] += 1
                else:
                    self.files.pop(name, None)
        if key != self.identity:
            self.identity, self.dirty = key, True

    def proof(self, name, signature, store, record):
        if not self.enabled:
            return
        value = self.files.get(name)
        if not value or value['signature'] != list(signature):
            value = self.files[name] = dict(signature=list(signature), first_seen=time.time(), transitions=0)
        value.update(folder=str(store.folder), session_id=store.session_id, record_id=record.id,
                     source_hash=record.source_sha256 or record.sha256)
        self.dirty = True

    def observe(self, identities):
        if not self.enabled:
            return []
        for name in list(self.files):
            if name not in identities or list(identities[name]) != self.files[name]['signature']:
                self.files.pop(name)
                self.dirty = True
        if self.dirty and time.monotonic() - self.last_save > 5:
            self.save()
        return self.candidates()

    def candidates(self):
        if not self.enabled:
            return []
        return [dict(value, name=name) for name, value in self.files.items()
                if value.get('source_hash') and value['transitions'] >= 3 and time.time() - value['first_seen'] >= 600]

    def relocate(self, old, new):
        for value in self.files.values():
            if value.get('folder') == str(old):
                value['folder'] = str(new)
                self.dirty = True
        if self.dirty:
            self.save()

    def clean(self, cancelled=lambda: False):
        """Quarantine only after rechecking both source identity and a verified backup."""
        quarantine = self.root / '.quarantine' / ('residual-' + str(time.time_ns()))
        moved, logs = [], []
        for item in self.candidates():
            if cancelled():
                raise InterruptedError(tr('操作已取消'))
            try:
                name = item['name']
                source = self.source / name
                folder = Path(item['folder'])
                if not safe_name(name) or source.is_symlink() or source.resolve().parent != self.source:
                    continue
                if self.root not in folder.resolve().parents or folder.is_symlink():
                    continue
                stat = source.stat()
                if [stat.st_size, stat.st_mtime_ns, stat.st_ino] != item['signature']:
                    continue
                store = SessionStore(folder).load()
                if store.session_id != item['session_id']:
                    continue
                record = next((r for r in store.records if r.id == item['record_id']), None)
                if not record or (record.source_sha256 or record.sha256) != item['source_hash']:
                    continue
                backup = folder / record.filename
                if backup.is_symlink() or file_hash(backup, cancelled) != record.sha256:
                    continue
                if file_hash(source, cancelled) != item['source_hash']:
                    continue
                stat = source.stat()
                if [stat.st_size, stat.st_mtime_ns, stat.st_ino] != item['signature']:
                    continue
                quarantine.mkdir(parents=True, exist_ok=True)
                # Persist intent before moving; even interrupted moves can be traced.
                atomic_json(quarantine / (name + '.json'), dict(item, original_path=str(source), moved_at=time.time()))
                shutil.move(str(source), str(quarantine / name))
                moved.append(name)
                self.files.pop(name, None)
                logs.append(tr('疑似残留已隔离：{0}', name))
            except InterruptedError:
                raise
            except (OSError, ValueError, KeyError, TypeError) as exc:
                logs.append(tr('残留处理已跳过：{0}', exc))
        self.save()
        return moved, logs


def roblox_running():
    """Use Windows process enumeration without a new dependency or console window."""
    import os
    if os.name != 'nt':
        return False
    import ctypes
    from ctypes import wintypes
    class Entry(ctypes.Structure):
        _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('pid', wintypes.DWORD),
                    ('heap', ctypes.c_size_t), ('module', wintypes.DWORD), ('threads', wintypes.DWORD),
                    ('parent', wintypes.DWORD), ('priority', wintypes.LONG), ('flags', wintypes.DWORD),
                    ('exe', wintypes.WCHAR * 260)]
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateToolhelp32Snapshot(2, 0)
    if handle == ctypes.c_void_p(-1).value:
        raise OSError(tr('无法确认 Roblox 是否已退出，请稍后重试。'))
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(entry)
        valid = kernel.Process32FirstW(handle, ctypes.byref(entry))
        while valid:
            if entry.exe.casefold() in ('robloxplayerbeta.exe', 'windows10universal.exe', 'robloxstudiobeta.exe'):
                return True
            valid = kernel.Process32NextW(handle, ctypes.byref(entry))
        return False
    finally:
        kernel.CloseHandle(handle)
