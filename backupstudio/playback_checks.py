"""Regression checks with a generated Vorbis tone, never user audio."""
from pathlib import Path
import shutil
import time
from .audio import AudioPlayer, PlaybackFrames, audio_info, waveform


def check_playback_paths(app, wait, root):
    import miniaudio
    folder = root / "中文体验 [⛏️] 🧪"
    folder.mkdir(parents=True, exist_ok=True)
    fixture = Path(__file__).resolve().parent.parent / "assets" / "test-tone.ogg"
    path = folder / "声音.ogg"
    shutil.copyfile(fixture, path)
    info = audio_info(path)
    assert info.sample_rate == 22050 and abs(info.duration - 1.2) < .02, info
    extensionless = folder / "RBX缓存"
    shutil.copyfile(fixture, extensionless)
    assert audio_info(extensionless) == info
    peaks, duration, _ = waveform(path, root / "unicode-wave-cache")
    assert len(peaks) > 0 and abs(duration - info.duration) < .05
    failures = []
    player = AudioPlayer(device_factory=lambda: miniaudio.PlaybackDevice(
        nchannels=2, sample_rate=44100, buffersize_msec=50, backends=[miniaudio.Backend.NULL]))
    player.failed.connect(failures.append)
    try:
        player.load(path)
        wait(lambda: player.state == "error" or (player.state == "playing" and player.position > .05))
        assert player.state == "playing" and player.duration > 1 and not failures, failures
        player.toggle()
        wait(lambda: player.state == "paused")
        player.seek(.6)
        wait(lambda: abs(player.position - .6) < .05)
        assert player.state == "paused"
        player.toggle()
        wait(lambda: player.state == "playing" and player.position > .7)
        player.unload()
        wait(lambda: player.path is None)
        broken = folder / "修复前.ogg"
        broken.write_bytes(b"broken audio")
        player.load(broken)
        wait(lambda: player.state == "error" and len(failures) == 1)
        player.toggle()
        wait(lambda: len(failures) == 2)
        assert player.state == "error" and player.duration == 0
        shutil.copyfile(fixture, broken)
        player.toggle()
        wait(lambda: player.state == "playing" and player.position > .05)
        assert abs(player.duration - info.duration) < .02
        player.unload()
        wait(lambda: player.path is None)
        # Leave the old failure queued without delivering Qt signals, then select a new file.
        failures.clear()
        missing = folder / "missing.ogg"
        player.load(missing)
        deadline = time.monotonic() + 2
        while player.state != "error" and time.monotonic() < deadline:
            time.sleep(.005)
        assert player.state == "error"
        player.load(extensionless)
        wait(lambda: player.path == str(extensionless) and player.state == "playing" and player.position > .05)
        assert not failures, "A previous selection's delayed error leaked into the new selection"
        finished = []
        player.ended.connect(lambda: finished.append(True))
        player.load(extensionless, position=1.05, loop=True)
        wait(lambda: player.path == str(extensionless) and player.state == "playing" and player.position > 1.0)
        wait(lambda: player.state == "playing" and .02 < player.position < .5)
        assert not finished
        # Decoder exceptions from the device callback must reach the worker instead of escaping CFFI.
        player.unload()
        wait(lambda: player.path is None)
        from unittest.mock import patch
        with patch.object(PlaybackFrames, 'read', side_effect=ValueError('simulated mid-stream decode failure')):
            player.load(path)
            wait(lambda: player.state == "error" and bool(failures))
        assert "simulated mid-stream" in failures[-1]
    finally:
        player.close()
        assert not player._thread or not player._thread.is_alive()
        player.deleteLater()
    return ["Unicode and emoji Vorbis metadata", "first-click OGG playback and duration", "Unicode waveform and extensionless audio",
            "pause/resume and seek after Unicode load", "failed-load retry revalidates duration", "stale playback error discarded",
            "single-track repeat keeps the device playing past EOF", "callback decode failure handled"]
