# Run against the images prepared by the coordinating build. No demo services or volumes.
param([switch]$SkipEmpty)
$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
$failed = @()
$previousNodePath = $env:NODE_PATH
$previousRunId = $env:QA_RUN_ID
$started = $false
try {
    $bundled = Join-Path $HOME '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules'
    if ((-not $env:NODE_PATH) -and (Test-Path -LiteralPath "$bundled/playwright")) {
        $env:NODE_PATH = $bundled
    }
    node -e "require('node:module').createRequire(require('node:path').resolve('qa/browser.cjs'))('playwright')"
    if ($LASTEXITCODE) { throw 'Playwright required. See qa/README.md' }
    $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    $env:QA_RUN_ID = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
    $out = "qa/runs/retest/$env:QA_RUN_ID"
    New-Item -ItemType Directory -Path $out | Out-Null
    Write-Output "Evidence directory $out"
    if (Test-Path -LiteralPath 'qa/.env.check') { ./qa/start.ps1 -Check -Stop }
    if (-not $SkipEmpty) {
        $started = $true
        ./qa/start.ps1 -Check -AdminOnly
        node qa/empty.cjs 2>&1 | Tee-Object -FilePath "$out/empty.log"
        if ($LASTEXITCODE) { $failed += 'empty' }
        ./qa/start.ps1 -Check -Stop
        $started = $false
    }
    $started = $true
    ./qa/start.ps1 -Check
    $suites = 'views','search','mobile','students','projects','meetings','protocol','draft','accounts','recovery','boundaries','concurrency'
    foreach ($suite in $suites) {
        Write-Output "Running $suite"
        node "qa/$suite.cjs" 2>&1 | Tee-Object -FilePath "$out/$suite.log"
        if ($LASTEXITCODE) { $failed += $suite }
    }
    Get-Content -Raw -Encoding utf8 qa/api.py |
        docker exec -i practicum-check-api-1 python -u - --browser 2>&1 |
        Tee-Object -FilePath "$out/api.txt"
    if ($LASTEXITCODE) { $failed += 'api' }
    Get-Content -Raw -Encoding utf8 qa/metrics.py |
        docker exec -i practicum-check-api-1 python -u - 2>&1 |
        Tee-Object -FilePath "$out/metrics.txt"
    if ($LASTEXITCODE) { $failed += 'metrics' }
    $results = [ordered]@{
        run = $env:QA_RUN_ID
        empty = -not $SkipEmpty
        suites = @($suites) + @('api', 'metrics')
        failed = @($failed)
    }
    $results | ConvertTo-Json | Set-Content -Encoding utf8 -LiteralPath "$out/summary.json"
    if ($failed.Count) { throw "Failed suites $failed. See $out" }
    Write-Output "All selected checks passed. See $out"
} finally {
    $env:NODE_PATH = $previousNodePath
    $env:QA_RUN_ID = $previousRunId
    try {
        if ($started) { ./qa/start.ps1 -Check -Stop }
    } finally {
        Pop-Location
    }
}
