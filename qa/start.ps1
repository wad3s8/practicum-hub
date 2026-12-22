param([switch]$Check, [switch]$Stop, [switch]$AdminOnly)
$ErrorActionPreference = 'Stop'
if ($AdminOnly -and -not $Check) { throw 'Use -AdminOnly only with -Check' }
$settings = if ($Check) { 'qa/.env.check' } else { 'qa/.env' }
$project = if ($Check) { 'practicum-check' } else { 'practicum-qa' }
$composeArgs = @('compose','--env-file',$settings,'-p',$project,'-f','compose.yaml','-f','qa/compose.yaml')
if ($Check) { $composeArgs += @('-f','qa/check.yaml') }
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    if ($Stop) {
        if ($Check) { docker @composeArgs down } else { docker @composeArgs stop }
        if ($LASTEXITCODE) { throw "Cannot stop $project" }
        return
    }
    if (-not $Check -and -not (Test-Path -LiteralPath 'qa/frontend')) {
        & "$PSScriptRoot/export-frontend.ps1" -PrepareCheckout
    }
    if (-not (Test-Path -LiteralPath $settings)) {
        function New-PracticumQaSecret {
            $bytes = New-Object byte[] 32
            $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
            try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
            return [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
        }
        @(
            "POSTGRES_DB=$($project.Replace('-','_'))"
            'POSTGRES_USER=practicum_qa'
            "POSTGRES_PASSWORD=$(New-PracticumQaSecret)"
            "JWT_SECRET=$(New-PracticumQaSecret)"
            "API_PORT=$(if ($Check) {18010} else {8010})"
            "CLIENT_PORT=$(if ($Check) {18080} else {8080})"
        ) | Set-Content -LiteralPath $settings -Encoding ascii
    }
    if ($Check) {
        docker @composeArgs up -d --no-build --wait
    } else {
        docker @composeArgs up -d --build --wait
    }
    if ($LASTEXITCODE) { throw 'Docker Compose startup failed' }
    $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    $mode = if ($AdminOnly) { 'empty' } else { 'demo' }
    Get-Content -Raw -Encoding utf8 qa/seed.py | docker @composeArgs exec -T api python - $mode
    if ($LASTEXITCODE) { throw 'QA seed failed' }
} finally {
    Pop-Location
}
