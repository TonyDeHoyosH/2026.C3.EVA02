#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if [[ -f .venv/bin/activate ]]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi

case " ${*:-} " in
  *" --dry-run "*|*" --prepare-only "*)
    exec python3 orchestration.py "$@"
    ;;
esac

echo "Cache flushing needs sudo in WSL. Authenticate once; no sudoers change is made."
sudo -v
(
  while true; do
    sudo -n -v
    sleep 60
  done
) &
SUDO_KEEPALIVE_PID=$!
trap 'kill "$SUDO_KEEPALIVE_PID" 2>/dev/null || true' EXIT INT TERM

python3 orchestration.py "$@"
