# Downloads the latest LibreHardwareMonitor release from GitHub and copies its DLLs into vendor\lhm.
# SysVane loads LibreHardwareMonitorLib.dll from there to read CPU/GPU/motherboard sensors.
# Re-run this script any time to update the library.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$dest = Join-Path $root 'vendor\lhm'
$tmp  = Join-Path $env:TEMP ("sysvane_lhm_" + [guid]::NewGuid().ToString('N'))

try {
    Write-Host 'Looking up the latest LibreHardwareMonitor release...'
    $api = @{ 'User-Agent' = 'SysVane' }
    if ($env:GITHUB_TOKEN) { $api['Authorization'] = "Bearer $($env:GITHUB_TOKEN)" }   # avoids rate limits in CI
    $rel = Invoke-RestMethod 'https://api.github.com/repos/LibreHardwareMonitor/LibreHardwareMonitor/releases/latest' `
        -Headers $api
    $zips = @($rel.assets | Where-Object { $_.name -like '*.zip' })
    if (-not $zips) { throw 'No zip asset found in the latest release.' }
    # Prefer the .NET Framework build (loads in pythonnet without a separate .NET runtime)
    $asset = $zips | Where-Object { $_.name -match 'net4|framework' } | Select-Object -First 1
    if (-not $asset) { $asset = $zips | Where-Object { $_.name -eq 'LibreHardwareMonitor.zip' } | Select-Object -First 1 }
    if (-not $asset) { $asset = $zips | Where-Object { $_.name -notmatch 'net\d{1,2}(\.|-|$)' } | Select-Object -First 1 }
    if (-not $asset) { $asset = $zips[0] }

    Write-Host "Downloading $($asset.name) ($($rel.tag_name))..."
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    $zip = Join-Path $tmp $asset.name
    Invoke-WebRequest $asset.browser_download_url -OutFile $zip -Headers @{ 'User-Agent' = 'SysVane' }
    Expand-Archive $zip -DestinationPath (Join-Path $tmp 'x') -Force

    $lib = Get-ChildItem (Join-Path $tmp 'x') -Recurse -Filter 'LibreHardwareMonitorLib.dll' | Select-Object -First 1
    if (-not $lib) { throw 'LibreHardwareMonitorLib.dll was not in the download.' }

    New-Item -ItemType Directory -Force -Path $dest | Out-Null
    Get-ChildItem $lib.DirectoryName -Filter '*.dll' | Copy-Item -Destination $dest -Force
    Get-ChildItem $lib.DirectoryName -Filter '*.json' -ErrorAction SilentlyContinue | Copy-Item -Destination $dest -Force
    Get-ChildItem $dest | Unblock-File    # remove the "downloaded from internet" mark so .NET will load them
    Set-Content (Join-Path $dest 'VERSION.txt') "$($rel.tag_name) - $($asset.name)"
    try {   # keep LibreHardwareMonitor's licence (MPL-2.0) next to its files
        Invoke-WebRequest 'https://raw.githubusercontent.com/LibreHardwareMonitor/LibreHardwareMonitor/master/LICENSE' `
            -OutFile (Join-Path $dest 'LICENSE') -Headers @{ 'User-Agent' = 'SysVane' }
    } catch { }
    Write-Host "Installed LibreHardwareMonitor $($rel.tag_name) into $dest"

    $pawn = Test-Path 'HKLM:\SYSTEM\CurrentControlSet\Services\PawnIO'
    if (-not $pawn) {
        Write-Host ''
        Write-Host 'NOTE: CPU temperatures also need the PawnIO driver. Install it from https://pawnio.eu' -ForegroundColor Yellow
        Write-Host '      and run SysVane as administrator.' -ForegroundColor Yellow
    }
}
catch {
    Write-Host "Sensor library setup failed: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'SysVane will still run, using Windows thermal zones for temperatures.'
}
finally {
    if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue }
}
