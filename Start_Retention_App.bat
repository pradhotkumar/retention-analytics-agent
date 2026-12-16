@echo off
title Retention Analytics Agent
cd /d "%~dp0"

echo ==========================================================
echo    Retention Analytics Agent - HR ^& OB Dashboard
echo ==========================================================
echo.
echo Starting up... Please wait a few seconds.
echo Your web browser will open automatically.
echo Keep this small window open while using the dashboard,
echo and simply close it when you are done.
echo.

set "PY_CMD="
where python >nul 2>nul
if %errorlevel%==0 (
    set "PY_CMD=python"
) else (
    where py >nul 2>nul
    if %errorlevel%==0 (
        set "PY_CMD=py -3"
    )
)

if "%PY_CMD%"=="" (
    echo [Setup Needed] Python was not found on this computer.
    echo Please install Python from https://www.python.org/downloads/
    echo ^(Make sure to check "Add Python to PATH" during installation.^)
    echo.
    pause
    exit /b 1
)

REM Check if dashboard is already open on port 8000
%PY_CMD% -c "import socket, sys; s=socket.socket(); s.settimeout(0.5); r=s.connect_ex(('127.0.0.1', 8000)); s.close(); sys.exit(0 if r==0 else 1)" >nul 2>nul
if %errorlevel%==0 (
    echo Dashboard is already running! Opening your browser...
    start "" "http://127.0.0.1:8000"
    timeout /t 2 >nul
    exit /b 0
)

REM Install lightweight Flask package silently if missing (app also works offline if pip fails)
%PY_CMD% -c "import flask" >nul 2>nul
if not %errorlevel%==0 (
    echo Installing lightweight dashboard helper ^(first-time only^)...
    %PY_CMD% -m pip install -q -r requirements.txt >nul 2>nul
)

REM Ensure SQLite HR database exists
if not exist "hr_retention.db" (
    echo Preparing HR database ^(300 employee records^)...
    %PY_CMD% setup_db.py
)

echo Dashboard ready at http://127.0.0.1:8000
%PY_CMD% app.py --open-browser
pause
