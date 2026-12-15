$ErrorActionPreference = "Stop"

$repo = $PSScriptRoot
$python = Join-Path $repo ".venv\Scripts\python.exe"
$demo = Join-Path $env:LOCALAPPDATA "ProjectCRAI-Demo"
$secretFile = Join-Path $demo "secret.key"

if (-not (Test-Path -LiteralPath $python)) {
    throw "Project Python environment not found: $python"
}
if (-not (Test-Path -LiteralPath (Join-Path $repo ".env"))) {
    throw "Project .env file is missing; copy .env.example to .env first."
}
if (Get-NetTCPConnection -LocalPort 45 -State Listen -ErrorAction SilentlyContinue) {
    throw "Port 45 is already in use. Close the existing app before starting another."
}

$resourceDirectory = Join-Path $demo "resources"
$profilePhotoDirectory = Join-Path $demo "profile_photos"
New-Item -ItemType Directory -Force -Path $demo, $resourceDirectory, $profilePhotoDirectory | Out-Null

if (-not (Test-Path -LiteralPath $secretFile)) {
    $secretBytes = New-Object byte[] 48
    $randomGenerator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $randomGenerator.GetBytes($secretBytes)
    }
    finally {
        $randomGenerator.Dispose()
    }
    [System.IO.File]::WriteAllText(
        $secretFile,
        [Convert]::ToBase64String($secretBytes),
        [System.Text.Encoding]::ASCII
    )
}

$secretKey = (Get-Content -LiteralPath $secretFile -Raw).Trim()
if (-not $secretKey) {
    throw "The local demo secret file is empty: $secretFile"
}

$env:APP_ENV = "production"
$env:SECRET_KEY = $secretKey
$env:DB_ENGINE = "mysql"
$env:RESOURCE_STORAGE_DIR = $resourceDirectory
$env:PROFILE_PHOTO_DIR = $profilePhotoDirectory
$env:HOST = "127.0.0.1"
$env:PORT = "45"
Remove-Item Env:GEMINI_API_KEY -ErrorAction SilentlyContinue
Remove-Item Env:PYTHON_DOTENV_DISABLED -ErrorAction SilentlyContinue
Remove-Item Env:FLASK_DEBUG -ErrorAction SilentlyContinue

Set-Location $repo
Write-Host "Starting the CRAI app with MariaDB on http://127.0.0.1:45"
Write-Host "Keep XAMPP's MariaDB service running and this PowerShell window open."
Write-Host "Press Ctrl+C to stop the app."
& $python "app.py"
