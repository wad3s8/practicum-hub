# Export by default. start.ps1 uses the same revision and patch check for a clean install.
param([switch]$PrepareCheckout)
$ErrorActionPreference = 'Stop'
$revision = '833afb6472749a69c6687da55ff22f8039776d6c'
$frontend = Join-Path $PSScriptRoot 'frontend'
$patch = Join-Path $PSScriptRoot 'frontend.patch'

if ($PrepareCheckout) {
    if (Test-Path -LiteralPath $frontend) { return }
    if (-not (Test-Path -LiteralPath $patch -PathType Leaf)) {
        throw 'Missing qa/frontend.patch. Restore it before starting a clean build.'
    }
    $source = 'https://github.com/kro5s/vpike-practicum-admin.git'
} else {
    if (-not (Test-Path -LiteralPath "$frontend/.git")) {
        throw 'Export requires the Git checkout in qa/frontend.'
    }
    $source = $frontend
}

if ($env:GIT_DIR -or $env:GIT_WORK_TREE -or $env:GIT_INDEX_FILE) {
    throw 'Run this script outside a Git hook, without Git repository or index overrides.'
}
function Invoke-FrontendGit {
    git @args
    if ($LASTEXITCODE) { throw "Git failed ($LASTEXITCODE): $args" }
}

$scratch = Join-Path $PSScriptRoot "runs/frontend-$([Guid]::NewGuid().ToString('N'))"
$temp = New-Item -ItemType Directory -Path $scratch
try {
    $copy = Join-Path $temp.FullName 'client'
    Invoke-FrontendGit clone --no-checkout --quiet -- $source $copy
    Invoke-FrontendGit -C $copy checkout --quiet --detach $revision
    $candidate = Join-Path $temp.FullName 'frontend.patch'
    if ($PrepareCheckout) {
        # A Windows checkout of the backend may have converted the patch itself to CRLF.
        # Latin-1 maps bytes one-to-one, preserving binary hunks and UTF-8 filenames.
        $encoding = [Text.Encoding]::GetEncoding(28591)
        $diff = [IO.File]::ReadAllText($patch, $encoding)
        if ($diff -match '^diff --git .*\r\n') { $diff = $diff.Replace("`r`n", "`n") }
        [IO.File]::WriteAllText($candidate, $diff, $encoding)
    } else {
        # Stage the working files in the disposable clone's index. Its checkout stays pristine.
        $workTree = "--work-tree=$frontend"
        Invoke-FrontendGit -C $copy $workTree add --update
        # Allow new source and asset files only. This exclude file belongs to the clone.
        @(
            '*', '!*/', '!*.ts', '!*.tsx', '!*.js', '!*.jsx', '!*.mjs', '!*.cjs', '!*.json'
            '!*.css', '!*.scss', '!*.html', '!*.svg', '!*.png', '!*.jpg', '!*.jpeg', '!*.webp'
            '!*.gif', '!*.ico', '!*.woff', '!*.woff2', '!*.ttf'
        ) | Set-Content -Encoding ascii -LiteralPath "$copy/.git/info/exclude"
        $exclude = @('.*', '.*/**', '*.env*', 'node_modules/**', '*secret*', '*credential*', '*password*',
                     '*token*', '*api_key*', '*api-key*', '*apikey*', '*private_key*') |
            ForEach-Object { ":(exclude,icase)**/$_" }
        $paths = @('src')
        if (Test-Path -LiteralPath "$frontend/tests" -PathType Container) { $paths += 'tests' }
        Invoke-FrontendGit -C $copy $workTree add --all -- @paths @exclude
        # Git writes the bytes directly, including Unicode and binary changes, even on PS 5.
        $options = @('--binary', '--full-index', '--no-ext-diff', '--no-textconv', '--no-color',
                     '--src-prefix=a/', '--dst-prefix=b/', "--output=$candidate")
        # Keep blank context lines empty when the patch itself is tracked by Git.
        Invoke-FrontendGit -C $copy -c diff.suppressBlankEmpty=true diff --cached @options $revision
        if (-not (Get-Item -LiteralPath $candidate).Length) { throw 'No frontend changes to export.' }
    }

    Invoke-FrontendGit -C $copy apply --check -- $candidate
    Invoke-FrontendGit -C $copy apply -- $candidate
    if ($PrepareCheckout) {
        # Directory.Move fails if another process has created qa/frontend in the meantime.
        [System.IO.Directory]::Move($copy, $frontend)
    } else {
        # The applied files must match the staged snapshot before replacing the previous patch.
        Invoke-FrontendGit -C $copy diff --quiet
        Move-Item -LiteralPath $candidate -Destination $patch -Force
        Write-Output "Verified qa/frontend.patch against $revision"
    }
} finally {
    if ((Resolve-Path -LiteralPath $temp.FullName).ProviderPath -eq $scratch) {
        Remove-Item -LiteralPath $temp.FullName -Recurse -Force
    }
}
