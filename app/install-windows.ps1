# Installs the built 9S app for this user and adds it to the Start menu. Run it again to update.
#   powershell -ExecutionPolicy Bypass -File app\install-windows.ps1
$ErrorActionPreference = 'Stop'

$project = Split-Path $PSScriptRoot
$built = Join-Path $PSScriptRoot 'build\windows\x64\runner\Release'
$target = Join-Path $env:LOCALAPPDATA 'Programs\9S'
$settings = Join-Path $env:APPDATA '9S\settings.json'

if (-not (Test-Path "$built\9S.exe")) { throw "Build the app first: cd app; flutter build windows" }
if (Get-Process | Where-Object { $_.Path -eq "$target\9S.exe" }) {
    throw "9S is running. Right-click its icon next to the clock, choose Quit, then run this again."
}

New-Item -ItemType Directory -Force $target | Out-Null
Copy-Item "$built\*" $target -Recurse -Force

# Tell the app where the 9S project is, so it can start it. Other settings are kept.
$data = if (Test-Path $settings) { Get-Content $settings -Raw -Encoding UTF8 | ConvertFrom-Json } else { [pscustomobject]@{} }
$data | Add-Member brainFolder $project -Force
New-Item -ItemType Directory -Force (Split-Path $settings) | Out-Null
$data | ConvertTo-Json | Out-File $settings -Encoding utf8

$link = (New-Object -ComObject WScript.Shell).CreateShortcut(
    (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\9S.lnk'))
$link.TargetPath = "$target\9S.exe"
$link.WorkingDirectory = $target
$link.Description = 'Your personal assistant'
$link.Save()

Start-Process "$target\9S.exe"
Write-Host "9S is installed. Open it any time from the Start menu."
