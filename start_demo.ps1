$ErrorActionPreference = "Stop"

$repo = $PSScriptRoot
$workspace = (Resolve-Path (Join-Path $repo "..\..")).Path
$python = Join-Path $workspace ".venv\Scripts\python.exe"
$demo = Join-Path $env:LOCALAPPDATA "ProjectCRAI-Demo"
$secretFile = Join-Path $demo "secret.key"

if (-not (Test-Path -LiteralPath $python)) {
    throw "Project Python environment not found: $python"
}
if (-not (Test-Path -LiteralPath (Join-Path $repo ".env"))) {
    throw "Project .env file is missing; Gemini configuration will not be available."
}
if (Get-NetTCPConnection -LocalPort 3001 -State Listen -ErrorAction SilentlyContinue) {
    throw "Port 3001 is already in use. Close the existing demo server before starting another."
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
$env:DB_FILE = Join-Path $demo "crai.db"
$env:RESOURCE_STORAGE_DIR = $resourceDirectory
$env:PROFILE_PHOTO_DIR = $profilePhotoDirectory
$env:HOST = "127.0.0.1"
$env:PORT = "3001"
Remove-Item Env:GEMINI_API_KEY -ErrorAction SilentlyContinue
Remove-Item Env:PYTHON_DOTENV_DISABLED -ErrorAction SilentlyContinue
Remove-Item Env:FLASK_DEBUG -ErrorAction SilentlyContinue

Set-Location $repo
Write-Host "Starting the CRAI demo on http://127.0.0.1:3001"
Write-Host "Keep this PowerShell window open while people use the public link."
Write-Host "Press Ctrl+C to stop the demo."
& $python "app.py"
