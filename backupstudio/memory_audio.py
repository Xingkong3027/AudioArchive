"""Bounded decoded PCM cache: fast seeking with no decoder/disk access on hits."""
from collections import OrderedDict
from dataclasses import dataclass
import threading
from .audio import audio_info


@dataclass(frozen=True)
class PCM:
    data: bytes
    rate: int = 44100
    channels: int = 2

    @property
    def duration(self):
        return len(self.data) / (self.rate * self.channels * 2)

    def stream(self, seek_frame=0):
        import array
        offset = seek_frame * self.channels * 2
        needed = yield array.array('h')
        while offset < len(self.data):
            end = min(len(self.data), offset + int(needed or 1024) * self.channels * 2)
            values = array.array('h'); values.frombytes(self.data[offset:end])
            offset = end
            needed = yield values


class MemoryAudioCache:
    def __init__(self, limit_mb=512):
        self.lock = threading.RLock()
        self.items = OrderedDict()
        self.aliases = {}
        self.attempted = set()
        self.bytes = 0
        self.reserved = 0
        self.epoch = 0
        self.limit_bytes = limit_mb * 1024**2

    def configure(self, limit_mb):
        with self.lock:
            self.limit_bytes = limit_mb * 1024**2
            self.epoch += 1
            self.attempted.clear()
            while self.bytes > self.limit_bytes and self.items:
                _, item = self.items.popitem(last=False); self.bytes -= len(item.data)

    def retain(self, keys):
        with self.lock:
            self.aliases = {k: v for k, v in self.aliases.items() if k in keys}
            keys = set(keys) | set(self.aliases.values())
            removed = set(self.items) - keys
            for key in list(self.items):
                if key not in keys:
                    self.bytes -= len(self.items.pop(key).data)
            self.attempted.intersection_update(keys)
            if removed:
                self.epoch += 1

    def get(self, key):
        with self.lock:
            item = self.items.get(key)
            if item:
                self.items.move_to_end(key)
            return item

    def pending(self, key):
        with self.lock:
            key = self.aliases.get(key, key)
            return key not in self.items and key not in self.attempted

    def preload(self, path, key, cancelled=lambda: False, priority=False):
        import miniaudio
        item = self.get(key)
        if item:
            return item
        estimate = 0
        reserved = False
        epoch = self.epoch
        try:
            info = audio_info(path)
            estimate = int(info.duration * 44100 * 4) + 65536
            with self.lock:
                # Allow headroom for conversion from mutable accumulation into
                # immutable PCM, plus decoder buffers. Never trust a bogus duration.
                budget = max(0, self.limit_bytes - self.reserved)
                if estimate * 2 > budget:
                    self.attempted.add(key); return None
                if priority:
                    while self.items and self.bytes + estimate * 2 > budget:
                        _, old = self.items.popitem(last=False); self.bytes -= len(old.data)
                if self.bytes + estimate * 2 > budget:
                    self.attempted.add(key); return None
                self.reserved += estimate * 2
                reserved = True
            raw = bytearray()
            stream = miniaudio.stream_file(str(path), nchannels=2, sample_rate=44100, frames_to_read=8192)
            try:
                for block in stream:
                    if cancelled() or epoch != self.epoch:
                        raise InterruptedError('Memory preload cancelled')
                    raw.extend(block.tobytes())
                    if len(raw) > estimate:
                        return None
            finally:
                stream.close()
            if not raw:
                return None
            item = PCM(bytes(raw))
            with self.lock:
                if cancelled() or epoch != self.epoch:
                    return None
                previous = self.items.get(key)
                if previous:
                    return previous
                self.items[key] = item; self.bytes += len(item.data)
            return item
        except InterruptedError:
            raise
        except Exception:
            return None  # Unsupported/too large files retain normal streaming.
        finally:
            with self.lock:
                if reserved:
                    self.reserved -= estimate * 2
                if not cancelled() and epoch == self.epoch:
                    self.attempted.add(key)
