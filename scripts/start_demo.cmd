@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_demo.ps1"
echo.
echo [start_demo] window kept open for reading logs. Press any key to close.
pause >nul
