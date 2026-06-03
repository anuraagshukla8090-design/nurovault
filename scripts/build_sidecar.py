"""
NeuronVault — PyInstaller Sidecar Build Script
===============================================
Builds the FastAPI backend into a self-contained Windows executable
for use as a Tauri sidecar.

Output: ui/src-tauri/binaries/neuronvault-server-x86_64-pc-windows-msvc.exe

Tauri's sidecar naming convention requires the Rust target triple suffix
so Tauri knows which binary to bundle for each target platform:
  - Windows x86_64: neuronvault-server-x86_64-pc-windows-msvc.exe
  - macOS arm64:    neuronvault-server-aarch64-apple-darwin
  - macOS x86_64:   neuronvault-server-x86_64-apple-darwin
  - Linux x86_64:   neuronvault-server-x86_64-unknown-linux-gnu

Usage:
    python scripts/build_sidecar.py                  # Build for current platform
    python scripts/build_sidecar.py --clean          # Clean dist/ first
    python scripts/build_sidecar.py --onefile        # Single-file exe (default)
    python scripts/build_sidecar.py --onedir         # Directory output (faster startup)

Requirements:
    pip install pyinstaller

Why PyInstaller vs alternatives:
    - Nuitka: faster runtime, much longer compile time
    - cx_Freeze: better Windows support but more config complexity
    - PyInstaller: battle-tested, good Windows MSVC support, straightforward for this use case
"""

from __future__ import annotations

import argparse
import platform
import shutil
import subprocess
import sys
from pathlib import Path

# ── Constants ─────────────────────────────────────────────────────────────────

SCRIPT_DIR = Path(__file__).parent
PROJECT_ROOT = SCRIPT_DIR.parent
ENTRY_POINT = PROJECT_ROOT / "src" / "neuronvault" / "desktop_server.py"
SIDECAR_NAME = "neuronvault-server"
OUTPUT_DIR = PROJECT_ROOT / "ui" / "src-tauri" / "binaries"

# Tauri target triple by platform
PLATFORM_TRIPLES: dict[str, str] = {
    "Windows-AMD64":   "x86_64-pc-windows-msvc",
    "Windows-x86_64":  "x86_64-pc-windows-msvc",
    "Darwin-arm64":    "aarch64-apple-darwin",
    "Darwin-x86_64":   "x86_64-apple-darwin",
    "Linux-x86_64":    "x86_64-unknown-linux-gnu",
    "Linux-aarch64":   "aarch64-unknown-linux-gnu",
}

# Directories PyInstaller can safely collect (reducing binary size)
# Add more as needed for sentence-transformers, chromadb, etc.
COLLECT_SUBMODULES = [
    "neuronvault",
    "uvicorn",
    "fastapi",
    "starlette",
    "sqlalchemy",
    "alembic",
    "aiosqlite",
    "anyio",
    "structlog",
    "watchfiles",
    "pydantic",
    "pydantic_settings",
    "httpx",
    "orjson",
    "click",
    "rich",
]

# Hidden imports that PyInstaller's static analysis may miss
HIDDEN_IMPORTS = [
    "neuronvault.main",
    "neuronvault.desktop_server",
    "sqlalchemy.dialects.sqlite",
    "aiosqlite",
    "anyio.abc",
    "anyio._backends._asyncio",
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
    "websockets",
    "websockets.legacy.server",
]


# ── Helpers ───────────────────────────────────────────────────────────────────


def detect_target_triple() -> str:
    """Return the Tauri target triple for the current machine."""
    system = platform.system()
    machine = platform.machine()
    key = f"{system}-{machine}"
    triple = PLATFORM_TRIPLES.get(key)
    if triple is None:
        print(f"[warn] Unknown platform {key!r} — using fallback binary name without triple")
        return ""
    return triple


def output_binary_name(triple: str) -> str:
    """Return the Tauri-expected binary filename."""
    suffix = ".exe" if platform.system() == "Windows" else ""
    if triple:
        return f"{SIDECAR_NAME}-{triple}{suffix}"
    return f"{SIDECAR_NAME}{suffix}"


def ensure_pyinstaller() -> None:
    """Check PyInstaller is available, abort with helpful message if not."""
    result = subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--version"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print("[error] PyInstaller is not installed.")
        print("        Install with: pip install pyinstaller")
        sys.exit(1)
    print(f"[info]  PyInstaller {result.stdout.strip()} found")


def build(*, onefile: bool = True, clean: bool = False) -> Path:
    """Run PyInstaller and return path to the produced binary."""
    triple = detect_target_triple()
    bin_name = output_binary_name(triple)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # Temp build dir inside project (not system temp — avoids permission issues)
    build_tmp = PROJECT_ROOT / ".pyinstaller_build"
    dist_tmp = PROJECT_ROOT / ".pyinstaller_dist"

    if clean:
        for d in (build_tmp, dist_tmp):
            if d.exists():
                shutil.rmtree(d)
                print(f"[info]  Cleaned {d}")

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--name", SIDECAR_NAME,
        "--distpath", str(dist_tmp),
        "--workpath", str(build_tmp),
        "--specpath", str(build_tmp),
        "--noconfirm",
        "--log-level", "WARN",
    ]

    if onefile:
        cmd.append("--onefile")
    else:
        cmd.append("--onedir")

    # Paths
    cmd += ["--paths", str(PROJECT_ROOT / "src")]

    # Hidden imports
    for imp in HIDDEN_IMPORTS:
        cmd += ["--hidden-import", imp]

    # Collect entire packages
    for mod in COLLECT_SUBMODULES:
        cmd += ["--collect-submodules", mod]

    # Data files — alembic migrations must be bundled
    alembic_dir = PROJECT_ROOT / "alembic"
    if alembic_dir.exists():
        cmd += ["--add-data", f"{alembic_dir}{';' if platform.system() == 'Windows' else ':'}alembic"]

    alembic_ini = PROJECT_ROOT / "alembic.ini"
    if alembic_ini.exists():
        cmd += ["--add-data", f"{alembic_ini}{';' if platform.system() == 'Windows' else ':'}." ]

    cmd.append(str(ENTRY_POINT))

    print(f"[info]  Building sidecar → {bin_name}")
    print(f"[info]  Entry: {ENTRY_POINT}")
    print(f"[info]  Mode: {'onefile' if onefile else 'onedir'}")
    print()

    result = subprocess.run(cmd, cwd=str(PROJECT_ROOT))
    if result.returncode != 0:
        print("\n[error] PyInstaller build failed")
        sys.exit(1)

    # Locate produced binary
    if onefile:
        suffix = ".exe" if platform.system() == "Windows" else ""
        src = dist_tmp / f"{SIDECAR_NAME}{suffix}"
    else:
        src = dist_tmp / SIDECAR_NAME

    if not src.exists():
        print(f"[error] Expected output not found: {src}")
        sys.exit(1)

    # Copy to Tauri binaries directory with correct name
    dest = OUTPUT_DIR / bin_name
    if dest.exists():
        dest.unlink()
    shutil.copy2(src, dest)

    print(f"\n[ok]    Sidecar binary → {dest}")
    print(f"        Size: {dest.stat().st_size / 1_048_576:.1f} MB")
    return dest


# ── CLI ───────────────────────────────────────────────────────────────────────


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build the NeuronVault FastAPI backend as a Tauri sidecar binary"
    )
    parser.add_argument(
        "--clean", action="store_true",
        help="Remove PyInstaller cache directories before building"
    )
    parser.add_argument(
        "--onedir", action="store_true",
        help="Build as a directory (faster startup) instead of single file (default)"
    )
    args = parser.parse_args()

    print("=== NeuronVault Sidecar Builder ===")
    print(f"Platform : {platform.system()} {platform.machine()}")
    print(f"Python   : {sys.version.split()[0]}")
    print(f"Output   : {OUTPUT_DIR}")
    print()

    ensure_pyinstaller()
    build(onefile=not args.onedir, clean=args.clean)

    print()
    print("Next steps:")
    print("  1. Install Rust: winget install Rustlang.Rustup")
    print("  2. cd ui && npm run build:tauri")


if __name__ == "__main__":
    main()
