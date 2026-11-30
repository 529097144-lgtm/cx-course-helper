# Build standalone exe (requires Python 3.10+ and pyinstaller)
# NOTE: keep ErrorActionPreference=Continue; PyInstaller writes progress to stderr,
# which PowerShell 5.1 would otherwise turn into fatal native-command errors.
$ErrorActionPreference = "Continue"
Set-Location (Split-Path -Parent $MyInvocation.MyCommand.Path)

$py = "python"
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    if (Get-Command py -ErrorAction SilentlyContinue) { $py = "py" } else { throw "Python not found in PATH" }
}

& $py -m pip install --quiet pyinstaller
if ($LASTEXITCODE -ne 0) { throw "pip install pyinstaller failed" }

$pyArgs = @(
    "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--noconsole",
    "--name", "CXHelper",
    "--add-data", "ocr.ps1;.",
    "--add-data", "chapters_raw.json;.",
    "--add-data", "VERSION;.",
    "app.py"
)
& $py @pyArgs
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }
Write-Host "Build OK: dist\CXHelper.exe"
