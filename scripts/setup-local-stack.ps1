# One-time setup for running the FULL test suite on native Windows (Issue #219).
# Downloads portable PostgreSQL (EnterpriseDB zip) and PostgREST into .tools\ (git-ignored),
# then installs Playwright's Chromium. Nothing is installed system-wide.
#
#   powershell -ExecutionPolicy Bypass -File scripts\setup-local-stack.ps1
#
# Safe to re-run: existing pieces are skipped. Versions can be overridden with
# $env:PG_VERSION / $env:POSTGREST_VERSION.
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # the progress bar makes Invoke-WebRequest ~10x slower on Windows PowerShell 5.1
$Root = Split-Path -Parent $PSScriptRoot
$Tools = Join-Path $Root ".tools"
$PgVersion = if ($env:PG_VERSION) { $env:PG_VERSION } else { "16.9-1" }
$RestVersion = if ($env:POSTGREST_VERSION) { $env:POSTGREST_VERSION } else { "v12.2.3" }
New-Item -ItemType Directory -Force $Tools | Out-Null

function Get-Zip($Url, $Dest) {
    Write-Host "Downloading $Url"
    Invoke-WebRequest -Uri $Url -OutFile $Dest -UseBasicParsing
}

# --- PostgreSQL -------------------------------------------------------------------------------------------------
$Initdb = Join-Path $Tools "pgsql\bin\initdb.exe"
if (Test-Path $Initdb) {
    Write-Host "PostgreSQL already at $Tools\pgsql"
} else {
    $Zip = Join-Path $Tools "postgresql.zip"
    Get-Zip "https://get.enterprisedb.com/postgresql/postgresql-$PgVersion-windows-x64-binaries.zip" $Zip
    Expand-Archive -Path $Zip -DestinationPath $Tools -Force   # the zip contains a top-level "pgsql" folder
    Remove-Item $Zip
    if (-not (Test-Path $Initdb)) { throw "initdb.exe not found after unpacking PostgreSQL" }
}

# --- PostgREST --------------------------------------------------------------------------------------------------
$Rest = Join-Path $Tools "postgrest.exe"
if (Test-Path $Rest) {
    Write-Host "PostgREST already at $Rest"
} else {
    $Zip = Join-Path $Tools "postgrest.zip"
    Get-Zip "https://github.com/PostgREST/postgrest/releases/download/$RestVersion/postgrest-$RestVersion-windows-x64.zip" $Zip
    $Tmp = Join-Path $Tools "postgrest-unpack"
    Expand-Archive -Path $Zip -DestinationPath $Tmp -Force    # the exe sits in a nested folder (artifacts\postgrest-windows-x64)
    $Found = Get-ChildItem $Tmp -Recurse -Filter postgrest.exe | Select-Object -First 1
    if ($Found) { Move-Item $Found.FullName $Rest -Force }
    Remove-Item $Zip, $Tmp -Recurse -Force
    if (-not (Test-Path $Rest)) { throw "postgrest.exe not found after unpacking PostgREST" }
}

# --- Playwright's Chromium ---------------------------------------------------------------------------------------
Push-Location $Root
try {
    python -m playwright install chromium
} finally { Pop-Location }

Write-Host ""
Write-Host "Done. Check the stack with:  python -c ""from watcher.devtools import cloudstack; print(cloudstack.available())"""
Write-Host "Then run everything CI runs:  scripts\check.ps1"
