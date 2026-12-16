# Changelog

## 0.7.0: SysVane (2026-12-15)
- **New name:** SysDeck is now **SysVane**. The first run copies your SysDeck settings, Microsoft 365 sign-in and registry backups over, and the installer removes an installed SysDeck.
- **Open source** under the MIT License.
- Licence audit: every bundled component, including indirect dependencies, is listed with its licence on the About page and in `THIRD_PARTY_NOTICES.md`.
- Smaller builds: unused packages (setuptools, PyYAML, chardet) are left out.
- Optional tip-jar and source-code buttons on the About page.
- Testers and contributors from `CREDITS.md` are thanked by name on the About page.
- GitHub Actions builds the installer when a release is published.

## 0.6.0
- **Calendar & mail:** Outlook/Teams calendar and Outlook inbox from Microsoft 365. Agenda views, one-click Join for Teams meetings, Accept/Tentative/Decline, new events with Teams links, unread mail, and meeting reminders as Windows notifications. The Dashboard shows the next meeting.
- Windows single sign-on through the Web Account Manager broker; sign-in tokens are encrypted with DPAPI.

## 0.5.0
- **Partitions:** a queued, previewed partition manager (create, delete, format, resize, letters, labels, MBR⇄GPT, wipe, initialise).
- **USB creator:** Windows ISOs (with install.wim splitting and Windows 11 setup tweaks), DD mode for Linux and raw images, compressed images and VHD/VHDX, format, bad-block and fake-capacity check, checksums.

## 0.4
- **Disk usage:** a WinDirStat-style analyser with a cushion treemap, reading the NTFS Master File Table directly in Administrator mode.
- Windows installer (Inno Setup).

## 0.3
- **Files:** a two-pane file manager in the spirit of Directory Opus.
- **About** page with licences.

## 0.2
- CPU and GPU benchmarks, registry cleaner, Suggestions, News & weather, dark/light/system themes, User/Administrator mode switch, per-app update progress.

## 0.1
- Dashboard, temperatures, processes (with force close), system info, storage and disk speed test, uninstaller, update checks.
