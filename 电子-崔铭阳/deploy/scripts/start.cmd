@echo off
setlocal
rem Double-click entry point. Bypasses the PowerShell execution policy for this
rem process only, then runs start.ps1 from the delivery root.
cd /d "%~dp0..\.."
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" %*
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" (
    echo.
    echo [ERROR] Failed with exit code %CODE%. Check logs\server.err.log
)
echo.
pause
exit /b %CODE%
