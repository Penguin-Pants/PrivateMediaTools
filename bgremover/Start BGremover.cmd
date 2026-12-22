@echo off
rem Double-click to start BGremover. The first start installs it and needs a network connection.
cd /d "%~dp0"
where node >nul 2>nul || (echo Install Node.js 20 or later from https://nodejs.org, then try again. & pause & exit /b 1)
if not exist "web\models\onnx-community\BiRefNet_lite-ONNX\onnx\model.onnx" (
  call npm ci || (pause & exit /b 1)
  call npm run setup || (pause & exit /b 1)
)
node scripts\serve.mjs --open || pause
