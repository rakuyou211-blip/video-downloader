@echo off
rem One-time setup for the video downloader (installs Python packages,
rem and offers to install ffmpeg / aria2 via winget).
setlocal

rem Find a working Python: prefer the py launcher, fall back to python on PATH.
set "PY="
py -c "import sys" >nul 2>nul
if %errorlevel%==0 set "PY=py"
if not defined PY (
    python -c "import sys" >nul 2>nul
    if %errorlevel%==0 set "PY=python"
)
if not defined PY (
    echo [ERROR] Python 3 was not found.
    echo Please install Python 3 from https://www.python.org/downloads/
    pause
    exit /b 1
)

echo Installing Python packages (yt-dlp, curl_cffi)...
%PY% -m pip install --user --upgrade yt-dlp curl_cffi
if errorlevel 1 (
    echo [ERROR] pip install failed. Check your internet connection.
    pause
    exit /b 1
)

where winget >nul 2>nul
if errorlevel 1 (
    echo.
    echo winget was not found ^(older Windows 10 / LTSC / N editions^).
    echo To use high-quality merge / MP3 convert, install ffmpeg manually:
    echo   - Install "App Installer" from the Microsoft Store, then re-run setup.bat, or
    echo   - Download ffmpeg from https://www.gyan.dev/ffmpeg/builds/ and add it to PATH
    echo   - You can also use the "ffmpeg を導入" button inside the app.
    goto :finish
)

where ffmpeg >nul 2>nul
if errorlevel 1 (
    echo.
    echo ffmpeg was not found. It is needed for high-quality merge / MP3 convert.
    choice /m "Install ffmpeg now via winget"
    if not errorlevel 2 winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements
)

where aria2c >nul 2>nul
if errorlevel 1 (
    echo.
    echo aria2c (optional, faster downloads) was not found.
    choice /m "Install aria2 now via winget"
    if not errorlevel 2 winget install -e --id aria2.aria2 --accept-package-agreements --accept-source-agreements
)

:finish
echo.
echo Setup complete. Start the app by double-clicking the launcher .bat file.
pause
endlocal
