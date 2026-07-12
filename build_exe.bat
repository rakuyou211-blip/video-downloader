@echo off
rem Build a standalone Windows EXE (runs without Python installed).
rem Output: dist\VideoDownloader.exe
setlocal
cd /d "%~dp0"
set "PY=py"
where py >nul 2>nul
if errorlevel 1 set "PY=python"

%PY% -m pip install --user --upgrade pyinstaller yt-dlp curl_cffi
%PY% -m PyInstaller --noconfirm --clean --onefile --noconsole ^
  --name VideoDownloader --icon icon.ico ^
  --add-data "icon.ico;." --add-data "icon.png;." ^
  video_downloader.py
if errorlevel 1 (
    echo [ERROR] Build failed.
    pause
    exit /b 1
)
echo.
echo Done. EXE: dist\VideoDownloader.exe
pause
endlocal
