param(
    [switch]$ForceApiMode
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path ".venv")) {
    python -m venv .venv
}

$python = Join-Path $PWD ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Virtualenv python not found at $python"
}

& $python -m pip install --upgrade pip
& $python -m pip install --no-build-isolation -e ".[dev]"

# Two env templates ship: .env.example (settings and keys) and
# .env.paths.example (machine path overrides). Copy each one only if its
# local file does not exist yet, so a rerun never overwrites your values.
if (-not (Test-Path ".env.paths.local") -and (Test-Path ".env.paths.example")) {
    Copy-Item ".env.paths.example" ".env.paths.local"
    Write-Host "Created .env.paths.local from .env.paths.example; edit the paths for this machine."
}
if (-not (Test-Path ".env")) {
    if (Test-Path ".env.example") {
        Copy-Item ".env.example" ".env"
        Write-Host "Created .env from .env.example; fill in your own keys and settings."
    } else {
        New-Item -ItemType File ".env" | Out-Null
        Write-Host "Created an empty .env; fill in keys by hand (config.py documents every variable)."
    }
}

if (-not $ForceApiMode) {
    $env:ANAM_USE_DIRECT_API = "false"
}

& $python -m pytest -q

Write-Host ""
Write-Host "Bootstrap complete."
if ($ForceApiMode) {
    Write-Host "Runtime preference left unchanged for direct API testing."
} else {
    Write-Host "Claude Code CLI remains the default runtime (ANAM_USE_DIRECT_API=false for this bootstrap run)."
}
