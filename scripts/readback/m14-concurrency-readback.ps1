#Requires -Version 5.1
<#
.SYNOPSIS
  Stage 4Q-4H-9C (task T15), hardened in 4Q-4H-9D (SECURITY-04): READ-ONLY AWS read-back for M1.4
  reserved-concurrency planning.

.DESCRIPTION
  Makes exactly six read-only AWS CLI calls. Each response is projected to an explicit field allowlist
  twice: by the AWS CLI (--query) and again here after parsing. Only allowlisted scalar fields are
  ever written; anything else (Environment, Environment.Variables, keys, tokens, ARNs with user or
  session names, code-size data) is dropped before it reaches the disk.

    1. sts get-caller-identity                    Account
    2. lambda get-account-settings                AccountLimit.ConcurrentExecutions,
                                                  AccountLimit.UnreservedConcurrentExecutions
    3. lambda get-function-concurrency  flight-parser          ReservedConcurrentExecutions
    4. lambda get-function-concurrency  flight-parser-wrapper  ReservedConcurrentExecutions
    5. lambda get-function-configuration flight-parser          FunctionName, LastModified, CodeSha256,
    6. lambda get-function-configuration flight-parser-wrapper  Handler, Runtime, MemorySize, Timeout,
                                                                Role, State, LastUpdateStatus

  Nothing is created, changed, invoked or deleted in AWS. No credentials are read, printed or stored
  by this script; the AWS CLI uses whatever credentials the owner's shell already has. Raw AWS output
  is never saved, and the AWS CLI's error stream (stderr) is discarded as it is produced: it is never
  written to any file, temporary or not, and never echoed. A failed call is reported only by its exit
  code and a safe category derived from that code (see Get-FailureCategory).

  The output is RESTRICTED (account ID, live code hashes, quota values). Keep it out of the public
  repository: it belongs in the private evidence repository as a new dated revision. The script
  refuses an -OutDir inside a folder that contains docs/PROJECT-STATE.md (the public repository) and
  an -OutDir that already contains files.

  Exit code: 0 = all six calls succeeded and passed the allowlist; 1 = any call failed or was
  rejected, or the output folder was refused.

.PARAMETER OutDir
  New or empty folder for the output. Must be outside the public repository.

.PARAMETER Region
  AWS Region (default ap-southeast-2).

.PARAMETER AwsProfile
  Optional AWS CLI profile name.

.EXAMPLE
  .\m14-concurrency-readback.ps1 -OutDir C:\evidence-staging\2026-12-28
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$OutDir,
    [ValidatePattern('^[a-z]{2}-[a-z]+-[0-9]$')][string]$Region = "ap-southeast-2",
    [ValidatePattern('^[A-Za-z0-9_.-]{0,64}$')][string]$AwsProfile = ""
)
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# PowerShell variable names are case-insensitive: every local below has a distinct name.
$fnNames = @("flight-parser", "flight-parser-wrapper")
$cfgFields = @("FunctionName", "LastModified", "CodeSha256", "Handler", "Runtime", "MemorySize", "Timeout",
               "Role", "State", "LastUpdateStatus")
# Credential-shaped text that must never be written, whatever field it arrives in.
$forbiddenPatterns = @(
    '(?i)environment', '(?i)\bvariables\b', '(?<![A-Z0-9])(AKIA|ASIA)[0-9A-Z]{16}(?![A-Z0-9])',
    '(?i)aws_secret_access_key', '(?i)secretaccesskey', '(?i)sessiontoken', '(?i)x-amz-security-token',
    '-----BEGIN [A-Z ]*PRIVATE KEY-----', '(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}', 'github_pat_[A-Za-z0-9_]{20,}',
    'sb_secret_[A-Za-z0-9]{8,}', 'eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.'
)

function Test-Forbidden([string]$text) {
    foreach ($pat in $forbiddenPatterns) { if ($text -match $pat) { return $true } }
    return $false
}

function Get-FailureCategory([int]$code) {
    # AWS CLI v2 return codes (documented); nothing from the error text is used.
    switch ($code) {
        130 { return "interrupted" }
        252 { return "invalid-command-or-parameters" }
        253 { return "cli-configuration-or-credentials-unavailable" }
        254 { return "aws-service-error" }
        255 { return "aws-cli-error" }
        default { return "aws-exit-$code" }
    }
}

function New-Projection([string[]]$fields, [string]$prefix) {
    # JMESPath multiselect hash, e.g. {FunctionName:FunctionName,Role:Role}; no spaces or quotes, so it
    # is passed to the native aws.exe unchanged by Windows PowerShell 5.1 as well.
    $pairs = @()
    foreach ($fld in $fields) { $pairs += ("{0}:{1}{0}" -f $fld, $prefix) }
    return "{" + ($pairs -join ",") + "}"
}

# ---- output folder ------------------------------------------------------------------------------
$targetDir = [System.IO.Path]::GetFullPath($OutDir).TrimEnd([char[]]@([char]92, [char]47))
$probeDir = $targetDir
while ($probeDir) {
    if (Test-Path -LiteralPath (Join-Path $probeDir "docs/PROJECT-STATE.md")) {
        Write-Error "Refusing to write RESTRICTED output inside the public repository ($probeDir). Choose a folder outside it." -ErrorAction Continue
        exit 1
    }
    $parentDir = [System.IO.Path]::GetDirectoryName($probeDir)
    if ($parentDir -eq $probeDir) { break }
    $probeDir = $parentDir
}
if (Test-Path -LiteralPath $targetDir -PathType Leaf) {
    Write-Error "-OutDir is a file: $targetDir" -ErrorAction Continue
    exit 1
}
if ((Test-Path -LiteralPath $targetDir) -and @(Get-ChildItem -LiteralPath $targetDir -Force).Count -gt 0) {
    Write-Error "-OutDir must be new or empty (it already has files): $targetDir" -ErrorAction Continue
    exit 1
}
New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
if (-not (Get-Command aws -ErrorAction SilentlyContinue)) {
    Write-Error "The AWS CLI (aws) is not on PATH." -ErrorAction Continue
    exit 1
}

# ---- the six calls, each with its field allowlist -------------------------------------------------
$callList = @(
    @{ Id = "01-sts-get-caller-identity"; Fields = @("Account")
       Argv = @("sts", "get-caller-identity", "--query", (New-Projection @("Account") ""), "--output", "json") },
    @{ Id = "02-lambda-get-account-settings"; Fields = @("ConcurrentExecutions", "UnreservedConcurrentExecutions")
       Argv = @("lambda", "get-account-settings", "--region", $Region, "--query",
                "{ConcurrentExecutions:AccountLimit.ConcurrentExecutions,UnreservedConcurrentExecutions:AccountLimit.UnreservedConcurrentExecutions}",
                "--output", "json") }
)
$seq = 3
foreach ($fn in $fnNames) {
    $callList += @{ Id = ("{0:D2}-lambda-get-function-concurrency-{1}" -f $seq, $fn); Fields = @("ReservedConcurrentExecutions")
                    Argv = @("lambda", "get-function-concurrency", "--function-name", $fn, "--region", $Region, "--query",
                             (New-Projection @("ReservedConcurrentExecutions") ""), "--output", "json") }
    $seq++
}
foreach ($fn in $fnNames) {
    $callList += @{ Id = ("{0:D2}-lambda-get-function-configuration-{1}" -f $seq, $fn); Fields = $cfgFields
                    Argv = @("lambda", "get-function-configuration", "--function-name", $fn, "--region", $Region, "--query",
                             (New-Projection $cfgFields ""), "--output", "json") }
    $seq++
}

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$prevEapVersion = $ErrorActionPreference
$ErrorActionPreference = "Continue"
$versionText = (& aws --version 2>$null | Out-String)
$ErrorActionPreference = $prevEapVersion
$cliVersion = "unknown"
if ($versionText -match '(aws-cli/[0-9][0-9A-Za-z.\-]*)') { $cliVersion = $Matches[1] }
$startedUtc = (Get-Date).ToUniversalTime().ToString("o")
$rows = @()
foreach ($call in $callList) {
    if ($call.Id -notmatch '^[0-9]{2}-[a-z0-9-]+$') { throw "unsafe output name: $($call.Id)" }
    $jsonPath = Join-Path $targetDir ($call.Id + ".json")
    if ([System.IO.Path]::GetDirectoryName([System.IO.Path]::GetFullPath($jsonPath)) -ne $targetDir) {
        throw "output path escapes the output folder: $jsonPath"
    }
    $argvFull = @($call.Argv)
    if ($AwsProfile) { $argvFull += @("--profile", $AwsProfile) }
    $callUtc = (Get-Date).ToUniversalTime().ToString("o")
    # stderr is discarded at the source (2>$null): never stored, never echoed. Windows PowerShell 5.1
    # turns redirected native stderr into a terminating error under "Stop", so Continue is used here.
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $stdoutText = & aws @argvFull 2>$null | Out-String
    $exitCode = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    $outcome = "ok"
    $sanitized = $null
    if ($null -eq $exitCode) {
        $outcome = "aws-failed:no-exit-code"
    } elseif ($exitCode -ne 0) {
        $outcome = "aws-failed:" + (Get-FailureCategory $exitCode)
    } else {
        $trimmed = "$stdoutText".Trim()
        $parsed = $null
        if ($trimmed.StartsWith("[")) {
            $outcome = "unexpected-shape"                       # checked on the text: PowerShell 7 unrolls arrays
        } else {
            # keep date strings as strings: -DateKind exists from PowerShell 7.5; 5.1 never converts them
            $cfjArgs = @{ InputObject = $trimmed }
            if ((Get-Command ConvertFrom-Json).Parameters.ContainsKey("DateKind")) { $cfjArgs["DateKind"] = "String" }
            try { $parsed = ConvertFrom-Json @cfjArgs } catch { $parsed = $null; $outcome = "unparseable-output" }
            if ($outcome -eq "ok" -and ($null -eq $parsed -or -not $trimmed.StartsWith("{"))) { $outcome = "unparseable-output" }
        }
        if ($outcome -eq "ok") {
            $kept = [ordered]@{}
            foreach ($fld in $call.Fields) {
                $prop = $parsed.PSObject.Properties[$fld]
                $val = $null
                if ($null -ne $prop) { $val = $prop.Value }
                if ($val -is [datetime]) { $val = $val.ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ss.fffZ") }   # PowerShell 7.0-7.4
                if ($null -ne $val -and -not ($val -is [string] -or $val -is [int] -or $val -is [long] -or
                                               $val -is [double] -or $val -is [decimal] -or $val -is [bool])) {
                    $outcome = "non-scalar-field:$fld"
                    break
                }
                $kept[$fld] = $val
            }
            if ($outcome -eq "ok") {
                $sanitized = ConvertTo-Json -InputObject $kept -Depth 2
                if (Test-Forbidden $sanitized) { $outcome = "credential-pattern-rejected"; $sanitized = $null }
            }
        }
    }
    if ($outcome -eq "ok") {
        [System.IO.File]::WriteAllText($jsonPath, $sanitized, $utf8NoBom)
    } else {
        Write-Warning ("{0}: {1} (exit code {2}); nothing was written for this call." -f $call.Id, $outcome, $exitCode)
    }
    $outFile = $null
    $outHash = $null
    if ($outcome -eq "ok") {
        $outFile = $call.Id + ".json"
        $outHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $jsonPath).Hash.ToLowerInvariant()
    }
    $rows += [ordered]@{
        id         = $call.Id
        command    = "aws " + ($argvFull -join " ")
        fields     = @($call.Fields)
        called_utc = $callUtc
        exit_code  = $exitCode
        outcome    = $outcome
        output     = $outFile
        sha256     = $outHash
    }
}
$summary = [ordered]@{
    schema         = "flight-readback-run/2"
    task           = "Stage 4Q-4H-9C T15 (hardened 4Q-4H-9D SECURITY-04)"
    classification = "RESTRICTED"
    region         = $Region
    started_utc    = $startedUtc
    aws_cli        = $cliVersion
    read_only      = $true
    field_allowlist = $true
    calls          = $rows
    note           = "Allowlisted fields only. Store in the private evidence repository as a new dated revision; never in the public repository."
}
$summaryText = ConvertTo-Json -InputObject $summary -Depth 5
$summaryPath = Join-Path $targetDir "00-summary.json"
[System.IO.File]::WriteAllText($summaryPath, $summaryText, $utf8NoBom)

$failed = @($rows | Where-Object { $_.outcome -ne "ok" })
Write-Host ("Read-back written to {0}: {1} calls, {2} failed or rejected. Output is RESTRICTED." -f $targetDir, $rows.Count, $failed.Count)
Write-Host ("00-summary.json SHA-256: {0}" -f (Get-FileHash -Algorithm SHA256 -LiteralPath $summaryPath).Hash.ToLowerInvariant())
if ($failed.Count -gt 0) { exit 1 }
exit 0
