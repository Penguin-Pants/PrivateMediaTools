@echo off
rem Startup checks local files only.
cd /d "%~dp0"
where node >nul 2>nul || (echo Install Node.js 20.15 or later from https://nodejs.org, then try again. & pause & exit /b 1)
rem The check finds an interrupted setup and an update of BGremover.
node scripts\setup.mjs --check || (
  echo Setup required. Run npm ci and npm run setup in this folder before you start.
  pause
  exit /b 1
)
node scripts\serve.mjs --open || pause
