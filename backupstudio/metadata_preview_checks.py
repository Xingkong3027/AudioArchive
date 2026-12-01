"""Native/frozen regression for metadata-only edits and playback priority."""
from pathlib import Path
import sys
import shutil
import time
import threading
from unittest.mock import patch
from .app import MainWindow
from .config import Settings
from .storage import SessionStore, atomic_json
from .catalog import metadata
from .audio import waveform


def check_metadata_preview(app, wait, root):
    import miniaudio
    from mutagen import File
    source = root / 'preview-source'
    source.mkdir()
    settings = Settings(str(source), str(root / 'preview-backups'), experience_enabled=False,
                        list_waveforms=False, volume=0)
    native = MainWindow(root / 'preview-profile', settings, autostart=False)
    native.player._device_factory = lambda: miniaudio.PlaybackDevice(nchannels=2, sample_rate=44100,
        buffersize_msec=40, backends=[miniaudio.Backend.NULL])
    release = threading.Event()
    try:
        native.show()
        assets = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'assets'
        file = source / 'source.ogg'
        shutil.copyfile(assets / 'test-tone.ogg', file)
        store = native.engine.store = SessionStore.create(native.engine.root)
        with native.audio_cache.acquire(file) as snapshot:
            digest, original_blob = snapshot.digest, snapshot.path
            record, _ = store.copy_source(snapshot.path, dict(metadata(snapshot.path),
                _policy=dict(mode='date_title', fields={'title': 'replace'})))
            waveform(snapshot.path, native.profile / 'wave-cache', include_cover=False,
                     content_hash=digest, audio_hash=digest)
        atomic_json(store.folder / 'experience.json', dict(version=1, session_id=store.session_id, name='Preview Game'))
        native.engine.customizations.add(store)
        changes, logs = native.engine.customizations.run(native.engine)
        assert changes and not logs
        native.display_store(store)
        first_path = str(store.folder / store.records[0].filename)
        # Actual backup work deliberately remains blocked throughout this click.
        entered = threading.Event()
        def background(cancelled):
            entered.set()
            while not release.wait(.01) and not cancelled():
                pass
        native.run_io(background, lambda _: None, foreground=False)
        wait(entered.is_set)
        with patch('backupstudio.audio._waveform', wraps=__import__('backupstudio.audio', fromlist=['_waveform'])._waveform) as wave:
            native.play_path(first_path)
            wait(lambda: native.player.state == 'playing' and not native.play_prepare_task and not native.wave_task)
            assert native.io_task is not None, 'Playback waited for the backup queue'
            assert Path(native.player.path) == original_blob, 'Tagged preview did not use original audio'
            assert wave.call_args.args[3] is False
        release.set()
        wait(lambda: not native.io_task)
        # A late callback from a deferred click must never replace the latest choice.
        second = source / 'second.ogg'
        shutil.copyfile(file, second)
        audio = File(str(second)); audio['title'] = ['Second selection']; audio.save()
        record, _ = store.copy_source(second, metadata(second))
        native.display_store(store)
        second_path = str(store.folder / record.filename)
        native.files_mutating = True
        native.play_path(first_path)
        native.play_path(second_path)
        native.files_mutating = False
        wait(lambda: native.current_path == second_path and native.player.state == 'playing' and not native.play_prepare_task)
        assert native.current_path != first_path
        # Closing must cancel the new independent preparer and release its leases.
        native.release_player()
        wait(lambda: not native.play_prepare_task)
        actual = native.audio_cache.acquire_audio
        waiting = threading.Event()
        def delayed(path, cancelled, *args):
            waiting.set()
            while not cancelled():
                time.sleep(.005)
            return actual(path, cancelled, *args)
        with patch.object(native.audio_cache, 'acquire_audio', side_effect=delayed):
            native.play_path(first_path)
            wait(waiting.is_set)
            native.close()
            wait(lambda: not native.isVisible())
            assert native.play_prepare_task is None
        assert not any(native.audio_cache.pins.values()), 'Preview leases survived close'
    finally:
        release.set()
        native.close()
        wait(lambda: not native.isVisible())
    return ['tagged playback reuses authenticated original snapshot',
            'playback starts while backup IO remains busy', 'player waveform excludes artwork loading',
            'rapid deferred clicks keep the latest selection', 'close cancels preview worker and releases leases']
