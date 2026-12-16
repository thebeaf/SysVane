@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" goto upgrade

call :findpy
if not defined PY (
  echo.
  echo  SysVane needs 64-bit Python 3.12 or 3.13.
  echo  Download it from https://www.python.org/downloads/windows/ and tick "Add python.exe to PATH".
  echo.
  pause
  exit /b 1
)

echo Setting up SysVane (first run only) using %PY% ...
%PY% -m venv .venv
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail
echo.> ".venv\deps_v0.6"
".venv\Scripts\python.exe" -m pip install "pythonnet>=3.0.3" --quiet
if errorlevel 1 echo  (pythonnet could not be installed - detailed temperatures will be unavailable)
".venv\Scripts\python.exe" -m pip install winrt-runtime winrt-Windows.Foundation winrt-Windows.Devices.Geolocation --quiet
if errorlevel 1 echo  (Windows Location support not installed - News and weather will locate you by IP address)
echo.> ".venv\winrt_tried"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0fetch_licenses.ps1" >nul 2>&1
if not exist "vendor\lhm\LibreHardwareMonitorLib.dll" (
  echo Downloading the LibreHardwareMonitor sensor library...
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_sensors.ps1"
)

:upgrade
rem pick up packages added in newer SysVane versions (once per version)
if not exist ".venv\deps_v0.6" (
  echo Updating SysVane's packages for v0.4...
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt --quiet
  if not errorlevel 1 echo.> ".venv\deps_v0.6"
)
if not exist "licenses\lgpl-3.0.txt" powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0fetch_licenses.ps1" >nul 2>&1
if exist ".venv\winrt_tried" goto run
echo Adding Windows Location support (one time)...
".venv\Scripts\python.exe" -m pip install winrt-runtime winrt-Windows.Foundation winrt-Windows.Devices.Geolocation --quiet >nul 2>&1
echo.> ".venv\winrt_tried"

:run
start "" ".venv\Scripts\pythonw.exe" "%~dp0main.py" %*
exit /b 0

:fail
echo.
echo Setup failed. Delete the .venv folder and run this file again.
pause
exit /b 1

:findpy
for %%V in (3.13 3.12) do (
  py -%%V -c "import struct,sys; sys.exit(0 if struct.calcsize('P')==8 else 1)" >nul 2>&1 && (set "PY=py -%%V" & goto :eof)
)
python -c "import struct,sys; sys.exit(0 if struct.calcsize('P')==8 and sys.version_info>=(3,10) else 1)" >nul 2>&1 && set "PY=python"
goto :eof
