<p align="center"><img src="docs/icon.png" width="76" alt=""></p>
<h1 align="center">SynoTorrentBridge</h1>

**English** · [Русский](README.ru.md) · [Changelog](CHANGELOG.md) · [MIT](LICENSE)

[![Release](https://img.shields.io/github/v/release/x3epx3ep/SynoTorrentBridge?color=2463eb)](https://github.com/x3epx3ep/SynoTorrentBridge/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/x3epx3ep/SynoTorrentBridge/total)](https://github.com/x3epx3ep/SynoTorrentBridge/releases)
[![Windows](https://github.com/x3epx3ep/SynoTorrentBridge/actions/workflows/windows.yml/badge.svg?branch=main)](https://github.com/x3epx3ep/SynoTorrentBridge/actions/workflows/windows.yml)
[![License](https://img.shields.io/github/license/x3epx3ep/SynoTorrentBridge)](LICENSE)

Send magnet links and .torrent files from Windows to Synology Download Station. On your PC, select files, folders or entire seasons and choose a destination on the NAS. Save favorite folders for quick access. Once the task is added, the NAS can finish the download on its own.

### [↓ Download for Windows 10/11 x64](https://github.com/x3epx3ep/SynoTorrentBridge/releases/latest)

| Latest release file | Which one to use |
| --- | --- |
| [**SynoTorrentBridge-Setup-…exe**](https://github.com/x3epx3ep/SynoTorrentBridge/releases/latest) | Recommended. Per-user installation with shortcuts and an optional **Send to Synology** context menu for .torrent files. No administrator rights required. |
| [SynoTorrentBridge.exe](https://github.com/x3epx3ep/SynoTorrentBridge/releases/latest/download/SynoTorrentBridge.exe) | Standalone executable. Keep it in a permanent folder. Settings and file associations still use your Windows profile. |
| [SHA256SUMS.txt](https://github.com/x3epx3ep/SynoTorrentBridge/releases/latest/download/SHA256SUMS.txt) | Checksums for both binaries. Use the file from the same release as your download. |

Both builds include Python. Setup supports English and Russian. The application interface is in Russian.

<p>
  <a href="docs/download.png"><img src="docs/download.png" width="56%" alt="File selection and NAS destination"></a>
  <a href="docs/settings.png"><img src="docs/settings.png" width="41%" alt="Connection and Windows integration settings"></a>
</p>

## Connect your NAS

1. Install Download Station on the NAS. Give your DSM account access to Download Station and the destination folder. Browsing and creating folders also requires File Station access.
2. Run Setup, then launch SynoTorrentBridge from Start. For standalone use, open the EXE directly.
3. Enter the NAS hostname shown in its certificate, your username and password. The default is HTTPS on port 5001. Keep certificate verification enabled.
4. Choose **Проверить подключение** (Test connection). Enter the one-time code if DSM requests it. DSM can remember your PC as a trusted device.
5. If you skipped file associations during setup, choose **Включить** (Enable) under Windows integration. Optionally enable startup and notifications. Click **Сохранить** (Save) to close the dialog.

Windows may ask you to choose a handler for magnet links or .torrent files. You can change the selection later in Windows Default apps.

## Start a download

Open a .torrent file or click a magnet link. Choose a recent destination, type a path such as `video/Movies`, or click **Обзор…** (Browse). The app offers to create missing folders and warns about possible duplicates by hash or exact title.

**To download a single season**, click **Ничего** (None), then check the season or folder you want. Use + to expand it. When files from multiple seasons share a folder, episode names such as S01E01 and S02E01 create groups in the dialog only. The original paths on the NAS stay intact. During a search, actions affect matches and the total includes all selected files.

**[Favorite folders](docs/favorites.png).** Add names and NAS paths in Settings or in the download dialog. Use the arrows to reorder the shortcuts. Optionally assign one destination each for TV shows, movies, music and software. The last destination is used when no rule matches. Before magnet metadata arrives, only the link's display name is available. You can override the suggested path or disable suggestions in Favorites.

- **Torrent files.** Select files and click **Скачать** (Download). Search by name, select video only, exclude subtitles or check the total selected size.
- **Magnet links.** Leave file selection enabled to choose after metadata arrives. Download Station may start transferring data before the list appears. The smallest file can continue downloading during selection. If metadata times out, check the task in Download Station.

File selection requires compatible Download Station 2 APIs on DSM 7. DSM 6 adds the whole torrent. If pending lists are unavailable, the app tries to exclude unwanted files after creation. Check the task on the NAS if selection could not be confirmed.

## Tray and updates

- Click the notification area icon to open settings. Right-click for NAS status and task count, **Открыть Download Station** (open in your browser), **Проверить подключение** (check connection) and **Выйти из программы** (exit). DSM may ask you to sign in. Look under hidden icons if needed.
- Closing settings leaves the app in the tray. With startup and notifications enabled, the monitor polls roughly once a minute and reports completed downloads, including tasks that go straight to seeding. Notifications require the PC to be running.
- Opening settings checks GitHub Releases. Use **Проверить** (Check) in settings or **Проверить обновления** (Check for updates) in the tray to check again. **О программе** (About) shows the last successful check, version, author and links to GitHub and the changelog. The tray does not periodically check for new releases.
- Review both versions and release notes before installing. **Напомнить позже** (Remind me later) defers the offer until you reopen settings. **Пропустить версию** (Skip this release) hides this version when settings open. A manual check still shows it.
- Updates require confirmation and a matching GitHub SHA-256 digest. Installed copies launch the new installer. Standalone copies update in place.

## Migration and removal

Exit the old copy, run Setup and select your preferred associations. The default folder is `%LOCALAPPDATA%\Programs\SynoTorrentBridge`. Your NAS settings carry over. The old standalone file stays on disk. Use the Start shortcut after migration to avoid changing registered paths by launching a different copy.

Remove SynoTorrentBridge from **Windows Settings → Apps → Installed apps** or use `--uninstall`. You can keep your settings and logs. NAS tasks remain intact. If Windows reports a locked file, close any older windows and exit from the tray.

## Troubleshooting

After changing the NAS address, test the connection and click Save to remember the device. A rejected login or a request for two-factor authentication pauses background login attempts. Correct your settings or use Test connection in the tray. Temporary network outages still trigger retries.

If the NAS returns no task ID or an incomplete file list, check Download Station before resubmitting. Exiting during magnet metadata retrieval requests cancellation using the ID returned by the NAS. If the connection drops, verify the task manually.

An unreadable configuration is protected against overwrite. An attempted write over malformed JSON creates a `config.json.damaged` copy. Keep both files private and back them up before recovery.

## Verify a download and protect your data

The installer and standalone EXE in the [latest release](https://github.com/x3epx3ep/SynoTorrentBridge/releases/latest) are unsigned. Windows SmartScreen may display a warning. In PowerShell, run the command for your download and compare the hash with the matching filename in `SHA256SUMS.txt`.

```powershell
Get-FileHash .\SynoTorrentBridge-Setup-*.exe -Algorithm SHA256
Get-FileHash .\SynoTorrentBridge.exe -Algorithm SHA256
```

Windows DPAPI protects the password. Settings and the trusted-device token live in `%APPDATA%\SynoTorrentBridge\config.json`. Never post that file. Redact NAS addresses, account names, download titles, links and secrets from any `bridge.log` excerpts you share.

[Commands and build instructions](docs/DEVELOPMENT.md) · [Roadmap](docs/ROADMAP.md) · [Report a bug](https://github.com/x3epx3ep/SynoTorrentBridge/issues/new/choose)
