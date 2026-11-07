@REM Windows one-click start: check Python, then delegate to scripts\dev.py.
@echo off
setlocal EnableExtensions
cd /d "%~dp0.."

REM Prefer the Python 3.13 launcher, then fall back to python on PATH.
set "PYTHON_CMD="
where py >nul 2>nul
if not errorlevel 1 (
    py -3.13 -c "import sys" >nul 2>nul
    if not errorlevel 1 set "PYTHON_CMD=py -3.13"
)

if not defined PYTHON_CMD (
    where python >nul 2>nul
    if not errorlevel 1 set "PYTHON_CMD=python"
)

if not defined PYTHON_CMD (
    echo [dev] Python not found. Install Python 3.13 and add it to PATH.
    echo [dev] Download: https://www.python.org/downloads/
    exit /b 1
)

%PYTHON_CMD% "%~dp0dev.py"
set "EXIT_CODE=%ERRORLEVEL%"
endlocal & exit /b %EXIT_CODE%
