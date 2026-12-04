# Audio Archive · Roblox 音频备份

[English](README.en.md) · [下载 Windows 版](https://github.com/Xingkong3027/AudioArchive/releases/latest) · [版本记录](CHANGELOG.md)

Audio Archive 是一款 Windows 桌面工具，用于备份、整理和试听本机 Roblox 音频缓存。它在备份目录内保存会话索引，也可以读取本机日志，把归档与对应的 Roblox 体验关联起来。本项目为独立开发，与 Roblox 官方无隶属关系。

## 开始使用

1. 在 [Releases](https://github.com/Xingkong3027/AudioArchive/releases/latest) 下载 Windows x64 单文件 EXE，双击运行。使用 EXE 无需另外安装 Python。
2. 打开「设置」检查源目录和备份目录。默认源目录是 `%TEMP%\Roblox\sounds`，默认归档位置是 Windows「文档」下的 `RobloxSoundsBackups`。
3. 开启备份，再进入会加载音频的 Roblox 体验。程序会在本机缓存文件写入稳定后开始复制。
4. 单击备份音频试听，通过「历史会话」查看已有归档。可在设置中选择简体中文、英文或跟随系统，重启后生效。

程序处理的是源目录中实际出现的文件。遇到内置播放器无法解码的音频，仍可备份、复制或用系统播放器打开。

## 主要功能

- **归档和去重**：按日期和时间建立会话，或开启体验检测后按体验建库。体验库通过 SHA-256 识别内容相同的缓存文件。
- **试听和分组**：波形可拖动跳转，支持全列表或组内播放。开启 SMTC 后可使用 Windows 媒体按键。选中音频后按数字键 **1–9** 移到同号组，**0** 对应 10 号组。右键组标题可复制整组文件。
- **整理和导出**：可重命名、另存为、管理体验黑名单，并在有恢复记录时还原音频元数据。备份索引随文件记录首次备份时间、原名和哈希。
- **体验信息**：根据本机记录保存 Place、Universe 和服务器 ID。体验名称、简介和封面可通过 Roblox 接口获取，两项自动更新可分别关闭。

备份音频、设置和日志保存在本机。体验查询可能向 Roblox 服务发送对应的公开 Place 或 Universe ID。设置和日志一般位于 `%LOCALAPPDATA%\StarSky\AudioArchive`。分享日志前请删去个人信息、文件路径和不想公开的会话 ID。

## 从源码运行和构建

使用 Windows x64 和 Python 3.14，可与已发布版本的环境对齐。在项目根目录打开 PowerShell。

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe main.py
```

可以用独立配置目录试玩内置示例文件。

```powershell
.\.venv\Scripts\python.exe main.py --profile "$env:TEMP\AudioArchiveDemo" --demo
```

构建及测试命令如下。打包产物位于 `dist/`，文件名包含版本号。

```powershell
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean AudioArchive.spec
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

报告问题时，建议附上软件与 Windows 版本、归档模式、复现步骤和脱敏的日志片段。

## 许可

项目原创源码和文档采用 [MIT License](LICENSE)。第三方依赖及组合后的 Windows EXE 另有适用条款，详见[第三方许可、对应源码与重建说明](THIRD_PARTY_NOTICES.md)。
