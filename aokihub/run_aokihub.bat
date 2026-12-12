@echo off
setlocal
cd /d "%~dp0"

where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw "app.py"
    exit /b 0
)

where python >nul 2>nul
if %errorlevel%==0 (
    python "app.py"
    exit /b 0
)

echo.
echo   Python was not found on PATH.
echo   Install Python 3.10+ from https://www.python.org/downloads/ and retry.
echo.
pause
