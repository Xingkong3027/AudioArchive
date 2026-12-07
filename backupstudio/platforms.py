from .i18n import tr
from pathlib import Path
import ctypes
import os
import subprocess
from PySide6.QtCore import QMimeData, QUrl, QByteArray, QDir
from PySide6.QtWidgets import QApplication


def copy_files(paths):
    files = [Path(p).resolve() for p in paths]
    if not files or not all(p.is_file() for p in files):
        raise ValueError(tr('部分文件已不存在，请刷新列表后再复制。'))
    mime = QMimeData()
    # Both formats must belong to the same clipboard object.
    mime.setText(' '.join(f'"{QDir.toNativeSeparators(str(path))}"' for path in files))
    mime.setUrls([QUrl.fromLocalFile(str(p)) for p in files])
    if os.name == "nt" and QApplication.platformName() == "windows":
        mime.setData('application/x-qt-windows-mime;value="Preferred DropEffect"', QByteArray((1).to_bytes(4, "little")))
    QApplication.clipboard().setMimeData(mime)


def flush_clipboard():
    if os.name == "nt" and QApplication.platformName() == "windows":
        # Materialize OLE data while the owning Qt application still exists.
        clipboard = QApplication.clipboard()
        if clipboard.ownsClipboard():
            ctypes.windll.ole32.OleFlushClipboard()


def open_external(path):
    if not Path(path).is_file():
        raise FileNotFoundError(tr('文件已不存在'))
    if os.name == "nt":
        os.startfile(str(Path(path).resolve()))
    else:
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).resolve())))


def reveal_file(path):
    if not Path(path).exists():
        raise FileNotFoundError(tr('文件已不存在'))
    if os.name == "nt":
        subprocess.Popen(["explorer.exe", "/select,", str(Path(path).resolve())])
    else:
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).resolve().parent)))
