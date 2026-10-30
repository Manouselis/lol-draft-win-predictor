#!/usr/bin/env bash
set -euo pipefail
task_repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
if [[ ! -x "$task_repo/.collector-venv/bin/python" ]]; then
  echo 'Run bash Setup-Ubuntu.sh once, then reopen the collector.'
  exit 1
fi
exec "$task_repo/.collector-venv/bin/python" "$task_repo/scripts/ubuntu/collector.py" "${1:-panel}"
