"""Synthetic dual-boot/service checks; no real key, dataset or Riot requests."""
import importlib.util
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from loldraft import ubuntu
from loldraft.config import Config, now_ts
from loldraft.schemas import Settings
from loldraft.storage import Store

ROOT = Path(__file__).resolve().parents[1]


def database(tmp_path):
    store = Store(tmp_path / "shared volume/data")
    with store.connect() as db:
        db.execute("INSERT INTO matches VALUES (?,?,?,?,?,?,?,?)",
                   ("SYNTHETIC_1", now_ts(), "16.21", "EUW1", 420, 1, "{}", now_ts()))
    return store


def test_missing_or_wrong_volume_never_creates_an_empty_database(tmp_path, monkeypatch):
    missing = tmp_path / "unmounted/data/matches.sqlite3"
    monkeypatch.setattr(ubuntu, "load_profile", lambda: {
        "database": str(missing), "volume_uuid": "ABC123", "relative_database": "data/matches.sqlite3"})
    monkeypatch.setattr(ubuntu, "mounts", lambda target=None: [{"target": str(tmp_path), "uuid": "WRONG"}])
    with pytest.raises(ubuntu.SetupError, match="unavailable"):
        ubuntu.database_path()
    assert not missing.parent.exists()


def test_shared_volume_can_move_and_readonly_mount_is_rejected(tmp_path, monkeypatch):
    store = database(tmp_path)
    mount = {"target": str(store.directory.parent), "uuid": "ABC123", "options": "rw,relatime"}
    monkeypatch.setattr(ubuntu, "load_profile", lambda: {
        "database": str(tmp_path / "old mount/data/matches.sqlite3"), "volume_uuid": "ABC123",
        "relative_database": "data/matches.sqlite3"})
    monkeypatch.setattr(ubuntu, "mounts", lambda target=None: [mount])
    assert ubuntu.database_path() == store.path
    mount["options"] = "ro,relatime"
    with pytest.raises(ubuntu.SetupError, match="read-only"):
        ubuntu.database_path()


def test_foreign_or_corrupt_database_is_not_modified(tmp_path, monkeypatch):
    path = tmp_path / "matches.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE unrelated (data TEXT)")
    original = path.read_bytes()
    with pytest.raises(ubuntu.SetupError, match="existing League"):
        ubuntu.describe_database(path)
    assert path.read_bytes() == original


def test_private_key_is_validated_before_save_and_never_enters_commands(tmp_path, monkeypatch):
    from loldraft import configuration
    store = database(tmp_path)
    private = tmp_path / "private/.env"
    config = Config(data_dir=store.directory, env_file=private)
    monkeypatch.setattr(ubuntu, "selected_store", lambda **kwargs: (config, store, Settings()))
    calls = []
    monkeypatch.setattr(ubuntu, "service", lambda action: calls.append(action))

    def rejected(*args):
        raise ValueError("Riot rejected this key.")
    monkeypatch.setattr(configuration, "validate_key", rejected)
    with pytest.raises(ubuntu.SetupError):
        ubuntu.save_renewed_key("SYNTHETIC_PRIVATE_KEY")
    assert not private.exists() and not calls
    monkeypatch.setattr(configuration, "validate_key", lambda key, region: None)
    ubuntu.save_renewed_key("SYNTHETIC_PRIVATE_KEY")
    assert calls == ["restart"]
    assert "SYNTHETIC_PRIVATE_KEY" in private.read_text(encoding="utf-8")
    if os.name != "nt":
        assert private.stat().st_mode & 0o777 == 0o600
        assert private.parent.stat().st_mode & 0o777 == 0o700
    monkeypatch.setattr(ubuntu, "service", lambda *args, **kwargs: "active")
    assert "SYNTHETIC_PRIVATE_KEY" not in json.dumps(ubuntu.status())


def test_launcher_paths_support_spaces_and_contain_no_key(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "local share"))
    root = tmp_path / "my repo 100%"
    unit, desktop = ubuntu.install_launchers(root)
    content = unit.read_text(encoding="utf-8")
    assert "my repo 100%%" in content
    assert "Restart=always" in content and "WantedBy=default.target" in content
    assert "TimeoutStopSec=60" in content and "NoNewPrivileges=yes" in content
    assert "RIOT_API_KEY" not in content + desktop.read_text(encoding="utf-8")
    assert "Terminal=false" in desktop.read_text(encoding="utf-8")
    with pytest.raises(ubuntu.SetupError):
        ubuntu.install_launchers(tmp_path / "bad\npath")


@pytest.mark.skipif(os.name == "nt", reason="POSIX worker shutdown is checked on Ubuntu")
def test_worker_sigterm_preserves_progress_without_loading_ml(tmp_path):
    ready = tmp_path / "ready"
    code = '''
import signal, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from loldraft import ubuntu, cli
from loldraft.config import Config
from loldraft.storage import Store
from loldraft.schemas import Settings
from types import SimpleNamespace
store = Store(Path(sys.argv[2]))
ubuntu.command = lambda *a, **k: SimpleNamespace(returncode=0, stdout="yes")
ubuntu.selected_store = lambda **k: (Config(data_dir=store.directory, riot_key="SYNTHETIC"), store, Settings())
def collect(config, store, settings, *, stop, auto_train):
    assert auto_train is False
    Path(sys.argv[3]).touch()
    stop.wait(20)
    store.set_meta("collection", {"status":"stopped", "message":"SYNTHETIC_SAVED"})
    assert not any(n in sys.modules for n in ("numpy", "sklearn", "scipy", "loldraft.model"))
    raise RuntimeError("SYNTHETIC_CANCELLED")
cli.run_collection = collect
raise SystemExit(ubuntu.worker())
'''
    env = {**os.environ, "XDG_STATE_HOME": str(tmp_path / "state")}
    process = subprocess.Popen([sys.executable, "-c", code, str(ROOT / "backend"), str(tmp_path / "data"), str(ready)],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    try:
        for _ in range(100):
            if ready.exists():
                break
            time.sleep(.05)
        assert ready.exists()
        process.send_signal(signal.SIGTERM)
        _, error = process.communicate(timeout=5)
        assert process.returncode == 0, error
        store = Store(tmp_path / "data")
        assert store.get_meta("collection")["message"] == "SYNTHETIC_SAVED"
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=5)


@pytest.mark.skipif(not os.getenv("DISPLAY") or os.name == "nt", reason="Tk smoke check uses Xvfb in Ubuntu CI")
def test_panel_opens_and_closing_it_does_not_stop_service(monkeypatch):
    spec = importlib.util.spec_from_file_location("ubuntu_panel", ROOT / "scripts/ubuntu/panel.py")
    panel = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(panel)
    real_tk = panel.tk.Tk
    services = []
    monkeypatch.setattr(ubuntu, "service", lambda action, **kw: services.append(action) or "active")
    monkeypatch.setattr(ubuntu, "status", lambda: {"service": "active", "database": "/shared/data/matches.sqlite3",
                                                 "dataset": {"stored_total": 7, "matches": 5, "training_matches": 4},
                                                 "scope": {"region": "EUW1", "queue": 420, "tiers": ["GOLD"]}})

    def timed_window():
        window = real_tk()
        window.after(600, window.destroy)
        return window
    monkeypatch.setattr(panel.tk, "Tk", timed_window)
    panel.open_panel()
    assert "stop" not in services


@pytest.mark.skipif(os.getenv("LOL_TEST_USER_SYSTEMD") != "1", reason="Real user service test runs only in isolated CI")
def test_real_user_service_starts_stops_and_saves_progress(tmp_path, monkeypatch):
    monkeypatch.setattr(ubuntu, "UNIT", "league-draft-synthetic-test.service")
    def ctl(*args):
        env = {k: v for k, v in os.environ.items() if k not in ("XDG_CONFIG_HOME", "XDG_DATA_HOME")}
        return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=75, env=env)
    if ctl("cat", ubuntu.UNIT).returncode == 0:
        pytest.skip("An existing collector service must not be changed by a test")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    fixture = tmp_path / "synthetic service repo"
    fixture.mkdir()
    (fixture / ".collector-venv").symlink_to(sys.prefix, target_is_directory=True)
    entry = fixture / "scripts/ubuntu/collector.py"
    entry.parent.mkdir(parents=True)
    data = tmp_path / "synthetic database"
    entry.write_text(f'''
import sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, {str(ROOT / "backend")!r})
from loldraft import ubuntu, cli
from loldraft.storage import Store
from loldraft.config import Config
from loldraft.schemas import Settings
store = Store(Path({str(data)!r}))
ubuntu.command = lambda *a, **k: SimpleNamespace(returncode=0, stdout="yes")
ubuntu.state_dir = lambda: Path({str(tmp_path / "private")!r})
ubuntu.selected_store = lambda **k: (Config(data_dir=store.directory, riot_key="SYNTHETIC"), store, Settings())
def collect(config, store, settings, *, stop, auto_train):
    store.set_meta("collection", {{"status":"running"}})
    stop.wait(60)
    store.set_meta("collection", {{"status":"stopped", "message":"SYNTHETIC_SAVED"}})
    raise RuntimeError("SYNTHETIC_CANCELLED")
cli.run_collection = collect
raise SystemExit(ubuntu.worker())
''', encoding="utf-8")
    unit, _ = ubuntu.install_launchers(fixture)
    try:
        assert ctl("link", str(unit)).returncode == 0
        assert ctl("daemon-reload").returncode == 0
        assert ctl("start", ubuntu.UNIT).returncode == 0
        store = None
        for _ in range(100):
            if (data / "matches.sqlite3").exists():
                store = Store(data)
                if (store.get_meta("collection") or {}).get("status") == "running":
                    break
            time.sleep(.1)
        assert store and store.get_meta("collection")["status"] == "running"
        assert ctl("is-active", ubuntu.UNIT).stdout.strip() == "active"
        assert ctl("stop", ubuntu.UNIT).returncode == 0
        assert store.get_meta("collection")["message"] == "SYNTHETIC_SAVED"
        assert ctl("is-active", ubuntu.UNIT).stdout.strip() == "inactive"
    finally:
        ctl("disable", "--now", ubuntu.UNIT)
        ctl("reset-failed", ubuntu.UNIT)
        ctl("daemon-reload")
