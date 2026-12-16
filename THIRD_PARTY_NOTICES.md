# Third-party notices

SysVane — Copyright © 2026 TheBeaf — https://www.thebeaf.net — released under the MIT License (see LICENSE.txt)

SysVane is built with the open-source software listed below. Each component remains under its own licence. To read the full licence texts on your PC, open **About** in SysVane and click **Licence** next to a component; the texts come from the installed packages. You can also follow the links below.

| Component | Purpose | Licence | Source / licence text |
|---|---|---|---|
| **Runtime and user interface** | | | |
| Python | Runtime (its LICENSE.txt also covers the OpenSSL, libffi, zlib, bzip2, xz and SQLite code it ships with) | PSF-2.0 | https://docs.python.org/3/license.html |
| Qt 6 and Qt for Python (PySide6, Shiboken6) | User interface, used under the LGPL-3.0 option | LGPL-3.0-only (or GPL-2.0-only / GPL-3.0-only / commercial) | https://doc.qt.io/qtforpython-6/licenses.html · source: https://download.qt.io/official_releases/QtForPython/ |
| psutil | System and process information | BSD-3-Clause | https://github.com/giampaolo/psutil |
| NumPy | Array maths (NTFS index decoding, treemap, benchmarks) | BSD-3-Clause; bundled parts 0BSD, MIT, Zlib, CC0-1.0; OpenBLAS BSD-3-Clause | https://numpy.org/ |
| **Windows integration** | | | |
| pywin32 | Windows APIs, DPAPI token encryption | PSF-2.0 | https://github.com/mhammond/pywin32 |
| pythonnet | .NET interop | MIT | https://github.com/pythonnet/pythonnet |
| clr-loader | .NET runtime loader (used by pythonnet) | MIT | https://github.com/pythonnet/clr-loader |
| cffi | C interface (used by clr-loader and cryptography) | MIT-0 | https://cffi.readthedocs.io/ |
| pycparser | C parser (used by cffi) | BSD-3-Clause | https://github.com/eliben/pycparser |
| PyWinRT | Windows Location API | MIT | https://github.com/pywinrt/pywinrt |
| **Hardware sensors** (downloaded by `setup_sensors.ps1` into `vendor\lhm`) | | | |
| LibreHardwareMonitor | Hardware sensors | MPL-2.0 | https://github.com/LibreHardwareMonitor/LibreHardwareMonitor |
| HidSharp | USB HID access | Apache-2.0 | https://www.zer7.com/software/hidsharp |
| DiskInfoToolkit | Drive sensors | MPL-2.0 | https://github.com/Blacktempel/DiskInfoToolkit |
| RAMSPDToolkit | Memory module sensors | MPL-2.0 | https://github.com/Blacktempel/RAMSPDToolkit |
| PawnIO modules | Sensor access modules loaded by LibreHardwareMonitor | LGPL-2.1 | https://github.com/namazso/PawnIO.Modules |
| Microsoft .NET packages (System.Management and others) | Support libraries that ship with LibreHardwareMonitor | MIT | https://github.com/dotnet/runtime |
| **Microsoft 365 sign-in** | | | |
| MSAL for Python | Sign-in | MIT | https://github.com/AzureAD/microsoft-authentication-library-for-python |
| pymsalruntime | Windows single sign-on (WAM broker) | MIT | https://pypi.org/project/pymsalruntime/ |
| Requests | HTTP (used by MSAL) | Apache-2.0 | https://requests.readthedocs.io/ |
| urllib3 | HTTP connections (used by Requests) | MIT | https://github.com/urllib3/urllib3 |
| idna | Internationalised domain names (used by Requests) | BSD-3-Clause | https://github.com/kjd/idna |
| charset-normalizer | Text encoding detection (used by Requests) | MIT | https://github.com/jawah/charset_normalizer |
| certifi | Trusted CA certificate list (used by Requests) | MPL-2.0 | https://github.com/certifi/python-certifi |
| PyJWT | Token parsing (used by MSAL) | MIT | https://github.com/jpadilla/pyjwt |
| cryptography | Token signatures (used by MSAL); includes OpenSSL (Apache-2.0) | Apache-2.0 OR BSD-3-Clause | https://github.com/pyca/cryptography |
| **Build tools** (their runtime parts end up in the .exe and installer) | | | |
| PyInstaller | Creates the .exe; its bootloader is inside SysVane.exe | GPL-2.0-or-later with bootloader exception | https://pyinstaller.org/en/stable/license.html |
| Inno Setup | Creates the installer; its setup engine is inside the installer | Inno Setup License (permissive) | https://jrsoftware.org/isinfo.php |

**Not included:** the **PawnIO driver** (GPL-2.0 with a linking exception), which LibreHardwareMonitor needs for CPU temperatures. Users install it themselves from https://pawnio.eu. SysVane only links to it.

## Notes on MPL-2.0 and LGPL-2.1 components

LibreHardwareMonitor, DiskInfoToolkit, RAMSPDToolkit and certifi are MPL-2.0, and the PawnIO modules are LGPL-2.1. SysVane uses them unmodified, as separate files: the .NET DLLs in `vendor\lhm` and certifi's `cacert.pem`. Their source code is available at the links above. If you modify any of those files and distribute the result, that file's source must be made available under its own licence. SysVane's own MIT code is unaffected.

## Notes on Qt / PySide6 (LGPL-3.0)

- SysVane uses the official, unmodified PySide6 and Qt libraries as separate dynamic libraries. In the `.exe` build these are the `PySide6\` and `shiboken6\` folders inside `dist\SysVane\_internal\`, and you can replace them with another compatible version.
- The source code for Qt and Qt for Python is available from The Qt Company: https://download.qt.io/official_releases/QtForPython/ and https://www.qt.io/download-open-source
- The full LGPL-3.0 and GPL-3.0 texts are on the About page (from the PySide6 package) and at https://www.gnu.org/licenses/

## Data and services

- **Weather data by Open-Meteo.com** (https://open-meteo.com/), licensed under CC BY 4.0. The free API is for non-commercial use (under 10,000 calls a day). A commercial fork needs an Open-Meteo API subscription.
- Calendar and mail come from **Microsoft Graph**, under Microsoft's API terms of use, through each user's own account and the app registration they configure.
- Headlines come from the RSS feeds of Google News, BBC and NPR. Headlines are © their publishers, and each item links to the original article.
- Approximate location is looked up through ipapi.co, ipinfo.io and BigDataCloud, using their free tiers.
- App updates use Microsoft winget (MIT): https://github.com/microsoft/winget-cli
- Icons are drawn with Segoe Fluent Icons, which ships with Windows and is not redistributed.

## Inspiration

The Files page pays tribute to Directory Opus by Jonathan Potter, the Amiga file manager. The Disk usage page is inspired by WinDirStat. Its cushion treemap uses the published technique of van Wijk and van de Wetering, and its squarified layout comes from Bruls, Huizing and van Wijk. Both were implemented from scratch for SysVane (formerly SysDeck). The Partitions and USB creator pages are inspired by AOMEI Partition Assistant and Rufus (Pete Batard). They use Windows' own Storage cmdlets, DISM and bootsect, and contain no code from those products.
