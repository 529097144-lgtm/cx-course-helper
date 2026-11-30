# Windows.Media.Ocr helper: OCR an image file.
# Usage: powershell.exe -NoProfile -ExecutionPolicy Bypass -File ocr.ps1 <imagePath> [-LangTag zh-Hans-CN] [-OutFile result.txt]
#   With -OutFile: results are written as UTF-8 lines "LINE<TAB>text<TAB>x,y,wxh" (no console-encoding issues).
#   Without -OutFile: printed to stdout.
param(
  [Parameter(Mandatory=$true)][string]$Path,
  [string]$LangTag = "",
  [string]$OutFile = ""
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]

function Await($WinRtTask, $ResultType) {
  $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
  $netTask = $asTask.Invoke($null, @($WinRtTask))
  $netTask.Wait(-1) | Out-Null
  $netTask.Result
}

$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Storage.StorageFile, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Foundation, ContentType=WindowsRuntime]

if ($LangTag -ne "") {
  $lang = New-Object Windows.Globalization.Language $LangTag
  $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
} else {
  $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
if ($null -eq $engine) { Write-Output "ERR: no OCR engine for lang '$LangTag'"; exit 1 }

$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync((Resolve-Path $Path).Path)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])

$sb = New-Object System.Text.StringBuilder
foreach ($line in $result.Lines) {
  $t = ""
  $minX = 1e9; $minY = 1e9; $maxX = -1; $maxY = -1
  foreach ($w in $line.Words) {
    $t += $w.Text
    $r = $w.BoundingRect
    if ($r.X -lt $minX) { $minX = $r.X }
    if ($r.Y -lt $minY) { $minY = $r.Y }
    if (($r.X + $r.Width) -gt $maxX) { $maxX = $r.X + $r.Width }
    if (($r.Y + $r.Height) -gt $maxY) { $maxY = $r.Y + $r.Height }
  }
  $null = $sb.AppendLine(("LINE`t{0}`t{1:F0},{2:F0},{3:F0}x{4:F0}" -f $t, $minX, $minY, ($maxX-$minX), ($maxY-$minY)))
}
$null = $sb.AppendLine("ENGINE_LANG`t" + $engine.RecognizerLanguage.LanguageTag)

if ($OutFile -ne "") {
  [System.IO.File]::WriteAllText($OutFile, $sb.ToString(), (New-Object System.Text.UTF8Encoding $false))
} else {
  Write-Output $sb.ToString()
}
