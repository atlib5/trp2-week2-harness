#!/usr/bin/env bash
# Start the harness front door locally for development.
# Usage: scripts/run_dev.sh
# Requires: .env with SIMHOURS_REGISTRATION_SECRET set (or a dev placeholder).
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
  echo "ERROR: .env not found. Copy .env.example to .env first." >&2
  exit 1
fi

exec uv run uvicorn harness.app:create_app \
  --factory \
  --host "${HARNESS_HOST:-127.0.0.1}" \
  --port "${HARNESS_PORT:-8090}"
