"""PyCharm entry point and single-file executable entry point."""
from __future__ import annotations
from backupstudio.i18n import tr
import argparse
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", type=Path, help="Override settings/cache directory")
    parser.add_argument("--demo", action="store_true", help="Use isolated generated example data")
    parser.add_argument("--self-test", type=Path, metavar="REPORT", help="Run packaged smoke checks and write a JSON report")
    args = parser.parse_args()
    from PySide6.QtCore import QStandardPaths, QTimer, QLockFile
    from PySide6.QtGui import QFont, QFontDatabase, QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox
    from backupstudio.widgets import STYLE
    from backupstudio.app import MainWindow
    app = QApplication(sys.argv)
    app.setOrganizationName("StarSky")
    app.setApplicationName("AudioArchive")
    app.setStyle("Fusion")
    if Path("C:/Windows/Fonts/msyh.ttc").exists():
        QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
    app.setFont(QFont("Microsoft YaHei", 9))
    app.setStyleSheet(STYLE)
    asset_root = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    icon = asset_root / "assets" / "app.ico"
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    if args.self_test:
        from backupstudio.smoke import run_smoke
        return run_smoke(app, args.self_test)
    profile = args.profile or Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))
    profile.mkdir(parents=True, exist_ok=True)
    from backupstudio.config import Settings
    from backupstudio.i18n import configure_language
    configure_language(Settings.load(profile, QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)).ui_language)
    lock = QLockFile(str(profile / "application.lock"))
    if not lock.tryLock(100):
        QMessageBox.information(None, "Audio Archive", tr('这个配置目录已有程序正在运行，请使用已打开的窗口。'))
        return 0
    handler = RotatingFileHandler(profile / "application.log", maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(message)s")
    settings = None
    if args.demo:
        from backupstudio.demo import create_demo
        settings = create_demo(profile / "demo", artwork=True)
    try:
        window = MainWindow(profile, settings)
    except Exception as exc:
        logging.exception("Startup failed")
        QMessageBox.critical(None, tr('无法启动'), str(exc))
        return 1
    window.show()
    result = app.exec()
    lock.unlock()
    return result


if __name__ == "__main__":
    try:
        result = main()
    except Exception:
        import json
        import traceback
        details = traceback.format_exc()
        if "--self-test" in sys.argv:
            report = Path(sys.argv[sys.argv.index("--self-test") + 1])
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text(json.dumps({"ok": False, "phase": "startup", "traceback": details}, ensure_ascii=False, indent=2), encoding="utf-8")
        elif getattr(sys, "frozen", False):
            folder = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "StarSky" / "AudioArchive"
            folder.mkdir(parents=True, exist_ok=True)
            report = folder / "startup-error.log"
            report.write_text(details, encoding="utf-8")
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, tr('程序启动失败，详细信息已保存到：\n{0}\n\n{1}', report, details.splitlines()[-1]), "Audio Archive", 0x10)
        else:
            raise
        result = 1
    raise SystemExit(result)
