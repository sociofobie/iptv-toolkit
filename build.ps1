[CmdletBinding()]
param([string]$Python = 'python',
      [string]$OutputDirectory = (Join-Path $PSScriptRoot 'dist'),
      [switch]$OfflineArchive)

$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $catalog = Get-Content -Raw -Encoding UTF8 'assets/catalog.json' | ConvertFrom-Json
    $items = @($catalog.oemClient)
    if ($OfflineArchive) { $items += @($catalog.launchers) + @($catalog.apps) }
    foreach ($item in $items) {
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
    & $Python -m PyInstaller --noconfirm --clean --windowed --onefile --name iptv-toolkit --icon app.ico --add-data 'web;web' --add-data 'tools;tools' --add-data 'assets/catalog.json;assets' --add-data 'assets/OEMClient.apk;assets' --add-data "$licenses;licenses" --collect-data webview --collect-data pythonnet --distpath $stage app.py
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
    @'
from pathlib import Path
import json
import shutil
import sys
import tempfile
import zipfile
from updater import ARCHIVE, EXE, VERSION

stage = Path(sys.argv[1])
dist = stage.parent
with tempfile.TemporaryDirectory(dir=dist) as temp:
    archive = Path(temp) / ARCHIVE
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=1) as bundle:
        bundle.write(stage / EXE, EXE)
        bundle.writestr('VERSION', VERSION)
        for file in (Path('README.md'), Path('assets/catalog.json'), Path('assets/OEMClient.apk'), *Path('tools').glob('*')):
            if file.is_file():
                bundle.write(file, file.as_posix())
        for file in (stage / 'licenses').iterdir():
            bundle.write(file, 'licenses/' + file.name)
    archive.replace(dist / ARCHIVE)
    if sys.argv[2] == 'True':
        offline = Path(temp) / 'iptv-toolkit-offline-windows-x64.zip'
        shutil.copyfile(dist / ARCHIVE, offline)
        catalog = json.loads(Path('assets/catalog.json').read_text(encoding='utf-8-sig'))
        with zipfile.ZipFile(offline, 'a', zipfile.ZIP_DEFLATED, compresslevel=1) as bundle:
            for item in catalog['launchers'] + catalog['apps']:
                for part in (item, *item.get('splits', [])):
                    file = Path('assets') / part['file']
                    bundle.write(file, file.as_posix())
        offline.replace(dist / offline.name)
'@ | & $Python - $stage $OfflineArchive.IsPresent.ToString()
    if ($LASTEXITCODE -ne 0) { throw 'Could not package release files.' }
    Get-Item -LiteralPath (Join-Path $stage 'iptv-toolkit.exe'),(Join-Path $dist 'iptv-toolkit-windows-x64.zip') | Select-Object FullName, Length
} finally {
    Pop-Location
}
