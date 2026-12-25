param(
    [string]$ListFile,
    [string]$OutFile,
    [double]$Scale = 2.0,
    [string]$Language = "ja-JP"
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

$langObj = New-Object Windows.Globalization.Language($Language)
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($langObj)
if ($null -eq $engine) { throw "Japanese OCR unavailable. Install Windows Japanese OCR (ja-JP) or use MIT." }

$files = Get-Content -LiteralPath $ListFile -Encoding UTF8
$records = @{}
if (Test-Path -LiteralPath $OutFile) {
    foreach ($line in Get-Content -LiteralPath $OutFile -Encoding UTF8) {
        if ($line.Trim()) { $records[($line | ConvertFrom-Json).file] = $line }
    }
}
$failed = $false

foreach ($f in $files) {
    try {
        if (-not (Test-Path -LiteralPath $f)) { throw "File not found" }
        $bmp = [System.Drawing.Bitmap]::FromFile($f)
        $limit = [Windows.Media.Ocr.OcrEngine]::MaxImageDimension
        $factor = [Math]::Min($Scale, $limit / [double][Math]::Max($bmp.Width, $bmp.Height))
        $w = [int]($bmp.Width * $factor); $h = [int]($bmp.Height * $factor)
        $resized = New-Object System.Drawing.Bitmap $w, $h
        $g = [System.Drawing.Graphics]::FromImage($resized)
        $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $g.DrawImage($bmp, 0, 0, $w, $h)
        $g.Dispose(); $bmp.Dispose(); $bmp = $resized

        $rect = New-Object System.Drawing.Rectangle 0, 0, $bmp.Width, $bmp.Height
        $data = $bmp.LockBits($rect, [System.Drawing.Imaging.ImageLockMode]::ReadOnly, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
        $bytes = New-Object byte[] ($data.Stride * $bmp.Height)
        [System.Runtime.InteropServices.Marshal]::Copy($data.Scan0, $bytes, 0, $bytes.Length)
        $bmp.UnlockBits($data)

        $buf = [System.Runtime.InteropServices.WindowsRuntime.WindowsRuntimeBufferExtensions]::AsBuffer($bytes)
        $sb = [Windows.Graphics.Imaging.SoftwareBitmap]::CreateCopyFromBuffer(
            $buf, [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8, $bmp.Width, $bmp.Height,
            [Windows.Graphics.Imaging.BitmapAlphaMode]::Ignore)
        $bmp.Dispose()

        try { $result = Await ($engine.RecognizeAsync($sb)) ([Windows.Media.Ocr.OcrResult]) }
        finally { $sb.Dispose() }
        $items = @()
        foreach ($line in @($result.Lines)) {
            $ws = @($line.Words)
            $x0 = 1e9; $y0 = 1e9; $x1 = -1e9; $y1 = -1e9
            foreach ($wd in $ws) {
                $r = $wd.BoundingRect
                if ($r.X -lt $x0) { $x0 = $r.X }
                if ($r.Y -lt $y0) { $y0 = $r.Y }
                if (($r.X + $r.Width) -gt $x1) { $x1 = $r.X + $r.Width }
                if (($r.Y + $r.Height) -gt $y1) { $y1 = $r.Y + $r.Height }
            }
            if ($ws.Count -eq 0) { continue }
            $txt = ($line.Text -replace " ", "")
            $items += [pscustomobject]@{
                x = [math]::Round($x0 / $factor, 1)
                y = [math]::Round($y0 / $factor, 1)
                w = [math]::Round(($x1 - $x0) / $factor, 1)
                h = [math]::Round(($y1 - $y0) / $factor, 1)
                t = $txt
            }
        }
        $obj = [pscustomobject]@{ file = [System.IO.Path]::GetFileName($f); lines = $items }
        $records[$obj.file] = $obj | ConvertTo-Json -Compress -Depth 5
        Write-Host ("OK " + [System.IO.Path]::GetFileName($f) + " " + $items.Count)
    } catch {
        $failed = $true
        $name = [System.IO.Path]::GetFileName($f)
        $records[$name] = [pscustomobject]@{ file = $name; error = $_.Exception.Message } | ConvertTo-Json -Compress
        Write-Host ("ERR " + [System.IO.Path]::GetFileName($f) + " " + $_.Exception.Message)
    }
}
$full = [IO.Path]::GetFullPath($OutFile)
[void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($full))
$tmp = $full + "." + [guid]::NewGuid().ToString("N")
[IO.File]::WriteAllLines($tmp, [string[]]$records.Values, [Text.UTF8Encoding]::new($false))
if ([IO.File]::Exists($full)) { [IO.File]::Replace($tmp, $full, $full + ".bak") }
else { [IO.File]::Move($tmp, $full) }
if ($failed) { exit 2 }

