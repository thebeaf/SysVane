"""Build the stand-alone SysVane folder (dist\\SysVane\\SysVane.exe) with PyInstaller.

    python tools\\build.py            normal build
    python tools\\build.py --admin    the exe always asks for administrator rights

Run from the SysVane folder (build_exe.bat and make_installer.bat do this for you).
Writes the app version to build\\version.txt so make_installer.bat can pass it to Inno Setup.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from importlib import metadata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from sysvane.core.utils import APP_NAME, APP_VERSION  # noqa: E402

SEP = os.pathsep            # PyInstaller --add-data separator (';' on Windows)


def have_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def have_dist(name: str) -> bool:
    try:
        metadata.distribution(name)
        return True
    except metadata.PackageNotFoundError:
        return False


def version_file() -> str:
    parts = [int(p) for p in APP_VERSION.split(".")[:3]] + [0]
    while len(parts) < 4:
        parts.append(0)
    v = tuple(parts[:4])
    text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={v}, prodvers={v}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'TheBeaf'),
      StringStruct('FileDescription', 'SysVane system toolkit'),
      StringStruct('FileVersion', '{APP_VERSION}'),
      StringStruct('InternalName', 'SysVane'),
      StringStruct('LegalCopyright', 'Copyright \\u00a9 2026 TheBeaf'),
      StringStruct('OriginalFilename', 'SysVane.exe'),
      StringStruct('ProductName', 'SysVane'),
      StringStruct('ProductVersion', '{APP_VERSION}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    os.makedirs("build", exist_ok=True)
    path = os.path.join("build", "version_info.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def main() -> int:
    admin = "--admin" in sys.argv
    if not have_module("PyInstaller"):
        print("Installing PyInstaller...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", "pyinstaller>=6.3"])

    args = ["main.py", "--noconfirm", "--clean", "--windowed", "--name", APP_NAME,
            "--icon", "sysvane.ico", "--version-file", version_file(),
            "--add-data", f"LICENSE.txt{SEP}.", "--add-data", f"THIRD_PARTY_NOTICES.md{SEP}.",
            "--add-data", f"sysvane.ico{SEP}.", "--add-data", f"CREDITS.md{SEP}.",
            "--add-data", f".github/FUNDING.yml{SEP}.",
            "--hidden-import", "win32com.client", "--hidden-import", "pythoncom"]
    if admin:
        args.append("--uac-admin")
    if os.path.exists(os.path.join("vendor", "lhm", "LibreHardwareMonitorLib.dll")):
        args += ["--add-data", f"vendor{SEP}vendor"]
    else:
        print("Note: vendor\\lhm is missing - detailed temperatures won't be in this build "
              "(run setup_sensors.ps1 first to include them).")
    if os.path.exists(os.path.join("licenses", "lgpl-3.0.txt")):
        args += ["--add-data", f"licenses{SEP}licenses"]
    for mod in ("pythonnet", "clr_loader", "winrt", "pymsalruntime"):          # optional extras: only if installed
        if have_module(mod):
            args += ["--collect-all", mod]
    # setuptools/PyYAML/chardet get pulled in by hooks but SysVane doesn't use them: keep them out
    args += ["--exclude-module", "setuptools", "--exclude-module", "pkg_resources", "--exclude-module", "yaml",
             "--exclude-module", "chardet"]
    # package metadata = version numbers and licence texts for the About page
    for dist in ("PySide6_Essentials", "shiboken6", "psutil", "numpy", "pywin32", "pythonnet", "clr_loader", "cffi",
                 "pycparser", "winrt-runtime", "msal", "pymsalruntime", "requests", "urllib3", "idna",
                 "charset_normalizer", "certifi", "PyJWT", "cryptography"):
        if have_dist(dist):
            args += ["--copy-metadata", dist]

    import PyInstaller.__main__
    PyInstaller.__main__.run(args)

    out = os.path.join("dist", APP_NAME)
    for f in ("LICENSE.txt", "THIRD_PARTY_NOTICES.md", "CREDITS.md"):
        shutil.copy2(f, out)
    exe = os.path.join(out, APP_NAME + (".exe" if sys.platform == "win32" else ""))
    if not os.path.exists(exe):
        print("Build failed: no exe produced.")
        return 1
    with open(os.path.join("build", "version.txt"), "w") as f:
        f.write(APP_VERSION)
    print(f"Built {exe}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
