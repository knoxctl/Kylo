@echo off
title KYLO - Minecraft Name Sweeper
cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (
    set "PY=py -3"
) else (
    where python >nul 2>nul
    if %errorlevel%==0 (
        set "PY=python"
    ) else (
        echo [!] Python 3 not found. Download it from https://www.python.org/downloads/
        echo     Make sure to check "Add Python to PATH" during installation.
        pause
        exit /b 1
    )
)

%PY% -c "import requests, rich" >nul 2>nul
if not %errorlevel%==0 (
    echo [*] Installing required packages...
    %PY% -m pip install -r requirements.txt
    if not %errorlevel%==0 (
        echo [!] Failed to install dependencies.
        pause
        exit /b 1
    )
)

%PY% kylo.py %*
pause