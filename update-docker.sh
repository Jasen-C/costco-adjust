#!/usr/bin/env bash
set -euo pipefail

# Safe updater for Docker Compose installs (Mac / Linux).
# Your data/ folder and .env file are untouched.
cd "$(dirname "$0")"

if [ -d .git ]; then
  echo "Pulling latest repo files..."
  git pull --ff-only origin main
fi

echo "Rebuilding and restarting container..."
docker compose pull --ignore-pull-failures || true
docker compose up -d --build
echo "Done! Open http://localhost:8088"
