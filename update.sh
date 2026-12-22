#!/usr/bin/env bash
set -euo pipefail

# Safe updater for local git + Python (uv) installs.
# Never touches data/ or .env.
cd "$(dirname "$0")"

echo "Pulling latest updates (fast-forward only)..."
git pull --ff-only origin main

echo "Updating Python dependencies..."
if command -v uv >/dev/null 2>&1; then
  uv pip install --python .venv/bin/python -r requirements.txt
else
  .venv/bin/pip install -r requirements.txt
fi

echo "Running test suite..."
.venv/bin/pytest -q

if command -v systemctl >/dev/null 2>&1 && systemctl --user is-active --quiet costco-adjust.service 2>/dev/null; then
  echo "Restarting costco-adjust.service..."
  systemctl --user restart costco-adjust.service
  echo "Done! Costco Adjust updated and restarted."
else
  echo "Done! Restart your running uvicorn process to apply the update."
fi
