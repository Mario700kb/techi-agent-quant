#Requires -Version 5.1
<#
.SYNOPSIS
    TECHI native MT5 Strategy Tester evidence collector (techi-windows-evidence-collection/1, IRE-4).

.DESCRIPTION
    Run it by hand on the Windows machine: with -Preflight BEFORE the Strategy Tester run, without it AFTER the run,
    once MT5 has closed (package revision 2 closes the terminal by itself: tester.ini ShutdownTerminal=1).

    1. Verifies every file of the package against package_manifest.json (SHA-256). Any difference: REFUSED.
    2. Finds the evidence of the run and copies it, byte for byte, into ONE ZIP file in -OutDir:
         run.json, deals.csv, ea_trades.csv (the EA's trades.csv), decisions.csv, equity.csv, equity_samples.csv
         report.htm (the Strategy Tester report), journal.log (tester agent log), tester.log (tester log)
         tester.ini, expert.set and package_manifest.json (the package files that were used)
       plus collection.json (what was found, what is MISSING and why, SHA-256 of everything, the terminal build,
       the installed EX5 and preset hashes, the price history files of the symbol) and SHA256SUMS.
    3. Anything it cannot find is listed as missing. Nothing is invented, repaired or converted.

    It refuses to collect while terminal64.exe of -DataDir or a metatester64.exe agent is still running: the
    tester writes its logs and the report until it closes. Every file is read with shared access, so a log another
    program still holds open is read, never skipped.

    It only READS the terminal folders and writes only the new ZIP in -OutDir. It makes no network call, starts
    no program, reads no account or login file, and never changes the terminal configuration. A file that holds
    a credential marker is refused and listed, never copied.

    AQ seals the ZIP into a techi-research-evidence/1 bundle (maq_api.research.windows_package seal).

.PARAMETER PackageDir
    The unpacked package folder (it contains package_manifest.json and this script).

.PARAMETER DataDir
    The terminal data folder (MT5: File > Open Data Folder).

.PARAMETER TesterRoot
    Where the tester agents keep their files. Default: %APPDATA%\MetaQuotes\Tester. <DataDir>\Tester is searched too.

.PARAMETER RunId
    The research run folder name under ...\MQL5\Files\techi_research\. Default: the newest one.

.PARAMETER OutDir
    Where the evidence ZIP is written. Default: the current folder.

.PARAMETER VerifyOnly
    Only verify the package checksums (step 1) and stop.

.PARAMETER Preflight
    Before the test: verify the package, then check -DataDir read-only and stop. Refused when MT5 is running, when
    <DataDir>\reports does not exist (the Strategy Tester does not create it and then writes no report), when a
    report of this package already exists, or when the installed EX5, preset or data files differ from the package.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\Collect-TechiEvidence.ps1 -PackageDir . -DataDir "C:\MT5-Research" -Preflight
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$PackageDir,
    [string]$DataDir = '',
    [string]$TesterRoot = '',
    [string]$RunId = '',
    [string]$OutDir = '',
    [switch]$VerifyOnly,
    [switch]$Preflight
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$CollectionFormat = 'techi-windows-evidence-collection/1'
$PackageFormat = 'techi-windows-test-package/1'
$MaxItemBytes = 32MB
$Utf8 = New-Object System.Text.UTF8Encoding($false)
# credential markers, assembled so that this file itself never contains them
$Markers = @(('PRIVATE' + ' KEY'), ('Pass' + 'word='), ('pass' + 'word='), ('techi' + '_demo'), ('auth' + '_token'))

function Stop-Refused([string]$Message) {
    Write-Host ('REFUSED: ' + $Message) -ForegroundColor Red
    exit 2
}

function Join-Parts([string[]]$Parts) {
    $path = $Parts[0]
    for ($i = 1; $i -lt $Parts.Count; $i++) { $path = Join-Path $path $Parts[$i] }
    return $path
}

function Open-Shared([string]$Path) {
    # read-only, sharing read, write and delete: MT5 keeps its logs open while it runs
    $share = [System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete
    return New-Object System.IO.FileStream($Path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, $share)
}

function Read-Bytes([string]$Path) {
    $stream = Open-Shared $Path
    try {
        $buffer = New-Object System.IO.MemoryStream
        $stream.CopyTo($buffer)
        return ,$buffer.ToArray()
    } finally { $stream.Dispose() }
}

function Get-Sha256([string]$Path) {
    $stream = Open-Shared $Path
    try {
        $hasher = [System.Security.Cryptography.SHA256]::Create()
        return [System.BitConverter]::ToString($hasher.ComputeHash($stream)).Replace('-', '').ToLowerInvariant()
    } finally { $stream.Dispose() }
}

function Test-SafeName([string]$Name) {
    if ($Name -notmatch '^[A-Za-z0-9._/-]{1,128}$') { return $false }
    if ($Name.StartsWith('/') -or $Name.Contains('..')) { return $false }
    return $true
}

function Get-Prop($Object, [string]$Name) {
    $prop = $Object.PSObject.Properties[$Name]
    if ($null -eq $prop) { return $null }
    return $prop.Value
}

function Read-Text([string]$Path) {
    # MT5 logs are UTF-16LE with a BOM; the reader detects the BOM
    $stream = Open-Shared $Path
    try {
        $reader = New-Object System.IO.StreamReader($stream, $Utf8, $true)
        return $reader.ReadToEnd()
    } finally { $stream.Dispose() }
}

function Get-RunningMt5([string]$Folder) {
    # names only, read from the process list; nothing is started or stopped
    $found = @()
    foreach ($process in @(Get-Process -Name 'terminal64', 'metatester64' -ErrorAction SilentlyContinue)) {
        $path = $null
        try { $path = $process.Path } catch { $path = $null }
        if ($process.ProcessName -eq 'metatester64') { $found += ('metatester64.exe (pid ' + $process.Id + ')') }
        elseif ($null -eq $path -or $path.StartsWith($Folder, [System.StringComparison]::OrdinalIgnoreCase)) {
            $found += ('terminal64.exe (pid ' + $process.Id + ')')
        }
    }
    return ,$found
}

function Find-Marker([string]$Path) {
    $text = Read-Text $Path
    foreach ($marker in $Markers) {
        if ($text.Contains($marker)) { return $true }
    }
    return $false
}

function Get-Newest($Items) {
    $list = @($Items | Sort-Object -Property LastWriteTimeUtc -Descending)
    if ($list.Count -eq 0) { return $null }
    return $list[0]
}

# ------------------------------------------------------------------ 1. verify the package
$PackageDir = (Resolve-Path -LiteralPath $PackageDir).Path
$manifestPath = Join-Path $PackageDir 'package_manifest.json'
if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) { Stop-Refused 'package_manifest.json not found in -PackageDir' }
$manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
if ((Get-Prop $manifest 'format') -ne $PackageFormat) { Stop-Refused ('not a ' + $PackageFormat + ' package') }
$packageId = [string](Get-Prop $manifest 'package_id')
$nonce = [string](Get-Prop $manifest 'nonce')
if ($packageId -notmatch '^[A-Za-z0-9._-]{1,64}$') { Stop-Refused 'invalid package id' }

$expected = @{}
foreach ($entry in (Get-Prop $manifest 'files').PSObject.Properties) {
    $name = [string]$entry.Name
    if (-not (Test-SafeName $name)) { Stop-Refused ('unsafe file name in the manifest: ' + $name) }
    $path = Join-Parts (@($PackageDir) + $name.Split('/'))
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { Stop-Refused ('package file missing: ' + $name) }
    $actual = Get-Sha256 $path
    if ($actual -ne [string](Get-Prop $entry.Value 'sha256')) { Stop-Refused ('package file changed: ' + $name) }
    $expected[$name] = $actual
}
Write-Host ('Package ' + $packageId + ': ' + $expected.Count + ' files verified (SHA-256).') -ForegroundColor Green
if ($VerifyOnly) { exit 0 }

if ($DataDir -eq '') { Stop-Refused '-DataDir is required (MT5: File > Open Data Folder)' }
$DataDir = (Resolve-Path -LiteralPath $DataDir).Path
$running = Get-RunningMt5 $DataDir
if ($running.Count -gt 0) {
    Stop-Refused ('MT5 is still running: ' + ($running -join ', ') + '. Wait until the test has finished and the terminal has closed, then run this again.')
}

# ------------------------------------------------------------------ preflight (before the test, read-only)
if ($Preflight) {
    $problems = @()
    $reportsDir = Join-Path $DataDir 'reports'
    if (-not (Test-Path -LiteralPath $reportsDir -PathType Container)) {
        $problems += ('the report folder does not exist: ' + $reportsDir + '. Create the folder before the test: the tester does not create it and then writes no report')
    }
    foreach ($extension in @('.htm', '.html')) {
        $old = Join-Path $reportsDir ('techi_' + $packageId + $extension)
        if (Test-Path -LiteralPath $old) { $problems += ('a report of this package already exists: ' + $old) }
    }
    foreach ($entry in (Get-Prop $manifest 'files').PSObject.Properties) {
        $installAs = Get-Prop $entry.Value 'install_as'
        if ($null -eq $installAs) { continue }
        $target = Join-Parts (@($DataDir) + ([string]$installAs).Split('\'))
        if (-not (Test-Path -LiteralPath $target -PathType Leaf)) { $problems += ('not installed: ' + $target) }
        elseif ((Get-Sha256 $target) -ne [string](Get-Prop $entry.Value 'sha256')) { $problems += ('differs from the package: ' + $target) }
    }
    if ($problems.Count -gt 0) {
        foreach ($problem in $problems) { Write-Host ('  - ' + $problem) -ForegroundColor Red }
        Stop-Refused ('preflight: ' + $problems.Count + ' problem(s); fix them before starting the test')
    }
    Write-Host ('Preflight PASS: MT5 closed; report folder ' + $reportsDir + ' exists; EX5, preset and data files installed as packaged.') -ForegroundColor Green
    Write-Host ('The report will be written to ' + (Join-Path $reportsDir ('techi_' + $packageId + '.htm')))
    exit 0
}

# ------------------------------------------------------------------ 2. locate the evidence
if ($OutDir -eq '') { $OutDir = (Get-Location).Path }
$OutDir = (Resolve-Path -LiteralPath $OutDir).Path
if ($RunId -ne '' -and $RunId -notmatch '^[A-Za-z0-9._-]{1,64}$') { Stop-Refused 'invalid -RunId' }
$spec = Get-Prop $manifest 'spec'
$expertPath = [string](Get-Prop $spec 'expert_path')
$expertName = [System.IO.Path]::GetFileNameWithoutExtension($expertPath)
$symbol = [string](Get-Prop $spec 'symbol')
$fromYear = [int]([string](Get-Prop $spec 'from_date')).Substring(0, 4)
$toText = ([string](Get-Prop $spec 'to_date')).Replace('-', '')
$toYear = [int]$toText.Substring(0, 4)
$toMonth = [int]$toText.Substring(0, 6)
$setName = 'techi_' + $packageId + '.set'

$items = [ordered]@{}
$sources = @{}
function Add-Evidence([string]$Name, [string]$Path, [string]$Label, [bool]$Required) {
    $record = [ordered]@{ status = 'missing'; required = $Required; source = $Label; sha256 = $null; bytes = $null; note = $null }
    if ($Path -eq '' -or -not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        $record.note = 'not found'
    } else {
        $size = (Get-Item -LiteralPath $Path).Length
        if ($size -gt $MaxItemBytes) {
            $record.status = 'too_large'; $record.bytes = $size; $record.note = 'larger than 32 MiB, not copied'
        } elseif (Find-Marker $Path) {
            $record.status = 'refused'; $record.note = 'holds a credential marker, not copied'
        } else {
            $record.status = 'captured'; $record.sha256 = Get-Sha256 $Path; $record.bytes = $size
            $script:sources[$Name] = $Path
        }
    }
    $script:items[$Name] = $record
}

# tester agents: %APPDATA%\MetaQuotes\Tester\<terminal id>\Agent-*\ and <DataDir>\Tester\Agent-*\
if ($TesterRoot -eq '' -and $null -ne $env:APPDATA) { $TesterRoot = Join-Parts @($env:APPDATA, 'MetaQuotes', 'Tester') }
$agents = @()
if ($TesterRoot -ne '' -and (Test-Path -LiteralPath $TesterRoot)) {
    foreach ($terminal in @(Get-ChildItem -LiteralPath $TesterRoot -Directory)) {
        $agents += @(Get-ChildItem -LiteralPath $terminal.FullName -Directory -Filter 'Agent-*')
    }
}
$localTester = Join-Path $DataDir 'Tester'
if (Test-Path -LiteralPath $localTester) { $agents += @(Get-ChildItem -LiteralPath $localTester -Directory -Filter 'Agent-*') }

$runs = @()
foreach ($agent in $agents) {
    $base = Join-Parts @($agent.FullName, 'MQL5', 'Files', 'techi_research')
    if (Test-Path -LiteralPath $base) {
        foreach ($run in @(Get-ChildItem -LiteralPath $base -Directory)) {
            if ($RunId -eq '' -or $run.Name -eq $RunId) { $runs += $run }
        }
    }
}
$runDir = Get-Newest $runs
$runLabel = 'agent/MQL5/Files/techi_research/<run>/'
$agentDir = $null
if ($null -ne $runDir) {
    $runLabel = 'agent/MQL5/Files/techi_research/' + $runDir.Name + '/'
    $agentDir = $runDir.Parent.Parent.Parent.Parent.FullName
}
foreach ($pair in @(@('run.json', 'run.json', $true), @('deals.csv', 'deals.csv', $true), @('ea_trades.csv', 'trades.csv', $true),
                    @('decisions.csv', 'decisions.csv', $false), @('equity.csv', 'equity.csv', $false),
                    @('equity_samples.csv', 'equity_samples.csv', $false))) {
    $path = ''
    if ($null -ne $runDir) { $path = Join-Path $runDir.FullName $pair[1] }
    Add-Evidence $pair[0] $path ($runLabel + $pair[1]) $pair[2]
}

# the Strategy Tester report (tester.ini Report=reports\techi_<package id>)
$report = ''
foreach ($extension in @('.htm', '.html')) {
    $candidate = Join-Parts @($DataDir, 'reports', ('techi_' + $packageId + $extension))
    if ($report -eq '' -and (Test-Path -LiteralPath $candidate -PathType Leaf)) { $report = $candidate }
}
Add-Evidence 'report.htm' $report ('data/reports/techi_' + $packageId + '.htm') $true
if ($report -eq '' -and -not (Test-Path -LiteralPath (Join-Path $DataDir 'reports') -PathType Container)) {
    $items['report.htm'].note = 'not found: the folder data/reports does not exist, so the tester wrote no report'
}

# logs that mention the expert: the agent log (journal.log) and the tester log (tester.log)
function Find-Log([string]$Folder) {
    if ($Folder -eq '' -or -not (Test-Path -LiteralPath $Folder)) { return '' }
    $hits = @()
    foreach ($log in @(Get-ChildItem -LiteralPath $Folder -File -Filter '*.log')) {
        if ((Read-Text $log.FullName).Contains($expertName)) { $hits += $log }
    }
    $newest = Get-Newest $hits
    if ($null -eq $newest) { return '' }
    return $newest.FullName
}
$agentLog = ''
if ($null -ne $agentDir) { $agentLog = Find-Log (Join-Path $agentDir 'logs') }
Add-Evidence 'journal.log' $agentLog 'agent/logs/<day>.log' $true
Add-Evidence 'tester.log' (Find-Log (Join-Path $localTester 'logs')) 'data/Tester/logs/<day>.log' $false

# the package files that were used
Add-Evidence 'tester.ini' (Join-Path $PackageDir 'tester.ini') 'package/tester.ini' $true
Add-Evidence 'expert.set' (Join-Path $PackageDir $setName) ('package/' + $setName) $false
Add-Evidence 'package_manifest.json' $manifestPath 'package/package_manifest.json' $true

# terminal build: the agent log first ("MetaTester 5 x64 build NNNN"), then the terminal log
$build = $null
$buildSource = $null
if ($agentLog -ne '') {
    $match = [regex]::Match((Read-Text $agentLog), 'build (\d{3,5})')
    if ($match.Success) { $build = [int]$match.Groups[1].Value; $buildSource = 'journal.log' }
}
if ($null -eq $build) {
    $terminalLog = Get-Newest @(Get-ChildItem -LiteralPath (Join-Path $DataDir 'logs') -File -Filter '*.log' -ErrorAction SilentlyContinue)
    if ($null -ne $terminalLog) {
        $match = [regex]::Match((Read-Text $terminalLog.FullName), 'build (\d{3,5})')
        if ($match.Success) { $build = [int]$match.Groups[1].Value; $buildSource = 'terminal log' }
    }
}

# installed EX5 and preset compared with the package
function Compare-Installed([string]$Path, [string]$Expected) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return [ordered]@{ status = 'missing'; sha256 = $null } }
    $actual = Get-Sha256 $Path
    $status = 'mismatch'
    if ($actual -eq $Expected) { $status = 'match' }
    return [ordered]@{ status = $status; sha256 = $actual }
}
$expertInstalled = Compare-Installed (Join-Parts (@($DataDir, 'MQL5', 'Experts') + $expertPath.Split('\'))) ([string](Get-Prop $manifest 'ex5_sha256'))
$setInstalled = Compare-Installed (Join-Parts @($DataDir, 'MQL5', 'Profiles', 'Tester', $setName)) ([string]$expected[$setName])

# price history files of the symbol (fingerprints only: hashed, never parsed)
$history = @()
$bases = Join-Path $DataDir 'bases'
if (Test-Path -LiteralPath $bases) {
    foreach ($server in @(Get-ChildItem -LiteralPath $bases -Directory)) {
        foreach ($kind in @('history', 'ticks')) {
            $folder = Join-Parts @($server.FullName, $kind, $symbol)
            if (-not (Test-Path -LiteralPath $folder)) { continue }
            foreach ($file in @(Get-ChildItem -LiteralPath $folder -File)) {
                $stem = [System.IO.Path]::GetFileNameWithoutExtension($file.Name)
                $keep = $false
                if ($kind -eq 'history' -and $stem -match '^\d{4}$') { $keep = ([int]$stem -ge ($fromYear - 1) -and [int]$stem -le $toYear) }
                if ($kind -eq 'ticks' -and $stem -match '^\d{6}$') { $keep = ([int]$stem -ge (($fromYear - 1) * 100 + 1) -and [int]$stem -le $toMonth) }
                if ($keep) {
                    $history += [ordered]@{ path = ('bases/' + $server.Name + '/' + $kind + '/' + $symbol + '/' + $file.Name)
                                            bytes = $file.Length; sha256 = (Get-Sha256 $file.FullName) }
                }
            }
        }
    }
}

# ------------------------------------------------------------------ 3. write the collection
$missing = @()
foreach ($name in $items.Keys) {
    if ($items[$name].status -ne 'captured') { $missing += $name }
}
if ($null -eq $build) { $missing += 'terminal_build' }
if ($history.Count -eq 0) { $missing += 'history' }
if ($expertInstalled.status -ne 'match') { $missing += 'expert_match' }

$selfHash = Get-Sha256 $PSCommandPath
$collection = [ordered]@{
    format             = $CollectionFormat
    package_id         = $packageId
    nonce              = $nonce
    collected_at       = [DateTime]::UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [System.Globalization.CultureInfo]::InvariantCulture)
    collector_sha256   = $selfHash
    powershell_version = $PSVersionTable.PSVersion.ToString()
    run_id             = $(if ($null -ne $runDir) { $runDir.Name } else { $null })
    items              = $items
    terminal           = [ordered]@{ build = $build; source = $buildSource }
    expert             = $expertInstalled
    preset             = $setInstalled
    history            = @($history)
    missing            = @($missing)
}
$collectionBytes = $Utf8.GetBytes(($collection | ConvertTo-Json -Depth 8))

$zipPath = Join-Path $OutDir ('techi-evidence-' + $packageId + '.zip')
if (Test-Path -LiteralPath $zipPath) { Stop-Refused ('the output file already exists: ' + $zipPath) }
Add-Type -AssemblyName System.IO.Compression
$sums = New-Object System.Text.StringBuilder
$stream = [System.IO.File]::Open($zipPath, [System.IO.FileMode]::CreateNew)
$zip = New-Object System.IO.Compression.ZipArchive($stream, [System.IO.Compression.ZipArchiveMode]::Create)
try {
    $payload = [ordered]@{}
    foreach ($name in $sources.Keys) { $payload[$name] = Read-Bytes $sources[$name] }
    $payload['collection.json'] = $collectionBytes
    foreach ($name in $payload.Keys) {
        $bytes = $payload[$name]
        $hash = [System.BitConverter]::ToString(([System.Security.Cryptography.SHA256]::Create()).ComputeHash($bytes)).Replace('-', '').ToLowerInvariant()
        [void]$sums.Append($hash + '  ' + $name + "`n")
        # entry names are written by hand with forward slashes (Compress-Archive in 5.1 writes backslashes)
        $entry = $zip.CreateEntry($name, [System.IO.Compression.CompressionLevel]::Optimal)
        $out = $entry.Open()
        try { $out.Write($bytes, 0, $bytes.Length) } finally { $out.Dispose() }
    }
    $sumBytes = $Utf8.GetBytes($sums.ToString())
    $entry = $zip.CreateEntry('SHA256SUMS', [System.IO.Compression.CompressionLevel]::Optimal)
    $out = $entry.Open()
    try { $out.Write($sumBytes, 0, $sumBytes.Length) } finally { $out.Dispose() }
} finally {
    $zip.Dispose()
    $stream.Dispose()
}

Write-Host ('Evidence written: ' + $zipPath)
if ($missing.Count -gt 0) {
    Write-Host ('MISSING (reported, not invented): ' + ($missing -join ', ')) -ForegroundColor Yellow
    Write-Host 'Required evidence that is missing makes AQ refuse to seal the bundle.' -ForegroundColor Yellow
}
exit 0
