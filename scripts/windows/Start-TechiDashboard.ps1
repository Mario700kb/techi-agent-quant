<#
.SYNOPSIS
    Start the TECHI backend API and dashboard on this Windows machine (single-host layout).

.DESCRIPTION
    Use this when the MT5 terminal, the gateway, the backend API and the dashboard all run on
    the same Windows PC. Start the gateway first (scripts\windows\Start-TechiGateway.ps1) in
    its own window. This script then:

      1. checks uv (and Node.js unless -Built is used), from the repository root;
      2. points the API at the local gateway (MAQ_GATEWAY_URL=http://127.0.0.1:<GatewayPort>)
         for this process only, unless MAQ_GATEWAY_URL is already set;
      3. checks MAQ_GATEWAY_TOKEN is set (the value is never printed);
      4. upgrades the dashboard database (alembic, additive migrations);
      5. starts `uv run maq-api serve` on 127.0.0.1:8000 and either the Vite dev server on
         127.0.0.1:5173 or, with -Built, serves the built dashboard from the API itself.

    It never enables paid AI analysis (MAQ_API_ENABLE_PAID_ANALYSIS is left as the operator set
    it), never binds beyond loopback, never opens a firewall port and never sends an order:
    broker writes stay locked in code.

.PARAMETER GatewayPort
    Port of the local gateway (default 8765).

.PARAMETER Built
    Build the dashboard once (npm ci + npm run build) and let maq-api serve it on port 8000.

.EXAMPLE
    .\scripts\windows\Start-TechiDashboard.ps1
    .\scripts\windows\Start-TechiDashboard.ps1 -Built
#>
[CmdletBinding()]
param(
    [int]$GatewayPort = 8765,
    [switch]$Built
)

$ErrorActionPreference = "Stop"
$repo = Resolve-Path (Join-Path $PSScriptRoot "..\..")
Set-Location $repo

function Write-Check([string]$Name, [bool]$Ok, [string]$Detail) {
    $mark = if ($Ok) { "[ OK ]" } else { "[FAIL]" }
    $color = if ($Ok) { "Green" } else { "Red" }
    Write-Host ("{0} {1}: {2}" -f $mark, $Name, $Detail) -ForegroundColor $color
    if (-not $Ok) { exit 1 }
}

Write-Check "repository" (Test-Path (Join-Path $repo "packages\maq-api")) "$repo"
$uv = Get-Command uv -ErrorAction SilentlyContinue
Write-Check "uv" ($null -ne $uv) "install from https://docs.astral.sh/uv/ if missing"
$npm = Get-Command npm -ErrorAction SilentlyContinue
Write-Check "Node.js / npm" ($null -ne $npm) "Node.js 20.19+ or 22.12+ is needed for the dashboard"

if (-not $env:MAQ_GATEWAY_URL) {
    $env:MAQ_GATEWAY_URL = "http://127.0.0.1:$GatewayPort"   # this process only
}
Write-Check "gateway URL" ($env:MAQ_GATEWAY_URL -match '^https?://') $env:MAQ_GATEWAY_URL
$tokenSet = -not [string]::IsNullOrEmpty($env:MAQ_GATEWAY_TOKEN) -and $env:MAQ_GATEWAY_TOKEN.Length -ge 16
Write-Check "gateway token" $tokenSet "MAQ_GATEWAY_TOKEN is set (value not shown)"
if ($env:MAQ_API_ENABLE_PAID_ANALYSIS -eq "1") {
    Write-Host "Note: paid AI analysis is ENABLED by the operator (each run still needs a one-time code)." -ForegroundColor Yellow
} else {
    Write-Host "Paid AI analysis is disabled (the free offline simulation is available)." -ForegroundColor Gray
}

& uv run --frozen maq-api db upgrade
if ($LASTEXITCODE -ne 0) { Write-Host "Database upgrade failed." -ForegroundColor Red; exit 1 }

if ($Built) {
    Push-Location (Join-Path $repo "dashboard")
    & npm ci
    & npm run build
    $buildExit = $LASTEXITCODE
    Pop-Location
    if ($buildExit -ne 0) { Write-Host "Dashboard build failed." -ForegroundColor Red; exit 1 }
    Write-Host "`nDashboard and API: http://127.0.0.1:8000 (Ctrl+C to stop)" -ForegroundColor Cyan
    & uv run --frozen maq-api serve --host 127.0.0.1 --port 8000
    exit $LASTEXITCODE
}

Write-Host "`nStarting maq-api on http://127.0.0.1:8000 in a new window..." -ForegroundColor Cyan
Start-Process -FilePath "uv" -ArgumentList @("run", "--frozen", "maq-api", "serve", "--host", "127.0.0.1", "--port", "8000") -WorkingDirectory $repo
Push-Location (Join-Path $repo "dashboard")
if (-not (Test-Path "node_modules")) { & npm ci }
Write-Host "Dashboard: http://127.0.0.1:5173 (Ctrl+C stops the dashboard; close the API window to stop the API)" -ForegroundColor Cyan
& npm run dev
$exitCode = $LASTEXITCODE
Pop-Location
exit $exitCode
