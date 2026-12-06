param(
    [string]$Version = "0.1.0",
    [string]$OutputDir = "dist",
    [switch]$SkipChecks
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Root

$python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not $SkipChecks) {
    if (-not (Test-Path -LiteralPath $python)) {
        throw "The virtual environment was not found. Run install.bat first."
    }
    Write-Host "Running tests..."
    & $python -m pytest -q
    if ($LASTEXITCODE -ne 0) {
        throw "Tests failed; the package was not created."
    }
    Write-Host "Running lint..."
    & $python -m ruff check .
    if ($LASTEXITCODE -ne 0) {
        throw "Lint failed; the package was not created."
    }
}

$releaseRoot = if ([System.IO.Path]::IsPathRooted($OutputDir)) {
    $OutputDir
}
else {
    Join-Path $Root $OutputDir
}
$packageName = "local-ai-studio-$Version"
$releaseDir = Join-Path $releaseRoot $packageName
$zipPath = Join-Path $releaseRoot "$packageName.zip"

if (Test-Path -LiteralPath $releaseDir) {
    Remove-Item -LiteralPath $releaseDir -Recurse -Force
}
if (Test-Path -LiteralPath $zipPath) {
    Remove-Item -LiteralPath $zipPath -Force
}
New-Item -ItemType Directory -Force -Path $releaseDir | Out-Null

$files = @(
    "app.py",
    "requirements.txt",
    "README.md",
    "start.bat",
    "install.bat",
    "install.ps1"
)
foreach ($file in $files) {
    $source = Join-Path $Root $file
    if (-not (Test-Path -LiteralPath $source)) {
        throw "Required package file is missing: $file"
    }
    Copy-Item -LiteralPath $source -Destination $releaseDir
}

$directories = @("src", "examples", "schemas", "docs")
foreach ($directory in $directories) {
    $source = Join-Path $Root $directory
    if (-not (Test-Path -LiteralPath $source)) {
        throw "Required package directory is missing: $directory"
    }
    Copy-Item -LiteralPath $source -Destination $releaseDir -Recurse
}

$streamlitDir = Join-Path $releaseDir ".streamlit"
New-Item -ItemType Directory -Force -Path $streamlitDir | Out-Null
Copy-Item -LiteralPath (Join-Path $Root ".streamlit\config.toml") `
    -Destination (Join-Path $streamlitDir "config.toml")

$configDir = Join-Path $releaseDir "config"
New-Item -ItemType Directory -Force -Path $configDir | Out-Null
Copy-Item -LiteralPath (Join-Path $Root "config\settings.example.yaml") `
    -Destination (Join-Path $configDir "settings.yaml")

Set-Content -LiteralPath (Join-Path $releaseDir "VERSION") -Value $Version -Encoding ASCII

Get-ChildItem -LiteralPath $releaseDir -Recurse -Directory -Filter "__pycache__" |
    Remove-Item -Recurse -Force
Get-ChildItem -LiteralPath $releaseDir -Recurse -File -Filter "*.pyc" |
    Remove-Item -Force

Compress-Archive -Path (Join-Path $releaseDir "*") -DestinationPath $zipPath -Force

Write-Host ""
Write-Host "Package created:"
Write-Host "  Folder: $releaseDir"
Write-Host "  Zip:    $zipPath"
