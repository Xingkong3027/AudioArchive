from __future__ import annotations
from .i18n import tr

from pathlib import Path
import hashlib
import os
import queue
import threading
import time
import tempfile
import math
from dataclasses import dataclass
from PySide6.QtCore import QObject, Signal, QTimer


NORMAL_SPEED = 100
MIN_SPEED = 1
MAX_SPEED = 1200


def clamp_playback_speed(value):
    return max(MIN_SPEED, min(MAX_SPEED, value))


@dataclass(frozen=True)
class AudioInfo:
    duration: float
    sample_rate: int


def audio_info(path):
    """Metadata through a Python file handle supports Unicode and extensionless files.

    miniaudio 1.71's Vorbis metadata helper uses narrow fopen on Windows, while
    its streaming decoder uses the wide-character API. Do not use that helper
    as the sole gate for playback. Metadata success is not proof of codec support.
    """
    import miniaudio
    from mutagen import File, MutagenError
    with Path(path).open("rb") as handle:
        try:
            audio = File(handle)
            duration = float(getattr(getattr(audio, "info", None), "length", 0))
            rate = int(getattr(getattr(audio, "info", None), "sample_rate", 0))
            if math.isfinite(duration) and duration > 0 and rate > 0:
                return AudioInfo(duration, rate)
        except (MutagenError, ValueError, TypeError, EOFError):
            pass
    info = miniaudio.get_file_info(str(path))
    if not math.isfinite(info.duration) or info.duration <= 0 or info.sample_rate <= 0:
        raise miniaudio.DecodeError(tr('音频没有有效的时长或采样率'))
    return AudioInfo(info.duration, info.sample_rate)


_wave_locks = [threading.Lock() for _ in range(64)]
_wave_prune_lock = threading.Lock()
_wave_pruned = {}


def waveform(path: Path, cache: Path, cancelled=lambda: False, include_cover=True, content_hash="", audio_hash=""):
    # List preview and player share one decode even when their tagged files differ.
    identity = str(Path(cache).resolve()) + ':' + (audio_hash or content_hash or str(path))
    lock = _wave_locks[hash(identity) % len(_wave_locks)]
    deadline = time.monotonic() + 30
    while not lock.acquire(timeout=.05):
        if cancelled():
            raise InterruptedError(tr('波形加载已取消'))
        if time.monotonic() >= deadline:
            raise OSError(tr('缓存繁忙，请稍后重试。'))
    try:
        if cancelled():
            raise InterruptedError(tr('波形加载已取消'))
        return _waveform(path, cache, cancelled, include_cover, content_hash, audio_hash)
    finally:
        lock.release()


def _waveform(path: Path, cache: Path, cancelled, include_cover, content_hash, audio_hash):
    """Decode in bounded blocks; cache a small envelope, never the entire PCM audio."""
    import miniaudio
    import numpy as np
    from .catalog import cover_bytes
    stat = path.stat()
    identity = f"content:{content_hash}:{stat.st_size}:v2" if content_hash else f"{path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}:v1"
    legacy_key = hashlib.sha256(identity.encode()).hexdigest()
    key = hashlib.sha256(f'audio:{audio_hash}:v3'.encode()).hexdigest() if audio_hash else legacy_key
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / f"{key}.npz"
    # Adopt an existing v1/v2 envelope once; tags and artwork never enter v3's key.
    candidates = [target] + ([cache / f'{legacy_key}.npz'] if key != legacy_key else [])
    for candidate in candidates:
        if not candidate.exists():
            continue
        try:
            with np.load(candidate, allow_pickle=False) as data:
                peaks, duration = data['peaks'], float(data['duration'])
            os.utime(candidate, None)
            if candidate != target:
                _save_wave(target, peaks, duration)
            return peaks, duration, cover_bytes(path) if include_cover else b''
        except (OSError, ValueError, KeyError):
            pass
    chunks = []
    # The envelope does not need audio resampling. Decode at the file's native
    # rate and let NumPy reduce the samples; older cached envelopes remain valid.
    try:
        rate = audio_info(path).sample_rate
    except miniaudio.DecodeError:
        # Unrecognized metadata must not prevent the streaming decoder from
        # trying extensionless cache files or an unusual container.
        rate = 11025
    total = 0
    stream = miniaudio.stream_file(str(path), output_format=miniaudio.SampleFormat.FLOAT32,
                                  nchannels=1, sample_rate=rate, frames_to_read=8192)
    try:
        for block in stream:
            if cancelled():
                raise InterruptedError(tr('波形加载已取消'))
            values = np.frombuffer(block, dtype=np.float32)
            total += len(values)
            if len(values):
                padded = np.pad(values, (0, (-len(values)) % 256))
                chunks.append(np.max(np.abs(padded.reshape(-1, 256)), axis=1))
    finally:
        stream.close()
    if not total:
        raise ValueError(tr('音频没有可解码的采样'))
    peaks = np.concatenate(chunks)
    group = max(1, int(np.ceil(len(peaks) / 4096)))
    peaks = np.pad(peaks, (0, (-len(peaks)) % group)).reshape(-1, group).max(axis=1).astype(np.float32)
    duration = total / rate
    if not cancelled():
        _save_wave(target, peaks, duration)
        _prune_waves(cache)
    return peaks, duration, cover_bytes(path) if include_cover else b""


def _save_wave(target, peaks, duration):
    import numpy as np
    temporary = None
    try:
        fd, name = tempfile.mkstemp(prefix='.wave-', suffix='.npz', dir=target.parent)
        os.close(fd)
        temporary = Path(name)
        np.savez_compressed(temporary, peaks=peaks, duration=duration)
        os.replace(temporary, target)
    except OSError:
        pass  # A full/unwritable cache must not prevent decoding.
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _prune_waves(cache):
    # Never enumerate the whole envelope cache for each newly tagged audio file.
    with _wave_prune_lock:
        key = str(cache.resolve())
        now = time.monotonic()
        if now - _wave_pruned.get(key, -100) < 60:
            return
        if len(_wave_pruned) >= 64:
            _wave_pruned.clear()
        _wave_pruned[key] = now
    files = []
    for file in cache.glob('*.npz'):
        if file.name.startswith('.'):
            continue
        try:
            stat = file.stat()
            files.append((stat.st_mtime, stat.st_size, file))
        except OSError:
            continue
    size = 0
    for _, length, file in sorted(files, reverse=True):
        size += length
        if size > 128 * 1024 ** 2:
            try:
                file.unlink(missing_ok=True)
            except OSError:
                pass


class PlaybackFrames:
    """Stereo PCM reader with an in-place rewind at the end of a loop."""
    def __init__(self, path, pcm, rate):
        self.pcm = pcm
        self.position = 0
        self.decoder = None
        if pcm is None:
            import miniaudio as ma
            self.ma = ma
            self.buffer = ma.ffi.new('int16_t[]', 16384 * 2)
            self.capacity = 16384
            self.read_count = ma.ffi.new('ma_uint64 *')
            decoder = ma.ffi.new('ma_decoder *')
            config = ma.lib.ma_decoder_config_init(ma.SampleFormat.SIGNED16.value, 2, rate)
            if os.name == 'nt':
                result = ma.lib.ma_decoder_init_file_w(ma.ffi.new('wchar_t[]', str(path)), ma.ffi.addressof(config), decoder)
            else:
                result = ma.lib.ma_decoder_init_file(os.fsencode(path), ma.ffi.addressof(config), decoder)
            if result != ma.lib.MA_SUCCESS:
                raise ma.DecodeError('failed to init decoder', result)
            self.decoder = decoder

    def seek(self, frame):
        if self.decoder is not None:
            result = self.ma.lib.ma_decoder_seek_to_pcm_frame(self.decoder, frame)
            if result != self.ma.lib.MA_SUCCESS:
                raise self.ma.DecodeError('failed to seek to frame', result)
        self.position = frame

    def read(self, frames):
        if self.pcm is not None:
            start = self.position * 4
            data = self.pcm.data[start:start + frames * 4]
        else:
            ma = self.ma
            if frames > self.capacity:
                self.buffer = ma.ffi.new('int16_t[]', frames * 2)
                self.capacity = frames
            self.read_count[0] = 0
            result = ma.lib.ma_decoder_read_pcm_frames(self.decoder, self.buffer, frames, self.read_count)
            if result not in (ma.lib.MA_SUCCESS, ma.lib.MA_AT_END):
                raise ma.DecodeError('failed to read PCM frames', result)
            data = bytes(ma.ffi.buffer(self.buffer, self.read_count[0] * 4))
        self.position += len(data) // 4
        return data

    def fill(self, frames, loop):
        data = self.read(frames)
        if not loop or len(data) == frames * 4:
            return data
        out = bytearray(data)
        while len(out) < frames * 4:
            self.seek(0)
            head = self.read(frames - len(out) // 4)
            if not head:
                break
            out.extend(head)
        return out

    def close(self):
        if self.decoder is not None:
            self.ma.lib.ma_decoder_uninit(self.decoder)
            self.decoder = None


class AudioPlayer(QObject):
    changed = Signal(str, float, float)
    failed = Signal(str)
    ended = Signal()

    def __init__(self, parent=None, device_factory=None):
        super().__init__(parent)
        self.commands = queue.Queue()
        self.notifications = queue.Queue()
        self.state = "stopped"
        self.position = 0.0
        self.duration = 0.0
        self.path = None
        self.volume = .7
        self._requested_rate = NORMAL_SPEED, True
        self._thread = None
        self._device_factory = device_factory
        self._selection_token = 0
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self.poll)
        self.timer.start()

    def command(self, name, value=None):
        if self._thread is None:
            self._thread = threading.Thread(target=self.run, daemon=True, name="audio-playback")
            self._thread.start()
        self.commands.put((name, value))

    def load(self, path, lease=None, pcm=None, *, duration=0, position=0, loop=False):
        self._selection_token += 1
        self.command("load", (str(path), self._selection_token, lease, pcm, duration, position, loop))

    def set_playback_speed(self, speed, change_pitch):
        setting = clamp_playback_speed(speed), bool(change_pitch)
        if setting != self._requested_rate:
            self._requested_rate = setting
            if self._thread is not None:
                self.command('rate')

    def set_loop(self, enabled):
        if self._thread is not None:
            self.command('loop', bool(enabled))

    def toggle(self):
        self.command("toggle")

    def seek(self, seconds):
        self.command("seek", float(seconds))

    def stop(self):
        self.command("stop")

    def unload(self):
        self._selection_token += 1
        self.command("unload", self._selection_token)

    def set_volume(self, value):
        self.volume = value
        if self._thread:
            self.command("volume", value)

    def poll(self):
        while True:
            try:
                kind, value = self.notifications.get_nowait()
            except queue.Empty:
                break
            if kind == "error":
                token, path, message = value
                if token == self._selection_token and path == self.path:
                    self.failed.emit(message)
            elif kind == "ended" and value == (self._selection_token, self.path) and self.state == "stopped":
                self.ended.emit()
        self.changed.emit(self.state, self.position, self.duration)

    def run(self):
        import miniaudio
        import numpy as np
        device = stream = generator = None
        epoch = 0
        rate = 44100
        selection_token = 0
        playback_lease = None
        pcm = None
        looping = False
        speed, change_pitch = self._requested_rate

        def release_stream():
            nonlocal stream, generator, epoch
            epoch += 1
            if device and generator is not None:
                device.stop()
            if generator:
                generator.close()
                generator = None
            if stream:
                stream.close()
                stream = None

        def start_at(position):
            nonlocal device, stream, generator
            if device is None:
                device = self._device_factory() if self._device_factory else miniaudio.PlaybackDevice(
                    nchannels=2, sample_rate=rate, buffersize_msec=50, app_name="Audio Archive")
            self.position = min(max(0, position), self.duration)
            stream = PlaybackFrames(self.path, pcm, rate)
            if self.position:
                stream.seek(int(self.position * rate))
            renderer = stream
            if speed != NORMAL_SPEED:
                from .playback_rate import RateFrames
                renderer = RateFrames(stream, rate, speed, change_pitch)
            token = epoch
            def callback():
                needed = yield b""
                while token == epoch:
                    try:
                        frames = renderer.fill(needed, looping)
                    except Exception as exc:
                        self.commands.put(("decode_error", (token, str(exc))))
                        return
                    if not frames:
                        self.commands.put(("ended", token))
                        return
                    # Apply gain to our PCM stream; this works across miniaudio versions
                    # and never changes the system-wide output volume.
                    data = frames if self.volume == 1 else (np.frombuffer(frames, dtype=np.int16).astype(np.float32) * self.volume).astype(np.int16).tobytes()
                    position = renderer.position / rate
                    needed = yield data
                    if token == epoch:
                        self.position = min(self.duration, position)
            generator = callback()
            next(generator)
            self.state = "playing"
            device.start(generator)

        while True:
            action, value = self.commands.get()
            try:
                if action == "close":
                    release_stream()
                    if playback_lease:
                        playback_lease.release()
                    if device:
                        device.close()
                    return
                if action == "load":
                    if value[1] != self._selection_token:
                        if value[2]:
                            value[2].release()
                        continue
                    release_stream()
                    if playback_lease:
                        playback_lease.release()
                    self.state = "loading"
                    self.path, selection_token, playback_lease, pcm, duration, position, looping = value
                    self.position = 0
                    self.duration = 0
                    self.duration = pcm.duration if pcm else duration or audio_info(self.path).duration
                    start_at(position if position < self.duration else 0)
                elif action in ("toggle", "pause", "resume") and self.path:
                    if self.state == "playing" and action != "resume":
                        release_stream()
                        self.state = "paused"
                    elif self.state != "playing" and action != "pause":
                        if self.state == "error" or self.duration <= 0:
                            self.duration = audio_info(self.path).duration
                        start_at(0 if self.position >= self.duration else self.position)
                elif action == "seek" and self.path:
                    if self.state == "error" or self.duration <= 0:
                        self.duration = audio_info(self.path).duration
                    was_playing = self.state == "playing"
                    release_stream()
                    self.position = min(max(0, value), self.duration)
                    if was_playing and self.position < self.duration:
                        start_at(self.position)
                    else:
                        self.state = "paused"
                elif action in ("stop", "unload"):
                    release_stream()
                    self.position = 0
                    self.state = "stopped"
                    if action == "unload":
                        if playback_lease:
                            playback_lease.release()
                            playback_lease = None
                        selection_token = value
                        self.path = None
                        pcm = None
                        self.duration = 0
                elif action == "volume":
                    self.volume = value
                elif action == 'loop':
                    looping = value
                elif action == 'rate':
                    new_speed, new_pitch = self._requested_rate
                    changed = new_speed != speed or (speed != NORMAL_SPEED and new_pitch != change_pitch)
                    speed, change_pitch = new_speed, new_pitch
                    if changed and self.state == 'playing' and self.position < self.duration:
                        release_stream()
                        start_at(self.position)
                elif action == "ended" and value == epoch:
                    release_stream()
                    self.position = self.duration
                    self.state = "stopped"
                    self.notifications.put(("ended", (selection_token, self.path)))
                elif action == "decode_error" and value[0] == epoch:
                    raise RuntimeError(value[1])
            except Exception as exc:
                try:
                    release_stream()
                except Exception:
                    pass
                self.state = "error"
                self.notifications.put(("error", (selection_token, self.path,
                    tr('无法内置播放：{0}。可使用系统播放器打开；备份和文件复制仍可用。', exc))))

    def close(self):
        self.timer.stop()
        if self._thread:
            self.commands.put(("close", None))
            self._thread.join(timeout=3)

