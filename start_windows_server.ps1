$ErrorActionPreference = "Stop"
$app = Join-Path $PSScriptRoot "app.py"
if (-not (Test-Path -LiteralPath $app)) {
    throw "app.py was not found in $PSScriptRoot"
}

$env:FILES_DIR = Join-Path $PSScriptRoot "files"
$env:LOG_URL = Read-Host "HP printer job-log URL (press Enter to skip printer log polling)"
if ($env:LOG_URL) {
    $securePassword = Read-Host "HP printer administrator password" -AsSecureString
    $passwordPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($securePassword)
    try {
        $env:PRINTER_PASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($passwordPointer)
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($passwordPointer)
    }
}

try {
    $pythonLauncher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($pythonLauncher) {
        & $pythonLauncher.Source -3 $app
    } else {
        & python.exe $app
    }
    if ($LASTEXITCODE -ne 0) {
        throw "Track Printer exited with code $LASTEXITCODE."
    }
} finally {
    Remove-Item Env:PRINTER_PASSWORD -ErrorAction SilentlyContinue
    Remove-Item Env:LOG_URL -ErrorAction SilentlyContinue
}
