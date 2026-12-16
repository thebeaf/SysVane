# Downloads the official licence texts that the About page shows for Qt (LGPL-3.0 / GPL-3.0),
# HidSharp (Apache-2.0), the MPL-2.0 sensor libraries and the PawnIO modules (LGPL-2.1)
# into the licenses folder. Safe to run again at any time.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$dest = Join-Path $root 'licenses'
New-Item -ItemType Directory -Force -Path $dest | Out-Null
$files = @{
    'lgpl-3.0.txt'   = 'https://www.gnu.org/licenses/lgpl-3.0.txt'
    'gpl-3.0.txt'    = 'https://www.gnu.org/licenses/gpl-3.0.txt'
    'apache-2.0.txt' = 'https://www.apache.org/licenses/LICENSE-2.0.txt'
    'mpl-2.0.txt'    = 'https://www.mozilla.org/media/MPL/2.0/index.txt'
    'lgpl-2.1.txt'   = 'https://www.gnu.org/licenses/old-licenses/lgpl-2.1.txt'
}
foreach ($name in $files.Keys) {
    try {
        Invoke-WebRequest $files[$name] -OutFile (Join-Path $dest $name) -Headers @{ 'User-Agent' = 'SysVane' } -TimeoutSec 15
        Write-Host "  saved $name"
    } catch {
        Write-Host "  couldn't download $name ($($_.Exception.Message))"
    }
}

# LibreHardwareMonitor's own licence (MPL-2.0), if its library is installed
$lhm = Join-Path $root 'vendor\lhm'
if ((Test-Path $lhm) -and -not (Test-Path (Join-Path $lhm 'LICENSE'))) {
    try {
        Invoke-WebRequest 'https://raw.githubusercontent.com/LibreHardwareMonitor/LibreHardwareMonitor/master/LICENSE' `
            -OutFile (Join-Path $lhm 'LICENSE') -Headers @{ 'User-Agent' = 'SysVane' } -TimeoutSec 15
    } catch { }
}
