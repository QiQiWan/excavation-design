@echo off
setlocal
cd /d "%~dp0"
powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0scripts\test-backend.ps1" fast
if errorlevel 1 goto :fail
pushd "%~dp0apps\web"
if not exist node_modules npm ci
if errorlevel 1 goto :fail
npm test
if errorlevel 1 goto :fail
npm run build
if errorlevel 1 goto :fail
popd
echo [PitGuard] Current source verification completed. No engineering approval is implied.
exit /b 0
:fail
echo [PitGuard] Current source verification failed. Check the output above.
exit /b 1
