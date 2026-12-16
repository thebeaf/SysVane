# SysVane

**One free app instead of six.** SysVane is an all-in-one toolkit for Windows: a system monitor, process manager, cleanup tools, a two-pane file manager, a disk-usage treemap, a partition manager, a bootable USB creator, benchmarks, and your Outlook/Teams calendar, in one clean, modern window.

[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE.txt)
[![Windows 11 / 10 (64-bit)](https://img.shields.io/badge/Windows-11%20%7C%2010%20(64--bit)-0078D4)](#download)
[![Free forever](https://img.shields.io/badge/price-free%20forever-2ea44f)](#support)

![SysVane's disk usage page: folder tree, file types and treemap](docs/screenshots/disk-usage.png)

- **Free for everyone, every feature.** No "pro" version, no ads, no account, no telemetry.
- **Open source** under the MIT License. Read it, fork it, build on it.
- **Careful by design.** Anything that deletes, partitions or writes a disk shows you what it will do and asks first. Registry fixes are backed up.

Copyright © 2026 TheBeaf · [www.thebeaf.net](https://www.thebeaf.net)

## Download

Get **`SysVane-Setup-<version>.exe`** from the [latest release](../../releases/latest) and run it.

- **Windows 11, 64-bit.** Windows 10 (version 1809 or newer, 64-bit) should work too, but it's tested less.
- Windows SmartScreen may say *"Windows protected your PC"*, because the installer isn't code-signed yet. Click **More info › Run anyway**. The source code is all here, so you can check it, or build it yourself (see [Build from source](#build-from-source)).
- CPU temperatures need the free [PawnIO](https://pawnio.eu) driver and Administrator mode. SysVane tells you when they're missing.

## Screenshots

| | |
|---|---|
| ![Calendar & mail: agenda, Next up card with Join button, unread mail](docs/screenshots/calendar.png) | ![Dashboard: live CPU, memory, disk and network graphs](docs/screenshots/dashboard.png) |
| **Calendar & mail.** Your Outlook/Teams agenda, one-click Join, unread mail | **Dashboard.** Live graphs, temperatures, top processes, next meeting |
| ![USB creator: drive, image and options](docs/screenshots/usb-creator.png) | ![Disk usage treemap](docs/screenshots/disk-usage.png) |
| **USB creator.** Windows and Linux ISOs, raw and compressed images, VHD/VHDX | **Disk usage.** Reads the NTFS file index directly; seconds, not minutes |

## Features

| Section | Page | What it does |
|---|---|---|
| Overview | **Dashboard** | Live CPU, memory, disk and network graphs; temperatures; top processes |
| | **Calendar & mail** | Your **Outlook / Teams calendar** and **Outlook inbox** from Microsoft 365. Agenda by day (Day, 3 days, Week, 2 weeks) with a mini calendar, a **Join** button on Teams meetings, a live "Next up" card, Accept / Tentative / Decline, and **New event** with an optional Teams link and invitations. The Dashboard shows your next meeting, and Windows notifications remind you before meetings (click to join). See *Microsoft 365 setup* below. |
| | **Suggestions** | Health checks with one-click fixes: disk space, old temp files, Recycle Bin, uptime, memory, startup apps, app and Windows updates, Microsoft Defender, power plan, Storage Sense, disk health and wear, CPU temperature, registry leftovers, Downloads size |
| | **News & weather** | Current conditions, a 12-hour and 7-day forecast (Open-Meteo), local headlines for your city, and world news (AP, Reuters, BBC, NPR or Google News) |
| Monitor | **Processes** | Filter and sort processes; *Close app*, *End task* or *End process tree*; set priority; open the file location (`Del` ends the selected task) |
| | **System info** | OS, CPU, RAM sticks, motherboard, BIOS, GPUs, disks, network adapters; copy or save as a report |
| | **Storage** | Drive space, disk health and SMART data, and an unbuffered disk speed test |
| Tools | **Files** | A two-pane file manager in the spirit of Directory Opus. It has drive pickers, back, forward and parent buttons, a path bar with autocomplete, and favourites. The bottom button bank has All, None, Toggle, Copy, Move, Rename, MakeDir, Delete, Read, HexRead, Show, GetSizes, Filter, Swap, Same and Parent. Copies and moves run in the background with a progress bar, speed and Cancel; if names clash it asks whether to replace, skip or keep both. Delete goes to the Recycle Bin, or use Shift+Del to delete permanently. You can drag and drop between panes and from Explorer. |
| | **Disk usage** | A WinDirStat-style analyser for a drive or folder. It shows a folder tree sorted by size with percentage bars, file types with treemap colours, the 500 largest files, and a cushion-shaded treemap: click a block to find it, double-click to zoom in. On NTFS drives in **Administrator mode** it reads the **Master File Table** directly, as WizTree and WinDirStat 2.5+ do, which takes seconds instead of minutes. Otherwise it walks folders. Right-click any item to open it, show it in Explorer or Files, or send it to the Recycle Bin. The Files page's GetSizes reuses the last scan, so it answers instantly. |
| | **Partitions** | A partition manager in the style of AOMEI Partition Assistant. Every partition is listed in a table and drawn on a graphical map of its disk. You can create, delete, format, shrink or extend, change the drive letter or label, set active, check for errors, wipe a disk, initialise it, convert MBR ⇄ GPT on an empty disk, and bring a disk online or offline. Changes are **queued and previewed** on the map, with Undo and Discard, and run only when you click **Apply**. Windows' boot, EFI, MSR and recovery partitions are protected, and the Windows disk can't be wiped. Needs Administrator mode. |
| | **USB creator** | A bootable USB maker in the style of Rufus. **Windows ISOs** are copied to FAT32 that boots on BIOS and UEFI: an oversized install.wim is split automatically, bootsect adds BIOS boot code, and optional Windows 11 tweaks go into `autounattend.xml` (skip TPM, Secure Boot and RAM checks, skip the Microsoft account, create a local account, copy regional settings, skip the privacy questions, turn off BitLocker). **Linux, hybrid ISOs and raw images** are written byte-for-byte (DD) with optional verify. It reads .iso .img .bin .raw .dd .wic, compressed .gz .xz .bz2 .zip .zst, and virtual disks .vhd and .vhdx. It can also just format a drive (FAT32, exFAT or NTFS), check for bad blocks and **fake-capacity drives**, and calculate MD5, SHA-1 and SHA-256 checksums. Only USB and removable drives are listed, unless you choose otherwise. |
| | **Benchmarks** | **CPU**: single-core and all-core scores from integer, floating-point, SHA-256 and zlib tests (one worker process per thread). **GPU**: two shader-heavy scenes rendered off-screen at 1080p, 1440p or 4K, giving FPS and a score. Results are saved in a history list, so you can compare runs and computers. |
| Maintain | **Software** | Uninstall desktop programs (silent uninstall for MSI packages) |
| | **Registry cleaner** | Conservative scan for entries that point to missing files. A `.reg` backup is saved before every fix and can be restored with one click. |
| | **Updates** | winget app updates with a **progress bar per app** and a **✓ / ✗ when each finishes**, an overall progress bar and a live log. A second tab lists pending Windows updates. |
| | **About** | Copyright, website link, and every open-source component with its licence (full text viewable) |
| | **Settings** | Theme (System, Light or Dark), °C/°F, refresh rate, location method, always start as admin, sensor status |

The **mode switch** at the bottom of the sidebar restarts SysVane in Administrator mode (with a UAC prompt) or back in User mode.

## Build from source

1. Install **64-bit Python 3.13 or 3.12** from python.org and tick *Add python.exe to PATH*.
2. Double-click **`run.bat`**. The first run sets everything up. If you're upgrading from v0.1, replace the files and keep your `.venv` folder. `run.bat` adds the new optional packages once.

`Ctrl+1` … `Ctrl+9` jump between pages.

## Notes

- **Temperatures:** Intel CPU temperatures need the PawnIO driver (<https://pawnio.eu>) and Administrator mode. See Settings › Temperature sensors.
- **Registry cleaning** tidies up; it won't make Windows noticeably faster. Backups are in `%LOCALAPPDATA%\SysVane\RegistryBackups`, and you can double-click one to restore it outside the app.
- **Location:** SysVane tries Windows Location first. This needs Location turned on and *Let desktop apps access your location* allowed. If that fails it uses your IP address, which is usually accurate to the city. You can also pick a city yourself with *Change location*.
- **GPU benchmark** uses OpenGL 3.3. On laptops with two GPUs, OpenGL may run on the integrated one unless you choose the dedicated GPU in the NVIDIA or AMD control panel.
- **CPU score scale:** 1,000 points equals one core of a 2.1 GHz Xeon server. Scores are comparable across your machines.

## Microsoft 365 setup

Microsoft makes every app that reads Outlook or Teams data register once in **Entra ID** (free; about five minutes). You do this once. The Calendar page walks you through it:

1. <https://entra.microsoft.com> › **App registrations** › **New registration** › name: *SysVane*.
2. **Supported account types:** *Accounts in any organizational directory and personal Microsoft accounts*, or *this organization only* if it's just for work.
3. **Redirect URI:** platform *Public client/native (mobile & desktop)*, value `http://localhost`.
4. **Authentication** › add `ms-appx-web://Microsoft.AAD.BrokerPlugin/<your client ID>` too, for Windows single sign-on.
5. **API permissions** › Microsoft Graph › *Delegated*: `Calendars.ReadWrite`, `Mail.Read` (`User.Read` is already there). In a work tenant, click **Grant admin consent**.
6. Paste the **Application (client) ID** into SysVane (Calendar page or Settings › Microsoft 365) and click **Sign in**.

**Shipping SysVane to other people:** put your client ID in `BUILTIN_CLIENT_ID` in `sysvane/core/m365.py` before you build. Your users then just click *Sign in*. A desktop app's client ID isn't a secret. People signing in from *other* companies may need their own IT admin to approve SysVane, depending on their tenant's consent policy. Personal Outlook.com accounts just work, but can't create Teams meeting links.

**Privacy:** SysVane talks only to Microsoft (`login.microsoftonline.com`, `graph.microsoft.com`). Nothing goes anywhere else. Tokens are cached in `%LOCALAPPDATA%\SysVane\m365_tokens.bin`, encrypted with Windows DPAPI so only your Windows account can read them. *Sign out* deletes them. Permissions are the minimum the features need: read and update your calendar, and read your mail. SysVane can't send mail.

## Files page keys
`Tab` switch pane · `Enter` open · `Backspace` / `Alt+Up` parent · `Alt+Left/Right` back/forward · `F2` rename · `F3` read · `F5` copy · `F6` move · `F7` new folder · `Del` Recycle Bin · `Shift+Del` delete permanently · `Ctrl+H` show hidden · `Ctrl+L` type a path · `Shift`-drag to move

## Licensing
SysVane is **open source under the MIT License**. Copyright © 2026 TheBeaf; see `LICENSE.txt`. You may use, modify and redistribute it, commercially or not, as long as the copyright notice and licence text stay with it.

Third-party components keep their own licences, listed in `THIRD_PARTY_NOTICES.md` and on the About page:
- **Qt for Python (PySide6)** is LGPL-3.0. That's compatible with MIT as long as Qt stays a separate, replaceable library, which it is in the build.
- **LibreHardwareMonitor** and its toolkits, plus **certifi**, are MPL-2.0. The **PawnIO modules** are LGPL-2.1.
- The rest are permissive: MIT, BSD, PSF or Apache-2.0.

`fetch_licenses.ps1` downloads the official LGPL, GPL, MPL and Apache texts into `licenses\`; `run.bat` does this automatically. Weather data comes from Open-Meteo under CC BY 4.0. Its free API is for non-commercial use, so a commercial fork would need an Open-Meteo subscription.

## Contributing
Bug reports, ideas and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for how the code is laid out and how to test a change. Everyone who tests or helps is thanked in [CREDITS.md](CREDITS.md) and on the app's About page.

## Support
SysVane is free, and it stays free: every feature, for everyone. If it saves you time and you'd like to say thanks, the **Sponsor** button at the top of this page takes tips, and every tip goes back into SysVane's development. Sponsors get a thank-you, never extra features. Bug reports and good ideas are just as welcome.

## Formerly SysDeck
Before v0.7 this project was called SysDeck. On first run SysVane copies the old settings, Microsoft 365 sign-in and registry backups over, and the installer removes an installed SysDeck.

## Make a Windows installer

Pushing a release on GitHub builds the installer automatically (`.github/workflows/build.yml`). To build it on your own PC:


1. Run `run.bat` once.
2. Double-click **`make_installer.bat`**. If Inno Setup isn't installed (free for non-commercial use; its authors ask commercial users to buy a licence), it offers to install it with winget. It then:
   - downloads the licence texts and the sensor library if they're missing,
   - builds `dist\SysVane\SysVane.exe` with PyInstaller, adding the icon and file version info,
   - compiles **`installer\SysVane-Setup-<version>.exe`**, and opens that folder.
3. Give that one file to anyone. It installs to Program Files (or "just for me"), adds a Start menu shortcut and an optional desktop icon, appears in *Apps › Installed apps* with an uninstaller, and upgrades older versions in place.

`make_installer.bat admin` builds an app that always runs as administrator. The normal build is usually better, because the sidebar's mode switch elevates only when you need it.

Because the installer isn't code-signed, Windows SmartScreen will show "Windows protected your PC" the first time. Click *More info › Run anyway*. Signing needs a paid code-signing certificate.

To build only the program folder without an installer, run `build_exe.bat`.

## Project layout

```
main.py                    entry point (multiprocessing-safe)
sysvane/app.py             main window, sidebar, mode switch, settings, shared context
sysvane/core/              logic, no UI
    monitor.py             live samplers: system stats, processes, sensors
    sensors.py             LibreHardwareMonitor / ACPI / nvidia-smi
    bench_cpu.py           CPU benchmark (multi-process)
    bench_gpu.py           GPU benchmark (OpenGL off-screen)
    health.py              suggestion checks + temp/recycle-bin cleaning
    regclean.py            registry scan, backup, fix, restore
    feeds.py               location, weather, news RSS
    software.py            installed programs + uninstall
    updates.py             winget parsing & live progress, Windows Update search
    sysinfo.py / storage.py / tasks.py / utils.py
tools/build.py             PyInstaller build (used by build_exe.bat / make_installer.bat)
SysVane.iss                Inno Setup installer script
sysvane.ico                app icon
sysvane/ui/theme.py        dark & light palettes, stylesheet, live switching
sysvane/ui/widgets.py      cards, charts, tables (checkbox + progress cells)
sysvane/pages/             one file per page
tests/test_core.py         parser / benchmark / cleaner / health tests
tests/test_m365.py         Microsoft 365 code against tests/fake_graph.py (no tenant needed)
```

## Not yet in the USB creator
Windows To Go, persistent storage for Linux live USBs, FreeDOS, UEFI:NTFS for large NTFS sticks, and syslinux for non-hybrid Linux ISOs on BIOS PCs.

## Ideas for later
Startup apps manager · Services page · Microsoft Store app removal · tray icon with a temperature readout and alerts · history graphs and CSV export · accent colour picker
