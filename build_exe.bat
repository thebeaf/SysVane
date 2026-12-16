@echo off
rem Builds a standalone SysVane folder in dist\SysVane (no Python needed on the target PC).
rem   build_exe.bat          -> normal build
rem   build_exe.bat admin    -> exe always asks for administrator rights
rem To make a proper Windows installer from it, use make_installer.bat instead.
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run run.bat once first so the environment is set up.
  pause
  exit /b 1
)
if not exist "licenses\lgpl-3.0.txt" powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0fetch_licenses.ps1"
set "FLAG="
if /i "%~1"=="admin" set "FLAG=--admin"
".venv\Scripts\python.exe" tools\build.py %FLAG%
if errorlevel 1 (
  echo Build failed.
  pause
  exit /b 1
)
echo.
echo Built: %~dp0dist\SysVane\SysVane.exe
echo Copy the whole dist\SysVane folder to use it on another PC, or run make_installer.bat.
pause
