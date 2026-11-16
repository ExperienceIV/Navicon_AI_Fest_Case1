#!/usr/bin/env bash
set -euo pipefail
radar_root="$(cd -- "$(dirname -- "$0")/.." && pwd)"
exec python3 "$radar_root/scripts/install_shortcuts.py" "$@"
