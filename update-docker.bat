@echo off
REM Safe updater for Docker Desktop installs on Windows.
REM Your data\ folder and .env file are untouched.
cd /d "%~dp0"

if exist .git (
  echo Pulling latest repo files...
  git pull --ff-only origin main
)

echo Rebuilding and restarting container...
docker compose pull --ignore-pull-failures
docker compose up -d --build
echo Done! Open http://localhost:8088
pause
