# scripts/package_release.ps1
# =============================================================
# NeuronVault — One-Shot Windows Release Packager
# =============================================================
# Usage:
#   .\scripts\package_release.ps1
#   .\scripts\package_release.ps1 -SkipSidecar    # Skip Python build
#   .\scripts\package_release.ps1 -SkipFrontend   # Skip npm build
#   .\scripts\package_release.ps1 -DryRun         # Print steps only
#
# Requirements:
#   - Python 3.11+ with PyInstaller installed
#   - Node.js 18+ with npm
#   - Rust toolchain (cargo, rustup)
#   - Tauri CLI (installed via npm in ui/)
#   - MSVC build tools (for Windows target)
#
# Output:
#   ui\src-tauri\target\release\bundle\nsis\NeuronVault_*.exe
# =============================================================

param(
    [switch]$SkipSidecar,
    [switch]$SkipFrontend,
    [switch]$SkipTauri,
    [switch]$DryRun,
    [string]$Version = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$Root = (Get-Item $PSScriptRoot).Parent.FullName
$UI   = Join-Path $Root "ui"

function Write-Step { param([string]$Msg) Write-Host "`n[BUILD] $Msg" -ForegroundColor Cyan }
function Write-Ok   { param([string]$Msg) Write-Host "  [OK]  $Msg" -ForegroundColor Green }
function Write-Warn { param([string]$Msg) Write-Host "  [WARN] $Msg" -ForegroundColor Yellow }
function Write-Fail { param([string]$Msg) Write-Host "  [FAIL] $Msg" -ForegroundColor Red; exit 1 }

if ($DryRun) { Write-Host "[DRY RUN] No commands will be executed." -ForegroundColor Yellow }

# ── Step 1: Build Python sidecar ────────────────────────────────────────────

if (-not $SkipSidecar) {
    Write-Step "Building Python sidecar (PyInstaller)"

    if (-not $DryRun) {
        Set-Location $Root
        python scripts\build_sidecar.py
        if ($LASTEXITCODE -ne 0) { Write-Fail "build_sidecar.py failed" }
    }
    Write-Ok "Sidecar binary built"
} else {
    Write-Warn "Skipping sidecar build (--SkipSidecar)"
}

# ── Step 2: Build frontend ────────────────────────────────────────────────────

if (-not $SkipFrontend) {
    Write-Step "Building frontend (npm run build)"

    if (-not $DryRun) {
        Set-Location $UI
        npm install --silent
        npm run build
        if ($LASTEXITCODE -ne 0) { Write-Fail "npm run build failed" }
        Set-Location $Root
    }
    Write-Ok "Frontend built → ui/dist/"
} else {
    Write-Warn "Skipping frontend build (--SkipFrontend)"
}

# ── Step 3: Build Tauri NSIS installer ───────────────────────────────────────

if (-not $SkipTauri) {
    Write-Step "Building Tauri NSIS installer"

    if (-not $DryRun) {
        Set-Location $UI
        npm run tauri build
        if ($LASTEXITCODE -ne 0) { Write-Fail "tauri build failed" }
        Set-Location $Root
    }

    # Find the NSIS installer
    $NsisDir   = Join-Path $UI "src-tauri\target\release\bundle\nsis"
    $Installer = Get-ChildItem -Path $NsisDir -Filter "NeuronVault_*.exe" -ErrorAction SilentlyContinue | Select-Object -First 1

    if ($Installer) {
        Write-Ok "Installer: $($Installer.FullName)"
        Write-Host "`n  Size: $('{0:N1} MB' -f ($Installer.Length / 1MB))" -ForegroundColor White
    } else {
        Write-Warn "Installer not found in $NsisDir (may still be building)"
    }
} else {
    Write-Warn "Skipping Tauri build (--SkipTauri)"
}

# ── Done ──────────────────────────────────────────────────────────────────────

Write-Host "`n[BUILD] Package complete!" -ForegroundColor Green
Write-Host "  Installer: ui\src-tauri\target\release\bundle\nsis\" -ForegroundColor White
