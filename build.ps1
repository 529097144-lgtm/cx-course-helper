# 打包成单文件 exe（需要 Python 3.10+ 与 pyinstaller）
$ErrorActionPreference = "Stop"
$py = "python"
if (Get-Command python -ErrorAction SilentlyContinue) { $py = "python" }
elseif (Get-Command py -ErrorAction SilentlyContinue) { $py = "py" }
& $py -m pip install --quiet pyinstaller
& $py -m PyInstaller --noconfirm --clean --onefile --noconsole --name CXHelper ^
    --add-data "ocr.ps1;." --add-data "chapters_raw.json;." app.py
Write-Host "完成：dist\CXHelper.exe"
