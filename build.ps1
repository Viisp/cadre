# Fabrique l'exécutable (PyInstaller) puis l'installeur (Inno Setup) : installer\Output\Cadre-Setup-*.exe
# La vidéo est dans Bobine depuis déc. 2026 : Cadre ne livre plus ffmpeg ni les sous-titres.

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location $root
# caches de build (pip, PyInstaller, fichiers temporaires) sur le disque du dépôt (D chez Tom), pas sur C
$cache = Join-Path (Split-Path $root -Qualifier) "\Cache"
$env:PIP_CACHE_DIR = "$cache\pip"; $env:PYINSTALLER_CONFIG_DIR = "$cache\pyinstaller"
$env:TEMP = $env:TMP = "$cache\temp"
New-Item -ItemType Directory -Force $env:TEMP | Out-Null
$py = "$root\.venv\Scripts\python.exe"

$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
          "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 introuvable" }

& $py -m pip install -q pyinstaller
& $py assets\build_icon.py

if (Test-Path build) { Remove-Item build -Recurse -Force }
& $py -m PyInstaller --noconfirm --clean --windowed --name Cadre --icon "$root\assets\app.ico" `
    --add-data "$root\assets\app.ico;assets" --add-data "$root\assets\logo.png;assets" `
    --distpath "$root\build\dist" --workpath "$root\build\work" --specpath "$root\build" main.py
if ($LASTEXITCODE) { throw "PyInstaller a échoué" }

& $iscc "$root\installer\Cadre.iss"
if ($LASTEXITCODE) { throw "Inno Setup a échoué" }
Get-ChildItem "$root\installer\Output\*.exe" | Select-Object Name, @{n = "Mo"; e = { [math]::Round($_.Length / 1MB) } }
