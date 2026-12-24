<#
.SYNOPSIS
One-command bootstrap for Acebot Backend + MT5 Worker + Cloudflare Tunnel on a Windows Server VPS.
#>
param(
    [string]$DatabaseUrl = "",
    [string]$CloudflareToken = "",
    [string]$AllowedOrigins = "https://tradebot-ix86.netlify.app",
    [string]$JwtSecret = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $RepoRoot

Write-Host "=== Acebot Windows VPS Setup ===" -ForegroundColor Cyan

# 1. Ensure Python venv & dependencies
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating Python virtual environment..."
    python -m venv .venv
}
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt

# 2. Configure backend/.env
$EnvPath = Join-Path $RepoRoot "backend\.env"
if (-not (Test-Path $EnvPath)) {
    Copy-Item (Join-Path $RepoRoot "backend\.env.example") $EnvPath
}

if (-not $DatabaseUrl) {
    $DatabaseUrl = Read-Host "Enter your Neon PostgreSQL DATABASE_URL"
}
if (-not $JwtSecret) {
    $JwtSecret = -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 40 | ForEach-Object { [char]$_ })
}

$EnvContent = Get-Content $EnvPath
$EnvContent = $EnvContent -replace "^DATABASE_URL=.*", "DATABASE_URL=$DatabaseUrl"
$EnvContent = $EnvContent -replace "^JWT_SECRET_KEY=.*", "JWT_SECRET_KEY=$JwtSecret"
$EnvContent = $EnvContent -replace "^ALLOWED_ORIGINS=.*", "ALLOWED_ORIGINS=$AllowedOrigins"
Set-Content -Path $EnvPath -Value $EnvContent -Encoding UTF8

# 3. Run Alembic migrations
Write-Host "Applying database migrations..."
Push-Location backend
..\.venv\Scripts\python.exe -m alembic upgrade head
Pop-Location

# 4. Install cloudflared if missing and save tunnel token
$CfFound = (Get-Command cloudflared -ErrorAction SilentlyContinue) -or (Test-Path "C:\Program Files (x86)\cloudflared\cloudflared.exe") -or (Test-Path "C:\Program Files\cloudflared\cloudflared.exe")
if (-not $CfFound) {
    Write-Host "Installing cloudflared via winget..."
    winget install --id Cloudflare.cloudflared -e --accept-package-agreements --accept-source-agreements
}

if ($CloudflareToken) {
    [Environment]::SetEnvironmentVariable("CLOUDFLARE_TUNNEL_TOKEN", $CloudflareToken, "User")
    $env:CLOUDFLARE_TUNNEL_TOKEN = $CloudflareToken
}

# 5. Open Windows Firewall for port 8000 (optional local/LAN access)
netsh advfirewall firewall add rule name="Acebot FastAPI 8000" dir=in action=allow protocol=TCP localport=8000 | Out-Null

# 6. Register auto-start on login and start server + tunnel now
& (Join-Path $PSScriptRoot "install_autostart_task.ps1")
& (Join-Path $PSScriptRoot "start_acebot_server.ps1")

Write-Host "Acebot Windows VPS setup complete! Ensure 64-bit MetaTrader 5 is installed and logged in with Algo Trading enabled." -ForegroundColor Green
