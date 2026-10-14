# Everything CI checks, in one command, for native Windows (Issue #219). Mirrors scripts/check.sh.
#   scripts\check.ps1            # lint + tests + strict screenshots (local UI and web viewer)
#   scripts\check.ps1 -Fast      # lint + tests only
# Needs scripts\setup-local-stack.ps1 to have been run once (portable Postgres + PostgREST + Chromium).
param([switch]$Fast)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

function Step($Title, [scriptblock]$Cmd) {
    Write-Host "==> $Title"
    & $Cmd
    if ($LASTEXITCODE -ne 0) { throw "FAILED: $Title (exit $LASTEXITCODE)" }
}

Step "ruff" { python -m ruff check . }
Step "node --check web/*.js" {
    # "web\*": -Include only filters a wildcard path (or -Recurse); on "web" it matched nothing.
    $files = Get-ChildItem web\* -Include *.js, *.mjs -File
    if (-not $files) { throw "no web/*.js files found" }
    foreach ($f in $files) {
        node --check $f.FullName
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
}
Step "makemigrations --check" { python manage.py makemigrations --check --dry-run }
$env:PW_REQUIRE_CLOUDSTACK = "1"      # a missing emulator is a failure, not a skip
# The same global random order as check.sh (Issue #312): an order dependence fails here too.
$seed = if ($env:PW_TEST_ORDER_SEED) { $env:PW_TEST_ORDER_SEED } else { "22101" }
Write-Host "Random test order seed: $seed (global)"
Step "pytest" { python -m pytest -q --random-order --random-order-bucket=global --random-order-seed=$seed }
if (-not $Fast) {
    Step "screenshots (local UI)" {
        python manage.py screenshot_ui --strict --scenarios demo empty --viewports desktop tablet mobile
    }
    Step "screenshots (web viewer)" {
        python manage.py screenshot_ui --strict --target web --out screenshots/web-viewer `
            --scenarios demo empty --viewports desktop tablet mobile
    }
}
Write-Host "All checks passed."
