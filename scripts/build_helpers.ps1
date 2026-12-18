function Test-WebView2RuntimeInstaller {
    param([Parameter(Mandatory = $true)][string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $false }
    $item = Get-Item -LiteralPath $Path
    # The offline x64 runtime installer is ~295 MB; reject partial downloads
    # or a stray online bootstrapper.
    if ($item.Length -lt 100MB) { return $false }
    $stream = $null
    try {
        $stream = [System.IO.File]::OpenRead($item.FullName)
        if ($stream.ReadByte() -ne 0x4D -or $stream.ReadByte() -ne 0x5A) { return $false }
    }
    catch {
        return $false
    }
    finally {
        if ($null -ne $stream) { $stream.Dispose() }
    }
    try {
        $signature = Get-AuthenticodeSignature -LiteralPath $item.FullName -ErrorAction Stop
        if ($signature.Status -ne 'Valid' -or $null -eq $signature.SignerCertificate) { return $false }
        return ($signature.SignerCertificate.Subject -like '*Microsoft Corporation*')
    }
    catch {
        return $false
    }
}

function Get-WebView2RuntimeInstaller {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [string]$Url = 'https://go.microsoft.com/fwlink/?linkid=2124701'
    )
    if (Test-WebView2RuntimeInstaller -Path $Path) { return }
    $directory = Split-Path -Parent $Path
    if ($directory -and -not (Test-Path -LiteralPath $directory)) {
        New-Item -ItemType Directory -Force -Path $directory | Out-Null
    }
    # Keep the .exe suffix so Authenticode validation works, and never trust a
    # partial download or an older invalid file at the final path.
    $temp = $Path + '.download.exe'
    if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Force }
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $temp
        if (-not (Test-WebView2RuntimeInstaller -Path $temp)) {
            throw 'The downloaded WebView2 runtime installer is incomplete or is not signed by Microsoft.'
        }
        Move-Item -LiteralPath $temp -Destination $Path -Force
        if (-not (Test-WebView2RuntimeInstaller -Path $Path)) {
            throw 'The WebView2 runtime installer could not be verified after moving it into place.'
        }
    }
    finally {
        if (Test-Path -LiteralPath $temp) {
            Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue
        }
    }
}
