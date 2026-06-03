"""
NeuronVault — Desktop Sidecar Server Entry Point
==================================================
PyInstaller / Tauri sidecar entry point for the desktop app.

This module wraps the FastAPI application with:
  1. User data directory provisioning (AppData/NeuronVault on Windows)
  2. Alembic migration runner (first-run and upgrades)
  3. Dynamic free-port discovery
  4. PORT= stdout announcement (Tauri protocol)
  5. Graceful SIGTERM/SIGINT handling
  6. --port / --data-dir / --reload / --skip-migrations CLI flags

Startup sequence (non-technical summary):
  app launches → find free port → run DB migrations → print PORT=N → start server

Protocol (Tauri reads stdout line by line):
  Line 1: "PORT=<n>"   ← Tauri blocks until it sees this
  Line 2: "READY"      ← Tauri emits 'backend-ready' event to frontend
  (subsequent lines are ignored by Tauri, go to OS log)

Design constraints:
  - All stdout output is machine-readable protocol lines only.
  - Uvicorn / app logs go to stderr (captured by Tauri as debug output).
  - This module is ONLY used in desktop/sidecar builds.
    Normal server invocation still uses `uvicorn neuronvault.main:app`.

Usage (Tauri sidecar):
    neuronvault-server.exe                # auto port
    neuronvault-server.exe --port 8000   # preferred port

Usage (dev / CI test):
    python -m neuronvault.desktop_server
    python src/neuronvault/desktop_server.py --port 8765 --reload
"""

from __future__ import annotations

import argparse
import os
import signal
import socket
import sys
from pathlib import Path


# ── User data directory ───────────────────────────────────────────────────────


def _get_data_dir(override: str | None = None) -> Path:
    """Return the user-writable data directory for NeuronVault.

    Windows: %APPDATA%\\NeuronVault
    macOS:   ~/Library/Application Support/NeuronVault
    Linux:   ~/.local/share/NeuronVault
    """
    if override:
        path = Path(override)
        path.mkdir(parents=True, exist_ok=True)
        return path

    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))

    path = base / "NeuronVault"
    path.mkdir(parents=True, exist_ok=True)
    return path


# ── Free port finder ──────────────────────────────────────────────────────────


def _find_free_port(preferred: int | None = None) -> int:
    """Find a free TCP port.

    Tries `preferred` first (consistent across restarts when available),
    then falls back to OS-assigned port.
    """
    candidates = [preferred, 0] if preferred else [0]
    for port in candidates:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("Could not find a free TCP port")


# ── Alembic migrations ────────────────────────────────────────────────────────


def _run_migrations(data_dir: Path) -> None:
    """Run Alembic migrations against the user's SQLite database.

    Uses the synchronous SQLite driver for alembic (aiosqlite is async-only).
    Failures are logged to stderr but never crash the server — the app can
    continue in degraded mode with an older schema.
    """
    try:
        import logging
        logging.getLogger("alembic").setLevel(logging.WARNING)

        from alembic import command
        from alembic.config import Config

        # Find alembic.ini — bundled with frozen exe, or in project root
        if getattr(sys, "frozen", False):
            ini_candidate = Path(getattr(sys, "_MEIPASS", "")) / "alembic.ini"
        else:
            # Running as script: go up from src/neuronvault/ to project root
            ini_candidate = Path(__file__).parents[2] / "alembic.ini"

        if not ini_candidate.exists():
            print(f"[warn] alembic.ini not found at {ini_candidate} — skipping migrations", file=sys.stderr)
            return

        db_path = data_dir / "neuronvault.db"
        # Alembic uses the synchronous sqlite:// scheme even for an aiosqlite DB file
        sync_url = f"sqlite:///{db_path}"

        alembic_dir = ini_candidate.parent / "alembic"

        cfg = Config(str(ini_candidate))
        cfg.set_main_option("sqlalchemy.url", sync_url)
        cfg.set_main_option("script_location", str(alembic_dir))

        command.upgrade(cfg, "head")
        print(f"[info] DB ready → {db_path}", file=sys.stderr, flush=True)

    except Exception as exc:  # noqa: BLE001
        print(f"[warn] Migration failed (app will still start): {exc}", file=sys.stderr, flush=True)


# ── Environment configuration ─────────────────────────────────────────────────


def _configure_environment(data_dir: Path, port: int) -> None:
    """Populate environment variables so NeuronVault settings resolve correctly.

    Called before importing neuronvault.main so pydantic-settings picks up the values.
    """
    db_path = data_dir / "neuronvault.db"
    log_dir = data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    # Desktop/sidecar flag — checked by main.py for PORT= echo
    os.environ.setdefault("NEURONVAULT_DESKTOP", "1")
    os.environ["NEURONVAULT_PORT"] = str(port)
    os.environ["NEURONVAULT_DATA_DIR"] = str(data_dir)

    # Database (async driver for the app, sync for alembic — same file)
    if "DATABASE_URL" not in os.environ:
        os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"

    # Suppress colour logs — output captured by Tauri, not a terminal
    os.environ.setdefault("APP_LOG_FORMAT", "json")

    # Bind only to loopback
    os.environ["APP_HOST"] = "127.0.0.1"
    os.environ["APP_PORT"] = str(port)


# ── Signal handling ───────────────────────────────────────────────────────────


def _announce_port(port: int) -> None:
    """Write PORT= and READY lines to stdout — Tauri reads these."""
    sys.stdout.write(f"PORT={port}\n")
    sys.stdout.flush()


# ── Server launch ─────────────────────────────────────────────────────────────


def run(port: int, reload: bool = False) -> None:
    """Start uvicorn with the NeuronVault FastAPI application."""
    import uvicorn

    _announce_port(port)

    print(f"[info] NeuronVault sidecar starting on http://127.0.0.1:{port}", file=sys.stderr, flush=True)

    # Suppress verbose uvicorn startup banner
    log_config = {
        "version": 1,
        "disable_existing_loggers": False,
        "handlers": {
            "default": {
                "class": "logging.StreamHandler",
                "stream": "ext://sys.stderr",
                "level": "WARNING",
            }
        },
        "root": {"handlers": ["default"], "level": "WARNING"},
    }

    config = uvicorn.Config(
        app="neuronvault.main:app",
        host="127.0.0.1",
        port=port,
        log_config=log_config,
        access_log=False,
        workers=1,
        lifespan="on",
        loop="asyncio",
        reload=reload,
    )
    server = uvicorn.Server(config)

    # Signal READY to Tauri after uvicorn is configured (but before actual listen)
    sys.stdout.write("READY\n")
    sys.stdout.flush()

    # Install SIGTERM handler for clean Tauri-initiated shutdown
    def _handle_sigterm(*_):
        server.should_exit = True

    try:
        signal.signal(signal.SIGTERM, _handle_sigterm)
    except (OSError, ValueError):
        pass  # Windows: SIGTERM not always registerable

    server.run()


# ── CLI ───────────────────────────────────────────────────────────────────────


def main() -> None:
    parser = argparse.ArgumentParser(
        description="NeuronVault Desktop Server — Tauri sidecar entry point",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--port", type=int, default=None,
        help="Preferred TCP port (default: auto-assign free port)",
    )
    parser.add_argument(
        "--data-dir", type=str, default=None, dest="data_dir",
        help="Override user data directory (default: OS AppData/NeuronVault)",
    )
    parser.add_argument(
        "--reload", action="store_true",
        help="Enable uvicorn auto-reload (development only)",
    )
    parser.add_argument(
        "--skip-migrations", action="store_true", dest="skip_migrations",
        help="Skip Alembic migration step on startup",
    )
    args = parser.parse_args()

    # ── Data directory ────────────────────────────────────────────────────────
    data_dir = _get_data_dir(args.data_dir)

    # ── Port ──────────────────────────────────────────────────────────────────
    preferred = args.port or int(os.environ.get("NEURONVAULT_PORT", "0")) or None
    try:
        port = _find_free_port(preferred)
    except RuntimeError as exc:
        print(f"[fatal] {exc}", file=sys.stderr)
        sys.exit(1)

    # ── Environment ───────────────────────────────────────────────────────────
    _configure_environment(data_dir, port)

    # ── Migrations ────────────────────────────────────────────────────────────
    if not args.skip_migrations:
        _run_migrations(data_dir)

    # ── Launch ────────────────────────────────────────────────────────────────
    try:
        run(port, reload=args.reload)
    except KeyboardInterrupt:
        pass
    except Exception as exc:  # noqa: BLE001
        print(f"[fatal] Server crashed: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
