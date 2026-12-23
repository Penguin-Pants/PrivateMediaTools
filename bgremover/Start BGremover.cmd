@echo off
rem Double-click to start BGremover. The first start and the start after an update install it and need a network connection.
cd /d "%~dp0"
where node >nul 2>nul || (echo Install Node.js 20.15 or later from https://nodejs.org, then try again. & pause & exit /b 1)
rem The check finds an interrupted setup and an update of BGremover.
node scripts\setup.mjs --check || (
  call npm ci || (pause & exit /b 1)
  call npm run setup || (pause & exit /b 1)
)
node scripts\serve.mjs --open || pause
