"""Build an explicit, secret-free Windows distribution. Run in an isolated build venv."""
import argparse
import hashlib
import importlib.metadata
import json
import subprocess
import sys
import zipfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--player-model", type=Path, help="Build the player app with an exported model")
    args = parser.parse_args()
    build = ROOT.parent / "desktop-build"
    build.mkdir(exist_ok=True)
    name = "LeagueDraftLab"
    entry = ROOT / "scripts/desktop_entry.py"
    model = None
    if args.player_model:
        sys.path.insert(0, str(ROOT / "backend"))
        from loldraft.champions import catalog
        from loldraft.config import now_ts
        from loldraft.portable import read_portable_model
        try:
            model = read_portable_model(args.player_model)
        except (OSError, ValueError):
            parser.error("Provide a valid prediction model exported by League Draft Lab")
        if model.metadata.expires_at <= now_ts():
            parser.error("Export a current model before building the player app")
        public = build / "public"
        if not catalog(public)["champions"]:
            parser.error("Data Dragon is unavailable. Retry when the champion catalog can be downloaded.")
        name = "LeagueDraftLabPlayer"
        entry = ROOT / "scripts/player_entry.py"
        edition_args = ["--add-data", str(public / "champions.json") + ":."]
        for module in ("cli", "configuration", "ingestion", "jobs", "riot", "ubuntu"):
            edition_args.extend(["--exclude-module", f"loldraft.{module}"])
    else:
        edition_args = ["--add-data", str(ROOT / "tests/fixtures") + ":tests/fixtures",
                        "--collect-submodules", "loldraft"]
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--windowed",
                    "--name", name, "--paths", str(ROOT / "backend"),
                    "--add-data", str(ROOT / "frontend/dist") + ":frontend/dist",
                    *edition_args, "--collect-submodules", "uvicorn",
                    "--exclude-module", "pytest", "--exclude-module", "pip_audit",
                    "--exclude-module", "PyInstaller", "--exclude-module", "pip",
                    "--distpath", str(build / "dist"), "--workpath", str(build / "work"),
                    "--specpath", str(build), str(entry)], check=True, cwd=ROOT)
    bundle = build / "dist" / name
    if model:
        if model.metadata.expires_at <= now_ts():
            parser.error("The model expired during the build. Export a current model and rebuild.")
        (bundle / "prediction-model.json").write_text(model.model_dump_json(by_alias=True), encoding="utf-8")
    (bundle / "LICENSE.txt").write_bytes((ROOT / "LICENSE").read_bytes())
    notices = []
    names = [line.split("==")[0] for line in (ROOT / "requirements.lock").read_text(encoding="utf-8").splitlines() if "==" in line]
    names.append("pyinstaller")
    for name in names:
        dist = importlib.metadata.distribution(name)
        notices.append(f"\n{name} {dist.version}\n")
        for file in dist.files or []:
            if ".dist-info" in str(file) and any(word in str(file).lower() for word in ("license", "copying", "notice")):
                path = Path(dist.locate_file(file))
                if path.is_file():
                    notices.append(path.read_text(encoding="utf-8", errors="replace"))
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if python_license.exists():
        notices.append(python_license.read_text(encoding="utf-8", errors="replace"))
    (bundle / "THIRD-PARTY-NOTICES.txt").write_text("\n".join(notices), encoding="utf-8")
    inputs = sorted([*ROOT.glob("backend/loldraft/*.py"), *ROOT.glob("frontend/dist/**/*"),
                     ROOT / "requirements.lock", entry])
    manifest = {str(path.relative_to(ROOT)).replace("\\", "/"): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in inputs if path.is_file()}
    (bundle / "BUILD-INFO.json").write_text(json.dumps({"version": VERSION, "inputs": manifest,
        "edition": "player" if model else "admin", "model": model.metadata.version if model else None}, indent=2), encoding="utf-8")
    readme = (
        f"League Draft Lab {VERSION}\n\nExtract the whole folder, then double-click LeagueDraftLab.exe.\n"
        "No Python, Node, administrator access, or installer is required.\n"
        "First use: Settings -> Connect Riot -> Validate key & start collecting.\n"
        "Keep the folder together: _internal contains the runtime.\n"
        "The browser shows the match database and private key file paths in Settings.\n"
        "The app needs an awake PC, Internet, a running collector and a valid key.\n"
        "It does not start automatically when Windows boots.\n"
        "Settings -> Quit app & save progress closes the background server.\n"
        "Live predictions remain disabled pending Riot review.\n"
        "This prototype does not include a key, match dataset, or trained model.\n")
    if model:
        readme = (f"League Draft Lab Player {VERSION}\n\nExtract the whole folder and double-click LeagueDraftLabPlayer.exe.\n"
                  "It opens manual draft predictions in your browser at http://127.0.0.1:8766/.\n"
                  "Keep _internal and prediction-model.json beside the executable.\n"
                  "Settings shows the model expiry. Replace prediction-model.json with a current model from the maintainer.\n"
                  "This local preview is unsigned. Settings -> Quit app stops the background server.\n")
    (bundle / "READ-ME.txt").write_text(readme, encoding="utf-8")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(args.output, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(bundle.rglob("*")):
            if path.is_file():
                archive.write(path, str(path.relative_to(bundle.parent)))
    digest = hashlib.sha256(args.output.read_bytes()).hexdigest()
    args.output.with_suffix(".zip.sha256").write_text(digest + "  " + args.output.name + "\n", encoding="utf-8")
    print(json.dumps({"archive": str(args.output), "sha256": digest, "bytes": args.output.stat().st_size}))


if __name__ == "__main__":
    main()
