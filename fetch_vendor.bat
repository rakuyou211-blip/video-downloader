@echo off
rem Download yt-dlp into vendor\ so the app can start fully offline from source.
rem (The EXE from Releases already bundles yt-dlp; this is only for running from source.)
setlocal
cd /d "%~dp0"

set "PY="
py -c "import sys" >nul 2>nul
if %errorlevel%==0 set "PY=py"
if not defined PY (
    python -c "import sys" >nul 2>nul
    if %errorlevel%==0 set "PY=python"
)
if not defined PY (
    echo [ERROR] Python 3 was not found. Install it from https://www.python.org/downloads/
    pause
    exit /b 1
)

echo Downloading yt-dlp into vendor\ ...
%PY% -m pip install --target vendor --upgrade yt-dlp
if errorlevel 1 (
    echo [ERROR] Failed. Check your internet connection.
    pause
    exit /b 1
)
echo.
echo Done. yt-dlp is now bundled in vendor\ for offline use.
pause
endlocal
