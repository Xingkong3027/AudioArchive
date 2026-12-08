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
- **Playback and playlists.** Preview MP3, WAV, FLAC, and Ogg Vorbis, seek on the waveform, and use optional Windows media keys through SMTC. Select rows and press **1–9** or **0** to add them to a numbered playlist (0 means playlist 10). Tracks can belong to several playlists. Use the three-dot menu in the backup audio panel to copy or export the current playlist.
- **Archive editing.** Rename or export selected audio, manage experience blacklists, and optionally write or restore MP3 and Ogg metadata when recovery records are available. Files that cannot be decoded in the built-in player can still be backed up or opened with an external player.
- **Experience details.** Place, Universe, and server IDs come from local detection and ID lookup as needed. Optional Roblox API requests fetch names, descriptions, and cover art. You can independently disable automatic updates or refresh saved details manually.

Audio backups, settings, and logs stay on your machine. Experience lookups may send public Place or Universe IDs to Roblox services. Settings and logs are normally under `%LOCALAPPDATA%\StarSky\AudioArchive`. Session indexes and artwork are stored in the backup folders. Please redact IDs, local paths, and personal data before sharing logs.

## Shared Audio Library

Select **Shared Audio Library (cross-experience deduplication)** under **Settings → Backup → Backup directory mode** and enable local experience detection. In the backup root, `All/Audio` stores SHA-256-named originals, `All/index.json` stores experience links, visits, display names, playlists and blocklists, and `All/Experiences` stores experience details and artwork.

Open **History** to browse All Audio, a single experience, or one visit. All Audio can show hash names with embedded artwork, or use the naming context of each file’s first or latest experience. Embedded artwork takes priority, with the experience artwork and the default audio icon as fallbacks. The library-wide date is the first backup date, while experience views use that experience’s date. Files can belong to multiple playlists. Keys 1–9 and 0 assign tracks without switching views. Choose which playlist number supplies the row color in Settings. The playlist playback modes stay in the selected playlist. The full-library modes play playlists in numerical order, place tracks in their earliest playlist, and play unassigned tracks last.

Use **Tools → Import experience archives to the shared library** to merge verified originals and keep existing archives. A previously retagged file is imported only if its original bytes can be recovered and verified against the source hash. Import also searches time-based archives and supports progress and cancellation. Copy and export each remember their own naming and tagging options. Use **Settings → Shared library copy and export** to reuse them without opening the options dialog. Read and copy the full paths, reasons, and hashes of skipped files under **Tools → View last import failures**. Removing a file from an experience unlinks it. Library-wide deletion moves the original into `All/Quarantine` and removes its links. Either operation can add a scoped blocklist entry.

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
