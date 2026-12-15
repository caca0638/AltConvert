param(
    [ValidateSet("onefile", "portable", "installer", "all")]
    [string]$Mode = "onefile",
    [switch]$SkipShortcut
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Version = (uv run python -c "import altconvert; print(altconvert.__version__)").Trim()
if (-not $Version) { $Version = "1.6.0" }

$running = Get-Process -Name "AltConvert" -ErrorAction SilentlyContinue
if ($running) {
    $running | Stop-Process -Force
    Start-Sleep -Milliseconds 600
}

$CommonArgs = @(
    "--noconfirm",
    "--windowed",
    "--name", "AltConvert",
    "--add-data", "altconvert\locales;altconvert\locales",
    "--hidden-import", "win32com.client",
    "--hidden-import", "win32gui",
    "--hidden-import", "pythoncom",
    "--hidden-import", "pywintypes",
    "--hidden-import", "pynput.keyboard._win32",
    "--hidden-import", "pynput.mouse._win32",
    "--hidden-import", "pillow_heif",
    "--hidden-import", "markdown",
    "--hidden-import", "pdf2docx",
    "--hidden-import", "docx",
    "--hidden-import", "lxml",
    "--hidden-import", "cv2",
    "--hidden-import", "PySide6.QtSvg",
    "--hidden-import", "PySide6.QtNetwork",
    "--hidden-import", "altconvert.cli",
    "--hidden-import", "altconvert.i18n",
    "--hidden-import", "altconvert.crash_report",
    "--hidden-import", "altconvert.shell_integration",
    "--hidden-import", "altconvert.ipc",
    "--hidden-import", "altconvert.engines.ocr_engine",
    "--hidden-import", "altconvert.engines.ocr_preprocess",
    "--hidden-import", "altconvert.engines.ocr_providers",
    "--hidden-import", "altconvert.engines.ocr_postprocess",
    "--hidden-import", "altconvert.engines._proc",
    "--hidden-import", "altconvert.engines.web_pdf_engine",
    "--hidden-import", "altconvert.engines.web_audio_engine",
    "--hidden-import", "altconvert.engines.pdf_tools",
    "--hidden-import", "altconvert.engines.image_tools",
    "--hidden-import", "altconvert.pipelines",
    "--hidden-import", "altconvert.watch_folder",
    "--hidden-import", "altconvert.ui.queue_table",
    "--hidden-import", "altconvert.ui.preview",
    "--hidden-import", "altconvert.ui.ocr_tab",
    "--hidden-import", "altconvert.ui.ocr_canvas",
    "--hidden-import", "altconvert.ui.screen_ocr",
    "--hidden-import", "altconvert.ui.onboarding",
    "--hidden-import", "altconvert.ui.toast",
    "--hidden-import", "altconvert.ui.tools_tab",
    "--collect-submodules", "send2trash",
    "--collect-submodules", "pdf2docx",
    "--collect-submodules", "docx",
    "--exclude-module", "PySide6.QtWebEngineCore",
    "--exclude-module", "PySide6.QtWebEngineWidgets",
    "--exclude-module", "PySide6.QtWebEngineQuick",
    "--exclude-module", "PySide6.QtPdf",
    "--exclude-module", "PySide6.QtPdfWidgets",
    "--exclude-module", "PySide6.QtQml",
    "--exclude-module", "PySide6.QtQuick",
    "--exclude-module", "PySide6.QtQuickWidgets",
    "--exclude-module", "PySide6.Qt3DCore",
    "--exclude-module", "PySide6.Qt3DRender",
    "--exclude-module", "PySide6.Qt3DInput",
    "--exclude-module", "PySide6.QtMultimedia",
    "--exclude-module", "PySide6.QtMultimediaWidgets",
    "--exclude-module", "PySide6.QtCharts",
    "--exclude-module", "PySide6.QtDesigner",
    "--exclude-module", "PySide6.QtHelp",
    "--exclude-module", "PySide6.QtLocation",
    "--exclude-module", "PySide6.QtPositioning",
    "--exclude-module", "PySide6.QtSensors",
    "--exclude-module", "PySide6.QtSerialPort",
    "--exclude-module", "PySide6.QtSql",
    "--exclude-module", "PySide6.QtTest",
    "--exclude-module", "PySide6.QtWebSockets",
    "--exclude-module", "PySide6.QtXml",
    "--exclude-module", "tkinter",
    "--exclude-module", "unittest",
    "--exclude-module", "pydoc",
    "--exclude-module", "doctest",
    "--exclude-module", "pytest",
    "--exclude-module", "matplotlib",
    "--exclude-module", "scipy"
)

if (Test-Path "$Root\assets\altconvert.ico") {
    $CommonArgs += @("--icon", "assets\altconvert.ico")
}
if (Test-Path "$Root\assets\version_info.txt") {
    $CommonArgs += @("--version-file", "assets\version_info.txt")
}

$ReleaseDir = Join-Path $Root "dist\release"
New-Item -ItemType Directory -Force -Path $ReleaseDir | Out-Null
$ReleaseArtifacts = @()

if ($Mode -in @("onefile", "all")) {
    Write-Host "Building standalone onefile AltConvert.exe (v$Version)..."
    uv run pyinstaller --onefile @CommonArgs main.py
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller onefile failed with exit code $LASTEXITCODE"
    }
    $ExeDest = Join-Path $Root "AltConvert.exe"
    Copy-Item -Path (Join-Path $Root "dist\AltConvert.exe") -Destination $ExeDest -Force

    $ReleaseExe = Join-Path $ReleaseDir "AltConvert-v$Version-win64.exe"
    Copy-Item -Path $ExeDest -Destination $ReleaseExe -Force
    $ReleaseArtifacts += $ReleaseExe

    if (-not $SkipShortcut) {
        $DesktopDir = [Environment]::GetFolderPath("Desktop")
        $ShortcutPath = Join-Path $DesktopDir "AltConvert.lnk"
        $WshShell = New-Object -ComObject WScript.Shell
        $Shortcut = $WshShell.CreateShortcut($ShortcutPath)
        $Shortcut.TargetPath = $ExeDest
        $Shortcut.WorkingDirectory = $Root
        if (Test-Path "$Root\assets\altconvert.ico") {
            $Shortcut.IconLocation = (Join-Path $Root "assets\altconvert.ico")
        } else {
            $Shortcut.IconLocation = "$ExeDest,0"
        }
        $Shortcut.Description = "AltConvert v$Version - Offline File Converter"
        $Shortcut.Save()
        Write-Host "Desktop shortcut created: $ShortcutPath"
    }
    Write-Host "Build completed: $ExeDest"
}

if ($Mode -in @("portable", "installer", "all")) {
    Write-Host "Building fast-start onedir bundle (v$Version)..."
    uv run pyinstaller --onedir @CommonArgs main.py
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller onedir failed with exit code $LASTEXITCODE"
    }
    $PortableZip = Join-Path $ReleaseDir "AltConvert-v$Version-win64-portable.zip"
    if (Test-Path $PortableZip) { Remove-Item $PortableZip -Force }
    Compress-Archive -Path (Join-Path $Root "dist\AltConvert\*") -DestinationPath $PortableZip -CompressionLevel Optimal
    $ReleaseArtifacts += $PortableZip
    Write-Host "Portable archive created: $PortableZip"
}

if ($Mode -in @("installer", "all")) {
    $Iscc = Get-Command iscc -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
    if (-not $Iscc) {
        foreach ($cand in @(
            "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
            "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
            "C:\Program Files\Inno Setup 6\ISCC.exe"
        )) {
            if (Test-Path $cand) { $Iscc = $cand; break }
        }
    }
    if ($Iscc) {
        & $Iscc (Join-Path $Root "packaging\AltConvert.iss")
        if ($LASTEXITCODE -ne 0) {
            throw "Inno Setup compilation failed with exit code $LASTEXITCODE"
        }
        $SetupExe = Join-Path $ReleaseDir "AltConvert-v$Version-win64-setup.exe"
        if (Test-Path $SetupExe) { $ReleaseArtifacts += $SetupExe }
        Write-Host "Installer created: $SetupExe"
    } else {
        Write-Warning "Inno Setup (ISCC.exe) not found; skipped installer .exe creation (portable ZIP ready)."
    }
}

if ($ReleaseArtifacts.Count -gt 0) {
    $SumsPath = Join-Path $ReleaseDir "SHA256SUMS.txt"
    $Lines = foreach ($item in $ReleaseArtifacts) {
        $hash = (Get-FileHash -Path $item -Algorithm SHA256).Hash.ToLower()
        "$hash  $(Split-Path -Leaf $item)"
    }
    $Lines | Set-Content -Path $SumsPath -Encoding UTF8
    Write-Host "Checksums written: $SumsPath"
}
