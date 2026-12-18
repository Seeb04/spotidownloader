[CmdletBinding()]
param(
    [switch]$ForceFfmpeg
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

. (Join-Path $PSScriptRoot 'build_helpers.ps1')

function Find-Iscc {
    $cmd = Get-Command 'ISCC.exe' -ErrorAction SilentlyContinue
    if ($null -ne $cmd) { return $cmd.Source }
    $candidates = New-Object System.Collections.Generic.List[string]
    if (${env:ProgramFiles(x86)}) { $candidates.Add((Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe')) }
    if ($env:ProgramFiles) { $candidates.Add((Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe')) }
    if ($env:LOCALAPPDATA) { $candidates.Add((Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe')) }
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    return $null
}

try {
    $setupScript = Join-Path $PSScriptRoot 'setup.ps1'
    $setupArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $setupScript)
    if ($ForceFfmpeg) { $setupArgs += '-ForceFfmpeg' }
    & powershell.exe @setupArgs
    if ($LASTEXITCODE -ne 0) { throw 'setup.ps1 failed.' }

    $venvPython = Join-Path $root '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $venvPython)) { throw '.venv\Scripts\python.exe was not found after setup.' }

    Write-Host 'Installing PyInstaller into .venv ...'
    & $venvPython -m pip install --upgrade 'pyinstaller>=6.0'
    if ($LASTEXITCODE -ne 0) { throw 'Could not install PyInstaller into .venv.' }

    $versionLines = @(& $venvPython -c 'import cadence; print(cadence.__version__)')
    if ($LASTEXITCODE -ne 0 -or $versionLines.Count -eq 0) { throw 'Could not read the app version.' }
    $version = ([string]$versionLines[$versionLines.Count - 1]).Trim()
    if (-not $version) { throw 'The app version was empty.' }

    $wvDir = Join-Path $root 'vendor\webview2'
    $wvPath = Join-Path $wvDir 'MicrosoftEdgeWebView2RuntimeInstallerX64.exe'
    Write-Host 'Checking Microsoft Edge WebView2 runtime installer ...'
    Get-WebView2RuntimeInstaller -Path $wvPath
    if (-not (Test-WebView2RuntimeInstaller -Path $wvPath)) {
        throw 'The WebView2 runtime installer is missing or invalid.'
    }

    $iscc = Find-Iscc
    if (-not $iscc) {
        if (Get-Command 'winget.exe' -ErrorAction SilentlyContinue) {
            Write-Host 'Inno Setup 6 was not found. Installing it with winget ...'
            & winget.exe install --id JRSoftware.InnoSetup --exact --silent --accept-package-agreements --accept-source-agreements
            if ($LASTEXITCODE -ne 0) {
                Write-Host ("winget exited with code " + $LASTEXITCODE + "; checking standard Inno Setup locations.")
            }
            $iscc = Find-Iscc
        }
    }
    if (-not $iscc) {
        throw 'Inno Setup 6 was not found. Install it from https://jrsoftware.org/isdl.php and run build_installer.bat again.'
    }
    Write-Host ("Using Inno Setup: " + $iscc)

    Write-Host 'Building BoingBoingDownloader.exe with PyInstaller ...'
    & $venvPython -m PyInstaller 'BoingBoingDownloader.spec' --noconfirm --clean
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed.' }
    $appExe = Join-Path $root 'dist\BoingBoingDownloader.exe'
    if (-not (Test-Path -LiteralPath $appExe)) { throw 'PyInstaller did not produce dist\BoingBoingDownloader.exe.' }

    $iss = Join-Path $root 'installer\BoingBoingDownloader.iss'

    Write-Host 'Compiling installer with bundled WebView2 runtime ...'
    & $iscc "/DAppVersion=$version" '/DWithWebView2' $iss
    if ($LASTEXITCODE -ne 0) { throw 'Inno Setup compilation failed (WithWebView2).' }
    $withSetup = Join-Path $root 'dist\BoingBoingDownloader-Setup-WithWebView2.exe'
    if (-not (Test-Path -LiteralPath $withSetup)) { throw 'Inno Setup did not produce dist\BoingBoingDownloader-Setup-WithWebView2.exe.' }

    Write-Host 'Compiling installer without WebView2 runtime ...'
    & $iscc "/DAppVersion=$version" $iss
    if ($LASTEXITCODE -ne 0) { throw 'Inno Setup compilation failed (WithoutWebView2).' }
    $withoutSetup = Join-Path $root 'dist\BoingBoingDownloader-Setup-WithoutWebView2.exe'
    if (-not (Test-Path -LiteralPath $withoutSetup)) { throw 'Inno Setup did not produce dist\BoingBoingDownloader-Setup-WithoutWebView2.exe.' }

    $withMb = [math]::Round((Get-Item -LiteralPath $withSetup).Length / 1MB, 1)
    $withoutMb = [math]::Round((Get-Item -LiteralPath $withoutSetup).Length / 1MB, 1)
    Write-Host ''
    Write-Host ("Installer ready: " + $withSetup + " (" + $withMb + " MB)")
    Write-Host ("Installer ready: " + $withoutSetup + " (" + $withoutMb + " MB)")
    exit 0
}
catch {
    Write-Host ''
    Write-Host ("Build failed: " + $_.Exception.Message) -ForegroundColor Red
    exit 1
}
