function Get-BasePython {
    $candidates = @(
        @{ Command = 'py'; Prefix = @('-3') },
        @{ Command = 'python'; Prefix = @() }
    )
    foreach ($candidate in $candidates) {
        if (-not (Get-Command $candidate.Command -ErrorAction SilentlyContinue)) { continue }
        $prefix = @($candidate.Prefix)
        $exitCode = 1
        $previous = $ErrorActionPreference
        try {
            # Windows PowerShell 5.1 turns redirected native stderr into a
            # terminating error while ErrorActionPreference is Stop, so probe
            # candidates under Continue and rely on the exit code instead.
            $ErrorActionPreference = 'Continue'
            $probe = @(& $candidate.Command @prefix -c "import sys; print(sys.executable); print(sys.version_info.major); print(sys.version_info.minor)" 2>$null)
            $exitCode = $LASTEXITCODE
        }
        finally {
            $ErrorActionPreference = $previous
        }
        if ($exitCode -eq 0 -and $probe.Count -ge 3) {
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
