"""Run the Ubuntu collector with the small Python 3.10+ environment."""
from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from loldraft import ubuntu  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("install", "panel", "collect", "status", "start", "stop"))
    args = parser.parse_args()
    if args.command == "panel":
        from panel import open_panel
        open_panel()
    elif args.command == "install":
        ubuntu.install_launchers(ROOT)
        if ubuntu.command(["systemctl", "--user", "daemon-reload"]).returncode:
            raise ubuntu.SetupError("Sign in to the Ubuntu desktop and run setup again; no user service session was found.")
        ubuntu.service("enable")
        print("Installed. Open League Draft Lab Collector from the Ubuntu application menu.")
    elif args.command == "collect":
        return ubuntu.worker()
    elif args.command == "status":
        print(json.dumps(ubuntu.status(), indent=2))
    elif args.command == "start":
        ubuntu.selected_store(auto_mount=True)
        ubuntu.service("restart")
        print("Background collection requested. Check status in the collector panel.")
    else:
        ubuntu.service("stop")
        print("Collection paused safely; saved data was preserved.")
    return 0


if __name__ == "__main__":
    try:
        result = main()
    except ubuntu.SetupError as exc:
        ubuntu.private_json(ubuntu.state_dir() / "ubuntu-status.json", {"message": str(exc)})
        print(str(exc), file=sys.stderr, flush=True)
        result = 2
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError):
        print("Collector unavailable. Check the data drive and private configuration in the panel.",
              file=sys.stderr, flush=True)
        result = 2
    raise SystemExit(result)
