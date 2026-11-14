<#
.SYNOPSIS
    Verify the Windows prerequisites and start the read-only TECHI MT5 gateway (Phase 2).

.DESCRIPTION
    Run this on the Windows x64 test machine from the repository root, with the MetaTrader 5
    terminal running and logged into a DEMO account. It:

      1. checks Windows x64, the repository, uv, Python and the MetaTrader5 package;
      2. checks MAQ_GATEWAY_TOKEN is set and long enough (the value is never printed);
      3. checks the bind address is loopback or private (never 0.0.0.0 or public);
      4. runs scripts/mt5_diagnostics.py (read-only) and STOPS if the account is not DEMO
         or the execution lock is missing (exit code 2);
      5. starts `uv run maq-gateway` (read-only; every write route answers 403).

    It does NOT open firewall ports, configure port forwarding, change MT5 settings or send
    any order. Opening a firewall rule, if needed, is a manual operator decision (see
    docs/operations/mac-windows-network.md).

.PARAMETER BindAddress
    127.0.0.1 (default: same machine / SSH tunnel), or this PC's Tailscale (100.x) or LAN address.

.PARAMETER ServerOffsetHours
    The trade server's zone minus UTC (MetaQuotes-Demo: 2 in winter, 3 in summer), or "auto"
    (default) to infer it from live ticks at start-up. On a closed market "auto" cannot infer
    it: the gateway then uses 0, reports it as unverified, and the dashboard flags quotes that
    arrive from the future. Pass the number explicitly in that case.

.PARAMETER CheckOnly
    Run every check, including the MT5 diagnostics, but do not start the gateway.

.EXAMPLE
    .\scripts\windows\Start-TechiGateway.ps1 -CheckOnly
    .\scripts\windows\Start-TechiGateway.ps1                       # offset auto-detected
    .\scripts\windows\Start-TechiGateway.ps1 -ServerOffsetHours 2
    .\scripts\windows\Start-TechiGateway.ps1 -BindAddress 100.101.102.103 -ServerOffsetHours 2
#>
[CmdletBinding()]
param(
    [string]$BindAddress = "127.0.0.1",
    [int]$Port = 8765,
    [string]$TerminalPath = $env:MAQ_TOOL__MT5__TERMINAL_PATH,
    [string]$ServerOffsetHours = "auto",
    [string]$CertFile,
    [string]$KeyFile,
    [switch]$CheckOnly
)

$ErrorActionPreference = "Stop"
$failures = New-Object System.Collections.Generic.List[string]

$offsetValue = 0.0
if ($ServerOffsetHours -ne "auto" -and -not [double]::TryParse($ServerOffsetHours, [System.Globalization.NumberStyles]::Float, [System.Globalization.CultureInfo]::InvariantCulture, [ref]$offsetValue)) {
    Write-Host "-ServerOffsetHours must be a number of hours (e.g. 2) or 'auto'." -ForegroundColor Red
    exit 2
}

function Write-Check([string]$Name, [bool]$Ok, [string]$Detail) {
    $mark = if ($Ok) { "[ OK ]" } else { "[FAIL]" }
    $color = if ($Ok) { "Green" } else { "Red" }
    Write-Host ("{0} {1}: {2}" -f $mark, $Name, $Detail) -ForegroundColor $color
    if (-not $Ok) { $failures.Add($Name) }
}

function Test-PrivateAddress([string]$Address) {
    if ($Address -in @("127.0.0.1", "localhost", "::1")) { return $true }
    $ip = $null
    if (-not [System.Net.IPAddress]::TryParse($Address, [ref]$ip)) { return $false }
    $b = $ip.GetAddressBytes()
    if ($b.Length -ne 4) { return ($b[0] -band 0xFE) -eq 0xFC }        # IPv6 ULA fc00::/7
    if ($b[0] -eq 10) { return $true }                                   # 10/8
    if ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31) { return $true }  # 172.16/12
    if ($b[0] -eq 192 -and $b[1] -eq 168) { return $true }               # 192.168/16
    if ($b[0] -eq 100 -and $b[1] -ge 64 -and $b[1] -le 127) { return $true } # Tailscale 100.64/10
    return $false
}

Write-Host "TECHI Agent Quant - read-only MT5 gateway (Phase 2: DEMO only, trading OFF)" -ForegroundColor Cyan

# 1. Platform and repository
Write-Check "Windows x64" ([Environment]::Is64BitOperatingSystem -and $env:OS -eq "Windows_NT") ([Environment]::OSVersion.VersionString)
$repo = (Get-Location).Path
Write-Check "repository root" (Test-Path (Join-Path $repo "config\execution_config.yaml")) $repo

# 2. Tooling
$uv = Get-Command uv -ErrorAction SilentlyContinue
Write-Check "uv" ($null -ne $uv) $(if ($uv) { (& uv --version) } else { "install: powershell -ExecutionPolicy ByPass -c `"irm https://astral.sh/uv/install.ps1 | iex`"" })
if ($uv) {
    $py = & uv run --frozen python -c "import sys; print(sys.version.split()[0])" 2>$null
    Write-Check "Python (uv)" ($LASTEXITCODE -eq 0) $(if ($py) { $py } else { "run: uv sync" })
    $mt5 = & uv run --frozen python -c "import MetaTrader5 as m; print(m.__version__)" 2>$null
    Write-Check "MetaTrader5 package" ($LASTEXITCODE -eq 0) $(if ($mt5) { $mt5 } else { "run: uv sync (installs it on Windows)" })
}

# 3. Token (never printed)
$token = $env:MAQ_GATEWAY_TOKEN
$tokenOk = -not [string]::IsNullOrEmpty($token) -and $token.Length -ge 16
Write-Check "MAQ_GATEWAY_TOKEN" $tokenOk $(if ($tokenOk) { "set ($($token.Length) characters; value not shown)" } else { "set a random value of 32+ characters (see the runbook); open a new terminal after setx" })
if ($tokenOk -and $token.Length -lt 32) { Write-Host "       note: 32+ characters recommended" -ForegroundColor Yellow }

# 4. Terminal path and bind address
Write-Check "MT5 terminal path" ([bool]$TerminalPath -and (Test-Path $TerminalPath)) $(if ($TerminalPath) { $TerminalPath } else { "set MAQ_TOOL__MT5__TERMINAL_PATH or pass -TerminalPath" })
Write-Check "bind address" (Test-PrivateAddress $BindAddress) "$BindAddress (loopback or private only; never 0.0.0.0 or public)"
if (($CertFile -and -not $KeyFile) -or ($KeyFile -and -not $CertFile)) { Write-Check "TLS files" $false "-CertFile and -KeyFile go together" }
if ($BindAddress -notin @("127.0.0.1", "localhost", "::1") -and -not $CertFile -and -not $BindAddress.StartsWith("100.")) {
    Write-Host "       warning: plain HTTP on a LAN is unencrypted; prefer Tailscale, an SSH tunnel or -CertFile/-KeyFile" -ForegroundColor Yellow
}

if ($failures.Count -gt 0) {
    Write-Host ("`n{0} check(s) failed: {1}. Fix them and run again." -f $failures.Count, ($failures -join ", ")) -ForegroundColor Red
    exit 1
}

# 5. Read-only MT5 diagnostics (DEMO account, execution lock, quotes)
New-Item -ItemType Directory -Force -Path (Join-Path $repo "reports") | Out-Null
& uv run --frozen python scripts/mt5_diagnostics.py --terminal $TerminalPath --symbols XAUUSD EURUSD GBPUSD --json reports/mt5_diag.json
$diag = $LASTEXITCODE
if ($diag -eq 2) {
    Write-Host "`nSTOP: the account is not DEMO or the execution lock is missing. The gateway will not start." -ForegroundColor Red
    exit 2
}
if ($diag -ne 0) { Write-Host "`nSome diagnostics failed (see above; a closed market makes quotes STALE). Continuing is allowed for DEMO accounts." -ForegroundColor Yellow }

if ($CheckOnly) {
    Write-Host "`nAll prerequisite checks passed (-CheckOnly: gateway not started)." -ForegroundColor Green
    exit 0
}

# 6. Start the read-only gateway (it re-checks DEMO-only and the bind address itself)
$gatewayArgs = @("run", "--frozen", "maq-gateway", "--host", $BindAddress, "--port", "$Port", "--server-offset-hours", "$ServerOffsetHours", "--terminal", $TerminalPath)
if ($CertFile) { $gatewayArgs += @("--ssl-certfile", $CertFile, "--ssl-keyfile", $KeyFile) }
Write-Host "`nStarting the read-only gateway on ${BindAddress}:$Port (Ctrl+C to stop)..." -ForegroundColor Cyan
& uv @gatewayArgs
exit $LASTEXITCODE
