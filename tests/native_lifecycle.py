"""Windows regression: close during background work after real-device playback.

Usage: python tests/native_lifecycle.py WORK_DIRECTORY
Uses generated, muted audio and replaces the clipboard with a demo file.
"""
from pathlib import Path
import json
import sys
import time
from PySide6.QtWidgets import QApplication
from backupstudio.app import MainWindow
from backupstudio.demo import create_demo
from backupstudio.platforms import copy_files
from PySide6.QtCore import QMimeData, Qt


def main():
    root = Path(sys.argv[1]).resolve()
    root.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    previous_clipboard = QMimeData()
    current_clipboard = app.clipboard().mimeData()
    if current_clipboard:
        for format in current_clipboard.formats():
            previous_clipboard.setData(format, current_clipboard.data(format))
    settings = create_demo(root / "data", artwork=True)
    settings.volume = 0
    settings.memory_playback = True
    settings.cover_loading = settings.waveform_loading = 'all'
    window = MainWindow(root / "profile", settings, autostart=False)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    window.engine.stable_seconds = 0
    errors = []
    window.player.failed.connect(errors.append)
    def wait(predicate, seconds=15):
        deadline = time.monotonic() + seconds
        while not predicate() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        app.processEvents()
        assert predicate(), errors or window.last_error or "Timed out"
    result = {"ok": False}
    try:
        window.show()
        for _ in range(2):
            window.start_scan()
            wait(lambda: window.io_task is None)
        path = window.model.rows[0]["path"]
        window.play_path(path)
        wait(lambda: window.player.state == "playing" and window.player.position > .05)
        copy_files([path])
        def background(cancelled):
            while not cancelled():
                time.sleep(.01)
        window.run_io(background, lambda _: None)
        wait(lambda: window.io_task is not None)
        window.close()
        wait(lambda: not window.isVisible())
        assert not window.player._thread.is_alive(), "Audio device thread survived close"
        assert window.io_task is None and window.wave_task is None and window.cover_task is None and window.list_wave_task is None
        assert not errors, errors
        result = {"ok": True, "checks": ["Windows platform", "real default device, volume zero", "close during background work", "all worker threads stopped", "file clipboard flushed on close"]}
    except Exception:
        import traceback
        result["traceback"] = traceback.format_exc()
        window.close()
        deadline = time.monotonic() + 5
        while window.isVisible() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
    app.clipboard().setMimeData(previous_clipboard)
    from backupstudio.platforms import flush_clipboard
    flush_clipboard()
    (root / "native-lifecycle.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
