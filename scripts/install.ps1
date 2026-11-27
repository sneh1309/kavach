# KAVACH installer: Python check -> private environment -> packages -> desktop shortcut
# -> guided setup -> optional automatic schedule. Safe to run again (it just updates).
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
Write-Host "`n=== Installing KAVACH ===`n" -ForegroundColor Cyan

# 1. Python 3.10+
$py = Get-Command python -ErrorAction SilentlyContinue
$ok = $false
if ($py) {
    $v = & python -c "import sys; print(sys.version_info >= (3,10))" 2>$null
    $ok = ($v -eq "True")
}
if (-not $ok) {
    Write-Host "Python 3.10+ not found - installing Python 3.12 (needs internet)..." -ForegroundColor Yellow
    winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}

# 2. Private environment + packages
if (-not (Test-Path ".venv")) { python -m venv .venv }
$vpy = Join-Path $root ".venv\Scripts\python.exe"
& $vpy -m pip install --upgrade pip --quiet
& $vpy -m pip install -e ".[dev]" --quiet
Write-Host "Packages installed." -ForegroundColor Green

# 3. Desktop shortcut that opens the easy menu
$desktop = [Environment]::GetFolderPath("Desktop")
$lnk = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $desktop "Kavach.lnk"))
$lnk.TargetPath = Join-Path $root ".venv\Scripts\kavach.exe"
$lnk.WorkingDirectory = $root
$lnk.Description = "Kavach trading shield"
$lnk.Save()
Write-Host "Desktop shortcut 'Kavach' created." -ForegroundColor Green

# 4. Quick self-test (no internet, no broker)
& $vpy -m pytest -q tests
if ($LASTEXITCODE -ne 0) { Write-Host "Self-test failed - please report the output above." -ForegroundColor Red; exit 1 }

# 5. Guided setup
& (Join-Path $root ".venv\Scripts\kavach.exe") setup

# 6. Optional schedule
$ans = Read-Host "Run Kavach automatically (scan, exits, weekly model update)? (y/n)"
if ($ans -like "y*") { & (Join-Path $PSScriptRoot "install_tasks.ps1") }

Write-Host "`nAll done. Double-click 'Kavach' on your desktop to start.`n" -ForegroundColor Cyan
