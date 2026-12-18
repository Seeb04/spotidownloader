[CmdletBinding()]
param(
    [switch]$ForceFfmpeg
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

. (Join-Path $PSScriptRoot 'setup_helpers.ps1')

try {
    $base = Get-BasePython
    $venvDir = Join-Path $root '.venv'
    $venvPython = Join-Path $venvDir 'Scripts\python.exe'

    if (-not (Test-Path -LiteralPath $venvPython)) {
        Write-Host 'Creating virtual environment in .venv ...'
        $prefix = @($base.Prefix)
        & $base.Command @prefix -m venv $venvDir
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $venvPython)) {
            throw 'Could not create the .venv virtual environment.'
        }
    }

    Write-Host 'Installing Python requirements ...'
    & $venvPython -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { throw 'Could not upgrade pip in .venv.' }
    & $venvPython -m pip install -r (Join-Path $root 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the Python requirements.' }

    $fetchArgs = @((Join-Path $root 'scripts\fetch_ffmpeg.py'))
    if ($ForceFfmpeg) { $fetchArgs += '--force' }
    & $venvPython @fetchArgs
    if ($LASTEXITCODE -ne 0) { throw 'FFmpeg could not be installed. Check your internet connection and run setup.bat again.' }

    & $venvPython (Join-Path $root 'scripts\fetch_quickjs.py')
    if ($LASTEXITCODE -ne 0) { throw 'The JavaScript runtime could not be installed. Check your internet connection and run setup.bat again.' }

    Write-Host ''
    Write-Host 'Setup complete.'
    Write-Host 'Run the app: .venv\Scripts\python.exe app.py'
    Write-Host 'FFmpeg folder: vendor\ffmpeg\bin'
    Write-Host 'JavaScript runtime folder: vendor\quickjs'
    exit 0
}
catch {
    Write-Host ''
    Write-Host ("Setup failed: " + $_.Exception.Message) -ForegroundColor Red
    exit 1
}
