from pathlib import Path
import json
import os
import sys
import tempfile
import time
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch


def check_qt_reference_count():
    from PySide6 import __version__ as pyside_version
    from PySide6.QtCore import QPoint, qVersion
    from shiboken6 import __version__ as shiboken_version

    # Older Windows wheels advanced the reference count once per Qt setter
    # call. The extended run exceeds the roughly 1.07 billion calls needed
    # to wrap the low 32 bits of an initially healthy CPython 3.14 counter.
    calls = 1_100_000_000 if os.environ.get("AUDIO_ARCHIVE_STRESS_QT") == "1" else 100_000
    point = QPoint()
    set_x = point.setX
    set_x(0)
    before = sys.getrefcount(None)
    for _ in range(calls):
        set_x(1)
    after = sys.getrefcount(None)
    assert before == after, f"Qt changed the None reference count from {before} to {after}"
    return dict(calls=calls, drift=after - before, python=sys.version.split()[0],
                qt=qVersion(), pyside=pyside_version, shiboken=shiboken_version)


def check_artwork_encoding(window):
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QImage, QPixmap
    from .widgets import decode_cover

    image = QImage(256, 256, QImage.Format.Format_RGB32)
    image.fill(0xff77bbaa)
    output = QBuffer()
    output.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(output, "PNG")
    payload = bytes(output.data())
    stop = Event()
    ready = Event()

    def load_covers():
        assert not decode_cover(payload).isNull()
        ready.set()
        while not stop.is_set():
            assert not decode_cover(payload).isNull()

    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(load_covers)
        try:
            assert ready.wait(5)
            pixmap = QPixmap.fromImage(image)
            for _ in range(60):
                window.media_controls.set_artwork(pixmap)
                assert window.media_controls.artwork.startswith(b"\x89PNG")
        finally:
            stop.set()
        worker.result(timeout=5)


def guard_test_image_writers(stack):
    # The self-test also captures screenshots while thumbnail workers run.
    from PySide6.QtGui import QImage, QPixmap
    from .image_io import image_codec_lock

    for image_type in (QImage, QPixmap):
        def save(image, *args, native_save=image_type.save, **kwargs):
            with image_codec_lock:
                return native_save(image, *args, **kwargs)
        stack.enter_context(patch.object(image_type, "save", save))


def run_smoke(app, report):
    report = Path(report)
    report.parent.mkdir(parents=True, exist_ok=True)
    from PySide6.QtCore import Qt, QPoint
    from PySide6.QtTest import QTest
    import miniaudio
    import numpy as np
    from .app import MainWindow
    from .demo import create_demo
    from .audio import AudioPlayer, waveform
    from .platforms import copy_files
    from .storage import SessionStore
    started = time.perf_counter()
    result = {"ok": False}
    window = None
    audio = None
    writers = ExitStack()
    def wait(predicate, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            if predicate():
                return
            time.sleep(.01)
        assert predicate(), "Timed out waiting for operation"
    try:
        qt_runtime = check_qt_reference_count()
        with tempfile.TemporaryDirectory(prefix="archive-test-") as directory:
            root = Path(directory)
            settings = create_demo(root / "data", artwork=True)
            window = MainWindow(root / "profile", settings, autostart=False)
            check_artwork_encoding(window)
            guard_test_image_writers(writers)
            window.engine.stable_seconds = 0
            window.show()
            for _ in range(5):
                app.processEvents()
            window.start_scan()
            wait(lambda: window.io_task is None)
            window.start_scan()
            wait(lambda: window.io_task is None)
            wait(lambda: len(window.model.rows) == 3 and window.io_task is None)
            assert len(window.model.rows) == 3, window.last_error
            from .list_checks import check_lists
            list_checks = check_lists(window, app, wait, root)
            path = window.model.rows[0]["path"]
            peaks, duration, cover = waveform(Path(path), root / "wave-cache")
            assert 0 < len(peaks) <= 4096 and duration > 1
            cached, cached_duration, _ = waveform(Path(path), root / "wave-cache")
            np.testing.assert_array_equal(peaks, cached)
            assert cached_duration == duration
            window.current_path = path
            wait(lambda: window.cover_task is None and all(window.model.cover_key(row) in window.model.covers for row in window.model.rows))
            first_icon = window.model.covers[window.model.cover_key(window.model.rows[0])]
            assert first_icon is not None and not first_icon.isNull(), "Embedded list cover missing"
            window.cover.setPixmap(first_icon.pixmap(42, 42))
            window.now_playing.setText(Path(path).name)
            window.external_button.setEnabled(True)
            window.wave.set_data(peaks, duration)
            window.table.selectRow(0)
            window.update_actions()
            window.search.setText("does-not-match")
            assert window.proxy.rowCount() == 0
            window.search.clear()
            assert window.proxy.rowCount() == 3
            # Selection and double-click must not spawn an external player or toggle twice.
            clicked = []
            original_play = window.play_path
            window.play_path = clicked.append
            window.last_clicked = (None, 0)
            first_point = window.table.visualRect(window.proxy.index(0, 0)).center()
            second_point = window.table.visualRect(window.proxy.index(1, 0)).center()
            QTest.mouseClick(window.table.viewport(), Qt.MouseButton.LeftButton, pos=first_point)
            QTest.mouseDClick(window.table.viewport(), Qt.MouseButton.LeftButton, pos=first_point)
            assert len(clicked) == 1, clicked
            QTest.mouseClick(window.table.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, pos=second_point)
            assert len(clicked) == 1, "Ctrl multi-select unexpectedly played audio"
            window.play_path = original_play
            copied = [row["path"] for row in window.model.rows[:2]]
            copy_files(copied)
            assert [Path(url.toLocalFile()).resolve() for url in app.clipboard().mimeData().urls()] == [Path(p).resolve() for p in copied]
            # Use miniaudio's null device for deterministic playback without making noise.
            audio = AudioPlayer(device_factory=lambda: miniaudio.PlaybackDevice(nchannels=2, sample_rate=44100, buffersize_msec=50, backends=[miniaudio.Backend.NULL]))
            audio.load(path)
            wait(lambda: audio.state == "playing" and audio.position > .05)
            audio.toggle()
            wait(lambda: audio.state == "paused")
            audio.seek(duration * .7)
            wait(lambda: abs(audio.position - duration * .7) < .1)
            assert audio.state == "paused"
            audio.toggle()
            wait(lambda: audio.state == "playing")
            audio.seek(.3)
            wait(lambda: .25 <= audio.position < 1)
            audio.stop()
            wait(lambda: audio.state == "stopped")
            assert audio.position == 0
            audio.close()
            audio = None
            # Waveform seeks only on release, and rejects an immediate stale position update.
            seeks = []
            window.wave.seekRequested.disconnect()
            window.wave.seekRequested.connect(seeks.append)
            point = QPoint(int(window.wave.width() * .72), window.wave.height() // 2)
            QTest.mousePress(window.wave, Qt.MouseButton.LeftButton, pos=point)
            assert not seeks
            QTest.mouseRelease(window.wave, Qt.MouseButton.LeftButton, pos=point)
            assert len(seeks) == 1 and seeks[0] > duration * .6
            window.wave.set_position(0)
            assert window.wave.position > duration * .6
            # The 50 ms player poll should redraw only when progress moves.
            with patch.object(window.wave, "update") as redraw:
                window.wave.set_position(window.wave.position)
                redraw.assert_not_called()
                window.wave.set_position(duration * .8)
                redraw.assert_called_once_with()
            report = Path(report)
            report.parent.mkdir(parents=True, exist_ok=True)
            for width, height, label in ((1100, 760, "default"), (820, 600, "compact")):
                window.resize(width, height)
                for _ in range(10):
                    app.processEvents()
                assert window.size().width() == width and window.size().height() == height
                assert window.tabs.count() == (4 if width < 1000 else 0)
                assert window.centralWidget().rect().contains(window.player_panel.geometry())
                assert window.wave.height() >= 70
                assert window.play_mode.parentWidget() is window.player_transport
                assert not window.player_options_below
                player_controls = (window.stop_button, window.play_mode, window.speed_box, window.speed_pitch, window.volume)
                positions = [control.mapTo(window.player_panel, control.rect().center()).x()
                             for control in player_controls]
                assert all(left < right for left, right in zip(positions, positions[1:]))
                assert window.wave.y() + window.wave.height() <= window.play_button.mapTo(window.player_panel, window.play_button.rect().topLeft()).y()
                window.grab().save(str(report.parent / f"AudioArchive-{label}.png"))
                assert window.table.viewport().height() >= 75, (label, window.table.viewport().height())
                if width < 1000:
                    window.log_action.setChecked(True)
                    window.toggle_logs(True)
                    app.processEvents()
                    assert window.size().height() == height
                    assert window.tabs.currentWidget() is window.logs
                    window.log_action.setChecked(False)
                    window.toggle_logs(False)
            window.resize(1100, 760)
            app.processEvents()
            assert window.splitter.count() == 3
            # Exercise the actual pause button and worker path, including a larger
            # replacement cache: fewer old files does not require a smaller total.
            import shutil
            old_store = window.engine.store
            old_index = old_store.path.read_bytes()
            window.monitor_button.setChecked(False)
            (Path(settings.source) / old_store.records[0].original_name).unlink()
            for name in ("after-pause-one", "after-pause-two"):
                shutil.copyfile(old_store.folder / old_store.records[0].filename, Path(settings.source) / name)
            window.start_scan()
            wait(lambda: window.io_task is None)
            observed_at = time.monotonic()
            wait(lambda: time.monotonic() - observed_at >= 1.1)
            window.start_scan()
            wait(lambda: window.io_task is None)
            assert not window.engine.session_change_pending and window.engine.store is old_store
            window.monitor_button.setChecked(True)
            window.start_scan()
            wait(lambda: window.io_task is None)
            assert window.engine.store is old_store and old_store.path.read_bytes() == old_index
            observed_at = time.monotonic()
            wait(lambda: time.monotonic() - observed_at >= 1.1)
            window.start_scan()
            wait(lambda: window.io_task is None)
            assert window.engine.store.folder != old_store.folder
            assert len(window.engine.store.records) == 4
            assert old_store.path.read_bytes() == old_index, "Pause/resume modified the old session"
            from .experience_checks import check_experience
            list_checks += check_experience(window, app, wait, root, report)
            from .cache_history_checks import check_cache_history
            list_checks += check_cache_history(window, app, wait, root, report)
            from .version24_checks import check_version24
            list_checks += check_version24(window, app, wait, root, report)
            from .version25_checks import check_version25
            list_checks += check_version25(window, app, wait, root, report)
            from .metadata_preview_checks import check_metadata_preview
            list_checks += check_metadata_preview(app, wait, root)
            from .comment_checks import check_comments
            list_checks += check_comments(app, wait, root, report)
            from .version26_checks import check_version26
            list_checks += check_version26(app, wait, root, report)
            from .version27_checks import check_version27
            list_checks += check_version27(app, wait, root, report)
            from .version28_checks import check_version28
            list_checks += check_version28(app, wait, root, report)
            from .version29_checks import check_version29
            list_checks += check_version29(app, wait, root, report)
            from .version210_checks import check_version210
            list_checks += check_version210(app, wait, root, report)
            from .version211_checks import check_version211
            list_checks += check_version211(app, wait, root, report)
            from .version212_checks import check_version212
            list_checks += check_version212(app, wait, root, report)
            from .version213_checks import check_version213
            list_checks += check_version213(app, wait, root, report)
            from .playback_checks import check_playback_paths
            list_checks += check_playback_paths(app, wait, root)
            from .shared_checks import check_shared
            list_checks += check_shared(app, wait, root, report)
            from .shared_presentation_checks import check_shared_presentation
            list_checks += check_shared_presentation(app, wait, root, report)
            from .transfer_checks import check_transfers
            list_checks += check_transfers(app, wait, root, report)
            from .history_maintenance_checks import check_history_maintenance
            list_checks += check_history_maintenance(app, wait, root, report)
            from .playback_speed_checks import check_playback_speed
            list_checks += check_playback_speed(app, wait, root)
            result = {"ok": True, "checks": ["background backup", "byte-preserving JSON index", "file URL clipboard", "embedded cover thumbnails", "waveform cache", "miniaudio null-device playback", "pause/resume", "seek while paused and playing", "waveform release behavior", "search", "820x600 layout", "adaptive panels", "pause/resume session boundary"] + list_checks, "elapsed_seconds": round(time.perf_counter() - started, 3)}
            result["qt_runtime"] = qt_runtime
            result["checks"] += ["Qt setters keep the None reference count stable",
                                 "stationary preview does not redraw the waveform",
                                 "thumbnail decoding and system media artwork encoding can overlap safely"]
            if os.environ.get("AUDIO_ARCHIVE_CHECK_NETWORK") == "1":
                from .experience_checks import check_live_api
                result["live_api"] = check_live_api(wait)
                result["checks"].append("live HTTPS: Place lookup, localized metadata and 512x512 icon")
            window.close()
            wait(lambda: not window.isVisible())
            window = None
    except Exception as exc:
        import traceback
        result = {"ok": False, "error": str(exc), "traceback": traceback.format_exc()}
    finally:
        writers.close()
        if audio:
            audio.close()
        if window:
            window.close()
            end = time.monotonic() + 10
            while (window.io_task or window.wave_task or window.cover_task or window.list_wave_task or window.play_prepare_task) and time.monotonic() < end:
                app.processEvents()
                time.sleep(.01)
        # The offscreen Qt platform does not own a native clipboard. Release its
        # MIME object before interpreter teardown; production flushes the Windows clipboard.
        app.clipboard().clear()
    Path(report).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if not result["ok"]:
        print(result["traceback"])
    return 0 if result["ok"] else 1
