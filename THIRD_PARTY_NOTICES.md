# Third-party notices

[简体中文说明](#中文说明) · [English project guide](README.en.md)

The repository's [MIT License](LICENSE) applies to original Audio Archive material. Dependencies retain their upstream copyright and license terms. Roblox names, logos, experience images, and audio in user caches are outside the grant.

## Windows release

The `v2.17.2` EXE was built with Python 3.14.5 x64 and PyInstaller 6.22.3. It embeds Mutagen and Qt for Python. Treat the GPL-covered combination as a GPLv3 distribution. The MIT permission for the original project code remains available separately. Qt components retain their upstream terms and notices.

| Component in or used to build the Windows bundle | Upstream terms and source |
| --- | --- |
| Mutagen 1.48.1 | GPL-2.0-or-later. [Versioned source distribution](https://pypi.org/project/mutagen/1.48.1/#files) · [Upstream documentation](https://mutagen.readthedocs.io/en/latest/) |
| Qt for Python and Shiboken 6.12.1 | [Community edition terms](https://doc.qt.io/qtforpython-6/commercial/index.html), including LGPLv3 and GPL options. [6.12.1 binding and Shiboken source](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/) |
| Qt 6.12.1 | [Qt licensing and third-party terms](https://doc.qt.io/qt-6/licensing.html). [Matching module sources](https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/) including `qtbase`, `qtsvg`, and `qtimageformats` |
| NumPy 2.5.3 | BSD-3-Clause and additional bundled notices, including OpenBLAS. [Versioned source distribution](https://pypi.org/project/numpy/2.5.3/#files) |
| pyminiaudio 1.71 | MIT wrapper with upstream notices for embedded decoders. [Versioned source distribution](https://pypi.org/project/miniaudio/1.71/#files) |
| SoundFile 0.13.1 and libsndfile 1.2.2 | SoundFile BSD-3-Clause and the Windows wheel’s native libsndfile LGPL-2.1 text. [Versioned SoundFile source and wheels](https://pypi.org/project/soundfile/0.13.1/#files) · [libsndfile 1.2.2 source](https://github.com/libsndfile/libsndfile/releases/tag/1.2.2) |
| filetype 1.2.0 | MIT. [Versioned source distribution](https://pypi.org/project/filetype/1.2.0/#files) |
| CFFI 2.1.1, pycparser 3.0 | MIT-0 and BSD-3-Clause, respectively. [CFFI source](https://pypi.org/project/cffi/2.1.1/#files) · [pycparser source](https://pypi.org/project/pycparser/3.0/#files) |
| PyWinRT runtime 4.2.1, Media interop 4.0.0, Windows SDK projections | MIT. [Runtime and projection sources](https://github.com/pywinrt/pywinrt) and exact packages in [requirements-lock.txt](requirements-lock.txt) |
| typing_extensions 4.16.0 | PSF-2.0. [Versioned source distribution](https://pypi.org/project/typing-extensions/4.16.0/#files) |
| CPython 3.14.5 | PSF license and bundled components' terms. [Source and release files](https://www.python.org/downloads/release/python-3145/) |
| OpenSSL 3.0.20 | Apache-2.0. [Versioned source](https://github.com/openssl/openssl/releases/tag/openssl-3.0.20) |
| PyInstaller 6.22.3 | GPL-2.0-or-later with a bootloader exception and Apache-2.0 for identified files. Its exception does not override dependency licenses. [License](https://www.pyinstaller.org/en/stable/license.html) · [Versioned source](https://pypi.org/project/pyinstaller/6.22.3/#files) |

See [licenses/](licenses/) for included license texts. The installed packages and upstream source archives provide additional component-specific notices.

### Obtain the application source and rebuild

The `v2.17.2` tag points to the [application source used for the EXE](https://github.com/Xingkong3027/AudioArchive/tree/v2.17.2), including `requirements-lock.txt`, `AudioArchive.spec`, test data, and build scripts. GitHub also provides a source ZIP and tarball on the [release page](https://github.com/Xingkong3027/AudioArchive/releases/tag/v2.17.2). Use the versioned upstream source locations above for bundled dependencies.

The MIT grant in this repository also covers the original Audio Archive source at that tag. The release's companion notices ZIP provides the license texts and this guide alongside the versioned EXE.

To run with modified libraries, install your compatible Qt/PySide6/Shiboken or Mutagen build in the application's virtual environment and run `main.py`. To produce a new EXE, run PyInstaller in that same environment with the project's spec file. See [rebuild commands](README.en.md#run-and-build-from-source). The original bundle extracts its own copies of the DLLs, so installing another copy of Qt on Windows does not replace the embedded libraries.

Before redistributing a binary, review the exact wheel and DLL inventory and include all applicable notices, corresponding source and rebuild materials. This document describes the main dependencies. Version-specific notices for additional native components, including the Qt software-rendering DLL and Windows runtimes shipped by the wheels, still need a full redistribution audit.

## 中文说明

项目原创源码和文档采用 [MIT](LICENSE)，允许商用与转售，分发时需保留版权及许可声明。Mutagen、Qt、NumPy、miniaudio 等依赖沿用自己的许可。Roblox 素材及用户备份音频不在本项目的授权范围内。

公开的 Windows EXE 打包了 [Mutagen](https://mutagen.readthedocs.io/en/latest/)（GPL-2.0-or-later）和 [Qt for Python](https://doc.qt.io/qtforpython-6/commercial/index.html) 社区版。应按 GPLv3 处理其中受 GPL 约束的组合分发，并保留各组件适用的许可及声明。这不影响单独使用项目原创源码时的 MIT 授权。上表列出依赖版本、源码入口和重建方式。转发 EXE 前还需核对实际打包的原生组件及完整分发材料。
