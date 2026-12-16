# Contributing to SysVane

Thanks for helping! Bug reports, ideas and pull requests are all welcome.

## Reporting a bug
Open an issue with:
- your Windows version (Settings › System › About),
- whether SysVane ran in User or Administrator mode,
- what you did, what you expected, and what happened,
- a screenshot if it's visual. For crashes, run `run.bat` from a terminal and paste the error.

## Running from source
1. Install 64-bit Python 3.12 or 3.13 from python.org (tick *Add python.exe to PATH*).
2. Run `run.bat`. It creates `.venv`, installs the requirements, downloads the sensor library and licence texts, and starts the app.

## How the code is laid out
- `sysvane/core/`: all logic, with **no UI code**, so it can be tested on its own.
- `sysvane/pages/`: one file per page. Register a new page in `sysvane/app.py` (`NAV` and `_page_classes`).
- `sysvane/ui/`: theme (dark/light palettes) and shared widgets. Read colours at paint time with `theme.qcolor(...)` so theme switching works.
- Long-running work goes through `run_async` in `sysvane/core/tasks.py`, so the window never freezes.

## Rules for changes
- Anything destructive (deleting, partitioning, writing disks, registry edits) must preview what it will do, ask first, and keep a backup where one is possible.
- Keep the UI uncluttered. A new feature should fit an existing page or earn its own.
- Keep SysVane free of telemetry, ads and accounts.
- Don't commit a real `BUILTIN_CLIENT_ID` in `sysvane/core/m365.py` unless you mean to share that app registration.
- If you add a dependency, add it to `requirements.txt`, the About page (`COMPONENTS` in `sysvane/pages/about.py`) and `THIRD_PARTY_NOTICES.md`, with its licence. It must be compatible with MIT.

## Testing
```
python tests/test_core.py
python tests/test_m365.py
```
`test_m365.py` runs the Microsoft 365 code against a fake Microsoft Graph server (`tests/fake_graph.py`), so it needs no tenant.

Features that touch real disks (partitions, the USB creator) must be tested on a **spare drive**, never your system disk.

## Credits
Testers and contributors are thanked by name on SysVane's About page. The list lives in `CREDITS.md`: add yourself in your pull request (Testers, Contributors or Special thanks), or ask to be added. Leave yourself out if you'd rather not be named.

## Licence
By contributing, you agree that your contribution is licensed under the MIT License (see `LICENSE.txt`).
