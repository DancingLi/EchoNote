$ErrorActionPreference = "Stop"

$AppRoot = Split-Path -Parent $PSScriptRoot
$StageDir = Join-Path $PSScriptRoot "stage"
$DistDir = Join-Path $AppRoot "dist"

# Read version dynamically from backend/version.py
$VersionMatch = Select-String -Path (Join-Path $AppRoot "backend\version.py") -Pattern 'APP_VERSION\s*=\s*"([^"]+)"'
if (-not $VersionMatch) { throw "Could not parse APP_VERSION from backend/version.py" }
$AppVersion = $VersionMatch.Matches[0].Groups[1].Value
Write-Output "Building EchoNote Installer v$AppVersion..."

# Resolve Inno Setup ISCC.exe
$IsccCandidates = @(
    (Join-Path $PSScriptRoot "tools\innosetup\ISCC.exe"),
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 7\ISCC.exe"
)
$IsccExe = $IsccCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $IsccExe) {
    $cmd = Get-Command iscc -ErrorAction SilentlyContinue
    if ($cmd) { $IsccExe = $cmd.Source }
}
if (-not $IsccExe) { throw "Inno Setup ISCC.exe not found." }

Write-Output "=== 1. Building frontend production bundle ==="
npm --prefix (Join-Path $AppRoot "frontend") run build

Write-Output "=== 2. Building native Windows GUI EchoNote.exe launcher ==="
Push-Location (Join-Path $PSScriptRoot "launcher")
try {
    cargo build --release
} finally {
    Pop-Location
}

Write-Output "=== 3. Staging installer payload into $StageDir ==="
if (Test-Path $StageDir) { Remove-Item $StageDir -Recurse -Force }
New-Item -ItemType Directory -Force -Path $StageDir, $DistDir | Out-Null

Copy-Item (Join-Path $PSScriptRoot "launcher\target\release\EchoNote.exe") -Destination $StageDir
Copy-Item (Join-Path $AppRoot "desktop.py") -Destination $StageDir
Copy-Item (Join-Path $AppRoot "README.md") -Destination $StageDir
Copy-Item (Join-Path $AppRoot "LICENSE") -Destination $StageDir
Set-Content -Path (Join-Path $StageDir ".installed") -Value $AppVersion -Encoding ASCII

Copy-Item (Join-Path $AppRoot "assets") -Destination (Join-Path $StageDir "assets") -Recurse

$StageBackend = Join-Path $StageDir "backend"
New-Item -ItemType Directory -Force -Path $StageBackend | Out-Null
Get-ChildItem (Join-Path $AppRoot "backend") -Filter "*.py" | Copy-Item -Destination $StageBackend

Copy-Item (Join-Path $AppRoot "frontend\dist") -Destination (Join-Path $StageDir "ui") -Recurse

if (Test-Path (Join-Path $AppRoot "data\diarization_models")) {
    Copy-Item (Join-Path $AppRoot "data\diarization_models") -Destination (Join-Path $StageDir "diarization_models") -Recurse
}

$StageVendor = Join-Path $StageDir "vendor"
New-Item -ItemType Directory -Force -Path $StageVendor | Out-Null
$SitePkg = Join-Path $AppRoot ".venv\Lib\site-packages"
Get-ChildItem $SitePkg | Where-Object {
    $_.Name -notmatch '^(pip|__pycache__)' -and $_.Extension -ne '.pth'
} | ForEach-Object {
    $dest = Join-Path $StageVendor $_.Name
    if ($_.PSIsContainer) {
        Copy-Item $_.FullName -Destination $dest -Recurse
    } else {
        Copy-Item $_.FullName -Destination $dest
    }
}
Get-ChildItem $StageVendor -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

Write-Output "=== 4. Compiling Windows Installer with Inno Setup ==="
& $IsccExe "/DMyAppVersion=$AppVersion" (Join-Path $PSScriptRoot "echonote.iss")
if ($LASTEXITCODE -ne 0) { throw "ISCC failed with exit code $LASTEXITCODE" }

$Installer = Get-Item (Join-Path $DistDir "EchoNote-Setup-$AppVersion.exe")
$Hash = (Get-FileHash -Path $Installer.FullName -Algorithm SHA256).Hash.ToLower()
$ShaFile = Join-Path $DistDir "SHA256SUMS.txt"
Set-Content -Path $ShaFile -Value "$Hash  $($Installer.Name)" -Encoding ASCII

Write-Output ""
Write-Output "SUCCESS! Built installer + checksum:"
Write-Output "  Path   : $($Installer.FullName)"
Write-Output "  Size   : $([math]::Round($Installer.Length / 1MB, 2)) MB"
Write-Output "  SHA256 : $Hash"
