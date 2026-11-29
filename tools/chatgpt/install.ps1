$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$devkit = Join-Path $project 'artifacts/chatgpt-devkit'
$revision = '0a36fefeb913055c8c7a1a29b63d82b96b2e841a'

if (!(Test-Path -LiteralPath $devkit)) {
    git clone --no-checkout -- https://github.com/openai/sign-in-with-chatgpt-devkit.git $devkit
    if ($LASTEXITCODE -ne 0) { throw 'Download of the ChatGPT DevKit failed.' }
    git -C $devkit checkout --detach $revision
    if ($LASTEXITCODE -ne 0) { throw 'Checkout of the required ChatGPT DevKit revision failed.' }
}

if (!(Test-Path -LiteralPath (Join-Path $devkit '.git'))) {
    throw "Expected a standalone DevKit checkout at $devkit"
}
$actual = git -C $devkit rev-parse HEAD
if ($LASTEXITCODE -ne 0 -or $actual -ne $revision) {
    throw "Expected ChatGPT DevKit revision $revision at $devkit"
}
$changes = git -C $devkit status --porcelain --untracked-files=no
if ($LASTEXITCODE -ne 0 -or $changes) { throw 'The DevKit checkout has local changes.' }
Push-Location -LiteralPath $devkit
try {
    npm ci --workspace @siwc/local --include-workspace-root --ignore-scripts --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw 'DevKit dependency installation failed.' }
    npm run build --workspace @siwc/local
    if ($LASTEXITCODE -ne 0) { throw 'DevKit build failed.' }
} finally {
    Pop-Location
}
node (Join-Path $PSScriptRoot 'bridge.mjs') check
if ($LASTEXITCODE -ne 0) { throw 'DevKit or Windows credential protection check failed.' }
