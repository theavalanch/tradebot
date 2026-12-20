$ErrorActionPreference = "Continue"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$EnvFile = Join-Path $RepoRoot "backend\.env"
$LogDir = Join-Path $RepoRoot "backend\logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

$UvicornLog = Join-Path $LogDir "uvicorn.log"
$TunnelLog = Join-Path $LogDir "tunnel.log"

# 1. Start FastAPI + MT5 Worker + Neon PostgreSQL
if (-not (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue)) {
    Start-Process -FilePath $VenvPython `
        -ArgumentList "-m uvicorn app.main:app --app-dir backend --env-file `"$EnvFile`" --host 0.0.0.0 --port 8000" `
        -WorkingDirectory $RepoRoot `
        -WindowStyle Hidden `
        -RedirectStandardOutput $UvicornLog `
        -RedirectStandardError (Join-Path $LogDir "uvicorn.err.log")
    Start-Sleep -Seconds 3
}

# 2. Expose HTTPS endpoint (uses cloudflared if installed, otherwise localhost.run SSH tunnel)
$CloudflaredPath = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source
if (-not $CloudflaredPath) {
    $CloudflaredPath = @("C:\Program Files (x86)\cloudflared\cloudflared.exe", "C:\Program Files\cloudflared\cloudflared.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if ($CloudflaredPath) {
    $TunnelToken = $env:CLOUDFLARE_TUNNEL_TOKEN
    if ($TunnelToken) {
        Start-Process -FilePath $CloudflaredPath -ArgumentList "tunnel run --token $TunnelToken" -WindowStyle Hidden -RedirectStandardOutput $TunnelLog -RedirectStandardError (Join-Path $LogDir "tunnel.err.log")
    } else {
        Start-Process -FilePath $CloudflaredPath -ArgumentList "tunnel --url http://127.0.0.1:8000" -WindowStyle Hidden -RedirectStandardOutput $TunnelLog -RedirectStandardError (Join-Path $LogDir "tunnel.err.log")
    }
} else {
    Start-Process -FilePath "ssh.exe" `
        -ArgumentList "-o StrictHostKeyChecking=no -o ServerAliveInterval=30 -R 80:127.0.0.1:8000 nokey@localhost.run" `
        -WindowStyle Hidden `
        -RedirectStandardOutput $TunnelLog `
        -RedirectStandardError (Join-Path $LogDir "tunnel.err.log")
}

Write-Host "Acebot backend + HTTPS tunnel started. Check logs in $LogDir"
