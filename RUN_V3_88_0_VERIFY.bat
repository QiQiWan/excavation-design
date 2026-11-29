@echo off
setlocal
cd /d "%~dp0"
echo [PitGuard] V3.88.0 verification filename is retained as a compatibility alias.
call "%~dp0RUN_CURRENT_VERIFY.bat" %*
exit /b %errorlevel%
