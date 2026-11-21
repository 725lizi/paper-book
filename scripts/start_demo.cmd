@echo off
cd /d "%~dp0"
rem Keep this window open while testing: the demo server runs as a child of this
rem console. Closing the window stops the server too (use stop_demo.cmd to stop
rem it without closing, then press any key here).
echo [start_demo] Starting paper-book demo server (port 8010)...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_demo.ps1"
echo.
echo [start_demo] Server is running in this window. Keep it open while testing.
echo [start_demo] Open the URL printed above (it ends with ?v=... so the browser
echo [start_demo] cannot reuse an old cached page).
echo [start_demo] Press any key to close this window; the server stops with it.
pause >nul