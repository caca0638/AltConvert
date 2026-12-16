param(
    [ValidateSet("onefile", "portable", "installer", "all")]
    [string]$Mode = "onefile",
    [switch]$SkipShortcut
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Version = (uv run python -c "import altconvert; print(altconvert.__version__)").Trim()
if (-not $Version) {
    throw "Could not determine altconvert.__version__"
}

$running = Get-Process -Name "AltConvert" -ErrorAction SilentlyContinue
if ($running) {
    $running | Stop-Process -Force
    Start-Sleep -Milliseconds 600
}

$SpecFile = Join-Path $Root "AltConvert.spec"
$ReleaseDir = Join-Path $Root "dist\release"
New-Item -ItemType Directory -Force -Path $ReleaseDir | Out-Null
$ReleaseArtifacts = @()

if ($Mode -in @("onefile", "all")) {
    Write-Host "Building standalone onefile AltConvert.exe (v$Version)..."
    $env:ALTCONVERT_BUILD_MODE = "onefile"
    uv run pyinstaller --noconfirm $SpecFile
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
    $env:ALTCONVERT_BUILD_MODE = "onedir"
    uv run pyinstaller --noconfirm $SpecFile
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
        & $Iscc "/DMyAppVersion=$Version" (Join-Path $Root "packaging\AltConvert.iss")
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
