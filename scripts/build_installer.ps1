[CmdletBinding()]
param(
    [switch]$ForceFfmpeg
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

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
    $wvPath = Join-Path $wvDir 'MicrosoftEdgeWebview2Setup.exe'
    if (-not (Test-Path -LiteralPath $wvPath) -or (Get-Item -LiteralPath $wvPath).Length -le 0) {
        New-Item -ItemType Directory -Force -Path $wvDir | Out-Null
        Write-Host 'Downloading Microsoft Edge WebView2 bootstrapper ...'
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -UseBasicParsing -Uri 'https://go.microsoft.com/fwlink/p/?LinkId=2124703' -OutFile $wvPath
        if (-not (Test-Path -LiteralPath $wvPath) -or (Get-Item -LiteralPath $wvPath).Length -le 0) {
            throw 'The WebView2 bootstrapper download failed.'
        }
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

    Write-Host 'Building NinamanDownloader.exe with PyInstaller ...'
    & $venvPython -m PyInstaller 'NinamanDownloader.spec' --noconfirm --clean
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed.' }
    $appExe = Join-Path $root 'dist\NinamanDownloader.exe'
    if (-not (Test-Path -LiteralPath $appExe)) { throw 'PyInstaller did not produce dist\NinamanDownloader.exe.' }

    Write-Host 'Compiling installer with Inno Setup ...'
    $iss = Join-Path $root 'installer\NinamanDownloader.iss'
    & $iscc "/DAppVersion=$version" $iss
    if ($LASTEXITCODE -ne 0) { throw 'Inno Setup compilation failed.' }

    $setupPath = Join-Path $root 'dist\NinamanDownloader-Setup.exe'
    if (-not (Test-Path -LiteralPath $setupPath)) { throw 'Inno Setup did not produce dist\NinamanDownloader-Setup.exe.' }
    $sizeMb = [math]::Round((Get-Item -LiteralPath $setupPath).Length / 1MB, 1)
    Write-Host ''
    Write-Host ("Installer ready: " + $setupPath + " (" + $sizeMb + " MB)")
    exit 0
}
catch {
    Write-Host ''
    Write-Host ("Build failed: " + $_.Exception.Message) -ForegroundColor Red
    exit 1
}
