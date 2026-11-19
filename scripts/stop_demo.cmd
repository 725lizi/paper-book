@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop_demo.ps1"
echo.
echo [stop_demo] done. Press any key to close.
pause >nul
