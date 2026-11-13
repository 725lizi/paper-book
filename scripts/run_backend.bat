@REM One-click backend start: run uvicorn from the project root on 0.0.0.0:8010.
@echo off
setlocal

REM Move to the project root (parent of this scripts folder) so backend.main and .env resolve.
cd /d "%~dp0.."

if not defined HOST set "HOST=0.0.0.0"
if not defined PORT set "PORT=8010"
if not defined PYTHON set "PYTHON=python"
REM Set RELOAD=1 for development hot reload (off by default for a stable one-click start).
if not defined RELOAD set "RELOAD=0"

set "RELOAD_ARG=--reload"
if "%RELOAD%"=="0" set "RELOAD_ARG="

echo [run_backend] root=%CD% python=%PYTHON% url=http://%HOST%:%PORT%
"%PYTHON%" -m uvicorn backend.main:app --host %HOST% --port %PORT% %RELOAD_ARG% %*
if errorlevel 1 (
    echo [run_backend] Failed to start. Run: "%PYTHON%" -m pip install -r requirements.txt
    exit /b 1
)
endlocal
