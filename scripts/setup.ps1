[CmdletBinding()]
param(
    [switch]$ForceFfmpeg
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

function Get-BasePython {
    $candidates = @(
        @{ Command = 'py'; Prefix = @('-3') },
        @{ Command = 'python'; Prefix = @() }
    )
    foreach ($candidate in $candidates) {
        if (-not (Get-Command $candidate.Command -ErrorAction SilentlyContinue)) { continue }
        $prefix = @($candidate.Prefix)
        $probe = @(& $candidate.Command @prefix -c "import sys; print(sys.executable); print(sys.version_info.major); print(sys.version_info.minor)" 2>$null)
        if ($LASTEXITCODE -eq 0 -and $probe.Count -ge 3) {
            $major = 0
            $minor = 0
            if ([int]::TryParse(([string]$probe[1]).Trim(), [ref]$major) -and [int]::TryParse(([string]$probe[2]).Trim(), [ref]$minor)) {
                if ($major -gt 3 -or ($major -eq 3 -and $minor -ge 11)) {
                    return @{ Command = $candidate.Command; Prefix = $prefix; Path = ([string]$probe[0]).Trim() }
                }
            }
        }
    }
    throw 'Python 3.11 or newer is required. Install it from https://www.python.org/downloads/ and run setup.bat again.'
}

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

    Write-Host ''
    Write-Host 'Setup complete.'
    Write-Host 'Run the app: .venv\Scripts\python.exe app.py'
    Write-Host 'FFmpeg folder: vendor\ffmpeg\bin'
    exit 0
}
catch {
    Write-Host ''
    Write-Host ("Setup failed: " + $_.Exception.Message) -ForegroundColor Red
    exit 1
}
