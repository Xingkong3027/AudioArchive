# Audio Archive

[简体中文](README.md) · [Windows downloads](https://github.com/Xingkong3027/AudioArchive/releases/latest) · [Changelog](CHANGELOG.md)

Audio Archive is a Windows desktop app for backing up, organizing, and previewing locally cached Roblox audio. It keeps an index alongside the backups and can associate each session with an experience using local Roblox logs. It is an independent project and is unaffiliated with Roblox.

## Get started

1. Download the versioned Windows x64 EXE from [Releases](https://github.com/Xingkong3027/AudioArchive/releases/latest) and run it. The packaged app does not require a separate Python installation.
2. Open **Settings** and check the source and backup paths. The defaults are `%TEMP%\Roblox\sounds` and `RobloxSoundsBackups` inside your Windows Documents folder.
3. Start backup and open a Roblox experience that loads sounds. The app waits for cache files to stabilize before copying them.
4. Click an item in the backup list to preview it. Use **History…** to reopen an archive and **Settings → Interface language** to select English or Simplified Chinese. Restart after changing the UI language.

The monitor backs up files actually present in the configured source folder. It does not download arbitrary Roblox asset IDs.

## Features

- **Two archive layouts.** Keep separate sessions by date and time, or organize by experience with SHA-256 deduplication. The experience layout requires log detection.
- **Playback and grouping.** Preview MP3, WAV, FLAC, and Ogg Vorbis, seek on the waveform, and use optional Windows media keys through SMTC. Select rows and press **1–9** or **0** to move them to an existing numbered group (0 means group 10). Right-click a group header to copy the entire group's files.
- **Archive editing.** Rename or export selected audio, manage experience blacklists, and optionally write or restore MP3 and Ogg metadata when recovery records are available. Files that cannot be decoded in the built-in player can still be backed up or opened with an external player.
- **Experience details.** Place, Universe, and server IDs come from local detection and ID lookup as needed. Optional Roblox API requests fetch names, descriptions, and cover art. You can independently disable automatic updates or refresh saved details manually.

Audio backups, settings, and logs stay on your machine. Experience lookups may send public Place or Universe IDs to Roblox services. Settings and logs are normally under `%LOCALAPPDATA%\StarSky\AudioArchive`. Session indexes and artwork are stored in the backup folders. Please redact IDs, local paths, and personal data before sharing logs.

## Run and build from source

Use 64-bit Python 3.14 on Windows to match the published build. In PowerShell, from the repository root:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe main.py
```

To try the app with generated files and an isolated profile:

```powershell
.\.venv\Scripts\python.exe main.py --profile "$env:TEMP\AudioArchiveDemo" --demo
```

To build a versioned single-file EXE in `dist/` and run the test suite:

```powershell
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean AudioArchive.spec
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

For bug reports, include the app version, Windows version, archive layout, steps to reproduce, and a short redacted log excerpt when helpful.

## License

Original Audio Archive source and documentation are available under the [MIT License](LICENSE). Third-party components and the combined Windows bundle carry additional license obligations. See [third-party notices, release source links, and rebuild instructions](THIRD_PARTY_NOTICES.md).
