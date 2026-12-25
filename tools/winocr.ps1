param(
    [string]$ImagePath,
    [double]$Scale = 1.0,
    [string]$Lang = "ja-JP"
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Runtime.WindowsRuntime

$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapPixelFormat, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapAlphaMode, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Foundation, ContentType = WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}

$bmp = [System.Drawing.Bitmap]::FromFile($ImagePath)
if ($Scale -ne 1.0) {
    $w = [int]($bmp.Width * $Scale); $h = [int]($bmp.Height * $Scale)
    $resized = New-Object System.Drawing.Bitmap $w, $h
    $g = [System.Drawing.Graphics]::FromImage($resized)
    $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $g.DrawImage($bmp, 0, 0, $w, $h)
    $g.Dispose(); $bmp.Dispose(); $bmp = $resized
}

$rect = New-Object System.Drawing.Rectangle 0, 0, $bmp.Width, $bmp.Height
$data = $bmp.LockBits($rect, [System.Drawing.Imaging.ImageLockMode]::ReadOnly, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
$bytes = New-Object byte[] ($data.Stride * $bmp.Height)
[System.Runtime.InteropServices.Marshal]::Copy($data.Scan0, $bytes, 0, $bytes.Length)
$bmp.UnlockBits($data)

$sb = [Windows.Graphics.Imaging.SoftwareBitmap]::CreateCopyFromBuffer(
    [System.Runtime.InteropServices.WindowsRuntime.WindowsRuntimeBufferExtensions]::AsBuffer($bytes),
    [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8,
    $bmp.Width, $bmp.Height,
    [Windows.Graphics.Imaging.BitmapAlphaMode]::Ignore)

$langObj = New-Object Windows.Globalization.Language($Lang)
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($langObj)
if ($null -eq $engine) { "NO ENGINE"; exit 1 }

$result = Await ($engine.RecognizeAsync($sb)) ([Windows.Media.Ocr.OcrResult])
$lines = @($result.Lines)
"LINES " + $lines.Length
foreach ($line in $lines) {
    $w0 = @($line.Words)[0]
    $r = $w0.BoundingRect
    $x = [int]$r.X; $y = [int]$r.Y; $wd = [int]$r.Width; $ht = [int]$r.Height
    $txt = ($line.Text -replace " ", "")
    "$x`t$y`t$wd`t$ht`t$txt"
}
$bmp.Dispose()



