"""Ubuntu 22.04+ collector support; deliberately independent of the web/ML stack."""
from __future__ import annotations

import json
import os
import re
import signal
import sqlite3
import subprocess
import tempfile
import threading
from pathlib import Path

from .config import Config, now_ts, private_state_dir
from .schemas import Settings
from .storage import Store

UNIT = "league-draft-collector.service"


class SetupError(ValueError):
    """Only fixed, credential-free messages may be shown in the panel or journal."""


def state_dir():
    return private_state_dir()


def private_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.parent.chmod(0o700)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".collector-", delete=False) as output:
            temporary = Path(output.name)
            os.chmod(temporary, 0o600)
            json.dump(value, output)
            output.write("\n")
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def command(arguments, timeout=10):
    return subprocess.run(arguments, capture_output=True, text=True, timeout=timeout, check=False)


def mounts(target=None):
    arguments = ["findmnt", "--json", "--output", "TARGET,UUID,FSTYPE,OPTIONS"]
    if target is not None:
        arguments += ["--target", str(target)]
    try:
        result = command(arguments)
        if result.returncode:
            return []
        def flatten(rows):
            for row in rows:
                yield row
                yield from flatten(row.get("children", []))
        return list(flatten(json.loads(result.stdout).get("filesystems", [])))
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        raise SetupError("Cannot inspect the data drive. Install util-linux and reopen the panel.") from None


def validate_database(path, *, integrity=False):
    path = Path(path)
    if not path.is_file():
        raise SetupError("The existing database is unavailable. Mount the Windows drive in Files, then click Start.")
    if not os.access(path, os.W_OK) or not os.access(path.parent, os.W_OK):
        raise SetupError("The data folder is not writable. Fully shut down Windows and mount its drive read/write.")
    try:
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"matches", "downloads", "meta"}.issubset(tables):
                raise SetupError("Choose the existing League Draft Lab matches.sqlite3 database.")
            if integrity and db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise SetupError("The database integrity check failed. Existing files were preserved.")
    except sqlite3.Error:
        raise SetupError("Cannot read this database. Existing files were preserved; check the selected file and drive.") from None


def describe_database(path):
    path = Path(path).expanduser().resolve()
    if path.name != "matches.sqlite3":
        raise SetupError("Select matches.sqlite3 inside the Windows repository's data folder.")
    validate_database(path, integrity=True)
    found = mounts(path)
    if not found:
        raise SetupError("Cannot identify the data drive. Mount it in Files first.")
    mount = found[0]
    if mount.get("fstype") in {"cifs", "nfs", "nfs4", "smbfs", "fuse.sshfs"}:
        raise SetupError("Select the database on a local disk; SQLite collection cannot use a network filesystem.")
    if "ro" in mount.get("options", "").split(","):
        raise SetupError("Windows data is mounted read-only. Fully shut down Windows before collecting in Ubuntu.")
    return {"version": 1, "database": str(path), "volume_uuid": mount.get("uuid") or "",
            "relative_database": str(path.relative_to(Path(mount["target"]).resolve()))}


def load_profile():
    try:
        profile = json.loads((state_dir() / "ubuntu-collector.json").read_text(encoding="utf-8"))
        relative = Path(profile["relative_database"])
        if (profile.get("version") != 1 or relative.is_absolute() or ".." in relative.parts
                or not Path(profile["database"]).is_absolute()
                or not re.fullmatch(r"[A-Za-z0-9-]*", profile["volume_uuid"])):
            raise ValueError
        return profile
    except (OSError, ValueError, KeyError, TypeError):
        raise SetupError("Choose your Windows matches.sqlite3 database in the collector panel first.") from None


def try_mount(uuid):
    """Ask UDisks' stable D-Bus API; never force, repair, unlock or change fstab."""
    if not uuid or not re.fullmatch(r"[A-Za-z0-9-]+", uuid):
        return
    try:
        device = (Path("/dev/disk/by-uuid") / uuid).resolve(strict=True)
        if device.parent != Path("/dev"):
            return
        component = "".join(chr(b) if chr(b).isascii() and chr(b).isalnum() else f"_{b:02x}"
                            for b in device.name.encode())
        command(["busctl", "--system", "--timeout=10", "call", "org.freedesktop.UDisks2",
                 "/org/freedesktop/UDisks2/block_devices/" + component,
                 "org.freedesktop.UDisks2.Filesystem", "Mount", "a{sv}", "1",
                 "auth.no_user_interaction", "b", "true"], timeout=15)
    except (OSError, subprocess.SubprocessError):
        pass  # The panel explains how to mount/unlock the drive using Files.


def database_path(*, auto_mount=False):
    profile = load_profile()
    uuid = profile["volume_uuid"]
    original = Path(profile["database"])
    available = mounts(original) if original.is_file() else []
    if available and (not uuid or available[0].get("uuid") == uuid):
        found = available[0]
        candidate = original
    else:
        available = [m for m in mounts() if uuid and m.get("uuid") == uuid]
        if not available and auto_mount:
            try_mount(uuid)
            available = [m for m in mounts() if uuid and m.get("uuid") == uuid]
        if not available:
            raise SetupError("Windows data drive is unavailable. Mount or unlock it in Files, then click Start.")
        found = available[0]
        candidate = Path(found["target"]) / profile["relative_database"]
    if "ro" in found.get("options", "").split(","):
        raise SetupError("Windows data drive is read-only. Fully shut down Windows; never force a hibernated volume.")
    validate_database(candidate)
    return candidate


def configuration():
    try:
        return Config.load(env_file=state_dir() / ".env")
    except (ValueError, OSError):
        raise SetupError("The private configuration cannot be read. Reopen setup; the key was not displayed.") from None


def selected_store(*, auto_mount=False):
    path = database_path(auto_mount=auto_mount)
    config = configuration()
    config.data_dir = path.parent
    store = Store(path.parent)
    try:
        settings = Settings.model_validate(store.get_meta("settings", {
            "region": config.region, "queue": config.queue, "target_matches": config.target_matches}))
    except ValueError:
        raise SetupError("Shared collection settings are invalid. Review them in the Windows app.") from None
    return config, store, settings


def service(action, *, check=True):
    if action not in {"start", "stop", "restart", "enable", "disable", "is-active"}:
        raise ValueError("Unsupported service action")
    result = command(["systemctl", "--user", action, UNIT], timeout=70 if action == "stop" else 20)
    if check and result.returncode:
        raise SetupError("The Ubuntu user service is unavailable. Run Setup-Ubuntu.sh in an Ubuntu desktop session.")
    return result.stdout.strip()


def status():
    active = service("is-active", check=False)
    config, store, settings = selected_store()
    collection = store.get_meta("collection") or {}
    # A saved 'running' marker can belong to an earlier Windows session.
    return {"service": active, "database": str(store.path), "key_configured": bool(config.riot_key),
            "dataset": store.stats(settings.region, settings.queue, settings.patches),
            "scope": {"region": settings.region, "queue": settings.queue, "tiers": settings.tiers},
            "message": collection.get("message", "") if active == "active" else "Collector is paused or waiting."}


def save_renewed_key(key):
    from .configuration import save_key, validate_key
    config, _, settings = selected_store(auto_mount=True)
    try:
        validate_key(key.strip(), settings.region)
    except ValueError as exc:
        raise SetupError(str(exc)) from None  # validate_key uses fixed credential-free messages.
    config.env_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    config.env_file.parent.chmod(0o700)
    save_key(config, key.strip())
    service("restart")


def worker():
    stop = threading.Event()
    for name in ("SIGINT", "SIGTERM"):
        signal.signal(getattr(signal, name), lambda *_: stop.set())
    while not stop.is_set():
        result = command(["timedatectl", "show", "--property=NTPSynchronized", "--value"])
        if result.returncode == 0 and result.stdout.strip() == "yes":
            break
        private_json(state_dir() / "ubuntu-status.json", {"message": "Waiting for network clock synchronization."})
        if stop.wait(10):
            return 0
    if stop.is_set():
        return 0
    config, store, settings = selected_store(auto_mount=True)
    validate_database(store.path, integrity=True)
    if not config.riot_key:
        raise SetupError("Open the collector panel and validate your Riot key to start downloads.")
    private_json(state_dir() / "ubuntu-status.json", {"message": "Collecting recent matches.", "updated_at": now_ts()})
    from .cli import run_collection
    try:
        run_collection(config, store, settings, stop=stop, auto_train=False)
    except RuntimeError:
        if not stop.is_set():
            raise SetupError("Collection paused. Check the panel and renew the key if it expired; retry in five minutes.") from None
    return 0


def unit_quote(value):
    value = str(value)
    if any(c in value for c in "\r\n\0"):
        raise SetupError("Use a repository path without newlines.")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'


def desktop_quote(value):
    value = str(value)
    if any(c in value for c in "\r\n\0"):
        raise SetupError("Use a repository path without newlines.")
    for char in ("\\", '"', "`", "$"):
        value = value.replace(char, "\\" + char)
    return '"' + value.replace("%", "%%") + '"'


def install_launchers(root):
    root = Path(root).resolve()
    python = root / ".collector-venv/bin/python"
    entry = root / "scripts/ubuntu/collector.py"
    config_home = Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config"))
    data_home = Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local/share"))
    unit = config_home / "systemd/user" / UNIT
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text("[Unit]\nDescription=League Draft Lab background match collector\nStartLimitIntervalSec=0\n\n"
                    "[Service]\nType=exec\nExecStart=" + unit_quote(python) + " " + unit_quote(entry) + " collect\n"
                    "Restart=always\nRestartSec=300\nTimeoutStopSec=60\nKillSignal=SIGTERM\nUMask=0077\n"
                    "NoNewPrivileges=yes\nEnvironment=PYTHONUNBUFFERED=1\n\n[Install]\nWantedBy=default.target\n",
                    encoding="utf-8")
    desktop = data_home / "applications/league-draft-collector.desktop"
    desktop.parent.mkdir(parents=True, exist_ok=True)
    desktop.write_text("[Desktop Entry]\nType=Application\nName=League Draft Lab Collector\n"
                       "Comment=Collect recent League matches in the background\nExec=" + desktop_quote(python)
                       + " " + desktop_quote(entry) + " panel\nIcon=utilities-system-monitor\n"
                       "Terminal=false\nCategories=Utility;\n", encoding="utf-8")
    return unit, desktop
