[CmdletBinding()]
param([string]$Python = 'python',
      [string]$OutputDirectory = (Join-Path $PSScriptRoot 'dist'))

$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $catalog = Get-Content -Raw -Encoding UTF8 'assets/catalog.json' | ConvertFrom-Json
    foreach ($item in (@($catalog.launchers) + @($catalog.apps) + @($catalog.oemClient))) {
        $parts = @($item)
        if ($item.splits) { $parts += $item.splits }
        foreach ($part in $parts) {
            $path = Join-Path 'assets' $part.file
            if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Missing APK: $path" }
            if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne $part.sha256) {
                throw "APK checksum mismatch: $path"
            }
        }
    }
    if (-not (Test-Path -LiteralPath 'tools/adb.exe')) { throw 'Missing tools/adb.exe' }
    $dist = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDirectory)
    $stage = Join-Path $dist 'iptv-toolkit'
    & $Python -m PyInstaller --noconfirm --clean --windowed --onefile --name iptv-toolkit --icon app.ico --add-data 'web;web' --collect-data webview --collect-data pythonnet --distpath $stage app.py
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
    foreach ($folder in @('assets','tools')) {
        $out = Join-Path $stage $folder
        [void][IO.Directory]::CreateDirectory($out)
        Copy-Item -Path (Join-Path $folder '*') -Destination $out -Recurse -Force
    }
    Copy-Item -LiteralPath 'README.md' -Destination $stage -Force
    $licenses = Join-Path $stage 'licenses'
    [void][IO.Directory]::CreateDirectory($licenses)
    Copy-Item -LiteralPath 'web/media/Rubik-OFL.txt' -Destination $licenses -Force
    @'
from importlib.metadata import distribution
from pathlib import Path
import shutil
import sys

destination = Path(sys.argv[1])
packages = ('pywebview', 'pythonnet', 'clr-loader', 'bottle', 'proxy-tools',
            'typing-extensions', 'cffi', 'pycparser', 'segno')
for name in packages:
    package = distribution(name)
    for file in package.files or ():
        if file.name.lower().startswith(('license', 'copying')):
            source = package.locate_file(file)
            if source.is_file():
                shutil.copyfile(source, destination / f'{name}-{file.name}')
shutil.copyfile(Path(sys.base_prefix) / 'LICENSE.txt', destination / 'Python-LICENSE.txt')
'@ | & $Python - $licenses
    if ($LASTEXITCODE -ne 0) { throw 'Could not collect runtime licenses.' }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = Join-Path $dist 'iptv-toolkit-windows-x64.zip'
    $temporary = Join-Path $dist ("archive-{0}.partial" -f [Guid]::NewGuid())
    [IO.Compression.ZipFile]::CreateFromDirectory($stage, $temporary, [IO.Compression.CompressionLevel]::Fastest, $false)
    if (Test-Path -LiteralPath $archive) {
        Move-Item -LiteralPath $temporary -Destination $archive -Force
    } else {
        [IO.File]::Move($temporary, $archive)
    }
    Get-Item -LiteralPath $archive | Select-Object FullName, Length
} finally {
    Pop-Location
}
