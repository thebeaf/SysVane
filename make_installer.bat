@echo off
rem Builds SysVane.exe and then the Windows installer: installer\SysVane-Setup-<version>.exe
rem   make_installer.bat          normal
rem   make_installer.bat admin    the installed app always runs as administrator
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Run run.bat once first so SysVane's Python environment is set up.
  pause
  exit /b 1
)

rem --- 1. find Inno Setup's compiler (ISCC.exe) ---
set "ISCC="
for %%P in ("%ProgramFiles%\Inno Setup 7\ISCC.exe" "%ProgramFiles(x86)%\Inno Setup 7\ISCC.exe" "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe" "%LocalAppData%\Programs\Inno Setup 7\ISCC.exe" "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe") do (
  if not defined ISCC if exist %%P set "ISCC=%%~P"
)
if not defined ISCC for /f "delims=" %%I in ('where ISCC.exe 2^>nul') do if not defined ISCC set "ISCC=%%I"
if not defined ISCC (
  echo.
  echo Inno Setup isn't installed. It makes the installer and is free for non-commercial use.
  echo.
  choice /m "Install Inno Setup 7 now with winget"
  if errorlevel 2 (
    echo Get it from https://jrsoftware.org/isdl.php and run this file again.
    pause
    exit /b 1
  )
  winget install --id JRSoftware.InnoSetup.7 -e -s winget --accept-package-agreements --accept-source-agreements
  for %%P in ("%ProgramFiles%\Inno Setup 7\ISCC.exe" "%LocalAppData%\Programs\Inno Setup 7\ISCC.exe") do (
    if not defined ISCC if exist %%P set "ISCC=%%~P"
  )
)
if not defined ISCC (
  echo Couldn't find ISCC.exe after installing. Open a new window and run this file again.
  pause
  exit /b 1
)
echo Using %ISCC%

rem --- 2. make sure licence texts and the sensor library are included ---
if not exist "licenses\lgpl-3.0.txt" powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0fetch_licenses.ps1"
if not exist "vendor\lhm\LibreHardwareMonitorLib.dll" powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_sensors.ps1"

rem --- 3. build dist\SysVane\SysVane.exe ---
set "BUILDFLAG="
if /i "%~1"=="admin" set "BUILDFLAG=--admin"
if not exist build mkdir build
echo Building SysVane.exe (this takes a minute or two)...
".venv\Scripts\python.exe" tools\build.py %BUILDFLAG% > build\build_log.txt 2>&1
if errorlevel 1 (
  type build\build_log.txt
  echo.
  echo The app build failed - see build\build_log.txt
  pause
  exit /b 1
)
set /p VER=<build\version.txt
echo Built SysVane %VER%

rem --- 4. compile the installer ---
"%ISCC%" /Q /DAppVersion=%VER% SysVane.iss
if errorlevel 1 (
  echo.
  echo Inno Setup reported an error.
  pause
  exit /b 1
)
echo.
echo Done:  %~dp0installer\SysVane-Setup-%VER%.exe
explorer.exe /select,"%~dp0installer\SysVane-Setup-%VER%.exe"
pause
