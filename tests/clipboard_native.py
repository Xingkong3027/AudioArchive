"""Windows integration test: export a real CF_HDROP clipboard, flush it, and exit."""
from pathlib import Path
import ctypes
import json
import sys
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from backupstudio.platforms import copy_files, flush_clipboard

root = Path(sys.argv[1])
root.mkdir(parents=True, exist_ok=True)
files = [root / "中文 文件.wav", root / "second sample.flac"]
files[0].write_bytes(b"clipboard test one")
files[1].write_bytes(b"clipboard test two")
app = QApplication([])
copy_files(files)
def check():
    flush_clipboard()
    user32 = ctypes.windll.user32
    user32.GetClipboardData.restype = ctypes.c_void_p
    shell = ctypes.windll.shell32
    shell.DragQueryFileW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_uint]
    assert user32.OpenClipboard(None)
    try:
        handle = user32.GetClipboardData(15)
        assert handle, "Clipboard contains no CF_HDROP file list"
        count = shell.DragQueryFileW(handle, 0xFFFFFFFF, None, 0)
        paths = []
        for i in range(count):
            length = shell.DragQueryFileW(handle, i, None, 0)
            text = ctypes.create_unicode_buffer(length + 1)
            shell.DragQueryFileW(handle, i, text, length + 1)
            paths.append(text.value)
        assert [Path(p) for p in paths] == files
        (root / "clipboard-report.json").write_text(json.dumps({"format": "CF_HDROP", "files": paths, "ok": True}, ensure_ascii=False), encoding="utf-8")
    finally:
        user32.CloseClipboard()
    app.quit()
QTimer.singleShot(100, check)
app.exec()
