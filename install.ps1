param()

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root

$venvPython = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $venvPython)) {
    Write-Host "Creating .venv..."
    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3.12 -m venv .venv
        if ($LASTEXITCODE -ne 0) {
            throw "Could not create the virtual environment. Install Python 3.12 and try again."
        }
    }
    elseif (Get-Command python -ErrorAction SilentlyContinue) {
        & python -m venv .venv
        if ($LASTEXITCODE -ne 0) {
            throw "Could not create the virtual environment. Install Python 3.12 and try again."
        }
    }
    else {
        throw "Python was not found. Install Python 3.12, then run install.bat again."
    }
}

if (-not (Test-Path -LiteralPath $venvPython)) {
    throw "The virtual environment was not created correctly."
}

if (-not (Test-Path -LiteralPath (Join-Path $Root "config\settings.yaml"))) {
    $configDir = Join-Path $Root "config"
    New-Item -ItemType Directory -Force -Path $configDir | Out-Null
    $example = Join-Path $Root "config\settings.example.yaml"
    if (Test-Path -LiteralPath $example) {
        Copy-Item -LiteralPath $example -Destination (Join-Path $configDir "settings.yaml")
    }
}

Write-Host "Installing Python dependencies..."
& $venvPython -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) {
    throw "Dependency installation failed. Check your network connection and try again."
}

Write-Host ""
Write-Host "Installation complete."
Write-Host "Run start.bat to launch Local AI Studio."
Write-Host "FFmpeg and ffprobe must be on PATH for the Assembly page."
