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
from .audio import PlaybackFrames, waveform


def check_metadata_preview(app, wait, root):
    import miniaudio
    from mutagen import File
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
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
        wave_release = threading.Event()
        original_wave = __import__('backupstudio.audio', fromlist=['_waveform'])._waveform
        def delayed_wave(path, cache, cancelled, *args, **kwargs):
            while not wave_release.wait(.01) and not cancelled():
                pass
            return original_wave(path, cache, cancelled, *args, **kwargs)
        prepare_release = threading.Event()
        acquire_audio = native.audio_cache.acquire_audio
        def delayed_prepare(path, cancelled, *args):
            while not prepare_release.wait(.01) and not cancelled():
                pass
            return acquire_audio(path, cancelled, *args)
        with (patch('backupstudio.audio._waveform', side_effect=delayed_wave) as wave,
              patch.object(native.audio_cache, 'acquire_audio', side_effect=delayed_prepare)):
            native.play_path(first_path)
            try:
                widget = native.wave
                target = QPoint(round(8 + (widget.width() - 16) * .35), widget.height() // 2)
                QTest.mousePress(widget, Qt.MouseButton.LeftButton, pos=QPoint(8, target.y()))
                QTest.mouseMove(widget, target)
                QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=target)
                assert .39 < native.preview_seek < .45
                native.player_changed('stopped', 0, 0)
                assert widget.position == native.preview_seek
                image = widget.grab()
                pixel = image.toImage().pixelColor(round(target.x() * image.devicePixelRatio()),
                                                   round(8 * image.devicePixelRatio()))
                assert pixel.green() > 200 and pixel.blue() > 180, pixel.name()
                prepare_release.set()
                wait(lambda: native.player.state == 'playing' and wave.called)
                assert native.player.position >= .39, 'The initial drag was not applied to playback'
                assert native.io_task is not None, 'Playback waited for the backup queue'
                assert Path(native.player.path) == original_blob, 'Tagged preview did not use original audio'
                assert wave.call_args.args[3] is False
                assert native.wave.duration > 1 and not len(native.wave.peaks)
                native.seek_preview(.5)
                wait(lambda: .45 <= native.player.position < .9)
            finally:
                prepare_release.set()
                wave_release.set()
            wait(lambda: not native.wave_task)
        release.set()
        wait(lambda: not native.io_task)
        native.release_player()
        wait(lambda: native.player.path is None)
        row = native.backup_row(first_path)
        thumbnail = (.1, .45, .3)
        native.model.waveforms[native.model.cover_key(row)] = thumbnail
        decoder_entered, decoder_release = threading.Event(), threading.Event()
        init_decoder = PlaybackFrames.__init__

        def delayed_decoder(self, *args, **kwargs):
            decoder_entered.set()
            decoder_release.wait(5)
            init_decoder(self, *args, **kwargs)

        with patch.object(PlaybackFrames, '__init__', delayed_decoder):
            native.play_path(first_path)
            try:
                assert native.wave.peaks is thumbnail
                assert not native.wave_ready
                wait(lambda: decoder_entered.is_set() and native.wave_ready)
                assert native.player.state == 'loading' and native.wave.peaks is not thumbnail
            finally:
                decoder_release.set()
            wait(lambda: native.player.state == 'playing')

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
            'playback and seeking work while backup IO and waveform decoding are blocked', 'player waveform excludes artwork loading',
            'the full-height playhead accepts a drag before the cache or waveform is ready',
            'cached row waveform appears immediately and gains detail independently of decoder startup',
            'rapid deferred clicks keep the latest selection', 'close cancels preview worker and releases leases']
