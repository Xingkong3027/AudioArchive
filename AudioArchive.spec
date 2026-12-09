# Single-file build: only one Qt binding and required Qt modules are bundled.
from pathlib import Path
import os
import sys
root = Path(SPECPATH)
import runpy
from PyInstaller.utils.hooks import collect_dynamic_libs
version = runpy.run_path(str(root / 'backupstudio' / '__init__.py'))['__version__']
# Resolve Windows system libraries from Windows itself. Unrelated programs on
# PATH can ship older ICU/UCRT DLLs that break Qt in the frozen application.
if os.name == 'nt':
    windows = Path(os.environ.get('SystemRoot', r'C:\Windows'))
    os.environ['PATH'] = os.pathsep.join(str(p) for p in (
        Path(sys.prefix) / 'Scripts', Path(sys.base_prefix), Path(sys.base_prefix) / 'DLLs',
        windows / 'System32', windows, windows / 'System32' / 'Wbem'))
a = Analysis([str(root / 'main.py')], pathex=[str(root)],
    binaries=collect_dynamic_libs('_soundfile_data'), datas=[(str(root / 'assets' / 'app.ico'), 'assets'), (str(root / 'assets' / 'test-tone.ogg'), 'assets'), (str(root / 'assets' / 'test-tone.mp3'), 'assets'), (str(root / 'assets' / 'test-tone.opus'), 'assets')],
    hiddenimports=['PySide6.support.deprecated', '_cffi_backend', 'numpy', 'miniaudio', 'filetype', 'mutagen.mp3', 'mutagen.wave',
                   'mutagen.flac', 'mutagen.oggvorbis', 'mutagen.oggopus', 'mutagen.mp4'],
    hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=['PyQt5', 'PyQt6', 'PySide2', 'tkinter', 'pygame', 'PIL', 'scipy', 'PySide6.QtMultimedia',
              'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'PySide6.QtQml', 'PySide6.QtQuick'],
    noarchive=False, optimize=0)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name=f'AudioArchive-{version}',
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    console=False, disable_windowed_traceback=False, target_arch=None,
    codesign_identity=None, entitlements_file=None,
    icon=str(root / 'assets' / 'app.ico') if (root / 'assets' / 'app.ico').exists() else None)
