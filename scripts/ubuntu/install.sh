#!/usr/bin/env bash
# Run once from a Linux-native clone as your normal Ubuntu desktop user.
set -euo pipefail
task_repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
if [[ "$(uname -s)" != Linux || "$(id -u)" == 0 ]]; then
  echo 'Run Setup-Ubuntu.sh as your normal Ubuntu desktop user, not as root.'
  exit 1
fi
task_fs="$(findmnt -n -o FSTYPE --target "$task_repo")"
case "$task_fs" in
  ntfs|ntfs3|fuseblk|vfat|exfat|cifs|nfs|nfs4)
    echo 'Clone the code into your Ubuntu home folder first. Only the match database belongs on the shared Windows drive.'
    exit 1
    ;;
esac
sudo apt-get update
sudo apt-get install -y python3 python3-venv python3-tk ca-certificates util-linux udisks2
sudo timedatectl set-ntp true
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else "Python 3.10 or newer is required")'
umask 077
python3 -m venv "$task_repo/.collector-venv"
"$task_repo/.collector-venv/bin/python" -m pip install --only-binary=:all: -r "$task_repo/requirements-collector.lock"
"$task_repo/.collector-venv/bin/python" -m pip check
"$task_repo/.collector-venv/bin/python" "$task_repo/scripts/ubuntu/collector.py" install
if [[ "${1:-}" != --no-gui && -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]]; then
  exec "$task_repo/.collector-venv/bin/python" "$task_repo/scripts/ubuntu/collector.py" panel
fi
echo 'Next: open League Draft Lab Collector in the application menu.'
echo 'Choose the existing Windows database, then validate a Riot key. No key belongs in this clone.'
