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

& $py -m pip install -q pyinstaller rapidocr==3.10.1 onnxruntime==1.32.0 opencv-python-headless==5.1.0.95
& $py assets\build_icon.py

if (Test-Path build) { Remove-Item build -Recurse -Force }
& $py -m PyInstaller --noconfirm --clean --windowed --name Cadre --icon "$root\assets\app.ico" `
    --add-data "$root\assets\app.ico;assets" --add-data "$root\assets\logo.png;assets" `
    --collect-data rapidocr --collect-submodules rapidocr --copy-metadata rapidocr `
    --exclude-module scipy --exclude-module torch --exclude-module matplotlib `
    --distpath "$root\build\dist" --workpath "$root\build\work" --specpath "$root\build" main.py
if ($LASTEXITCODE) { throw "PyInstaller a échoué" }

# lecture du texte : le décodeur vidéo d'OpenCV (40 Mo) ne sert pas, puis essai réel de l'exécutable avant de le livrer
Remove-Item "$root\build\dist\Cadre\_internal\cv2\opencv_videoio_ffmpeg*.dll" -ErrorAction SilentlyContinue
$check = "$root\build\lecture.txt"
$p = Start-Process "$root\build\dist\Cadre\Cadre.exe" -ArgumentList "--test-lecture", "`"$check`"" -PassThru
if (-not $p.WaitForExit(120000)) { $p.Kill(); throw "Lecture du texte : pas de réponse" }
$result = if (Test-Path $check) { Get-Content $check -Raw -Encoding utf8 } else { "aucun résultat" }
if ($result -ne "OK") { throw "Lecture du texte en panne : $result" }

& $iscc "$root\installer\Cadre.iss"
if ($LASTEXITCODE) { throw "Inno Setup a échoué" }
Get-ChildItem "$root\installer\Output\*.exe" | Select-Object Name, @{n = "Mo"; e = { [math]::Round($_.Length / 1MB) } }
